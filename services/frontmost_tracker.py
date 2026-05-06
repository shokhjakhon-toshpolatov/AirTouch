"""Tracks the most recently active non-AirTouch app so we can re-activate
it when the user wants to record a macro.

When the user opens AirTouch's settings window, AirTouch becomes the
frontmost app. We want to know what the user was using *before* that, so
that when they hit Record we can pop them back into it automatically and
their gestures start in the right context.
"""
from __future__ import annotations

import os

import objc
from AppKit import (
    NSApplicationActivateIgnoringOtherApps,
    NSWorkspace,
    NSWorkspaceDidActivateApplicationNotification,
)
from Foundation import NSObject

_OWN_PID = os.getpid()


class FrontmostTracker:
    def __init__(self):
        self._last_other_pid: int | None = None
        self._observer = _TrackerWorkspaceObserver.alloc().initWithTracker_(self)
        center = NSWorkspace.sharedWorkspace().notificationCenter()
        center.addObserver_selector_name_object_(
            self._observer,
            "appActivated:",
            NSWorkspaceDidActivateApplicationNotification,
            None,
        )
        # Seed with whatever's currently frontmost (if it's not us).
        self._record_current()

    def stop(self):
        center = NSWorkspace.sharedWorkspace().notificationCenter()
        center.removeObserver_(self._observer)

    def _record_current(self):
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return
        pid = int(app.processIdentifier())
        if pid == _OWN_PID:
            return
        self._last_other_pid = pid

    def last_other_app(self):
        """Return the NSRunningApplication for the most recently active
        non-AirTouch app, or None."""
        if self._last_other_pid is None:
            return None
        for app in NSWorkspace.sharedWorkspace().runningApplications():
            if int(app.processIdentifier()) == self._last_other_pid:
                return app
        # Cached pid no longer running — clear and bail.
        self._last_other_pid = None
        return None

    def activate_last_other(self) -> bool:
        """Bring the last-known non-AirTouch app to the front. Returns
        True if we successfully asked the system to activate it."""
        app = self.last_other_app()
        if app is None:
            return False
        return bool(app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps))


class _TrackerWorkspaceObserver(NSObject):
    # ObjC ivar — see comment in app.py:_Tick.
    tracker = objc.ivar()

    def initWithTracker_(self, tracker):
        self = objc.super(_TrackerWorkspaceObserver, self).init()
        if self is None:
            return None
        self.tracker = tracker
        return self

    def appActivated_(self, _notification):
        self.tracker._record_current()
