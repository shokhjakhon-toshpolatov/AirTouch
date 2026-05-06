"""Borderless top-right floating panel that hosts macro-recording controls.

The panel is shown when the user hits 'Record' on an action slot. It exposes
three buttons:
  Start recording — calls into AirTouch to begin capturing HID events.
  Stop recording  — stops capture; the recorded events are saved to the slot.
  Cancel          — closes the panel without recording / discards.

The main settings window is hidden while the recorder is visible so it does
not pollute the captured stream.
"""
from typing import TYPE_CHECKING

import objc
from AppKit import (
    NSApp,
    NSBackingStoreBuffered,
    NSButton,
    NSColor,
    NSEvent,
    NSFont,
    NSObject,
    NSPanel,
    NSPointInRect,
    NSScreen,
    NSStatusWindowLevel,
    NSTextField,
    NSView,
    NSVisualEffectView,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import (
    NSDate,
    NSMakeRect,
    NSRunLoop,
    NSRunLoopCommonModes,
    NSTimer,
)

# NSVisualEffectView material for floating HUD-style overlays. Defined as
# a constant since the symbolic name isn't always exported.
VE_MATERIAL_HUD = 12  # NSVisualEffectMaterialHUDWindow
VE_BLEND_BEHIND = 0
VE_STATE_ACTIVE = 1

if TYPE_CHECKING:
    from app import AirTouch


PANEL_W = 240.0
PANEL_H = 110.0
EDGE_INSET = 24.0


class FloatingRecorder:
    def __init__(self, app: "AirTouch"):
        self._app = app
        self._slot_idx: int | None = None
        self._panel: NSPanel | None = None
        self._timer: NSTimer | None = None
        self._target = _RecorderTarget.alloc().initWithRecorder_(self)
        self._title_label: NSTextField | None = None
        self._timer_label: NSTextField | None = None
        self._start_btn: NSButton | None = None
        self._stop_btn: NSButton | None = None
        self._cancel_btn: NSButton | None = None
        self._capture_started_at_ms: float | None = None

    # ---- public API used by AirTouch ---------------------------------------

    def open(self, slot_idx: int):
        if self._panel is not None:
            return
        self._slot_idx = slot_idx
        slot_name = self._slot_name()
        try:
            self._build_panel(slot_name)
        except Exception:
            # If panel construction fails partway through we must still
            # tear down whatever was created so the next open() doesn't
            # see a half-built state. The timer hasn't started yet, so
            # nothing to invalidate there.
            if self._panel is not None:
                self._panel.orderOut_(None)
                self._panel = None
            self._slot_idx = None
            raise
        self._start_ui_timer()

    def close(self):
        self._stop_ui_timer()
        if self._panel is not None:
            self._panel.orderOut_(None)
            self._panel = None
        self._slot_idx = None
        self._capture_started_at_ms = None

    def is_open(self) -> bool:
        return self._panel is not None

    # ---- button handlers (called from _RecorderTarget) ---------------------

    def on_start(self):
        if self._slot_idx is None or self._capture_started_at_ms is not None:
            return
        if self._app.begin_macro_capture(self._slot_idx):
            from time import time
            self._capture_started_at_ms = time() * 1000.0
            self._refresh_buttons(recording=True)

    def on_stop(self):
        if self._capture_started_at_ms is None:
            return
        self._app.stop_macro_recording()
        # MacroService callback will trigger close() via app.on_macro_finished.

    def on_cancel(self):
        if self._capture_started_at_ms is not None:
            self._app.stop_macro_recording()
        self.close()

    # ---- internals ---------------------------------------------------------

    def _slot_name(self) -> str:
        if self._slot_idx is None:
            return ""
        actions = self._app.config.actions
        if 0 <= self._slot_idx < len(actions):
            slot = actions[self._slot_idx]
            return slot.name or "Untitled"
        return ""

    def _build_panel(self, slot_name: str):
        screen = self._screen_under_cursor()
        sf = screen.frame()
        x = sf.origin.x + sf.size.width - PANEL_W - EDGE_INSET
        y = sf.origin.y + sf.size.height - PANEL_H - EDGE_INSET
        rect = NSMakeRect(x, y, PANEL_W, PANEL_H)

        style = (
            NSWindowStyleMaskBorderless
            | NSWindowStyleMaskNonactivatingPanel
        )
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, style, NSBackingStoreBuffered, False
        )
        panel.setLevel_(NSStatusWindowLevel)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setMovableByWindowBackground_(True)
        panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
        )

        # NSVisualEffectView gives us a system-blurred HUD background that
        # respects the user's appearance (light/dark) and high-contrast
        # accessibility setting — instead of a hardcoded near-black box.
        content = NSVisualEffectView.alloc().initWithFrame_(
            NSMakeRect(0, 0, PANEL_W, PANEL_H)
        )
        content.setMaterial_(VE_MATERIAL_HUD)
        content.setBlendingMode_(VE_BLEND_BEHIND)
        content.setState_(VE_STATE_ACTIVE)
        content.setWantsLayer_(True)
        content.layer().setCornerRadius_(12.0)
        content.layer().setMasksToBounds_(True)

        title = NSTextField.labelWithString_(f"Recording: {slot_name}")
        title.setFont_(NSFont.systemFontOfSize_(13))
        title.setTextColor_(NSColor.labelColor())
        title.setFrame_(NSMakeRect(14, PANEL_H - 28, PANEL_W - 28, 18))
        content.addSubview_(title)
        self._title_label = title

        timer_lbl = NSTextField.labelWithString_("0.0s")
        timer_lbl.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(11, 0.0))
        timer_lbl.setTextColor_(NSColor.secondaryLabelColor())
        timer_lbl.setFrame_(NSMakeRect(14, PANEL_H - 46, PANEL_W - 28, 14))
        content.addSubview_(timer_lbl)
        self._timer_label = timer_lbl

        start = NSButton.buttonWithTitle_target_action_(
            "Start", self._target, "startClicked:"
        )
        start.setFrame_(NSMakeRect(14, 12, 70, 28))
        start.setKeyEquivalent_("\r")  # Return triggers Start
        content.addSubview_(start)
        self._start_btn = start

        stop = NSButton.buttonWithTitle_target_action_(
            "Stop", self._target, "stopClicked:"
        )
        stop.setFrame_(NSMakeRect(90, 12, 70, 28))
        stop.setEnabled_(False)
        content.addSubview_(stop)
        self._stop_btn = stop

        cancel = NSButton.buttonWithTitle_target_action_(
            "Cancel", self._target, "cancelClicked:"
        )
        cancel.setFrame_(NSMakeRect(166, 12, 60, 28))
        cancel.setKeyEquivalent_("\x1b")  # Esc triggers Cancel
        content.addSubview_(cancel)
        self._cancel_btn = cancel

        panel.setContentView_(content)
        panel.orderFrontRegardless()
        self._panel = panel

    def _screen_under_cursor(self) -> NSScreen:
        """Return the screen containing the mouse cursor; fall back to main."""
        try:
            point = NSEvent.mouseLocation()
            for s in NSScreen.screens():
                if NSPointInRect(point, s.frame()):
                    return s
        except Exception:
            pass
        return NSScreen.mainScreen()

    def _refresh_buttons(self, recording: bool):
        if self._start_btn is not None:
            self._start_btn.setEnabled_(not recording)
        if self._stop_btn is not None:
            self._stop_btn.setEnabled_(recording)
        if self._title_label is not None and self._slot_idx is not None:
            prefix = "Recording" if recording else "Ready"
            self._title_label.setStringValue_(f"{prefix}: {self._slot_name()}")

    def _start_ui_timer(self):
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            0.1, self._target, "tick:", None, True
        )
        # Schedule on the main run loop explicitly — open() may be invoked
        # from a service callback running on a worker thread, in which case
        # currentRunLoop() would attach the timer to a loop that never runs.
        NSRunLoop.mainRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        self._timer = timer

    def _stop_ui_timer(self):
        if self._timer is not None:
            self._timer.invalidate()
            self._timer = None

    def _on_tick(self):
        if self._timer_label is None:
            return
        if self._capture_started_at_ms is None:
            self._timer_label.setStringValue_("Press Start when ready")
            return
        from time import time
        elapsed = (time() * 1000.0 - self._capture_started_at_ms) / 1000.0
        self._timer_label.setStringValue_(f"{elapsed:0.1f}s")


class _RecorderTarget(NSObject):
    # ObjC ivar — see comment in app.py:_Tick.
    recorder = objc.ivar()

    def initWithRecorder_(self, recorder):
        self = objc.super(_RecorderTarget, self).init()
        if self is None:
            return None
        self.recorder = recorder
        return self

    def startClicked_(self, sender):
        self.recorder.on_start()

    def stopClicked_(self, sender):
        self.recorder.on_stop()

    def cancelClicked_(self, sender):
        self.recorder.on_cancel()

    def tick_(self, timer):
        self.recorder._on_tick()
