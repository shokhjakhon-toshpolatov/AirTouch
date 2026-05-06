import math

WRIST = 0
THUMB_TIP = 4
THUMB_IP = 3
INDEX_PIP = 6
INDEX_TIP = 8
MIDDLE_PIP = 10
MIDDLE_TIP = 12
RING_PIP = 14
RING_TIP = 16
PINKY_PIP = 18
PINKY_TIP = 20

EXTEND_RATIO = 1.25


def _dist(a, b) -> float:
    return math.dist((a.x, a.y), (b.x, b.y))


class FingerState:
    """Immutable snapshot of which fingers are extended on one hand."""

    __slots__ = ("thumb", "index", "middle", "ring", "pinky")

    def __init__(self, flags: list[bool]):
        self.thumb, self.index, self.middle, self.ring, self.pinky = flags

    @property
    def non_thumb_count(self) -> int:
        return sum([self.index, self.middle, self.ring, self.pinky])

    @property
    def is_fist(self) -> bool:
        return self.non_thumb_count == 0

    @property
    def is_open_palm(self) -> bool:
        return self.non_thumb_count >= 4


class HandLandmarks:
    """Typed wrapper around a MediaPipe 21-point hand landmark list."""

    __slots__ = ("_lm",)

    def __init__(self, lm):
        self._lm = lm

    @property
    def wrist(self):
        return self._lm[WRIST]

    @property
    def thumb_tip(self):
        return self._lm[THUMB_TIP]

    @property
    def thumb_ip(self):
        return self._lm[THUMB_IP]

    @property
    def index_tip(self):
        return self._lm[INDEX_TIP]

    @property
    def index_pip(self):
        return self._lm[INDEX_PIP]

    @property
    def middle_tip(self):
        return self._lm[MIDDLE_TIP]

    @property
    def middle_pip(self):
        return self._lm[MIDDLE_PIP]

    @property
    def ring_tip(self):
        return self._lm[RING_TIP]

    @property
    def ring_pip(self):
        return self._lm[RING_PIP]

    @property
    def pinky_tip(self):
        return self._lm[PINKY_TIP]

    @property
    def pinky_pip(self):
        return self._lm[PINKY_PIP]

    def dist(self, a, b) -> float:
        return _dist(a, b)

    def fingers_extended(self, extend_ratio: float = EXTEND_RATIO) -> FingerState:
        wrist = self.wrist
        pairs = [
            (self.thumb_tip, self.thumb_ip),
            (self.index_tip, self.index_pip),
            (self.middle_tip, self.middle_pip),
            (self.ring_tip, self.ring_pip),
            (self.pinky_tip, self.pinky_pip),
        ]
        return FingerState([
            _dist(tip, wrist) > _dist(pip, wrist) * extend_ratio
            for tip, pip in pairs
        ])

    def is_thumb_abducted(self, max_cos: float = 0.55, min_cos: float | None = None) -> bool:
        """Geometric thumb-out check independent of fingers_extended.

        Measures the angle between the wrist→thumb_tip vector and the
        wrist→index_pip vector (the palm's "up" axis).
          - L-shape: thumb points sideways → angle ~80–90° → cos near 0
          - Thumb curled across palm: thumb tip near index column →
            angle ~10–30° → cos near 0.9–1.0
        cos_angle must satisfy ``min_cos <= cos_angle < max_cos`` (lower
        bound skipped when ``min_cos`` is None). Larger angle → smaller
        cosine, so passing both bounds restricts the angle to a window.
        """
        wrist = self.wrist
        v_thumb = (self.thumb_tip.x - wrist.x, self.thumb_tip.y - wrist.y)
        v_index = (self.index_pip.x - wrist.x, self.index_pip.y - wrist.y)
        m_thumb = math.hypot(*v_thumb)
        m_index = math.hypot(*v_index)
        if m_thumb < 1e-4 or m_index < 1e-4:
            return False
        cos_angle = (v_thumb[0] * v_index[0] + v_thumb[1] * v_index[1]) / (m_thumb * m_index)
        if cos_angle >= max_cos:
            return False
        if min_cos is not None and cos_angle < min_cos:
            return False
        return True
