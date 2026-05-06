"""Standalone AX recorder smoke test.

Run:
    python -m OOP.tools.ax_probe

Launches an event loop and prints every AX notification observed on the
frontmost app. Click around in Safari / Finder / System Settings — you
should see entries like:

    [Safari] AXFocusedUIElementChanged · AXTextField · "Address Bar"
    [Safari] AXValueChanged · AXTextField · "Address Bar"  value="youtube.com"
    [Safari] AXPressed · AXButton · "Reload"

Electron apps (VS Code, Slack, Discord) typically print very little because
their UI isn't AX-exposed — that's the limitation we knew about.

Press Ctrl+C to quit."""
import signal
import sys

from PyObjCTools import AppHelper

from services.ax_recorder import AXRecorder


def _print_event(e: dict):
    app = e.get("app") or "?"
    notif = e.get("notification") or ""
    role = e.get("role") or ""
    title = e.get("title") or ""
    val = e.get("value")
    base = f"[{app}] {notif} · {role}"
    if title:
        base += f' · "{title}"'
    if val is not None and val != "":
        base += f"  value={val!r}"
    print(base, flush=True)


def main():
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    rec = AXRecorder(on_event=_print_event)
    if not rec.start():
        print("Failed to attach AX observer. Make sure AirTouch has "
              "Accessibility permission (System Settings → Privacy & "
              "Security → Accessibility).", file=sys.stderr)
        sys.exit(1)
    print("AX probe running. Frontmost-app activity will print here. Ctrl+C to quit.",
          flush=True)
    try:
        AppHelper.runEventLoop()
    finally:
        rec.stop()


if __name__ == "__main__":
    main()
