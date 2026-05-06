import time
from collections import deque
from typing import TYPE_CHECKING

from core.action_poses import match_pose
from core.config import GestureConfig
from core.gestures import (
    AppSwitcherGesture,
    CustomPoseGesture,
    DockGesture,
    PinkyTapGesture,
    QuitGesture,
    ScrollGesture,
    VolumeGesture,
    WindowMoveGesture,
)
from core.labels import GestureLabel
from core.landmarks import FingerState, HandLandmarks
from core.pose import HandFilter, PoseSignature

if TYPE_CHECKING:
    from services.executor import ActionExecutor
    from services.macro_player import MacroPlayer

FINGER_HISTORY = 3
_FINGER_NAMES = ("thumb", "index", "middle", "ring", "pinky")
_STICKY_LABELS = {
    GestureLabel.RELEASE,
    GestureLabel.CLICK,
    GestureLabel.SCROLL_UP,
    GestureLabel.SCROLL_DOWN,
    GestureLabel.APP_SWITCHER,
    GestureLabel.VOLUME_UP,
    GestureLabel.VOLUME_DOWN,
    GestureLabel.CUSTOM_POSE,
}


class GestureEngine:
    def __init__(
        self,
        executor: "ActionExecutor",
        macro_player: "MacroPlayer",
        config: GestureConfig | None = None,
        on_replay_started=None,
        on_replay_done=None,
    ):
        self.executor = executor
        self.config = config or GestureConfig()
        self.last_gesture: GestureLabel = GestureLabel.IDLE
        self.last_signature: PoseSignature | None = None
        self.last_match: tuple = (None, float("inf"))
        self.last_debug_pose: str | None = None  # action-pose preset id (or None)

        self._macro_player = macro_player

        self._quit = QuitGesture(self.executor, self.config)
        self._drag = WindowMoveGesture(self.executor, self.config)
        self._scroll = ScrollGesture(self.executor, self.config)
        self._app_switcher = AppSwitcherGesture(self.executor, self.config)
        self._click = PinkyTapGesture(self.executor, self.config)
        self._dock = DockGesture(self.executor, self.config, click_gesture=self._click)
        self._volume = VolumeGesture(self.executor, self.config)
        self._custom_pose = CustomPoseGesture(
            self.executor,
            self.config,
            macro_player=self._macro_player,
            on_replay_started=on_replay_started,
            on_replay_done=on_replay_done,
        )

        self._hand_filter = HandFilter(min_hand_size=self.config.tuning.min_hand_size)
        self._finger_history: deque = deque(maxlen=FINGER_HISTORY)

    @property
    def active_action_slot(self) -> int | None:
        """Index of the custom-action slot currently held after firing,
        or None when no slot is held."""
        return self._custom_pose.active_slot

    def process(self, result, now_ms: float | None = None) -> GestureLabel:
        now_ms = now_ms if now_ms is not None else time.time() * 1000.0
        self._hand_filter.min_hand_size = self.config.tuning.min_hand_size
        hands_raw = result.hand_landmarks

        if not hands_raw:
            self._reset_all()
            self._finger_history.clear()
            self.last_gesture = GestureLabel.IDLE
            self.last_signature = None
            self.last_match = (None, float("inf"))
            self.last_debug_pose = None
            return self.last_gesture

        hands_lm = [HandLandmarks(h) for h in hands_raw]
        filtered = self._hand_filter.filter(hands_lm)
        if not filtered:
            self._reset_all()
            self._finger_history.clear()
            self.last_gesture = GestureLabel.IDLE
            self.last_signature = None
            self.last_match = (None, float("inf"))
            self.last_debug_pose = None
            return self.last_gesture

        signature = PoseSignature.from_hands(filtered)
        self.last_signature = signature

        lm = filtered[0]
        fingers = self._stable_fingers(lm.fingers_extended())
        # CustomPoseGesture now matches FingerState + landmark geometry
        # (see core.action_poses) instead of recorded landmark signatures.
        self.last_match = self._custom_pose.best_match_info(fingers, lm)
        # Preset-pose detection is purely for the debug overlay; skip it
        # when the overlay is off so we don't pay the cost every frame.
        if self.config.debug_pose_detection:
            detected = match_pose(fingers, lm)
            self.last_debug_pose = detected.label if detected else None
        else:
            self.last_debug_pose = None

        quit_label = self._quit.detect(lm, fingers, now_ms)
        app_switcher_label = self._app_switcher.detect(lm, fingers, now_ms)
        drag_label = self._drag.detect(lm, fingers, now_ms)
        if drag_label == GestureLabel.RELEASE:
            self._quit.invalidate()

        label = (
            quit_label
            or app_switcher_label
            or drag_label
            or self._volume.detect(lm, fingers, now_ms)
            or self._scroll.detect(lm, fingers, now_ms)
            or self._click.detect(lm, fingers, now_ms)
            or self._dock.detect(lm, fingers, now_ms)
            or self._custom_pose.detect(fingers, lm, now_ms)
        )

        if label:
            self.last_gesture = label
        elif self.last_gesture not in _STICKY_LABELS:
            self.last_gesture = GestureLabel.IDLE

        return self.last_gesture

    def _stable_fingers(self, current: FingerState) -> FingerState:
        self._finger_history.append(current)
        if len(self._finger_history) < FINGER_HISTORY:
            return current
        flags = []
        for attr in _FINGER_NAMES:
            votes = sum(getattr(f, attr) for f in self._finger_history)
            flags.append(votes * 2 > FINGER_HISTORY)
        return FingerState(flags)

    def _reset_all(self):
        self._quit.reset()
        self._drag.reset()
        self._scroll.reset()
        self._app_switcher.reset()
        self._click.reset()
        self._dock.reset()
        self._volume.reset()
        self._custom_pose.reset()
