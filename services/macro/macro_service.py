from typing import Callable

from core.config import GestureConfig
from services.macro.macro_optimizer import MacroOptimizer
from services.macro.macro_recorder import MacroRecorder


class MacroService:
    def __init__(
        self,
        config: GestureConfig,
        recorder: MacroRecorder,
        on_config_changed: Callable[[], None],
        ui_sync: Callable[[], None],
        on_capture_done: Callable[[int], None] | None = None,
    ):
        self._config = config
        self._recorder = recorder
        self._optimizer = MacroOptimizer()
        self._recording_slot: int | None = None
        self._error: str = ""
        self._on_config_changed = on_config_changed
        self._ui_sync = ui_sync
        self._on_capture_done = on_capture_done

    def is_active(self) -> bool:
        return self._recorder.is_active()

    def start(self, slot_index: int) -> bool:
        if slot_index < 0 or slot_index >= len(self._config.actions):
            return False
        if self._recorder.is_active():
            return False
        print(f"[MacroService] capture STARTING for slot {slot_index}", flush=True)
        self._recording_slot = slot_index
        self._error = ""

        def on_finished(events):
            print(f"[MacroService] capture STOPPED — {len(events)} raw events", flush=True)
            optimized = self._optimizer.optimize(events)
            print(f"[MacroService] optimized to {len(optimized)} events", flush=True)
            if 0 <= slot_index < len(self._config.actions):
                self._config.actions[slot_index].events = optimized
                self._on_config_changed()
            self._recording_slot = None
            self._ui_sync()
            if self._on_capture_done is not None:
                self._on_capture_done(slot_index)

        def on_error(msg):
            self._error = msg
            self._recording_slot = None
            self._ui_sync()
            if self._on_capture_done is not None:
                self._on_capture_done(slot_index)

        ok = self._recorder.start(on_finished, on_error)
        if not ok:
            self._recording_slot = None
        self._ui_sync()
        return ok

    def stop(self):
        self._recorder.stop()

    def recording_slot(self) -> int | None:
        return self._recording_slot

    def error(self) -> str:
        return self._error
