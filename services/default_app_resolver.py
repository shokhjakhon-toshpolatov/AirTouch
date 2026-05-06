"""Resolves the user's default app for a URL or file via macOS Launch
Services. Used to populate the "Open with → Default (X)" label in the
action editor so the user can see which app would actually run."""
from __future__ import annotations

import os

from AppKit import NSWorkspace
from Foundation import NSURL


def default_app_for_url(url_string: str) -> str:
    """Returns the localized name of the app macOS would launch for this
    URL, or "" if it can't be resolved."""
    if not url_string:
        return ""
    if "://" not in url_string:
        url_string = "https://" + url_string
    nsurl = NSURL.URLWithString_(url_string)
    if nsurl is None:
        return ""
    app_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(nsurl)
    return _name_from_app_url(app_url)


def default_app_for_file(path: str) -> str:
    """Returns the localized name of the app macOS would launch for this
    file path, or "" if the path doesn't exist or can't be resolved."""
    if not path or not os.path.exists(path):
        return ""
    nsurl = NSURL.fileURLWithPath_(path)
    if nsurl is None:
        return ""
    app_url = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(nsurl)
    return _name_from_app_url(app_url)


def _name_from_app_url(app_url) -> str:
    if app_url is None:
        return ""
    path = str(app_url.path() or "")
    if not path:
        return ""
    base = os.path.basename(path)
    if base.endswith(".app"):
        base = base[:-4]
    return base


# Hardcoded shortlists used by the "Open with" dropdown to surface common
# alternates without enumerating every Launch Services handler. Users can
# always pick something arbitrary via the "Other…" file picker.
COMMON_BROWSERS = [
    "Safari", "Google Chrome", "Firefox", "Microsoft Edge",
    "Brave Browser", "Arc", "Opera",
]

COMMON_FILE_OPENERS = [
    "Preview", "TextEdit", "QuickTime Player", "Visual Studio Code",
    "Pages", "Numbers", "Keynote",
]
