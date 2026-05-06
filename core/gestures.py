from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

from core.config import GestureConfig
from core.labels import GestureLabel
from core.landmarks import HandLandmarks, FingerState
from core.smoothing import BaseSmoothing, ExponentialSmoothing

if TYPE_CHECKING:
    from services.executor import ActionExecutor

CLICK_COOLDOWN_MS = 300


def _is_tight_fist(lm) -> bool:
    """Stricter than fingers.is_fist (which is just 'all four fingers not
    clearly extended'). Requires each fingertip to actually be at or behind
    its PIP joint relative to the wrist — i.e. a real clenched fist, not a
    half curl."""
    wrist = lm.wrist
    pairs = [
        (lm.index_tip, lm.index_pip),
        (lm.middle_tip, lm.middle_pip),
        (lm.ring_tip, lm.ring_pip),
        (lm.pinky_tip, lm.pinky_pip),
    ]
    for tip, pip in pairs:
        tip_d = ((tip.x - wrist.x) ** 2 + (tip.y - wrist.y) ** 2) ** 0.5
        pip_d = ((pip.x - wrist.x) ** 2 + (pip.y - wrist.y) ** 2) ** 0.5
        if tip_d > pip_d * 0.95:
            return False
    return True


QUIT_GRACE_MS = 200
FIST_RELEASE_HOLD_MS = 150
SNAP_MARGIN_PX = 50
SCROLL_COOLDOWN_MS = 100
SCROLL_PUMP_MAX_MS = 450  # max curl duration that still counts as a pump
SWIPE_WINDOW_MS = 500
SWIPE_COOLDOWN_MS = 350
DOCK_POSE_GRACE_MS = 120
THUMB_GESTURE_MARGIN = 0.08
VOLUME_REPEAT_MS_DEFAULT = 350
DOCK_POST_CLICK_LOCKOUT_MS = 1000
# Cursor freeze applied AFTER a tap fires so the click can't be visually
# stolen by the next dock recompute. Much shorter than the engage-lockout
# above — just covers the click feedback window.
DOCK_POST_TAP_PIN_MS = 200


class BaseGesture(ABC):
    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        self.executor = executor
        self.config = config

    @abstractmethod
    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        """Return a GestureLabel if active this frame, None otherwise."""

    def reset(self):
        """Called when no hands are detected."""


class QuitGesture(BaseGesture):
    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self.candidate_since_ms: float | None = None
        self.armed = True
        self._last_palm_ms: float = float("-inf")

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.quit_gesture:
            return None

        if fingers.is_open_palm:
            self._last_palm_ms = now_ms
            if not self.armed:
                return None
            if self.candidate_since_ms is None:
                self.candidate_since_ms = now_ms
            elif now_ms - self.candidate_since_ms >= self.config.tuning.quit_hold_ms:
                self.candidate_since_ms = None
                self.armed = False
                self.executor.quit_front_app()
                return GestureLabel.QUIT_APP
        else:
            if self.candidate_since_ms is not None and now_ms - self._last_palm_ms < QUIT_GRACE_MS:
                return None
            self.candidate_since_ms = None
            self.armed = True
        return None

    def invalidate(self):
        """Cancel any pending quit candidate and require the user to lower their
        hand before re-arming. Called when another gesture has consumed the same
        open-palm pose (e.g. releasing a window drag)."""
        self.candidate_since_ms = None
        self._last_palm_ms = float("-inf")
        self.armed = False

    def reset(self):
        self.candidate_since_ms = None
        self._last_palm_ms = float("-inf")
        self.armed = True


