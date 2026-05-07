"""Subscribes to macOS Accessibility (AX) notifications on the frontmost
application and emits semantic events.

Note: AirTouch's own process is excluded — otherwise the floating recorder
panel would record its own timer ticks, status labels, and Stop button.

Step A scope: a console logger. Useful as a standalone diagnostic to verify
that AirTouch can observe the user's interactions semantically (e.g. seeing
'AXPress · AXButton · "New Tab"' instead of just a click coordinate).

Later steps will (B) feed these events into the macro recorder alongside HID
events, (C) replay them via AX tree walk, and (D) dedupe overlapping HID
events in the optimizer.

Usage (standalone):
    rec = AXRecorder(on_event=print)
    rec.start()                # begins observing the frontmost app
    # ... user interacts with UI ...
    rec.stop()

It auto-reattaches the observer when the frontmost app changes.
"""
from __future__ import annotations

import os
import time
from typing import Callable

_OWN_PID = os.getpid()
# Roles that are read-only or display-only; AXValueChanged on these is
# almost always a UI tick (timer, status label) and replaying it does
# nothing useful. We drop them at capture time.
_NOISY_ROLES = {"AXStaticText", "AXProgressIndicator", "AXImage"}

import ApplicationServices as AX
import objc
from AppKit import NSWorkspace, NSWorkspaceDidActivateApplicationNotification
from CoreFoundation import (
    CFRunLoopAddSource,
    CFRunLoopGetCurrent,
    CFRunLoopRemoveSource,
    kCFRunLoopDefaultMode,
)
from Foundation import NSObject

# AX notifications worth tracking. We only subscribe to events that
# represent something the user actively did — clicks (AXPressed), typed
# values (AXValueChanged on editable roles), and menu picks
# (AXMenuItemSelected). Focus / window / scroll changes are ambient app
# state and produce noise we don't want in the recording.
_NOTIFICATIONS = (
    "AXValueChanged",
    "AXMenuItemSelected",
    "AXPressed",
)

# AXValueChanged fires on every kind of value-bearing element including
# read-only ones (status text, progress bars). We only want it for
# elements the user can actively type or pick into.
_USER_INPUT_ROLES = {
    "AXTextField",
    "AXTextArea",
    "AXComboBox",
    "AXSearchField",
    "AXCheckBox",
    "AXRadioButton",
    "AXSlider",
}


def _attr(element, name: str):
    err, val = AX.AXUIElementCopyAttributeValue(element, name, None)
    if err != AX.kAXErrorSuccess:
        return None
    return val


def _describe(element) -> dict:
    """Pull a small set of useful attributes off an AX element, plus its
    enclosing window title for disambiguation."""
    role = _attr(element, "AXRole") or ""
    title = _attr(element, "AXTitle") or ""
    desc = _attr(element, "AXDescription") or ""
    value = _attr(element, "AXValue")
    if value is not None and not isinstance(value, (str, int, float, bool)):
        value = None
    label = title or desc or ""
    return {
        "role": str(role),
        "title": str(label),
        "value": value if isinstance(value, (str, int, float, bool)) else None,
        "window_title": _enclosing_window_title(element),
    }


def _enclosing_window_title(element) -> str:
    """Walk up via AXWindow / AXParent until we find the AXWindow ancestor
    (or hit a top). Returns the window title (best-effort) for use as a
    disambiguator on replay."""
    # Some elements expose AXWindow directly.
    win = _attr(element, "AXWindow")
    if win is None:
        node = element
        for _ in range(20):
            parent = _attr(node, "AXParent")
            if parent is None:
                break
            node_role = _attr(parent, "AXRole") or ""
            if str(node_role) == "AXWindow":
                win = parent
                break
            node = parent
    if win is None:
        return ""
    title = _attr(win, "AXTitle")
    return str(title) if title else ""


