import signal
import objc
from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
from Foundation import (
    NSObject,
    NSTimer,
    NSRunLoop,
    NSRunLoopCommonModes,
)
from PyObjCTools import AppHelper

from services.camera import CameraSource
from core.config import GestureConfig
from core.engine import GestureEngine
from core.pose import SkeletonRenderer
from services.executor import ActionExecutor
from services.macro.macro_player import MacroPlayer
from services.config_controller import ConfigController
from services.frame_processor import FrameProcessor
from services.frontmost_tracker import FrontmostTracker
from services.macro.macro_recorder import MacroRecorder
from services.macro.macro_service import MacroService
from ui.controller import UIController

FRAME_HZ = 30.0


class AirTouch:
    def __init__(self, config: GestureConfig | None = None):
        self.config = config or GestureConfig()
        self.paused = False
        self._engine: GestureEngine | None = None
        self._camera: CameraSource | None = None
        self._ns_app = None
        self._tick_target = None
        self._skeleton = SkeletonRenderer()
        self._replaying: bool = False
        self._ui = UIController(self)
        self._config_controller = ConfigController(self.config, self._ui)
        self._frontmost_tracker = FrontmostTracker()
        self._macro_service = MacroService(
            self.config,
            MacroRecorder(),
            self._config_controller.on_config_changed,
            self._ui.sync,
            on_capture_done=self._on_macro_capture_done,
        )
        self._frame_processor: FrameProcessor | None = None

    def __enter__(self):
        self._camera = CameraSource().__enter__()
        self._engine = GestureEngine(
            executor=ActionExecutor(self.config),
            macro_player=MacroPlayer(),
            config=self.config,
            on_replay_started=self._on_replay_started,
            on_replay_done=self._on_replay_done,
        )
        self._frame_processor = FrameProcessor(
            self.config,
            self._engine,
            self._camera,
            self._skeleton,
        )
        return self

    def _on_replay_started(self):
        self._replaying = True

    def _on_replay_done(self):
        self._replaying = False

    def __exit__(self, *_):
        self._cleanup()

    def run(self):
        self._print_startup()
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        self._ns_app = NSApplication.sharedApplication()
        self._ns_app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
        self._ui.build()
        self._ns_app.activateIgnoringOtherApps_(True)
        self._tick_target = _Tick.alloc().initWithController_(self)
        timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0 / FRAME_HZ, self._tick_target, "tick:", None, True
        )
        NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSRunLoopCommonModes)
        AppHelper.runEventLoop()

    def show_window(self):
        self._ui.show_window()

    def set_pause(self, value: bool):
        self.paused = bool(value)
        if self._camera is not None:
            if self.paused:
                self._camera.close()
            else:
                self._camera.open()
        self._config_controller.on_config_changed()

    def toggle_pause(self):
        self.set_pause(not self.paused)

    def set_gesture_enabled(self, name: str, value: bool):
        self._config_controller.set_gesture_enabled(name, value)

    def toggle_gesture(self, name: str):
        self._config_controller.toggle_gesture(name)

    def set_tuning(self, field: str, value):
        self._config_controller.set_tuning(field, value)

    # ---- New action API ----------------------------------------------------

    def add_action(self, name: str = "", preset_id: str = "") -> int:
        return self._config_controller.add_action(name, preset_id)

    def delete_action(self, index: int):
        self._config_controller.delete_action(index)

    def set_action_name(self, index: int, name: str):
        self._config_controller.set_action_name(index, name)

    def set_action_preset(self, index: int, preset_id: str):
        self._config_controller.set_action_preset(index, preset_id)

    def set_action_enabled(self, index: int, value: bool):
        self._config_controller.set_action_enabled(index, value)

    def set_action_target_type(self, index: int, target_type: str):
        self._config_controller.set_action_target_type(index, target_type)

    def set_action_target(self, index: int, target: str):
        self._config_controller.set_action_target(index, target)

    def set_action_open_with(self, index: int, open_with: str):
        self._config_controller.set_action_open_with(index, open_with)

    def used_preset_ids(self, exclude_index: int | None = None) -> set[str]:
        return self._config_controller.used_preset_ids(exclude_index)

    # ---- LEGACY: kind/data setter kept so any stale UI binding fails
    # soft instead of crashing. Remove once panes.py is fully migrated.

    def set_action(self, index: int, name: str | None = None,
                   kind: str | None = None, data: str | None = None,
                   enabled: bool | None = None):
        self._config_controller.set_action(index, name, kind, data, enabled)

    def add_action_slot(self):
        self._config_controller.add_action_slot()

    def delete_action_slot(self, index: int):
        self._config_controller.delete_action_slot(index)

    def start_macro_recording(self, slot_index: int) -> bool:
        """Open the floating recorder for the given slot. Capture begins
        when the user clicks Start in the floating window (begin_macro_capture).

        Hides the settings window and re-activates the user's previously
        focused app (e.g. Chrome) so they don't have to manually click
        back into it before starting capture.
        """
        if slot_index < 0 or slot_index >= len(self.config.actions):
            return False
        self._ui.hide_window()
        self._frontmost_tracker.activate_last_other()
        self._ui.open_recorder(slot_index)
        return True

    def begin_macro_capture(self, slot_index: int) -> bool:
        """Actually start the HID listener. Called by the floating recorder's
        Start button after the user is positioned and ready."""
        return self._macro_service.start(slot_index)

    def stop_macro_recording(self):
        self._macro_service.stop()

    def is_macro_recording(self) -> bool:
        return self._macro_service.is_active()

    def macro_recording_slot(self) -> int | None:
        return self._macro_service.recording_slot()

    def macro_error(self) -> str:
        return self._macro_service.error()

    def _on_macro_capture_done(self, slot_index: int):
        """Called by MacroService when capture finishes (success or error).
        Closes the floating recorder and brings the main window back."""
        self._ui.close_recorder()
        self._ui.show_window()

    def apply_preset(self, name: str) -> bool:
        return self._config_controller.apply_preset(name)

    def quit(self):
        self._cleanup()
        AppHelper.stopEventLoop()

    def tick(self):
        if self._frame_processor is None:
            return
        preview_active = self._ui.is_preview_active()
        macro_recording = self._macro_service.is_active()
        self._frame_processor.tick(
            paused=self.paused,
            preview_active=preview_active,
            macro_recording=macro_recording,
            replaying=self._replaying,
            on_preview=self._ui.update_preview,
        )

    def _cleanup(self):
        if self._camera is not None:
            self._camera.close()
            self._camera = None
        self._frame_processor = None

    def _print_startup(self):
        enabled = []
        if self.config.click:
            enabled.append("click")
        if self.config.window_move:
            enabled.append("window move")
        if self.config.dock_mode:
            enabled.append("dock mode")
        if self.config.scroll_mode:
            enabled.append("scroll")
        if self.config.quit_gesture:
            enabled.append("quit gesture")
        print("AirTouch running. Click the hand icon in the menu bar to open the window.")
        print("  Press Ctrl+C here or Quit from the menu/window to stop.")
        print(f"  Active gestures: {', '.join(enabled) if enabled else 'none'}")


class _Tick(NSObject):
    # Declared as ObjC ivars: NSObject subclasses don't accept arbitrary
    # Python attributes — assignment seems to work but can crash under
    # archiving / runtime introspection. objc.ivar() with default '@' type
    # bridges Python objects safely.
    controller = objc.ivar()

    def initWithController_(self, controller):
        self = objc.super(_Tick, self).init()
        if self is None:
            return None
        self.controller = controller
        return self

    def tick_(self, timer):
        self.controller.tick()


if __name__ == "__main__":
    from core.config import GestureConfig
    from services.persistence import load as load_config

    config = load_config() or GestureConfig()
    with AirTouch(config=config) as app:
        app.run()
