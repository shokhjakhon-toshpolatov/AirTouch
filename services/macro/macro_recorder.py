"""Records system-wide mouse + keyboard events (HID stream) plus, when the
AX recorder is available, semantic AX events (button presses, text-field
value changes, menu selections) into a single timestamped event list.

The optimizer / player can use the AX entries to compress or replace HID
events with higher-fidelity ops."""
import os
import sys
import time
import traceback

import objc
import Quartz
from AppKit import (
    NSWorkspace,
    NSWorkspaceDidActivateApplicationNotification,
    NSWorkspaceDidLaunchApplicationNotification,
)
from Foundation import NSObject

from services.macro.ax_recorder import AXRecorder
from services.macro.macro_events import KEY_ESCAPE

_OWN_PID = os.getpid()


class MacroRecorder:
    """Listens to system input via CGEventTap. Esc stops recording (and is excluded
    from the resulting event list)."""

    def __init__(self):
        self._tap = None
        self._run_loop_source = None
        self._events: list[dict] = []
        self._start_ts: float | None = None
        self._last_event_ts: float | None = None
        self._on_finished = None
        self._on_error = None
        self._active = False
        self._ax_recorder: AXRecorder | None = None
        self._workspace_observer = None
        self._last_activated_pid: int | None = None

    def is_active(self) -> bool:
        return self._active

    def start(self, on_finished, on_error) -> bool:
        """Returns True if recording began. False on permission failure."""
        if self._active:
            return False
        self._on_finished = on_finished
        self._on_error = on_error
        self._events = []
        self._start_ts = time.monotonic()
        self._last_event_ts = self._start_ts

        mask = (
            (1 << Quartz.kCGEventLeftMouseDown)
            | (1 << Quartz.kCGEventLeftMouseUp)
            | (1 << Quartz.kCGEventRightMouseDown)
            | (1 << Quartz.kCGEventRightMouseUp)
            | (1 << Quartz.kCGEventMouseMoved)
            | (1 << Quartz.kCGEventLeftMouseDragged)
            | (1 << Quartz.kCGEventRightMouseDragged)
            | (1 << Quartz.kCGEventKeyDown)
            | (1 << Quartz.kCGEventKeyUp)
            | (1 << Quartz.kCGEventFlagsChanged)
            | (1 << Quartz.kCGEventScrollWheel)
        )

        self._tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            mask,
            self._callback,
            None,
        )
        if self._tap is None:
            if self._on_error:
                self._on_error(
                    "Input Monitoring permission required. "
                    "Open System Settings → Privacy & Security → Input Monitoring "
                    "and enable AirTouch."
                )
            return False

        self._run_loop_source = Quartz.CFMachPortCreateRunLoopSource(None, self._tap, 0)
        Quartz.CFRunLoopAddSource(
            Quartz.CFRunLoopGetMain(),
            self._run_loop_source,
            Quartz.kCFRunLoopCommonModes,
        )
        Quartz.CGEventTapEnable(self._tap, True)
        self._active = True

        # AX recorder runs alongside HID. Failure to attach (rare; usually
        # means accessibility permission missing on the focused app) is not
        # fatal — recording continues HID-only.
        try:
            self._ax_recorder = AXRecorder(on_event=self._on_ax_event)
            self._ax_recorder.start()
        except Exception:
            print("[MacroRecorder] AX recorder failed to start; "
                  "continuing HID-only:", file=sys.stderr)
            traceback.print_exc()
            self._ax_recorder = None

        # Workspace activation/launch tracker — captures Dock clicks and
        # Cmd+Tab as `open_app` events so the optimizer can dedupe the
        # surrounding mouse/keyboard noise and replay launches as a single
        # `open -a APP` instead of clicking pixel-perfect on the dock.
        try:
            self._workspace_observer = _MacroWorkspaceObserver.alloc().initWithRecorder_(self)
            center = NSWorkspace.sharedWorkspace().notificationCenter()
            center.addObserver_selector_name_object_(
                self._workspace_observer, "appActivated:",
                NSWorkspaceDidActivateApplicationNotification, None,
            )
            center.addObserver_selector_name_object_(
                self._workspace_observer, "appLaunched:",
                NSWorkspaceDidLaunchApplicationNotification, None,
            )
        except Exception:
            print("[MacroRecorder] workspace observer setup failed:",
                  file=sys.stderr)
            traceback.print_exc()
            self._workspace_observer = None

        # Seed the recording with an `open_app` for whatever's currently
        # frontmost. This ensures replay always activates the target app
        # first, whether or not it was running at record time and whether
        # or not it's running at replay time. `open -a APP` is idempotent
        # (just activates already-running apps).
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        front_pid = int(front.processIdentifier()) if front is not None else 0
        if front is not None and front_pid != _OWN_PID:
            name = str(front.localizedName() or "")
            if name:
                # Mark as "seed" so the optimizer can drop it later if the
                # user immediately switches to another app — i.e. they
                # weren't actually intending to record actions in this app,
                # they just happened to be in it when clicking Start.
                self._events.append({
                    "type": "open_app",
                    "name": name,
                    "dt_ms": 0,
                    "_seed": True,
                })
                self._last_activated_pid = front_pid
            else:
                self._last_activated_pid = front_pid
        else:
            # Frontmost is AirTouch (e.g. user hadn't clicked back to a
            # real app yet) — let the next activation event fire normally.
            self._last_activated_pid = _OWN_PID
        return True

    def stop(self):
        if not self._active:
            return
        self._active = False
        if self._tap is not None:
            Quartz.CGEventTapEnable(self._tap, False)
            if self._run_loop_source is not None:
                Quartz.CFRunLoopRemoveSource(
                    Quartz.CFRunLoopGetMain(),
                    self._run_loop_source,
                    Quartz.kCFRunLoopCommonModes,
                )
            # Invalidate the CFMachPort so the kernel-side tap is torn
            # down. Without this, repeat start()/stop() cycles pile up
            # live taps that can still call back into half-disposed
            # recorder state.
            Quartz.CFMachPortInvalidate(self._tap)
        self._tap = None
        self._run_loop_source = None
        if self._ax_recorder is not None:
            try:
                self._ax_recorder.stop()
            except Exception:
                print("[MacroRecorder] AX recorder stop failed:", file=sys.stderr)
                traceback.print_exc()
            self._ax_recorder = None
        if self._workspace_observer is not None:
            try:
                NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(
                    self._workspace_observer
                )
            except Exception:
                print("[MacroRecorder] workspace observer removal failed:",
                      file=sys.stderr)
                traceback.print_exc()
            self._workspace_observer = None
        self._last_activated_pid = None
        events = self._events
        self._events = []
        if self._on_finished:
            cb = self._on_finished
            self._on_finished = None
            cb(events)

    def _callback(self, proxy, event_type, event, refcon):
        if not self._active:
            return event
        if event_type == Quartz.kCGEventKeyDown:
            keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if keycode == KEY_ESCAPE:
                Quartz.CFRunLoopPerformBlock(
                    Quartz.CFRunLoopGetMain(),
                    Quartz.kCFRunLoopCommonModes,
                    self.stop,
                )
                return event

        now = time.monotonic()
        dt_ms = int((now - (self._last_event_ts or now)) * 1000)
        self._last_event_ts = now

        recorded = self._encode(event_type, event, dt_ms)
        if recorded is not None:
            self._events.append(recorded)
        return event

    def _on_ax_event(self, ax_event: dict):
        """Called by AXRecorder when a notification fires. Tags it with a
        delta-from-previous timestamp and appends to the same event list."""
        if not self._active:
            return
        now = time.monotonic()
        dt_ms = int((now - (self._last_event_ts or now)) * 1000)
        self._last_event_ts = now
        # Re-key to match HID conventions (`type` is required by player).
        ax_event = dict(ax_event)
        ax_event["dt_ms"] = dt_ms
        self._events.append(ax_event)

    def _on_app_activated(self):
        """Workspace fired NSWorkspaceDidActivateApplicationNotification.
        Synthesize an `open_app` event for any non-AirTouch activation that
        differs from the previously-tracked frontmost app, so a Dock click
        compresses to `open -a APP` on replay instead of literal click coords."""
        if not self._active:
            return
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return
        pid = int(app.processIdentifier())
        if pid == _OWN_PID:
            return
        if pid == self._last_activated_pid:
            return
        self._last_activated_pid = pid
        name = str(app.localizedName() or "")
        if not name:
            return
        now = time.monotonic()
        dt_ms = int((now - (self._last_event_ts or now)) * 1000)
        self._last_event_ts = now
        self._events.append({
            "type": "open_app",
            "name": name,
            "dt_ms": dt_ms,
        })

    @staticmethod
    def _encode(event_type, event, dt_ms):
        loc = Quartz.CGEventGetLocation(event)
        x, y = int(loc.x), int(loc.y)
        if (
            event_type == Quartz.kCGEventMouseMoved
            or event_type == Quartz.kCGEventLeftMouseDragged
            or event_type == Quartz.kCGEventRightMouseDragged
        ):
            return {"type": "mouse_move", "x": x, "y": y, "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventLeftMouseDown:
            return {"type": "mouse_down", "button": "left", "x": x, "y": y, "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventLeftMouseUp:
            return {"type": "mouse_up", "button": "left", "x": x, "y": y, "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventRightMouseDown:
            return {"type": "mouse_down", "button": "right", "x": x, "y": y, "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventRightMouseUp:
            return {"type": "mouse_up", "button": "right", "x": x, "y": y, "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventScrollWheel:
            dy = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis1)
            dx = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGScrollWheelEventDeltaAxis2)
            return {"type": "scroll", "dx": int(dx), "dy": int(dy), "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventKeyDown:
            keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            flags = Quartz.CGEventGetFlags(event)
            return {"type": "key_down", "code": int(keycode), "flags": int(flags), "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventKeyUp:
            keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            flags = Quartz.CGEventGetFlags(event)
            return {"type": "key_up", "code": int(keycode), "flags": int(flags), "dt_ms": dt_ms}
        if event_type == Quartz.kCGEventFlagsChanged:
            keycode = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            flags = Quartz.CGEventGetFlags(event)
            return {"type": "key_down", "code": int(keycode), "flags": int(flags), "dt_ms": dt_ms}
        return None


class _MacroWorkspaceObserver(NSObject):
    # ObjC ivar — see comment in app.py:_Tick.
    recorder = objc.ivar()

    def initWithRecorder_(self, recorder):
        self = objc.super(_MacroWorkspaceObserver, self).init()
        if self is None:
            return None
        self.recorder = recorder
        return self

    def appActivated_(self, _notification):
        self.recorder._on_app_activated()

    def appLaunched_(self, _notification):
        self.recorder._on_app_activated()