class AXRecorder:
    def __init__(self, on_event: Callable[[dict], None]):
        self._on_event = on_event
        self._observer = None
        self._observed_pid: int | None = None
        self._app_elem = None
        self._run_loop_source = None
        self._workspace_observer = _AXWorkspaceObserver.alloc().initWithRecorder_(self)
        self._active = False

    # ---- public ------------------------------------------------------------

    def start(self) -> bool:
        if self._active:
            return True
        # Subscribe to "frontmost app changed" first so we follow focus.
        center = NSWorkspace.sharedWorkspace().notificationCenter()
        center.addObserver_selector_name_object_(
            self._workspace_observer,
            "appActivated:",
            NSWorkspaceDidActivateApplicationNotification,
            None,
        )
        ok = self._attach_to_frontmost()
        self._active = True
        return ok

    def stop(self):
        if not self._active:
            return
        self._active = False
        center = NSWorkspace.sharedWorkspace().notificationCenter()
        center.removeObserver_(self._workspace_observer)
        self._detach()

    # ---- internals ---------------------------------------------------------

    def _attach_to_frontmost(self) -> bool:
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return False
        pid = int(app.processIdentifier())
        if pid == _OWN_PID:
            # Frontmost is AirTouch itself (e.g. the floating recorder
            # panel just appeared). Don't observe ourselves.
            self._detach()
            return False
        if pid == self._observed_pid:
            return True
        self._detach()

        app_elem = AX.AXUIElementCreateApplication(pid)
        err, observer = AX.AXObserverCreate(pid, _ax_callback, None)
        if err != AX.kAXErrorSuccess or observer is None:
            return False

        # Stash a reference to self on the observer via context (the
        # callback has no closure access to instance state).
        _OBSERVER_TO_RECORDER[id(observer)] = self

        for notif in _NOTIFICATIONS:
            AX.AXObserverAddNotification(
                observer, app_elem, notif, id(observer)
            )

        source = AX.AXObserverGetRunLoopSource(observer)
        CFRunLoopAddSource(CFRunLoopGetCurrent(), source, kCFRunLoopDefaultMode)

        self._observer = observer
        self._observed_pid = pid
        self._app_elem = app_elem
        self._run_loop_source = source
        self._app_name = str(app.localizedName())
        return True

    def _detach(self):
        if self._observer is not None and self._run_loop_source is not None:
            CFRunLoopRemoveSource(
                CFRunLoopGetCurrent(), self._run_loop_source, kCFRunLoopDefaultMode
            )
        if self._observer is not None:
            _OBSERVER_TO_RECORDER.pop(id(self._observer), None)
        self._observer = None
        self._observed_pid = None
        self._app_elem = None
        self._run_loop_source = None
        self._app_name = ""

    def _on_workspace_app_activated(self):
        if self._active:
            self._attach_to_frontmost()

    def _emit(self, notification: str, element):
        if element is None:
            return
        # Belt-and-suspenders: never emit events from our own process even
        # if attachment slipped through.
        if self._observed_pid == _OWN_PID:
            return
        info = _describe(element)
        role = info.get("role") or ""
        # AXValueChanged: only emit when the user could actually have caused
        # the change (text fields, combos, checkboxes, etc.). Status labels,
        # progress bars, and any other passive value updates are noise.
        if notification == "AXValueChanged" and role not in _USER_INPUT_ROLES:
            return
        # Belt-and-suspenders: still drop the legacy noisy roles even if
        # somehow they slipped through.
        if (
            notification == "AXValueChanged"
            and role in _NOISY_ROLES
        ):
            return
        event = {
            "type": "ax_event",
            "notification": notification,
            "app": getattr(self, "_app_name", "") or "",
            **info,
            "ts_ms": int(time.monotonic() * 1000),
        }
        try:
            self._on_event(event)
        except Exception:
            # Don't let consumer exceptions kill the AX run loop, but
            # surface them so they aren't silently lost.
            import sys, traceback
            print("[AXRecorder] on_event raised:", file=sys.stderr)
            traceback.print_exc()


# Global observer→recorder map: AXObserverCreate's callback is a plain C
# function with refcon, so we can't bind self directly. id(observer) is
# passed in as refcon and looked up here.
_OBSERVER_TO_RECORDER: dict[int, AXRecorder] = {}


@objc.callbackFor(AX.AXObserverCreate)
def _ax_callback(observer, element, notification, refcon):
    rec = _OBSERVER_TO_RECORDER.get(int(refcon))
    if rec is None:
        return
    notif = str(notification) if notification is not None else ""
    rec._emit(notif, element)


class _AXWorkspaceObserver(NSObject):
    # ObjC ivar — see comment in app.py:_Tick.
    recorder = objc.ivar()

    def initWithRecorder_(self, recorder):
        self = objc.super(_AXWorkspaceObserver, self).init()
        if self is None:
            return None
        self.recorder = recorder
        return self

    def appActivated_(self, _notification):
        self.recorder._on_workspace_app_activated()
