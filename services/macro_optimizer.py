"""Rewrites raw macro events into higher-level operations.

Three passes run in order:
  1. strip cursor noise — drop intermediate mouse_move events; keep only
     the one immediately before each click/scroll. Replay only needs the
     position at the moment of action.
  2. detect Spotlight app launch — Cmd+Space → typed text → Return →
     `open_app(name)`.
  3. detect URL navigation — `open_app` (just produced or already present)
     followed by Cmd+L / Cmd+T → typed URL → Return → `open_url(name, url)`,
     which the player replays via macOS's `open -a APP URL`.

Anything not matched falls through unchanged."""
import re

KEY_SPACE = 49
KEY_RETURN = 36
KEY_DELETE = 51
KEY_L = 37
KEY_T = 17

_FLAG_CMD = 0x100000
_FLAG_SHIFT = 0x20000


class MacroOptimizer:
    def optimize(self, events: list[dict]) -> list[dict]:
        events = self._strip_cursor_noise(events)
        events = self._dedupe_hid_around_ax(events)
        events = self._debounce_value_changes(events)
        events = self._drop_unused_seed_app(events)
        events = self._detect_spotlight_launches(events)
        events = self._detect_url_from_ax(events)
        events = self._dedupe_open_apps(events)
        events = self._drop_inert_open_apps(events)
        events = self._detect_url_navigations(events)
        # Strip the seed marker so replay events are clean.
        for e in events:
            e.pop("_seed", None)
        return events

    # ---- pass 2.5: drop seed open_app if user immediately switched apps ----

    @staticmethod
    def _drop_unused_seed_app(events: list[dict]) -> list[dict]:
        """The seed `open_app` (added at recording start so replay knows
        which app to bring up) is wanted only if the user actually
        operated in that app. If the recording shows the user immediately
        leaving for another app — and never doing any AX action in the
        seeded app — the seed is noise and would re-launch (e.g. Finder
        showing Recents) on replay. Drop it."""
        if not events:
            return events
        seed_idx = None
        for i, e in enumerate(events):
            if e.get("type") == "open_app" and e.get("_seed"):
                seed_idx = i
                break
        if seed_idx is None:
            return events
        seed_name = (events[seed_idx].get("name") or "").lower()
        if not seed_name:
            return events

        # Look for any AX event in this app or any other event explicitly
        # targeting it. If none, and another open_app for a different app
        # appears later, the seed was not the user's intent.
        used = False
        other_open_app_after = False
        for e in events[seed_idx + 1:]:
            if e.get("type") == "ax_event" and (e.get("app") or "").lower() == seed_name:
                used = True
                break
            if e.get("type") == "open_app":
                other_name = (e.get("name") or "").lower()
                if other_name and other_name != seed_name and \
                        seed_name not in other_name and other_name not in seed_name:
                    other_open_app_after = True

        if used or not other_open_app_after:
            return events
        # Drop the seed; its dt_ms (0) doesn't perturb timings.
        return events[:seed_idx] + events[seed_idx + 1:]

    # ---- pass 4.3: AX-based URL navigation detection -----------------------

    @staticmethod
    def _detect_url_from_ax(events: list[dict]) -> list[dict]:
        """When the AX recorder captured an AXValueChanged on a text/combo
        in a browser app, and the new value is URL-shaped, replace the AX
        event with a direct `open_url(app, url)` op. Drops any nearby
        Return key_down too. This makes URL navigation reliable regardless
        of whether the OS-level keystrokes survived the dedup pass — we
        replay as a single `open -a APP URL` shell command.

        Acts only on browser apps to avoid misinterpreting URL-shaped
        text typed into other apps (Slack, Notes)."""
        out: list[dict] = []
        i = 0
        while i < len(events):
            e = events[i]
            if (
                e.get("type") == "ax_event"
                and e.get("notification") == "AXValueChanged"
                and (e.get("app") or "").lower() in _BROWSER_NAMES
                and isinstance(e.get("value"), str)
                and _looks_like_url(e["value"])
            ):
                app_name = e["app"]
                url = _normalize_url(e["value"])
                out.append({
                    "type": "open_url",
                    "name": app_name,
                    "url": url,
                    "dt_ms": e.get("dt_ms", 0),
                })
                # Skip the trailing Return key_down (within ~600ms) so it
                # doesn't fire on replay against whatever the open_url
                # ends up landing on.
                j = i + 1
                while j < len(events) and j - i <= 5:
                    nxt = events[j]
                    if nxt.get("type") == "key_down" and nxt.get("code") == KEY_RETURN:
                        j += 1
                        break
                    j += 1
                i = j
                continue
            out.append(e)
            i += 1
        return out

    # ---- pass 4.4: drop open_apps that were never acted in -----------------

    @staticmethod
    def _drop_inert_open_apps(events: list[dict]) -> list[dict]:
        """Drop any `open_app(X)` for which the recording contains no
        subsequent AX event with `app == X` AND a later open_app for a
        different app exists. This handles transient app switches where
        the user briefly tabbed to an app but didn't actually do anything
        in it (e.g. the Finder seed, or an accidental Cmd+Tab flicker).

        We never drop the LAST open_app — there must always be a
        landing-state app for replay."""
        if not events:
            return events
        open_app_idxs = [i for i, e in enumerate(events) if e.get("type") == "open_app"]
        if len(open_app_idxs) < 2:
            return events
        last_idx = open_app_idxs[-1]
        drop = set()
        for k, idx in enumerate(open_app_idxs):
            if idx == last_idx:
                continue
            name = (events[idx].get("name") or "").lower()
            if not name:
                continue
            # Was there an AX event for this app between this open_app
            # and the next open_app (or end of recording)?
            stop = open_app_idxs[k + 1] if k + 1 < len(open_app_idxs) else len(events)
            had_ax = False
            for j in range(idx + 1, stop):
                e = events[j]
                if e.get("type") == "ax_event" and (e.get("app") or "").lower() == name:
                    had_ax = True
                    break
            if not had_ax:
                drop.add(idx)
        if not drop:
            return events
        return [e for i, e in enumerate(events) if i not in drop]

    # ---- pass 4.5: dedupe open_app events ---------------------------------

    @staticmethod
    def _dedupe_open_apps(events: list[dict]) -> list[dict]:
        """Multiple recording sources can produce an `open_app` for the
        same launch: the Spotlight pattern detector (typed name, e.g.
        'chrome') and the workspace activation observer (canonical name,
        e.g. 'Google Chrome'). They refer to the same intent, so we keep
        only one — preferring the longer, more canonical name.

        Two open_app events are considered duplicates if they fall within
        3 seconds and one name is a case-insensitive substring of the
        other (handles 'chrome' ↔ 'Google Chrome', 'safari' ↔ 'Safari',
        etc.). Timing is preserved by carrying forward dt_ms."""
        if not events:
            return events
        WINDOW_MS = 3000

        # absolute timestamps
        t = 0
        ts = []
        for e in events:
            t += int(e.get("dt_ms", 0))
            ts.append(t)

        drop = [False] * len(events)
        last_open_idx: int | None = None
        for i, e in enumerate(events):
            if e.get("type") != "open_app":
                continue
            if last_open_idx is None:
                last_open_idx = i
                continue
            if ts[i] - ts[last_open_idx] > WINDOW_MS:
                last_open_idx = i
                continue
            prev_name = (events[last_open_idx].get("name") or "").lower()
            cur_name = (e.get("name") or "").lower()
            if not prev_name or not cur_name:
                last_open_idx = i
                continue
            if prev_name in cur_name or cur_name in prev_name:
                # Same app launch via two paths. Drop the shorter (less
                # canonical) name; keep the longer one.
                if len(cur_name) >= len(prev_name):
                    drop[last_open_idx] = True
                    last_open_idx = i
                else:
                    drop[i] = True
            else:
                last_open_idx = i

        out: list[dict] = []
        prev_ts: int | None = None
        for i, e in enumerate(events):
            if drop[i]:
                continue
            new_e = dict(e)
            if prev_ts is None:
                new_e["dt_ms"] = int(e.get("dt_ms", 0))
            else:
                new_e["dt_ms"] = max(0, ts[i] - prev_ts)
            out.append(new_e)
            prev_ts = ts[i]
        return out

    # ---- pass 1.7: debounce AXValueChanged ---------------------------------

    @staticmethod
    def _debounce_value_changes(events: list[dict]) -> list[dict]:
        """Typing into a text field fires one AXValueChanged per keystroke.
        Replaying all of them would set the field to "y", "yo", "you", ...
        end-state once. We keep only the LAST AXValueChanged in a burst
        (per-element, gap >= 1500ms between bursts), since the final value
        is the only one that matters.

        Element identity = (app, role, title). dt_ms timestamps are merged
        so the kept event preserves cumulative timing of the dropped ones."""
        if not events:
            return events
        BURST_GAP_MS = 1500

        # absolute timestamps
        t = 0
        ts = []
        for e in events:
            t += int(e.get("dt_ms", 0))
            ts.append(t)

        # find the index of the last AXValueChanged in each burst
        last_in_burst: dict[tuple, int] = {}
        keep_indices: set[int] = set()
        burst_start_for: dict[tuple, int] = {}
        last_seen_at: dict[tuple, int] = {}
        # Build a forward map of "next same-element AXValueChanged within burst"
        # so we know which to drop and which to keep.
        next_in_burst: list[int | None] = [None] * len(events)
        for i, e in enumerate(events):
            if e.get("type") != "ax_event" or e.get("notification") != "AXValueChanged":
                continue
            key = (e.get("app", ""), e.get("role", ""), e.get("title", ""))
            prev = last_seen_at.get(key)
            if prev is not None and ts[i] - ts[prev] <= BURST_GAP_MS:
                next_in_burst[prev] = i
            last_seen_at[key] = i

        # Mark drops: an AXValueChanged is dropped if it has a successor in
        # its burst (i.e. another, later one will overwrite it).
        drop = [False] * len(events)
        for i, nxt in enumerate(next_in_burst):
            if nxt is not None:
                drop[i] = True

        # Rebuild list, recomputing dt_ms.
        out: list[dict] = []
        prev_ts: int | None = None
        for i, e in enumerate(events):
            if drop[i]:
                continue
            new_e = dict(e)
            if prev_ts is None:
                new_e["dt_ms"] = int(e.get("dt_ms", 0))
            else:
                new_e["dt_ms"] = max(0, ts[i] - prev_ts)
            out.append(new_e)
            prev_ts = ts[i]
        return out

    # ---- pass 1.5: drop HID events covered by an AX event ------------------

    @staticmethod
    def _dedupe_hid_around_ax(events: list[dict]) -> list[dict]:
        """When an AX press / value-change is recorded, the same user action
        also produced a low-level click or keystroke run. Replaying both
        would double-fire (AXPress on the right element, then a coordinate
        click that lands somewhere else after layout shifts), so we drop
        the HID events covered by an AX event within ±400ms.

        This is a coarse pass: we flatten dt_ms into running absolute
        timestamps, find AXPressed/AXValueChanged events, and remove any
        mouse_down/mouse_up/key_down/key_up that falls inside their window.
        """
        if not events:
            return events

        # Build absolute timestamps so we can compare across the list.
        t = 0
        ts = []
        for e in events:
            t += int(e.get("dt_ms", 0))
            ts.append(t)

        drop = [False] * len(events)
        WINDOW_MS = 400
        for i, e in enumerate(events):
            etype = e.get("type")
            if etype == "open_app":
                # Dock click / Cmd+Tab: the trigger (click or modifier keys)
                # always precedes the workspace activation; events AFTER
                # the activation are the user's next actions (e.g. typing
                # a URL) and must not be dropped. Asymmetric backward window.
                _drop_hid_in_asym_window(events, ts, drop, ts[i],
                                         back_ms=800, forward_ms=0,
                                         hid_types={"mouse_down", "mouse_up",
                                                    "key_down", "key_up"})
                continue
            if etype != "ax_event":
                continue
            notif = e.get("notification") or ""
            if notif == "AXPressed":
                _drop_hid_in_window(events, ts, drop, ts[i], WINDOW_MS,
                                    {"mouse_down", "mouse_up"})
            elif notif == "AXValueChanged" and isinstance(e.get("value"), str):
                # Value changes correspond to typing runs that may span
                # longer; widen the window for those.
                _drop_hid_in_window(events, ts, drop, ts[i], 1500,
                                    {"key_down", "key_up"})

        # Rebuild event list, recomputing dt_ms from preserved indices.
        out: list[dict] = []
        prev_ts: int | None = None
        for i, e in enumerate(events):
            if drop[i]:
                continue
            new_e = dict(e)
            if prev_ts is None:
                new_e["dt_ms"] = int(e.get("dt_ms", 0))
            else:
                new_e["dt_ms"] = max(0, ts[i] - prev_ts)
            out.append(new_e)
            prev_ts = ts[i]
        return out

    # ---- pass 1: cursor noise -----------------------------------------------

    @staticmethod
    def _strip_cursor_noise(events: list[dict]) -> list[dict]:
        """Drop mouse_move events except the one right before a click/scroll.
        Also trims leading and trailing mouse_move runs."""
        out: list[dict] = []
        pending_move: dict | None = None
        for e in events:
            t = e["type"]
            if t == "mouse_move":
                # Coalesce: keep only the latest position; emit only if it
                # turns out to be the position right before a click/scroll.
                if pending_move is not None:
                    # Carry forward accumulated time so timing isn't lost.
                    e = dict(e)
                    e["dt_ms"] = pending_move.get("dt_ms", 0) + e.get("dt_ms", 0)
                pending_move = e
                continue
            if t in ("mouse_down", "scroll") and pending_move is not None:
                out.append(pending_move)
                pending_move = None
            elif pending_move is not None:
                # Move was followed by something other than a click/scroll
                # (typing, modifier press) — discard it; cursor position
                # didn't matter for that action.
                # Preserve its accumulated dt on the next event.
                e = dict(e)
                e["dt_ms"] = pending_move.get("dt_ms", 0) + e.get("dt_ms", 0)
                pending_move = None
            out.append(e)
        # Trailing pending_move discarded (cursor wandered after last action).
        return out

    # ---- pass 2: spotlight app launch --------------------------------------

    def _detect_spotlight_launches(self, events: list[dict]) -> list[dict]:
        out: list[dict] = []
        i = 0
        while i < len(events):
            consumed, replacement = self._try_spotlight(events, i)
            if consumed > 0 and replacement is not None:
                out.append(replacement)
                i += consumed
                continue
            out.append(events[i])
            i += 1
        return out

    def _try_spotlight(self, events: list[dict], i: int):
        """Cmd+Space → typed text → Return → open_app(text)."""
        window = events[i:i + 200]
        space_idx = self._find_modified_keydown(window, KEY_SPACE, _FLAG_CMD)
        if space_idx is None:
            return (0, None)
        end_idx, text = self._collect_typed_until_return(window, space_idx + 1)
        if end_idx is None or not text:
            return (0, None)
        if not re.match(r"^[A-Za-z0-9 ]{2,50}$", text):
            return (0, None)
        return (
            end_idx + 1,
            {"type": "open_app", "name": text.strip(),
             "dt_ms": events[i].get("dt_ms", 0)},
        )

    # ---- pass 3: URL navigation --------------------------------------------

    def _detect_url_navigations(self, events: list[dict]) -> list[dict]:
        out: list[dict] = []
        i = 0
        while i < len(events):
            e = events[i]
            if e.get("type") == "open_app":
                consumed, url_op = self._try_url_after_app(events, i + 1, e["name"])
                if url_op is not None:
                    out.append(e)
                    out.append(url_op)
                    i += 1 + consumed
                    continue
            out.append(e)
            i += 1
        return out

    def _try_url_after_app(self, events: list[dict], start: int, app_name: str):
        """After open_app for a browser, look for a typed URL → Return run.

        Two trigger paths:
          (a) explicit: Cmd+L or Cmd+T → typed URL → Return
          (b) implicit: user clicks the address bar (or it was already
              focused on a fresh tab) → typed URL → Return

        Only produces open_url if the app is a recognized browser AND the
        typed text passes the URL shape check, so non-browser typing
        (composing email, search box) won't be misclassified."""
        if app_name.lower() not in _BROWSER_NAMES:
            return (0, None)
        window = events[start:start + 200]
        # Path (a): start scanning for typed text right after Cmd+L / Cmd+T
        # if present; otherwise path (b): start scanning from the first
        # plain-text key_down.
        trigger_idx = self._find_modified_keydown(window, KEY_L, _FLAG_CMD)
        if trigger_idx is None:
            trigger_idx = self._find_modified_keydown(window, KEY_T, _FLAG_CMD)
        if trigger_idx is not None:
            scan_from = trigger_idx + 1
        else:
            scan_from = self._find_first_typed_keydown(window)
            if scan_from is None:
                return (0, None)
        end_idx, text = self._collect_typed_until_return(window, scan_from)
        if end_idx is None or not text:
            return (0, None)
        if not _looks_like_url(text):
            return (0, None)
        return (
            end_idx + 1,
            {"type": "open_url", "name": app_name, "url": _normalize_url(text),
             "dt_ms": events[start].get("dt_ms", 0)},
        )

    # ---- shared helpers ----------------------------------------------------

    @staticmethod
    def _find_modified_keydown(events: list[dict], code: int, flag: int):
        for j, e in enumerate(events):
            if e["type"] == "key_down" and e["code"] == code and (e["flags"] & flag):
                return j
        return None

    @staticmethod
    def _collect_typed_until_return(events: list[dict], start: int):
        """Walks events from `start`, reconstructing the typed string until
        a Return key_down. Backspace pops the last char (so a "hc → ⌫⌫ →
        chrome" run reconstructs as "chrome", not "hcchrome"). Returns
        (return_idx, text) or (None, "") if we hit a non-typing event."""
        chars: list[str] = []
        for j in range(start, len(events)):
            e = events[j]
            if e["type"] == "key_down" and e["code"] == KEY_RETURN:
                return (j, "".join(chars))
            if e["type"] == "key_down" and e["code"] == KEY_DELETE:
                if chars:
                    chars.pop()
                continue
            if e["type"] == "key_down" and not (e["flags"] & _FLAG_CMD):
                ch = _keycode_to_char(e["code"], bool(e["flags"] & _FLAG_SHIFT))
                if ch is not None:
                    chars.append(ch)
                # unknown keys are ignored (act as no-op rather than aborting)
            elif e["type"] in ("mouse_down", "mouse_up"):
                # Mouse click during typing → not a clean type→Return pattern.
                return (None, "")
        return (None, "")

    @staticmethod
    def _find_first_typed_keydown(events: list[dict]) -> int | None:
        """Index of the first plain-text key_down (no Cmd modifier),
        skipping past any leading Cmd-flagged keys, mouse events, AX
        events, etc. Used by the URL detector for path (b) where the user
        clicks an address bar rather than pressing Cmd+L."""
        for j, e in enumerate(events):
            if (
                e.get("type") == "key_down"
                and e.get("code") != KEY_RETURN
                and not (e.get("flags", 0) & _FLAG_CMD)
            ):
                ch = _keycode_to_char(e["code"], bool(e.get("flags", 0) & _FLAG_SHIFT))
                if ch is not None and ch != " ":
                    return j
        return None


