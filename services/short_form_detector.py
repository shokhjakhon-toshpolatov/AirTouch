import subprocess
import time

import objc
from AppKit import NSWorkspace, NSWorkspaceDidActivateApplicationNotification
from Foundation import NSObject

# URL substrings that indicate short-form video content
_URL_PATTERNS = [
    "youtube.com/shorts",
    "tiktok.com",
    "instagram.com/reels",
    "snapchat.com/spotlight",
    "pinterest.com/watch",
]

# App names (lowercased) that are natively short-form video
_NATIVE_APPS = {"tiktok", "capcut"}

# Browser app names → AppleScript to get active tab URL
_BROWSER_SCRIPTS = {
    "Safari":         'tell application "Safari" to get URL of front document',
    "Google Chrome":  'tell application "Google Chrome" to get URL of active tab of front window',
    "Microsoft Edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
    "Brave Browser":  'tell application "Brave Browser" to get URL of active tab of front window',
    "Arc":            'tell application "Arc" to get URL of active tab of front window',
    "Opera":          'tell application "Opera" to get URL of active tab of front window',
}

# Re-check the browser URL at most this often while staying in the same app.
# Guards against navigating to a new page without switching apps.
_URL_RECHECK_TTL = 4.0  # seconds


class ShortFormDetector:
    """Detects short-form video context with no background polling.

    App tracking is event-driven (NSWorkspace notification fires only on real
    app switches). AppleScript runs only when is_short_form_context() is
    actually called (i.e. when a scroll fires) and at most once per
    _URL_RECHECK_TTL seconds while the same browser stays focused.
    """

    def __init__(self):
        self._app_name: str = ""
        self._url_cache: str | None = None
        self._url_cache_time: float = 0.0

        self._sync_app()

        self._observer = _AppObserver.alloc().initWithDetector_(self)
        NSWorkspace.sharedWorkspace().notificationCenter().addObserver_selector_name_object_(
            self._observer,
            "appActivated:",
            NSWorkspaceDidActivateApplicationNotification,
            None,
        )

    def is_short_form_context(self) -> bool:
        if any(n in self._app_name.lower() for n in _NATIVE_APPS):
            return True

        script = _BROWSER_SCRIPTS.get(self._app_name)
        if script is None:
            return False

        now = time.monotonic()
        if self._url_cache is not None and now - self._url_cache_time < _URL_RECHECK_TTL:
            return any(p in self._url_cache for p in _URL_PATTERNS)

        url = _run_applescript(script)
        self._url_cache = url
        self._url_cache_time = now
        return any(p in url for p in _URL_PATTERNS)

    def _on_app_switch(self):
        self._sync_app()
        self._url_cache = None  # stale — re-fetch on next scroll

    def _sync_app(self):
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        self._app_name = app.localizedName() or ""


class _AppObserver(NSObject):
    detector = objc.ivar()

    def initWithDetector_(self, detector):
        self = objc.super(_AppObserver, self).init()
        if self is None:
            return None
        self.detector = detector
        return self

    def appActivated_(self, _notification):
        self.detector._on_app_switch()


def _run_applescript(script: str) -> str:
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=0.5,
        )
        return result.stdout.strip()
    except Exception:
        return ""
