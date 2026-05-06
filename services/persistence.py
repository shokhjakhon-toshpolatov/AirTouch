import json
import sys
from dataclasses import asdict, fields
from pathlib import Path

from core.config import ActionSlot, GestureConfig, GestureTuning

SETTINGS_DIR = Path.home() / "Library" / "Application Support" / "AirTouch"
SETTINGS_FILE = SETTINGS_DIR / "settings.json"


def save(config: GestureConfig) -> None:
    try:
        SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps(asdict(config), indent=2))
    except OSError as exc:
        # Don't silently lose user changes — at minimum tell them why.
        print(f"[persistence] save failed: {exc}", file=sys.stderr)


def load() -> GestureConfig | None:
    if not SETTINGS_FILE.exists():
        return None
    try:
        data = json.loads(SETTINGS_FILE.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[persistence] load failed ({SETTINGS_FILE}): {exc}", file=sys.stderr)
        return None

    tuning_data = data.pop("tuning", {}) or {}
    tuning_allowed = {f.name for f in fields(GestureTuning)}
    tuning_kwargs = {k: v for k, v in tuning_data.items() if k in tuning_allowed}

    actions_data = data.pop("actions", []) or []
    action_allowed = {f.name for f in fields(ActionSlot)}
    actions = []
    for s in actions_data:
        if not isinstance(s, dict):
            continue
        slot = ActionSlot(**{k: v for k, v in s.items() if k in action_allowed})
        # Best-effort one-way migration: pre-preset slots stored their event
        # list under `macro_events`. Lift it onto the new `events` field so
        # old recordings still play back. preset_id can't be inferred from
        # the legacy custom pose signature, so the slot will load as
        # unassigned and the user reassigns a preset via the UI.
        if not slot.events and slot.macro_events:
            slot.events = slot.macro_events
        # Normalise empty target_type from older configs to "app".
        if not slot.target_type:
            slot.target_type = "app"
        actions.append(slot)

    config_allowed = {f.name for f in fields(GestureConfig)} - {"tuning", "actions"}
    config_kwargs = {k: v for k, v in data.items() if k in config_allowed}

    try:
        return GestureConfig(
            **config_kwargs,
            tuning=GestureTuning(**tuning_kwargs),
            actions=actions,
        )
    except TypeError:
        return None
