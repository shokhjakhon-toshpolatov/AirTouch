import subprocess

import pyautogui
from AppKit import NSWorkspace
import ApplicationServices as AX
import Quartz

from services.short_form_detector import ShortFormDetector

pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0


class ActionExecutor:
    EDGE_MARGIN = 8

    def __init__(self):
        self.screen_w, self.screen_h = pyautogui.size()
        self._short_form_detector = ShortFormDetector()

    def is_short_form_context(self) -> bool:
        return self._short_form_detector.is_short_form_context()

    def move_cursor_to_dock(self, nx: float):
        nx = max(0.0, min(1.0, nx))
        x = int(self.EDGE_MARGIN + nx * (self.screen_w - 2 * self.EDGE_MARGIN))
        pyautogui.moveTo(x, self.screen_h - 1)

    def click(self):
        pyautogui.click()

    def scroll(self, amount: float):
        clicks = int(amount)
        if clicks != 0:
            pyautogui.scroll(clicks)

    def quit_front_app(self):
        # Don't send Cmd+Q. Apps like Chrome / Slack intercept that
        # specific hotkey and require it to be held ("Warn Before
        # Quitting"), so the gesture appears to do nothing. Asking the
        # frontmost NSRunningApplication to terminate skips that
        # intercept entirely — same behaviour as the Dock's "Quit"
        # menu item, which closes those apps cleanly.
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is None:
            return
        # Fall back to Cmd+Q if terminate() returns False (some agent /
        # accessory apps refuse it); the hotkey still works for them.
        if not front.terminate():
            pyautogui.hotkey('command', 'q')

    def switch_desktop_left(self):
        # Requires "Use keyboard shortcuts to switch Spaces" enabled in
        # System Settings → Keyboard → Shortcuts → Mission Control.
        pyautogui.hotkey('ctrl', 'left')

    def switch_desktop_right(self):
        pyautogui.hotkey('ctrl', 'right')

    # --- App switcher (Cmd+Tab) ---
    # Holds Command down for the duration of the gesture. _open() also presses
    # Tab once so the switcher appears with the next app already selected.

    def app_switcher_open(self):
        pyautogui.keyDown('command')
        pyautogui.press('tab')

    def app_switcher_next(self):
        pyautogui.press('tab')

    def app_switcher_prev(self):
        pyautogui.hotkey('shift', 'tab')

    def app_switcher_commit(self):
        pyautogui.keyUp('command')

    def get_front_window_element(self):
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        pid = app.processIdentifier()
        app_elem = AX.AXUIElementCreateApplication(pid)
        err, win = AX.AXUIElementCopyAttributeValue(app_elem, 'AXFocusedWindow', None)
        if err != AX.kAXErrorSuccess:
            return None
        return win

    def get_window_position(self, window) -> tuple[float, float] | None:
        err, pos_val = AX.AXUIElementCopyAttributeValue(window, 'AXPosition', None)
        if err != AX.kAXErrorSuccess:
            return None
        ok, point = AX.AXValueGetValue(pos_val, AX.kAXValueCGPointType, None)
        if not ok:
            return None
        return (point.x, point.y)

    def get_window_size(self, window) -> tuple[float, float] | None:
        err, size_val = AX.AXUIElementCopyAttributeValue(window, 'AXSize', None)
        if err != AX.kAXErrorSuccess:
            return None
        ok, size = AX.AXValueGetValue(size_val, AX.kAXValueCGSizeType, None)
        if not ok:
            return None
        return (size.width, size.height)

    def set_window_position(self, window, x: float, y: float):
        point = Quartz.CGPointMake(x, y)
        val = AX.AXValueCreate(AX.kAXValueCGPointType, point)
        AX.AXUIElementSetAttributeValue(window, 'AXPosition', val)

    def set_window_size(self, window, w: float, h: float):
        size = Quartz.CGSizeMake(w, h)
        val = AX.AXValueCreate(AX.kAXValueCGSizeType, size)
        AX.AXUIElementSetAttributeValue(window, 'AXSize', val)

    def snap_window(self, window, zone: str):
        # Order matters: macOS clamps the new size to fit between the
        # window's CURRENT position and the screen edges. If the window
        # is floating mid-screen, sizing it first to (sw, sh) gets
        # clipped to roughly the bottom half — exactly what users see
        # when "snap-to-top" only fills slightly more than half. Move
        # the window to (0, 0) FIRST, then resize.
        sw, sh = self.screen_w, self.screen_h
        if zone == 'top':
            self.set_window_position(window, 0, 0)
            self.set_window_size(window, sw, sh)
            return
        if zone == 'left':
            self.set_window_position(window, 0, 0)
            self.set_window_size(window, sw // 2, sh)
            return
        if zone == 'right':
            # Move out of the way first so the half-width fits, then
            # snap to the actual right edge using whatever AX let us
            # commit (some apps clamp width to a min).
            self.set_window_position(window, sw // 2, 0)
            self.set_window_size(window, sw // 2, sh)
            actual = self.get_window_size(window)
            actual_w = actual[0] if actual else sw // 2
            self.set_window_position(window, max(0, sw - actual_w), 0)

    # NX_KEYTYPE constants for media key events
    _NX_KEYTYPE_SOUND_UP   = 0
    _NX_KEYTYPE_SOUND_DOWN = 1

    def volume_up(self):
        self._send_media_key(self._NX_KEYTYPE_SOUND_UP)

    def volume_down(self):
        self._send_media_key(self._NX_KEYTYPE_SOUND_DOWN)

    @staticmethod
    def _send_media_key(key_code: int):
        # Post a real NSSystemDefined HID media key event (same path as the
        # F11/F12 keyboard keys) so the system OSD volume indicator appears.
        # AppleScript bypasses the HID layer and skips the overlay.
        from AppKit import NSEvent
        for key_down in (True, False):
            ev = NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                14,       # NSSystemDefined
                (0, 0),
                0xa00,    # NSEventModifierFlagFunction
                0, 0, None,
                8,        # NX_SUBTYPE_AUX_CONTROL_BUTTONS
                (key_code << 16) | (0xa00 if key_down else 0xb00),
                -1,
            )
            if ev is not None:
                cg = ev.CGEvent()
                if cg is not None:
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, cg)

    def open_app(self, name: str):
        if not name:
            return
        # `open` exits immediately after handing off to LaunchServices, so
        # subprocess.run waits ~ms and reaps the child — no zombie pile-up.
        subprocess.run(["open", "-a", name], check=False)

    def open_target(self, target: str, open_with: str = ""):
        """Open a URL or file path. If `open_with` is given, route through
        that specific app (e.g. open this URL in Firefox). Otherwise let
        macOS pick the user's default handler for that scheme / file type."""
        if not target:
            return
        if open_with:
            subprocess.run(["open", "-a", open_with, target], check=False)
        else:
            subprocess.run(["open", target], check=False)

    def open_link(self, url: str, open_with: str = ""):
        """Open a URL in the default browser. Prepends https:// if no scheme
        is present so bare URLs like 'youtube.com/shorts' work correctly."""
        if not url:
            return
        if "://" not in url:
            url = "https://" + url
        self.open_target(url, open_with)

    def fire_hotkey(self, keys_str: str):
        _ALIASES = {"cmd": "command", "opt": "option", "alt": "option",
                    "win": "command", "control": "ctrl"}
        parts = [_ALIASES.get(k.strip().lower(), k.strip().lower())
                 for k in keys_str.split("+") if k.strip()]
        if not parts:
            return
        if len(parts) == 1:
            pyautogui.press(parts[0])
        else:
            pyautogui.hotkey(*parts)
