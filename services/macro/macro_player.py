"""Replays a list of macro events.

For HID events (mouse, keyboard, scroll) we use CGEventPost. For semantic
ax_event entries, we walk the focused app's AX tree to find an element
matching the recorded role+title, then call AXPress (or AXSetValue) — this
makes replay survive layout changes and is dramatically faster than
keystroke-by-keystroke replay."""
import subprocess
import threading
import time

import ApplicationServices as AX
from AppKit import NSWorkspace
from Foundation import NSOperationQueue
import Quartz


class MacroPlayer:
    """Plays a sequence of macro events asynchronously. Calls on_done when finished."""

    def __init__(self):
        self._thread: threading.Thread | None = None

    def play(self, events: list[dict], on_done=None) -> None:
        if self._thread is not None and self._thread.is_alive():
            print("[MacroPlayer] play() ignored: previous run still active", flush=True)
            return
        types = {}
        for e in events:
            types[e.get("type", "?")] = types.get(e.get("type", "?"), 0) + 1
        print(f"[MacroPlayer] play: {len(events)} events {types}", flush=True)
        self._thread = threading.Thread(
            target=self._run, args=(events, on_done), daemon=True
        )
        self._thread.start()

    def is_playing(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self, events: list[dict], on_done):
        try:
            for e in events:
                if e.get("type") == "ax_event":
                    # AX events are response-driven: skip the recorded
                    # delay and instead poll for the target element to
                    # appear in the live tree (up to ~12s). This makes
                    # replay tolerate slow page loads, network latency,
                    # etc. — we proceed when the UI is actually ready,
                    # not when an arbitrary timer elapsed.
                    self._dispatch_ax_event_with_wait(e)
                else:
                    dt = max(0, e.get("dt_ms", 0))
                    if dt > 0:
                        time.sleep(min(dt / 1000.0, 5.0))
                    self._dispatch(e)
        finally:
            if on_done is not None:
                # Marshal to the main thread: callers (engine state, UI
                # sync) expect main-thread invariants. Calling on_done
                # directly from this worker is the kind of subtle bug
                # that crashes intermittently under archiving.
                NSOperationQueue.mainQueue().addOperationWithBlock_(on_done)

    def _dispatch(self, e: dict):
        t = e.get("type")
        if t == "mouse_move":
            self._post_mouse(Quartz.kCGEventMouseMoved, e["x"], e["y"], 0)
        elif t == "mouse_down":
            kind, btn = (
                (Quartz.kCGEventLeftMouseDown, 0)
                if e["button"] == "left"
                else (Quartz.kCGEventRightMouseDown, 1)
            )
            self._post_mouse(kind, e["x"], e["y"], btn)
        elif t == "mouse_up":
            kind, btn = (
                (Quartz.kCGEventLeftMouseUp, 0)
                if e["button"] == "left"
                else (Quartz.kCGEventRightMouseUp, 1)
            )
            self._post_mouse(kind, e["x"], e["y"], btn)
        elif t == "scroll":
            ev = Quartz.CGEventCreateScrollWheelEvent(
                None, Quartz.kCGScrollEventUnitPixel, 2, e["dy"], e["dx"]
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        elif t == "key_down":
            ev = Quartz.CGEventCreateKeyboardEvent(None, e["code"], True)
            Quartz.CGEventSetFlags(ev, e["flags"])
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        elif t == "key_up":
            ev = Quartz.CGEventCreateKeyboardEvent(None, e["code"], False)
            Quartz.CGEventSetFlags(ev, e["flags"])
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        elif t == "open_app":
            # subprocess.run reaps the (immediately-exiting) `open` child;
            # Popen leaks it as a zombie for the life of the process.
            subprocess.run(["open", "-a", e["name"]], check=False)
            _wait_for_app_frontmost(e["name"], timeout=3.0)
        elif t == "open_url":
            # macOS `open -a APP URL` launches the app and navigates in one
            # call; no need to replay Cmd+L + typing + Return.
            subprocess.run(["open", "-a", e["name"], e["url"]], check=False)
            _wait_for_app_frontmost(e["name"], timeout=3.0)
        elif t == "paste_text":
            self._paste_text(e["text"])
        elif t == "ax_event":
            self._dispatch_ax_event(e)

    def _dispatch_ax_event_with_wait(self, e: dict, timeout: float = 12.0,
                                     poll: float = 0.2):
        """Response-driven dispatch: poll the live AX tree until the target
        element exists (or timeout), then perform the recorded action.
        This makes replay robust to variable page-load times — we wait
        for the UI to be ready instead of guessing with fixed sleeps."""
        notif = e.get("notification") or ""
        if notif not in ("AXPressed", "AXValueChanged", "AXMenuItemSelected"):
            print(f"[MacroPlayer] ax skip (non-actionable notif): {notif}", flush=True)
            return
        app_name = e.get("app") or ""
        role = e.get("role") or ""
        title = e.get("title") or ""
        if not app_name or not role:
            print(f"[MacroPlayer] ax skip (missing app/role): app={app_name!r} role={role!r}", flush=True)
            return
        window_title = e.get("window_title") or ""

        deadline = time.monotonic() + timeout
        target = None
        last_app_missing = False
        while time.monotonic() < deadline:
            app_elem = _find_app_by_name(app_name)
            if app_elem is None:
                last_app_missing = True
                time.sleep(poll)
                continue
            last_app_missing = False
            target = _find_element(app_elem, role, title, max_depth=12,
                                   window_title=window_title)
            if target is not None:
                break
            time.sleep(poll)

        if target is None:
            if last_app_missing:
                print(f"[MacroPlayer] ax skip: app {app_name!r} not running after {timeout}s", flush=True)
            else:
                print(f"[MacroPlayer] ax miss after {timeout}s: {role} title={title!r} window={window_title!r} in {app_name}", flush=True)
            return

        if notif == "AXValueChanged":
            value = e.get("value")
            if isinstance(value, str):
                AX.AXUIElementSetAttributeValue(target, "AXValue", value)
                print(f"[MacroPlayer] ax setvalue: {role} {title!r} = {value!r}", flush=True)
            return
        AX.AXUIElementPerformAction(target, "AXPress")
        print(f"[MacroPlayer] ax press: {role} {title!r}", flush=True)

    def _dispatch_ax_event(self, e: dict):
        # Kept for the type==ax_event branch in _dispatch (used when called
        # outside the main loop's response-driven path).
        self._dispatch_ax_event_with_wait(e)

    def _post_mouse(self, kind, x: int, y: int, button: int):
        ev = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    def _paste_text(self, text: str):
        from AppKit import NSPasteboard, NSStringPboardType
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(text, NSStringPboardType)
        time.sleep(0.05)
        for code, down in [(55, True), (9, True), (9, False), (55, False)]:
            ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
            time.sleep(0.02)


# ---- launch synchronization ------------------------------------------------

def _wait_for_app_frontmost(name: str, timeout: float = 3.0, poll: float = 0.1) -> bool:
    """Block until the named app becomes the frontmost application or
    `timeout` elapses. Used after `open -a` to make sure subsequent AX
    events in the macro target a fully-launched app.

    Cold launches typically need ~1s; already-running apps come forward
    in <100ms."""
    target = name.lower()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and (front.localizedName() or "").lower() == target:
            # Tiny extra settle so the app's first window has a chance to
            # build out its AX tree before we walk it.
            time.sleep(0.15)
            return True
        time.sleep(poll)
    return False


# ---- AX tree lookup --------------------------------------------------------

def _find_app_by_name(name: str):
    """Return the AXUIElement for the running app whose localizedName
    matches `name` (case-insensitive). None if not currently running."""
    if not name:
        return None
    target = name.lower()
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        local = (app.localizedName() or "").lower()
        if local == target:
            return AX.AXUIElementCreateApplication(int(app.processIdentifier()))
    return None


def _attr(element, name: str):
    err, val = AX.AXUIElementCopyAttributeValue(element, name, None)
    if err != AX.kAXErrorSuccess:
        return None
    return val


def _find_element(root, role: str, title: str, max_depth: int = 10,
                  window_title: str = ""):
    """BFS the AX tree for a child whose AXRole matches `role` and whose
    AXTitle (or AXDescription) matches `title`. Returns the element or None.

    Search order:
      1. If we have a recorded `window_title`, find that specific AXWindow
         in the app's window list and search inside it first.
      2. Otherwise, try the focused window first.
      3. Fall back to walking all children.

    If `title` is empty (common for Electron / custom widgets that don't
    expose AXTitle), we accept the first element of the matching role
    we find — assumption being that the user's intent was the focused
    or only such element.
    """
    queue = []
    if window_title:
        windows = _attr(root, "AXWindows") or []
        for w in windows:
            if str(_attr(w, "AXTitle") or "") == window_title:
                queue.append((w, 0))
                break
    if not queue:
        focused = _attr(root, "AXFocusedWindow")
        if focused is not None:
            queue.append((focused, 0))
    queue.append((root, 0))
    seen_addrs: set[int] = set()
    while queue:
        node, depth = queue.pop(0)
        addr = id(node)
        if addr in seen_addrs:
            continue
        seen_addrs.add(addr)
        node_role = _attr(node, "AXRole") or ""
        if str(node_role) == role:
            if not title:
                # No recorded title — accept first matching role.
                return node
            node_title = _attr(node, "AXTitle") or _attr(node, "AXDescription") or ""
            if str(node_title) == title:
                return node
        if depth >= max_depth:
            continue
        children = _attr(node, "AXChildren") or []
        for child in children:
            queue.append((child, depth + 1))
    return None
