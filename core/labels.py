from enum import Enum


class GestureLabel(str, Enum):
    IDLE = "IDLE"
    QUIT_APP = "QUIT APP"
    WIN_HOLD = "WIN HOLD"
    WIN_MOVE = "WIN MOVE"
    RELEASE = "RELEASE"
    CLICK = "CLICK"
    DOCK = "DOCK"
    SCROLL_UP = "SCROLL ↑"
    SCROLL_DOWN = "SCROLL ↓"
    APP_SWITCHER = "⌘ TAB"
    VOLUME_UP = "VOL ↑"
    VOLUME_DOWN = "VOL ↓"
    CUSTOM_POSE = "POSE"

    def __str__(self) -> str:
        return self.value
