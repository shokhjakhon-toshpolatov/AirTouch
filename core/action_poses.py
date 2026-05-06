"""Pre-made hand poses available as action triggers.

Each entry is keyed by a stable id (used in saved configs). The matcher
receives the FingerState and the HandLandmarks and returns True if the
user's hand currently matches the pose.

L-shape additionally checks landmark geometry (HandLandmarks.is_thumb_abducted)
because MediaPipe's tip-vs-pip ratio for the thumb is too noisy to trust.
This also disambiguates L-shape from scroll's idle pose.
"""
import math
from dataclasses import dataclass
from typing import Callable

from core.landmarks import FingerState, HandLandmarks

# L-shape requires the wrist→thumb-tip / wrist→index-pip angle to fall in
# [60°, 105°] — a real human "L" with the thumb out varies a lot frame to
# frame, so a tight 80°–95° window misses the gesture in practice. Cosine
# is monotonically decreasing on [0°, 180°], so the allowed cosine range
# becomes [cos(105°), cos(60°)).
_L_SHAPE_MAX_COS = math.cos(math.radians(60.0))
_L_SHAPE_MIN_COS = math.cos(math.radians(105.0))


@dataclass(frozen=True)
class ActionPose:
    id: str
    label: str
    description: str
    match: Callable[[FingerState, HandLandmarks], bool]


ACTION_POSES: list[ActionPose] = [
    ActionPose(
        id="rock",
        label="Rock",
        description="Index + pinky extended, middle and ring curled.",
        match=lambda f, lm: f.index and f.pinky and not f.middle and not f.ring,
    ),
    ActionPose(
        id="ok",
        label="OK",
        description="Index curled into thumb pinch; middle, ring, pinky extended.",
        match=lambda f, lm: f.middle and f.ring and f.pinky and not f.index,
    ),
    ActionPose(
        id="l_shape",
        label="L-shape",
        description="Thumb splayed out + index extended; middle/ring/pinky curled.",
        match=lambda f, lm: (
            f.index and not f.middle and not f.ring and not f.pinky
            and lm.is_thumb_abducted(max_cos=_L_SHAPE_MAX_COS, min_cos=_L_SHAPE_MIN_COS)
        ),
    ),
    ActionPose(
        id="pinky_ring",
        label="Pinky + Ring",
        description="Pinky and ring extended, others curled.",
        match=lambda f, lm: f.ring and f.pinky and not f.index and not f.middle,
    ),
]


ACTION_POSES_BY_ID: dict[str, ActionPose] = {p.id: p for p in ACTION_POSES}


def match_pose(fingers: FingerState, lm: HandLandmarks) -> ActionPose | None:
    for pose in ACTION_POSES:
        if pose.match(fingers, lm):
            return pose
    return None