class WindowMoveGesture(BaseGesture):
    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self.active = False
        self.candidate_since_ms: float | None = None
        self.release_since_ms: float | None = None
        self._window_elem = None
        self._anchor_wrist: tuple[float, float] | None = None
        self._anchor_win_pos: tuple[float, float] | None = None
        # Track the last frame the user was in the pinky-only (cursor) pose.
        # A fist that follows immediately after is most likely a click-tap
        # transition, not a drag — drag engagement is delayed by click_window_ms
        # so the brief curl can resolve first.
        self._last_cursor_pose_ms: float = float("-inf")

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.window_move:
            if self.active:
                self._stop()
            return None

        is_cursor_pose = (
            fingers.pinky
            and not fingers.index
            and not fingers.middle
            and not fingers.ring
        )
        if is_cursor_pose:
            self._last_cursor_pose_ms = now_ms

        if fingers.is_open_palm and self.active:
            self._stop()
            return GestureLabel.RELEASE

        if fingers.is_fist:
            # Exclude only a clear thumbs-up / thumbs-down (handled by
            # VolumeGesture).
            delta = lm.wrist.y - lm.thumb_tip.y
            index_pip_y = lm.index_pip.y
            thumbs_up_pose = (
                delta > THUMB_GESTURE_MARGIN
                and lm.thumb_tip.y < index_pip_y - 0.03
            )
            thumbs_down_pose = (
                delta < -THUMB_GESTURE_MARGIN
                and lm.thumb_tip.y > index_pip_y + 0.03
            )
            if thumbs_up_pose or thumbs_down_pose:
                self.candidate_since_ms = None
                return None
            # Tight-fist required for INITIAL engagement (rejects half-curl).
            # Once the drag is active, a regular fist suffices so a slight
            # finger relaxation mid-drag doesn't release.
            if not self.active and not _is_tight_fist(lm):
                self.candidate_since_ms = None
                return None
            self.release_since_ms = None
            if self.candidate_since_ms is None:
                self.candidate_since_ms = now_ms
            held_long_enough = (
                now_ms - self.candidate_since_ms >= self.config.tuning.fist_hold_ms
            )
            # When the fist follows a recent index-only (cursor) pose, also
            # require the click-protection window has elapsed so a brief
            # scroll-pump curl doesn't accidentally engage drag.
            past_click_window = (
                now_ms - self._last_cursor_pose_ms >= self.config.tuning.click_window_ms
            )
            if self.active or (held_long_enough and past_click_window):
                return self._handle_move(lm)
        else:
            self.candidate_since_ms = None
            if self.active:
                if self.release_since_ms is None:
                    self.release_since_ms = now_ms
                if now_ms - self.release_since_ms >= FIST_RELEASE_HOLD_MS:
                    self._stop()
                    self.release_since_ms = None
                    return GestureLabel.RELEASE
                return GestureLabel.WIN_HOLD

        return None

    def _handle_move(self, lm: HandLandmarks) -> GestureLabel | None:
        wrist = lm.wrist
        if not self.active:
            win = self.executor.get_front_window_element()
            if win is None:
                return None
            pos = self.executor.get_window_position(win)
            if pos is None:
                return None
            self._window_elem = win
            self._anchor_wrist = (wrist.x, wrist.y)
            self._anchor_win_pos = pos
            self.active = True
            return GestureLabel.WIN_HOLD

        wx0, wy0 = self._anchor_wrist
        win_x0, win_y0 = self._anchor_win_pos
        gain = self.config.tuning.fist_drag_gain
        sw, sh = self.executor.screen_w, self.executor.screen_h
        dx = (wrist.x - wx0) * sw * gain
        dy = (wrist.y - wy0) * sh * gain
        new_x = max(-sw // 2, min(sw - SNAP_MARGIN_PX, win_x0 + dx))
        new_y = max(0, min(sh - SNAP_MARGIN_PX, win_y0 + dy))
        self.executor.set_window_position(self._window_elem, new_x, new_y)
        return GestureLabel.WIN_MOVE

    def _stop(self):
        if self._window_elem:
            self._try_snap()
        self.active = False
        self._window_elem = None
        self._anchor_wrist = None
        self._anchor_win_pos = None

    def _try_snap(self):
        pos = self.executor.get_window_position(self._window_elem)
        if pos is None:
            return
        x, y = pos
        sw = self.executor.screen_w
        size = self.executor.get_window_size(self._window_elem)
        right_edge = x + size[0] if size else x
        if x < SNAP_MARGIN_PX:
            self.executor.snap_window(self._window_elem, 'left')
        elif right_edge > sw - SNAP_MARGIN_PX:
            self.executor.snap_window(self._window_elem, 'right')
        elif y < SNAP_MARGIN_PX:
            self.executor.snap_window(self._window_elem, 'top')

    def reset(self):
        self.candidate_since_ms = None
        self.release_since_ms = None
        self._last_cursor_pose_ms = float("-inf")
        self._stop()


class PinkyTapGesture(BaseGesture):
    """Pinky tap fires a click. Required pose: pinky extended, others curled.
    Tap by briefly curling and uncurling the pinky — the click fires on the
    way back up if the whole down-up cycle fits within click_window_ms.

    DockGesture is held off during a quick tap (via its own click-window wait)
    and is locked out for DOCK_POST_CLICK_LOCKOUT_MS after a click fires, so
    the cursor doesn't jump to the dock immediately after a click."""

    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self._was_pinky = False
        self._curl_start_ms: float | None = None
        self.last_fired_ms: float = float("-inf")

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.click:
            self._reset_internal()
            return None

        others_extended = fingers.index or fingers.middle or fingers.ring

        if others_extended and self._curl_start_ms is None:
            self._reset_internal()
            return None

        pinky = fingers.pinky
        label = None

        if self._was_pinky and not pinky:
            if not others_extended:
                self._curl_start_ms = now_ms
        elif not self._was_pinky and pinky:
            if (
                self._curl_start_ms is not None
                and not others_extended
                and now_ms - self._curl_start_ms <= self.config.tuning.click_window_ms
                and now_ms - self.last_fired_ms >= CLICK_COOLDOWN_MS
            ):
                self.executor.click()
                self.last_fired_ms = now_ms
                label = GestureLabel.CLICK
            self._curl_start_ms = None

        self._was_pinky = pinky
        return label

    def _reset_internal(self):
        self._was_pinky = False
        self._curl_start_ms = None

    def reset(self):
        self._reset_internal()
        self.last_fired_ms = float("-inf")


class DockGesture(BaseGesture):
    """Pinky-only-extended pose steers the cursor along the dock. Hand x maps
    to cursor x along the bottom edge of the screen.

    Click-vs-dock arbitration:
      • A short pinky tap (down + back up within click_window_ms) belongs to
        the PinkyTapGesture and fires a click in place. To stop dock from
        stealing the cursor mid-tap, dock waits click_window_ms before
        engaging the first time the pose is seen.
      • After a click fires, dock is locked out for DOCK_POST_CLICK_LOCKOUT_MS
        so the cursor doesn't snap to the dock once the user is still holding
        pinky up post-click. Holding pinky steady past the lockout (~1 s)
        engages dock as expected."""

    def __init__(
        self,
        executor: "ActionExecutor",
        config: GestureConfig,
        smoother: BaseSmoothing | None = None,
        click_gesture: "PinkyTapGesture | None" = None,
    ):
        super().__init__(executor, config)
        self._smoother = smoother or ExponentialSmoothing(config.tuning.smoothing_alpha)
        self._last_valid_ms: float = float("-inf")
        self._last_nx: float | None = None
        self._dock_active = False
        self._pose_since_ms: float | None = None
        self._click_gesture = click_gesture

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.dock_mode:
            self._hard_reset()
            return None

        in_dock_pose = (
            fingers.pinky
            and not fingers.index
            and not fingers.middle
            and not fingers.ring
        )

        tuning = self.config.tuning

        if in_dock_pose:
            if self._pose_since_ms is None:
                self._pose_since_ms = now_ms
            # Hold off cursor takeover until the click window has passed —
            # lets PinkyTapGesture fire a click first if the user is tapping.
            if not self._dock_active and now_ms - self._pose_since_ms < tuning.click_window_ms:
                return None
            # Post-click lockout: don't engage dock for ~1 s after a click
            # fired, so the cursor doesn't snap to the dock right after a tap.
            if (
                not self._dock_active
                and self._click_gesture is not None
                and now_ms - self._click_gesture.last_fired_ms < DOCK_POST_CLICK_LOCKOUT_MS
            ):
                return None
            self._dock_active = True

            if hasattr(self._smoother, "alpha"):
                self._smoother.alpha = tuning.smoothing_alpha

            pinky_y = lm.pinky_tip.y
            if pinky_y < tuning.frame_margin_y or pinky_y > 1.0 - tuning.frame_margin_y:
                self._smoother.reset()
                self._last_nx = None
                return None

            # Pin BEFORE updating the smoother so a tap-induced lateral
            # finger drift doesn't bleed into the smoother and reappear
            # as a cursor jump when the pin window ends.
            if (
                self._click_gesture is not None
                and now_ms - self._click_gesture.last_fired_ms < DOCK_POST_TAP_PIN_MS
                and self._last_nx is not None
            ):
                self.executor.move_cursor_to_dock(self._last_nx)
                self._last_valid_ms = now_ms
                return GestureLabel.DOCK

            raw_x = lm.pinky_tip.x
            curr = self._smoother.current
            if curr is None or abs(raw_x - curr) > tuning.dead_zone:
                smoothed_x = self._smoother.update(raw_x)
            else:
                smoothed_x = curr

            nx = (smoothed_x - tuning.frame_margin_x) / (1.0 - 2.0 * tuning.frame_margin_x)
            self.executor.move_cursor_to_dock(nx)
            self._last_valid_ms = now_ms
            self._last_nx = nx
            return GestureLabel.DOCK

        # Not in dock pose. If dock mode is already active, absorb brief
        # flickers via the grace period so a momentary pose drop doesn't
        # immediately exit dock mode.
        if (
            self._dock_active
            and self._last_nx is not None
            and now_ms - self._last_valid_ms <= DOCK_POSE_GRACE_MS
        ):
            self.executor.move_cursor_to_dock(self._last_nx)
            return GestureLabel.DOCK

        # Past grace or never activated — reset everything.
        self._dock_active = False
        self._pose_since_ms = None
        self._hard_reset()
        return None

    def _hard_reset(self):
        self._smoother.reset()
        self._last_nx = None

    def reset(self):
        self._hard_reset()
        self._last_valid_ms = float("-inf")
        self._dock_active = False
        self._pose_since_ms = None


class ScrollGesture(BaseGesture):
    """Pump-based scrolling. Fires on the UNCURL transition (curled → extended)
    only when the curl was brief — sustained curls are reserved for the app
    switcher gesture, so a held finger doesn't fire scroll.

      • If middle was also extended at the start of the curl → scroll UP.
      • If only index was extended (middle already curled)   → scroll DOWN.
    """

    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self._was_index = False
        self._was_middle = False
        self._curl_start_ms: float | None = None
        self._curl_with_middle = False
        self._last_fired_ms = float("-inf")

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.scroll_mode:
            self._reset_internal()
            return None

        # Ring or pinky extended → out of scroll context (dock / quit / desktop).
        if fingers.ring or fingers.pinky:
            self._reset_internal()
            return None

        # Thumb splayed out → user is doing L-shape, not scrolling. Disambiguates
        # the shared "index up, middle/ring/pinky curled" pose between scroll's
        # idle state and the L-shape action gesture.
        if lm.is_thumb_abducted():
            self._reset_internal()
            return None

        label = None

        # extended → curled : remember start time and which fingers were up.
        if self._was_index and not fingers.index:
            self._curl_start_ms = now_ms
            self._curl_with_middle = self._was_middle

        # curled → extended : fire only if curl was a brief pump.
        if (
            not self._was_index and fingers.index
            and self._curl_start_ms is not None
            and now_ms - self._curl_start_ms <= SCROLL_PUMP_MAX_MS
            and now_ms - self._last_fired_ms >= SCROLL_COOLDOWN_MS
        ):
            if self.config.short_form_scroll and self.executor.is_short_form_context():
                clicks = 1
            else:
                clicks = self.config.tuning.scroll_per_pump
            if self._curl_with_middle:
                self.executor.scroll(clicks)
                label = GestureLabel.SCROLL_UP
            else:
                self.executor.scroll(-clicks)
                label = GestureLabel.SCROLL_DOWN
            self._last_fired_ms = now_ms

        if not self._was_index and fingers.index:
            # Reset the tracker on any uncurl (whether we fired or not).
            self._curl_start_ms = None

        self._was_index = fingers.index
        self._was_middle = fingers.middle
        return label

    def _reset_internal(self):
        self._was_index = False
        self._was_middle = False
        self._curl_start_ms = None

    def reset(self):
        self._reset_internal()
        self._last_fired_ms = float("-inf")


class AppSwitcherGesture(BaseGesture):
    """Three fingers up (index + middle + ring, pinky down) → App Switcher.

    Mechanic:
      1. Hold index + middle + ring extended (pinky curled, thumb free).
      2. Swipe the wrist sideways past app_switcher_step. The first step
         opens the switcher (Cmd held + Tab) and counts as one advance.
         Each subsequent step further right sends Tab; left sends Shift+Tab.
      3. Curl all three fingers closed → Cmd released → highlighted app
         becomes frontmost.
      4. Dropping the pose without closing also commits (best-effort cleanup).
    """

    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self._active = False
        self._entry_x: float | None = None
        self._entry_time_ms: float | None = None
        self._anchor_x: float | None = None
        self._last_advance_ms: float = float("-inf")
        self._smoother = ExponentialSmoothing(0.35)

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.app_switcher:
            self._abort()
            return None

        three_up = (
            fingers.index and fingers.middle and fingers.ring and not fingers.pinky
        )

        # All three curl closed while active → commit.
        all_down = not fingers.index and not fingers.middle and not fingers.ring and not fingers.pinky
        if self._active and all_down:
            self.executor.app_switcher_commit()
            self._cleanup_silent()
            return GestureLabel.APP_SWITCHER

        if not three_up:
            # Pose dropped without explicit commit → clean up so Cmd isn't held.
            if self._active:
                self._abort()
            self._entry_x = None
            self._entry_time_ms = None
            return None

        # --- three_up pose is held ---

        wrist_x = self._smoother.update(lm.wrist.x)

        if self._entry_x is None:
            self._entry_x = wrist_x
            self._anchor_x = wrist_x
            self._entry_time_ms = now_ms
            return None

        # Wait for the wrist landmark to settle after the pose transition
        # before measuring movement — MediaPipe shifts the wrist estimate
        # as fingers extend, which can look like a large dx without real movement.
        if now_ms - self._entry_time_ms < 250:
            self._anchor_x = wrist_x
            return None

        step = self.config.tuning.app_switcher_step
        advance_cooldown_ms = self.config.tuning.app_switcher_hold_ms
        anchor = self._anchor_x or wrist_x
        dx = wrist_x - anchor

        if abs(dx) >= step and now_ms - self._last_advance_ms >= advance_cooldown_ms:
            direction = 1 if dx > 0 else -1
            # Shift anchor back 30 % of step toward where we came from so that
            # reversing immediately requires ~1.3× step while continuing the
            # same direction only needs ~0.7× step — prevents accidental reversal.
            new_anchor = wrist_x - direction * step * 0.3
            if not self._active:
                # First step opens the switcher; Tab is already sent by open().
                self.executor.app_switcher_open()
                self._active = True
                self._anchor_x = new_anchor
                self._last_advance_ms = now_ms
                return GestureLabel.APP_SWITCHER
            if dx > 0:
                self.executor.app_switcher_next()
            else:
                self.executor.app_switcher_prev()
            self._anchor_x = new_anchor
            self._last_advance_ms = now_ms

        return GestureLabel.APP_SWITCHER if self._active else None

    def _abort(self):
        if self._active:
            self.executor.app_switcher_commit()
        self._cleanup_silent()

    def _cleanup_silent(self):
        self._active = False
        self._entry_x = None
        self._entry_time_ms = None
        self._anchor_x = None
        self._last_advance_ms = float("-inf")
        self._smoother.reset()

    def reset(self):
        self._abort()
        self._last_advance_ms = float("-inf")


class VolumeGesture(BaseGesture):
    """Thumbs up (fist + thumb above wrist) → volume up.
    Thumbs down (fist + thumb below wrist) → volume down.
    Holds and repeats while the pose is maintained."""

    def __init__(self, executor: "ActionExecutor", config: GestureConfig):
        super().__init__(executor, config)
        self._direction: int = 0
        self._last_fired_ms: float = float("-inf")

    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.volume_gesture:
            self._direction = 0
            return None

        if not fingers.is_fist:
            self._direction = 0
            return None

        # Thumb must be clearly above (or below) the curled index PIP knuckle.
        # A wrapped fist has the thumb tip near/below the index PIP, which would
        # otherwise pass the wrist-relative check and falsely fire volume.
        delta = lm.wrist.y - lm.thumb_tip.y  # positive = thumb above wrist
        index_pip_y = lm.index_pip.y
        thumb_clearly_up = (
            delta > THUMB_GESTURE_MARGIN
            and lm.thumb_tip.y < index_pip_y - 0.03
        )
        thumb_clearly_down = (
            delta < -THUMB_GESTURE_MARGIN
            and lm.thumb_tip.y > index_pip_y + 0.03
        )
        if thumb_clearly_up:
            direction = 1
        elif thumb_clearly_down:
            direction = -1
        else:
            self._direction = 0
            return None

        repeat_ms = self.config.tuning.volume_repeat_ms
        if direction != self._direction or now_ms - self._last_fired_ms >= repeat_ms:
            self._direction = direction
            self._last_fired_ms = now_ms
            if direction == 1:
                self.executor.volume_up()
                return GestureLabel.VOLUME_UP
            else:
                self.executor.volume_down()
                return GestureLabel.VOLUME_DOWN

        return GestureLabel.VOLUME_UP if direction == 1 else GestureLabel.VOLUME_DOWN

    def reset(self):
        self._direction = 0
        self._last_fired_ms = float("-inf")


class CustomPoseGesture:
    """Matches the live FingerState against user-defined action slots.

    Each ActionSlot binds a preset pose id (see core.action_poses) to a
    recorded event sequence. On a stable preset match held for pose_hold_ms,
    the slot's events are replayed via MacroPlayer.

    Not a BaseGesture subclass because it dispatches by preset id rather
    than running per-hand finger logic.
    """

    def __init__(
        self,
        executor: "ActionExecutor",
        config: GestureConfig,
        macro_player=None,
        on_replay_started=None,
        on_replay_done=None,
    ):
        self.executor = executor
        self.config = config
        self._macro_player = macro_player
        self._on_replay_started = on_replay_started
        self._on_replay_done = on_replay_done
        self._matched_slot: int | None = None
        self._matched_since_ms: float | None = None
        self._fired_for_slot: int | None = None
        # Tracks the slot most recently fired AND held continuously since.
        # Cleared only after a real release (no-match for >= RELEASE_GRACE_MS),
        # so brief frame drops or pose flicker between frames cannot re-fire.
        self._held_after_fire: int | None = None
        self._unmatched_since_ms: float | None = None

    RELEASE_GRACE_MS = 600

    @property
    def active_slot(self) -> int | None:
        """Slot most recently fired and still held without release. None
        once the user has released the pose for RELEASE_GRACE_MS."""
        return self._held_after_fire

    def detect(self, fingers, lm, now_ms: float) -> GestureLabel | None:
        if fingers is None or lm is None:
            self._note_unmatched(now_ms)
            return None
        slot_idx = self._match_slot(fingers, lm)
        if slot_idx is None:
            self._note_unmatched(now_ms)
            return None
        # We have a match — clear the unmatched timer.
        self._unmatched_since_ms = None
        if self._matched_slot != slot_idx:
            self._matched_slot = slot_idx
            self._matched_since_ms = now_ms
            self._fired_for_slot = None
        # Don't re-fire while the user is still holding the same pose
        # they already fired. They must release (RELEASE_GRACE_MS of
        # no match) before the same slot can fire again.
        if self._held_after_fire == slot_idx:
            return None
        if (
            self._fired_for_slot != slot_idx
            and self._matched_since_ms is not None
            and now_ms - self._matched_since_ms >= self.config.tuning.pose_hold_ms
        ):
            self._fire(slot_idx)
            self._fired_for_slot = slot_idx
            self._held_after_fire = slot_idx
            return GestureLabel.CUSTOM_POSE
        return None

    def _note_unmatched(self, now_ms: float):
        """Tracks how long we've been without a matching pose. Only after
        the grace period do we actually clear `_held_after_fire`, so a
        single dropped frame doesn't re-arm the same gesture."""
        if self._unmatched_since_ms is None:
            self._unmatched_since_ms = now_ms
        if now_ms - self._unmatched_since_ms >= self.RELEASE_GRACE_MS:
            self._reset_match()
            self._held_after_fire = None

    def _match_slot(self, fingers, lm) -> int | None:
        from core.action_poses import ACTION_POSES_BY_ID
        for i, slot in enumerate(self.config.actions):
            if not slot.enabled or not slot.preset_id:
                continue
            if not self._slot_has_target(slot):
                continue
            pose = ACTION_POSES_BY_ID.get(slot.preset_id)
            if pose is None:
                continue
            if pose.match(fingers, lm):
                return i
        return None

    @staticmethod
    def _slot_has_target(slot) -> bool:
        """A slot is fireable when it has the data its target_type needs:
        a target string for app/link/file, recorded events for custom."""
        target_type = (slot.target_type or "app")
        if target_type == "custom":
            return bool(slot.events)
        return bool(slot.target)

    def _fire(self, slot_idx: int):
        slot = self.config.actions[slot_idx]
        target_type = (slot.target_type or "app")
        # Direct-dispatch fast paths (no macro replay involvement).
        if target_type == "app" and slot.target:
            print(f"[CustomPose] firing slot {slot_idx} ({slot.name!r}): "
                  f"open app {slot.target!r}", flush=True)
            self.executor.open_app(slot.target)
            return
        if target_type == "link" and slot.target:
            print(f"[CustomPose] firing slot {slot_idx} ({slot.name!r}): "
                  f"open link {slot.target!r}"
                  f"{' with ' + slot.open_with if slot.open_with else ''}", flush=True)
            self.executor.open_link(slot.target, slot.open_with or "")
            return
        if target_type == "file" and slot.target:
            print(f"[CustomPose] firing slot {slot_idx} ({slot.name!r}): "
                  f"open file {slot.target!r}"
                  f"{' with ' + slot.open_with if slot.open_with else ''}", flush=True)
            self.executor.open_target(slot.target, slot.open_with or "")
            return
        # Custom (recorded macro) path.
        if not slot.events or self._macro_player is None:
            print(f"[CustomPose] fire skipped: slot={slot_idx} "
                  f"target_type={target_type!r} events={len(slot.events) if slot.events else 0} "
                  f"player={'set' if self._macro_player else 'None'}", flush=True)
            return
        print(f"[CustomPose] firing slot {slot_idx} ({slot.name!r}) "
              f"with {len(slot.events)} events", flush=True)
        if self._on_replay_started:
            self._on_replay_started()
        self._macro_player.play(slot.events, on_done=self._on_replay_done)

    def best_match_info(self, fingers, lm) -> tuple:
        """Returns the matched slot index (or None) and a 0.0 distance.
        Kept for HUD compatibility; FingerState matching is binary."""
        if fingers is None or lm is None:
            return (None, float("inf"))
        idx = self._match_slot(fingers, lm)
        return (idx, 0.0 if idx is not None else float("inf"))

    def _reset_match(self):
        self._matched_slot = None
        self._matched_since_ms = None
        self._fired_for_slot = None

    def reset(self):
        self._reset_match()
        self._held_after_fire = None
        self._unmatched_since_ms = None

    def current_match(self) -> tuple:
        return (self._matched_slot, 0.0)
