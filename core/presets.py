from dataclasses import fields

from core.config import GestureTuning


PRESETS = {
    "Default": GestureTuning(),
    "Sensitive": GestureTuning(
        smoothing_alpha=0.32,
        frame_margin_x=0.10,
        frame_margin_y=0.10,
        fist_hold_ms=160,
        quit_hold_ms=900,
        click_window_ms=300,
        dead_zone=0.008,
        fist_drag_gain=2.1,
        scroll_per_pump=8,
        swipe_threshold=0.10,
        app_switcher_hold_ms=200,
        app_switcher_step=0.06,
    ),
    "Relaxed": GestureTuning(
        smoothing_alpha=0.15,
        frame_margin_x=0.20,
        frame_margin_y=0.20,
        fist_hold_ms=320,
        quit_hold_ms=1600,
        click_window_ms=200,
        dead_zone=0.025,
        fist_drag_gain=1.5,
        scroll_per_pump=3,
        swipe_threshold=0.20,
        app_switcher_hold_ms=350,
        app_switcher_step=0.10,
    ),
}


def apply_preset_to(tuning: GestureTuning, preset_name: str) -> bool:
    preset = PRESETS.get(preset_name)
    if preset is None:
        return False
    for f in fields(GestureTuning):
        setattr(tuning, f.name, getattr(preset, f.name))
    return True


def identify_preset(tuning: GestureTuning) -> str | None:
    for name, preset in PRESETS.items():
        if all(getattr(preset, f.name) == getattr(tuning, f.name) for f in fields(GestureTuning)):
            return name
    return None
