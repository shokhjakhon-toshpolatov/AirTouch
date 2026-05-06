from typing import Protocol

from core.config import ActionSlot, GestureConfig
from core.presets import apply_preset_to
from services.persistence import save as save_config


class _UISync(Protocol):
    def sync(self) -> None:
        ...


class ConfigController:
    def __init__(self, config: GestureConfig, ui: _UISync):
        self._config = config
        self._ui = ui

    def set_gesture_enabled(self, name: str, value: bool):
        if not hasattr(self._config, name):
            return
        setattr(self._config, name, bool(value))
        self.on_config_changed()

    def toggle_gesture(self, name: str):
        if not hasattr(self._config, name):
            return
        self.set_gesture_enabled(name, not getattr(self._config, name))

    def set_tuning(self, field: str, value):
        if not hasattr(self._config.tuning, field):
            return
        setattr(self._config.tuning, field, value)
        self.on_config_changed()

    # ---- New action API (preset_id + events) ------------------------------

    def add_action(self, name: str = "", preset_id: str = "") -> int:
        """Append a new empty slot. Returns its index."""
        self._config.actions.append(
            ActionSlot(name=name, preset_id=preset_id, target_type="app")
        )
        self.on_config_changed()
        return len(self._config.actions) - 1

    def delete_action(self, index: int):
        if index < 0 or index >= len(self._config.actions):
            return
        del self._config.actions[index]
        self.on_config_changed()

    def set_action_name(self, index: int, name: str):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].name = name
            self.on_config_changed()

    def set_action_preset(self, index: int, preset_id: str):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].preset_id = preset_id
            self.on_config_changed()

    def set_action_enabled(self, index: int, value: bool):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].enabled = bool(value)
            self.on_config_changed()

    def set_action_events(self, index: int, events: list):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].events = events
            self.on_config_changed()

    def set_action_target_type(self, index: int, target_type: str):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].target_type = target_type
            self.on_config_changed()

    def set_action_target(self, index: int, target: str):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].target = target
            self.on_config_changed()

    def set_action_open_with(self, index: int, open_with: str):
        if 0 <= index < len(self._config.actions):
            self._config.actions[index].open_with = open_with
            self.on_config_changed()

    def used_preset_ids(self, exclude_index: int | None = None) -> set[str]:
        """Preset ids already bound to a slot (used to filter the dropdown)."""
        return {
            s.preset_id for i, s in enumerate(self._config.actions)
            if s.preset_id and i != exclude_index
        }

    # ---- LEGACY: kind/data/custom-pose API. Kept for backwards compat with
    # callers that haven't been migrated yet. The new flow uses the methods
    # above. Safe to delete once nothing references them.

    def set_action(
        self,
        index: int,
        name: str | None = None,
        kind: str | None = None,
        data: str | None = None,
        enabled: bool | None = None,
    ):
        if index < 0 or index >= len(self._config.actions):
            return
        slot = self._config.actions[index]
        if name is not None:
            slot.name = name
        if kind is not None:
            slot.action_kind = kind
        if data is not None:
            slot.action_data = data
        if enabled is not None:
            slot.enabled = enabled
        self.on_config_changed()

    def add_action_slot(self):
        self.add_action()

    def delete_action_slot(self, index: int):
        self.delete_action(index)

    def apply_preset(self, name: str) -> bool:
        if not apply_preset_to(self._config.tuning, name):
            return False
        self.on_config_changed()
        return True

    def on_config_changed(self):
        self._ui.sync()
        save_config(self._config)
