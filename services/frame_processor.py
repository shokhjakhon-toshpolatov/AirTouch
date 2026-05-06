import time
from collections import deque

import cv2

from core.config import GestureConfig
from core.engine import GestureEngine
from core.labels import GestureLabel
from core.landmarks import HandLandmarks
from core.pose import SkeletonRenderer
from services.camera import CameraSource


class FrameProcessor:
    def __init__(
        self,
        config: GestureConfig,
        engine: GestureEngine,
        camera: CameraSource,
        skeleton: SkeletonRenderer,
    ):
        self._config = config
        self._engine = engine
        self._camera = camera
        self._skeleton = skeleton
        self._frame_times: deque = deque(maxlen=60)

    def tick(
        self,
        *,
        paused: bool,
        preview_active: bool,
        macro_recording: bool,
        replaying: bool,
        on_preview,
    ) -> None:
        # Pause hard-stops the pipeline so the camera LED goes dark.
        if paused:
            return

        captured = self._camera.capture() if self._camera else None
        if captured is None:
            return
        frame, result, now_ms = captured
        h, w = frame.shape[:2]

        gesture = None
        if macro_recording or replaying:
            pass
        else:
            gesture = self._engine.process(result, now_ms)
            self._frame_times.append(time.time())

        fps = self._current_fps()

        if preview_active:
            self._render_overlay(frame, result, w, h)
            on_preview(frame, self._preview_label(gesture), fps)

    def _preview_label(self, gesture) -> str:
        """Action name when the live gesture is a fired custom action,
        otherwise the gesture label itself."""
        if gesture == GestureLabel.CUSTOM_POSE:
            slot_idx = self._engine.active_action_slot
            if slot_idx is not None and 0 <= slot_idx < len(self._config.actions):
                slot = self._config.actions[slot_idx]
                name = (slot.name or "").strip()
                if name:
                    return name
        return str(gesture) if gesture is not None else "IDLE"

    def _current_fps(self) -> float:
        if len(self._frame_times) < 2:
            return 0.0
        span = self._frame_times[-1] - self._frame_times[0]
        if span <= 0:
            return 0.0
        return (len(self._frame_times) - 1) / span

    def _render_overlay(self, frame, result, w: int, h: int):
        tuning = self._config.tuning
        x1 = int(tuning.frame_margin_x * w)
        y1 = int(tuning.frame_margin_y * h)
        x2 = int((1.0 - tuning.frame_margin_x) * w)
        y2 = int((1.0 - tuning.frame_margin_y) * h)
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 120), 2)

        hands_raw = result.hand_landmarks if result else []
        hands_lm = [HandLandmarks(h) for h in hands_raw]
        fingers = [hl.fingers_extended() for hl in hands_lm]
        self._skeleton.draw(frame, hands_raw, fingers)

        best_idx, dist = self._engine.last_match
        if best_idx is not None and 0 <= best_idx < len(self._config.actions):
            threshold = self._config.tuning.pose_match_threshold
            if threshold > 0:
                pct = max(0, min(100, int((1 - dist / threshold) * 100)))
            else:
                pct = 0
            name = self._config.actions[best_idx].name or f"Slot {best_idx + 1}"
            text = f"Match: {name} ({pct}%)"
            cv2.putText(
                frame,
                text,
                (w - 240, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                (255, 255, 255),
                1,
                cv2.LINE_AA,
            )

        if self._config.debug_pose_detection:
            label = self._engine.last_debug_pose
            text = f"Pose: {label}" if label else "Pose: —"
            cv2.putText(
                frame, text, (12, h - 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                (80, 220, 255) if label else (160, 160, 160),
                1, cv2.LINE_AA,
            )