# ---- keycode → char mapping ------------------------------------------------

_KEYCODE_MAP = {
    0: "a", 11: "b", 8: "c", 2: "d", 14: "e", 3: "f", 5: "g", 4: "h",
    34: "i", 38: "j", 40: "k", 37: "l", 46: "m", 45: "n", 31: "o", 35: "p",
    12: "q", 15: "r", 1: "s", 17: "t", 32: "u", 9: "v", 13: "w", 7: "x",
    16: "y", 6: "z",
    18: "1", 19: "2", 20: "3", 21: "4", 23: "5", 22: "6", 26: "7", 28: "8",
    25: "9", 29: "0",
    49: " ",
    27: "-", 24: "=",
    33: "[", 30: "]",
    41: ";", 39: "'",
    43: ",", 47: ".", 44: "/",
    42: "\\",
}

_SHIFT_MAP = {
    "1": "!", "2": "@", "3": "#", "4": "$", "5": "%",
    "6": "^", "7": "&", "8": "*", "9": "(", "0": ")",
    "-": "_", "=": "+",
    "[": "{", "]": "}",
    ";": ":", "'": '"',
    ",": "<", ".": ">", "/": "?",
    "\\": "|",
}


def _keycode_to_char(code: int, shift: bool) -> str | None:
    base = _KEYCODE_MAP.get(code)
    if base is None:
        return None
    if not shift:
        return base
    if base.isalpha():
        return base.upper()
    return _SHIFT_MAP.get(base, base)


