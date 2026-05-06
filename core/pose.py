"""Hand-pose primitives: signature computation, hand filtering, skeleton rendering."""
import math
from dataclasses import dataclass

import cv2

from core.landmarks import HandLandmarks


# MediaPipe 21-point connectivity
_BONES = [
    (0, 1), (1, 2), (2, 3), (3, 4),         # thumb
    (0, 5), (5, 6), (6, 7), (7, 8),         # index
    (5, 9), (9, 10), (10, 11), (11, 12),    # middle
    (9, 13), (13, 14), (14, 15), (15, 16),  # ring
    (13, 17), (17, 18), (18, 19), (19, 20), # pinky
    (0, 17),                                # palm base
]
_FINGERTIPS = {4, 8, 12, 16, 20}


@dataclass
class PoseSignature:
    """Translation/scale-invariant hand-pose vector. Single hand = 42 dims;
    two hands = 86 dims (42 + 42 + 2 for inter-wrist offset)."""
    vector: list
    hand_count: int

    @classmethod
    def from_hands(cls, hands: list) -> "PoseSignature | None":
        if not hands:
            return None
        ordered = sorted(hands, key=lambda h: h.wrist.x)
        ordered = ordered[:2]
        per_hand = [cls._normalize_hand(h) for h in ordered]
        vec = [v for h in per_hand for v in h]
        if len(ordered) == 2:
            scale = cls._hand_scale(ordered[0])
            if scale > 1e-6:
                dx = (ordered[1].wrist.x - ordered[0].wrist.x) / scale
                dy = (ordered[1].wrist.y - ordered[0].wrist.y) / scale
                vec.extend([dx, dy])
            else:
                vec.extend([0.0, 0.0])
        return cls(vector=vec, hand_count=len(ordered))

    @staticmethod
    def _hand_scale(h: HandLandmarks) -> float:
        wx, wy = h.wrist.x, h.wrist.y
        mcp = h._lm[9]
        return math.dist((wx, wy), (mcp.x, mcp.y))

    @classmethod
    def _normalize_hand(cls, h: HandLandmarks) -> list:
        scale = cls._hand_scale(h) or 1.0
        wx, wy = h.wrist.x, h.wrist.y
        out = []
        for p in h._lm:
            out.append((p.x - wx) / scale)
            out.append((p.y - wy) / scale)
        return out

    def distance(self, other: "PoseSignature") -> float:
        if self.hand_count != other.hand_count:
            return float("inf")
        if len(self.vector) != len(other.vector):
            return float("inf")
        n = len(self.vector)
        s = sum((a - b) ** 2 for a, b in zip(self.vector, other.vector))
        return math.sqrt(s / n)


class HandFilter:
    """Selects the closest (largest in frame) hands and discards background hands."""

    def __init__(self, min_hand_size: float = 0.05, max_hands: int = 2):
        self.min_hand_size = min_hand_size
        self.max_hands = max_hands

    def filter(self, hands: list) -> list:
        sized = [(self._size(h), h) for h in hands]
        sized = [(s, h) for s, h in sized if s >= self.min_hand_size]
        sized.sort(key=lambda t: t[0], reverse=True)
        return [h for _, h in sized[:self.max_hands]]

    @staticmethod
    def _size(h: HandLandmarks) -> float:
        return PoseSignature._hand_scale(h)


class SkeletonRenderer:
    """Draws a hand skeleton on a BGR frame. No state."""

    BONE_COLOR = (200, 200, 200)
    JOINT_COLOR = (0, 200, 255)
    TIP_COLOR = (60, 60, 255)
    EXTENDED_BONE_COLOR = (60, 220, 60)

    def draw(self, frame, hands_lm, fingers_per_hand) -> None:
        h, w = frame.shape[:2]
        for hand_idx, lm in enumerate(hands_lm):
            fingers = fingers_per_hand[hand_idx] if hand_idx < len(fingers_per_hand) else None
            self._draw_one(frame, lm, fingers, w, h)

    def _draw_one(self, frame, lm, fingers, w, h):
        pts = [(int(p.x * w), int(p.y * h)) for p in lm]
        finger_for_bone = self._finger_index_per_landmark()
        for a, b in _BONES:
            color = self.BONE_COLOR
            if fingers is not None:
                fi = finger_for_bone.get(b)
                if fi is not None and self._is_extended(fingers, fi):
                    color = self.EXTENDED_BONE_COLOR
            cv2.line(frame, pts[a], pts[b], color, 2, cv2.LINE_AA)
        for i, p in enumerate(pts):
            color = self.TIP_COLOR if i in _FINGERTIPS else self.JOINT_COLOR
            radius = 5 if i in _FINGERTIPS else 4
            cv2.circle(frame, p, radius, color, -1, cv2.LINE_AA)

    @staticmethod
    def _finger_index_per_landmark() -> dict:
        return {
            1: 0, 2: 0, 3: 0, 4: 0,
            5: 1, 6: 1, 7: 1, 8: 1,
            9: 2, 10: 2, 11: 2, 12: 2,
            13: 3, 14: 3, 15: 3, 16: 3,
            17: 4, 18: 4, 19: 4, 20: 4,
        }

    @staticmethod
    def _is_extended(fingers, fi: int) -> bool:
        return [fingers.thumb, fingers.index, fingers.middle, fingers.ring, fingers.pinky][fi]
