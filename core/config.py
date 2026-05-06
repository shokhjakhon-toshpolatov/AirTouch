from dataclasses import dataclass, field


@dataclass
class ActionSlot:
    name: str = ""
    preset_id: str = ""              # one of ACTION_POSES ids ("rock", "ok", ...)
    enabled: bool = True

    # Direct-dispatch action: simple, common case.
    target_type: str = "app"         # "app" | "link" | "file" | "custom"
    target: str = ""                 # app name, URL, or absolute file path
    open_with: str = ""              # specific app to open `target` with; "" = system default

    # Recorded macro path (target_type == "custom" only).
    events: list = field(default_factory=list)

    # LEGACY (kept for old persisted configs to deserialize without errors).
    pose_signature: list = field(default_factory=list)
    pose_hand_count: int = 1
    action_kind: str = ""
    action_data: str = ""
    macro_events: list = field(default_factory=list)


@dataclass
class GestureTuning:
    smoothing_alpha: float = 0.22
    frame_margin_x: float = 0.15
    frame_margin_y: float = 0.15
    fist_hold_ms: int = 220
    quit_hold_ms: int = 1200
    click_window_ms: int = 200
    dead_zone: float = 0.015
    fist_drag_gain: float = 1.8
    scroll_per_pump: int = 5
    swipe_threshold: float = 0.15
    app_switcher_hold_ms: int = 350
    app_switcher_step: float = 0.12
    volume_repeat_ms: int = 350
    min_hand_size: float = 0.05
    pose_match_threshold: float = 0.08
    pose_match_margin: float = 0.015
    pose_hold_ms: int = 350


@dataclass
class GestureConfig:
    click: bool = True
    window_move: bool = True
    dock_mode: bool = True
    quit_gesture: bool = True
    scroll_mode: bool = True
    app_switcher: bool = True
    volume_gesture: bool = True
    short_form_scroll: bool = True
    debug_pose_detection: bool = False  # HUD overlay shows recognized action pose even if no slot is bound
    tuning: GestureTuning = field(default_factory=GestureTuning)
    # User-defined actions. Each slot binds a name + a preset gesture id +
    # a recorded event sequence. Starts empty; user adds slots via the UI.
    actions: list = field(default_factory=list)