# ---- URL heuristics --------------------------------------------------------

_URL_RE = re.compile(
    r"^(?:https?://)?[A-Za-z0-9.\-]+\.[A-Za-z]{2,}(?:[/?#][^\s]*)?$"
)

_BROWSER_NAMES = {
    "google chrome", "chrome", "safari", "firefox", "microsoft edge",
    "edge", "brave browser", "brave", "arc", "opera", "vivaldi",
    "duckduckgo privacy browser",
}


def _looks_like_url(text: str) -> bool:
    text = text.strip()
    if not text:
        return False
    return bool(_URL_RE.match(text))


def _normalize_url(text: str) -> str:
    text = text.strip()
    if not text.startswith(("http://", "https://")):
        text = "https://" + text
    return text


def _drop_hid_in_window(events, ts, drop, center_ms, half_window, hid_types):
    """Mark HID events of the given types whose absolute timestamp falls
    within ±half_window of center_ms for removal."""
    lo = center_ms - half_window
    hi = center_ms + half_window
    for j, ev in enumerate(events):
        if ev.get("type") not in hid_types:
            continue
        if lo <= ts[j] <= hi:
            drop[j] = True


def _drop_hid_in_asym_window(events, ts, drop, center_ms,
                             back_ms, forward_ms, hid_types):
    """Asymmetric variant — used for open_app where the trigger keys
    happen before the activation event but the user's next actions
    happen after."""
    lo = center_ms - back_ms
    hi = center_ms + forward_ms
    for j, ev in enumerate(events):
        if ev.get("type") not in hid_types:
            continue
        if lo <= ts[j] <= hi:
            drop[j] = True
