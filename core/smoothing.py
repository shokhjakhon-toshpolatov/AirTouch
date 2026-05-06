from abc import ABC, abstractmethod


class BaseSmoothing(ABC):
    @property
    @abstractmethod
    def current(self) -> float | None:
        """Current smoothed value, or None before the first update."""

    @abstractmethod
    def update(self, value: float) -> float:
        """Feed a new raw sample and return the smoothed result."""

    @abstractmethod
    def reset(self):
        """Clear internal state."""


class ExponentialSmoothing(BaseSmoothing):
    """Single-pole IIR low-pass filter. Higher alpha = more responsive."""

    def __init__(self, alpha: float):
        self._alpha = alpha
        self._current: float | None = None

    @property
    def current(self) -> float | None:
        return self._current

    @property
    def alpha(self) -> float:
        return self._alpha

    @alpha.setter
    def alpha(self, value: float) -> None:
        self._alpha = value

    def update(self, value: float) -> float:
        if self._current is None:
            self._current = value
        else:
            self._current = self._alpha * value + (1 - self._alpha) * self._current
        return self._current

    def reset(self):
        self._current = None


class NullSmoothing(BaseSmoothing):
    """Pass-through smoother — returns raw values unchanged. Useful for testing."""

    def __init__(self):
        self._current: float | None = None

    @property
    def current(self) -> float | None:
        return self._current

    def update(self, value: float) -> float:
        self._current = value
        return value

    def reset(self):
        self._current = None
