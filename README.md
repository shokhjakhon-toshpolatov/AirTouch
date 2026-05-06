# AirTouch

Hands-free macOS control via hand gestures detected through your webcam. Powered by Google MediaPipe.

## Requirements

- macOS 12+
- Python 3.10+
- A webcam
- Accessibility permission (for window move / app switcher)
- Input Monitoring permission (for macro recording)

## Setup

```bash
git clone <repo-url>
cd AirTouch
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Grant camera access: **System Settings → Privacy & Security → Camera → Terminal**

## Run

```bash
source venv/bin/activate
python app.py
```

A hand icon appears in the menu bar. Click it to open the settings window, or press **Ctrl+C** in the terminal to quit.

---

## Gestures

| Pose | Action |
|---|---|
| **Pinky only extended** | Move cursor (dock navigation mode) |
| **Pinky tap** (curl + uncurl within click window) | Left click |
| **Tight fist, hold** | Grab & drag the frontmost window |
| **Open palm after dragging** | Release window; snap to edge if near one |
| **Open palm, hold** | Quit frontmost app |
| **Index + middle + ring extended, swipe sideways** | App Switcher (Cmd+Tab); curl all three to commit |
| **Index extended, pump** (brief curl + uncurl) | Scroll down |
| **Index + middle extended, pump** | Scroll up |
| **Thumbs up** (fist + thumb above wrist) | Volume up (repeats while held) |
| **Thumbs down** (fist + thumb below wrist) | Volume down (repeats while held) |
| **Custom recorded pose** | User-defined: open app, hotkey, or replay macro |

Each gesture can be individually enabled/disabled from the settings window.

---

## Architecture

```
OOP/
├── app.py                    # AirTouch root — NSRunLoop tick, coordinates all services
├── core/
│   ├── action_poses.py       # Pre-made action-trigger poses + matcher
│   ├── config.py             # GestureConfig, GestureTuning, ActionSlot dataclasses
│   ├── engine.py             # GestureEngine — dispatches to gesture classes, returns label
│   ├── gestures.py           # One class per gesture (BaseGesture subclasses)
│   ├── labels.py             # GestureLabel enum
│   ├── landmarks.py          # HandLandmarks wrapper + FingerState
│   ├── pose.py               # PoseSignature, HandFilter, SkeletonRenderer
│   ├── presets.py            # Named tuning presets (Default / Sensitive / Relaxed)
│   └── smoothing.py          # ExponentialSmoothing
├── services/
│   ├── ax_recorder.py        # Subscribes to macOS Accessibility notifications (semantic events)
│   ├── camera.py             # CameraSource — webcam capture + MediaPipe inference
│   ├── config_controller.py  # Mutates GestureConfig, saves settings, notifies UI
│   ├── default_app_resolver.py # Resolves the default app for a URL/file via Launch Services
│   ├── executor.py           # ActionExecutor — all PyAutoGUI / Accessibility API calls
│   ├── frame_processor.py    # Per-tick pipeline: capture → engine → preview render
│   ├── frontmost_tracker.py  # Tracks last non-AirTouch frontmost app (for macro re-activation)
│   ├── macro_events.py       # Event type constants
│   ├── macro_optimizer.py    # Trims redundant events before storing a macro
│   ├── macro_player.py       # Replays macro event lists via CGEventPost (async thread)
│   ├── macro_recorder.py     # Records system input via CGEventTap
│   ├── macro_service.py      # Coordinates recorder + optimizer + config write
│   ├── persistence.py        # JSON load/save to ~/Library/Application Support/AirTouch/
│   └── pose_recorder.py      # State machine for in-progress custom-pose capture
├── tools/
│   └── ax_probe.py           # Standalone AX-recorder smoke test (python -m OOP.tools.ax_probe)
└── ui/
    ├── controller.py         # UIController — thin coordinator for menu + window
    ├── floating_recorder.py  # Borderless top-right panel hosting macro Start/Stop/Cancel
    ├── menubar.py            # NSStatusItem menu bar icon + menu
    ├── panes.py              # Settings window tab panes
    ├── uikit.py              # Reusable AppKit widget helpers
    └── window.py             # SettingsWindow — preview + config UI
```

**Data flow per tick:**

```
NSTimer (30 Hz)
  └─ AirTouch.tick()
       └─ FrameProcessor.tick()
            ├─ CameraSource.capture()   →  (BGR frame, HandLandmarkerResult, now_ms)
            ├─ GestureEngine.process()  →  GestureLabel
            │    └─ each gesture class .detect()
            │         └─ ActionExecutor.*()   (side effects: cursor, click, hotkey…)
            └─ SkeletonRenderer.draw() + UIController.update_preview()  (if window open)
```

Settings changes flow: `UIController` → `AirTouch.*()` → `ConfigController` → mutate `GestureConfig` → `persistence.save()` → `UIController.sync()`.

---

## Module Reference

### `core/config.py`

| Class | Purpose |
|---|---|
| `GestureConfig` | Top-level feature flags (`click`, `window_move`, `dock_mode`, …) + `tuning` + `actions` |
| `GestureTuning` | All numeric thresholds (see Tuning section below) |
| `ActionSlot` | One custom-pose action: pose signature, action kind, action data, optional macro events |

### `core/engine.py — GestureEngine`

Instantiates one object per gesture class, runs them in priority order inside `process()`, and returns a `GestureLabel`. Maintains a 3-frame majority-vote finger-state buffer (`_stable_fingers`) to suppress jitter.

Priority order (first non-`None` wins):

1. `QuitGesture`
2. `AppSwitcherGesture`
3. `WindowMoveGesture`
4. `VolumeGesture`
5. `ScrollGesture`
6. `PinkyTapGesture`
7. `DockGesture`
8. `CustomPoseGesture`

### `core/gestures.py`

All gesture classes inherit `BaseGesture(executor, config)` and implement:

- `detect(lm, fingers, now_ms) → GestureLabel | None`
- `reset()` — called when no hands are visible

`CustomPoseGesture` matches against named poses defined in [OOP/core/action_poses.py](OOP/core/action_poses.py) using `FingerState` + landmark geometry (rather than recorded `PoseSignature` vectors).

### `core/landmarks.py`

`HandLandmarks` wraps a MediaPipe 21-point list and exposes named properties (`wrist`, `index_tip`, `pinky_pip`, …). `fingers_extended()` computes a `FingerState` by comparing each tip distance from wrist against its PIP distance × `EXTEND_RATIO` (1.25).

### `core/pose.py`

`PoseSignature` — translation/scale-invariant pose vector. Single hand = 42 dims; two hands = 86 dims (42 + 42 + 2 inter-wrist offset). Used by `CustomPoseGesture` matching.

`HandFilter` — discards hands smaller than `min_hand_size` (wrist→middle-MCP distance), keeps the two largest.

### `services/camera.py — CameraSource`

Context manager. On `__enter__` it opens the webcam and loads the MediaPipe `HandLandmarker` in `VIDEO` mode. `capture()` reads one frame, mirrors it (`cv2.flip`), runs inference, and returns `(frame, result, now_ms)`.

### `services/executor.py — ActionExecutor`

Pure macOS action abstraction. Uses PyAutoGUI for cursor/click/scroll/hotkeys and the Accessibility API (via `ApplicationServices`) for window position/size. Never called from `app.py` directly — only through gesture classes.

### `services/macro_recorder.py — MacroRecorder`

Installs a passive `CGEventTap` that records mouse + keyboard events system-wide. Press **Esc** to stop. Requires **Input Monitoring** permission.

### `services/macro_player.py — MacroPlayer`

Replays a list of recorded events on a daemon thread via `CGEventPost`, respecting the original inter-event timing.

### `services/ax_recorder.py — AXRecorder`

Subscribes to macOS Accessibility notifications on the frontmost app and emits semantic events (e.g. `AXPress · AXButton · "New Tab"`). Excludes AirTouch's own process so the floating recorder doesn't capture itself. Standalone smoke test: `python -m OOP.tools.ax_probe`.

### `services/frontmost_tracker.py`

Tracks the last non-AirTouch frontmost app so macro recording can pop the user back into the app they were using before opening the settings window.

### `services/persistence.py`

Saves/loads `GestureConfig` as JSON at `~/Library/Application Support/AirTouch/settings.json`. Unknown fields are silently ignored so old settings files don't crash newer versions.

---

## Tuning

All thresholds live in `GestureTuning` ([OOP/core/config.py](OOP/core/config.py)):

| Field | Default | What it controls |
|---|---|---|
| `smoothing_alpha` | `0.22` | Exponential smoothing for dock cursor (higher = more responsive, jitterier) |
| `frame_margin_x/y` | `0.15` | Dead margin at frame edges (normalized); gestures outside this zone are ignored |
| `fist_hold_ms` | `220` | Duration to hold a tight fist before window-drag engages |
| `quit_hold_ms` | `1200` | Duration to hold open palm before quit fires |
| `click_window_ms` | `200` | Max pinky-curl duration that counts as a tap (not a drag) |
| `dead_zone` | `0.015` | Min normalized movement before dock cursor updates |
| `fist_drag_gain` | `1.8` | Multiplier mapping wrist delta → window position delta |
| `scroll_per_pump` | `5` | PyAutoGUI scroll clicks fired per pump |
| `app_switcher_step` | `0.08` | Normalized wrist displacement per app-switcher advance |
| `volume_repeat_ms` | `350` | Repeat rate while a thumbs-up/down is held |
| `min_hand_size` | `0.05` | Minimum hand size to track (filters background hands) |
| `pose_match_threshold` | `0.08` | Max normalized distance for a custom-pose match |
| `pose_match_margin` | `0.015` | Second-best match must be this much worse than best |
| `pose_hold_ms` | `350` | How long a pose must be held before the action fires |

Three named presets are available from the UI or `apply_preset(name)`: **Default**, **Sensitive**, **Relaxed**.

---

## Custom Poses & Macros

1. Open the settings window (click the hand icon in the menu bar).
2. Go to the **Actions** tab.
3. Click **Record Pose** next to a slot, hold your hand in the desired shape for 2 seconds.
4. Set the action kind:
   - **hotkey** — e.g. `cmd+space`, `f10`
   - **open_app** — e.g. `Safari`, `Terminal`
   - **macro** — click **Record Macro**, perform the action, press **Esc** to stop.

Macros are stored as a list of timestamped `CGEvent` records inside the `ActionSlot` and replayed via `MacroPlayer`.

---

## Adding a New Gesture

1. Add a class to [OOP/core/gestures.py](OOP/core/gestures.py) that inherits `BaseGesture`:

```python
class MyGesture(BaseGesture):
    def detect(self, lm: HandLandmarks, fingers: FingerState, now_ms: float) -> GestureLabel | None:
        if not self.config.my_gesture_flag:
            return None
        # ... detection logic using lm / fingers ...
        self.executor.some_action()
        return GestureLabel.MY_GESTURE

    def reset(self):
        # clear any held state
        pass
```

2. Add the label to [OOP/core/labels.py](OOP/core/labels.py).
3. Add a feature flag to `GestureConfig` in [OOP/core/config.py](OOP/core/config.py).
4. Instantiate the class and call `.detect()` inside `GestureEngine.process()` in [OOP/core/engine.py](OOP/core/engine.py) at the correct priority position.
5. If a new macOS action is needed, add it to `ActionExecutor` in [OOP/services/executor.py](OOP/services/executor.py).

---

## Failsafe

Move your physical mouse to any corner of the screen to immediately abort PyAutoGUI (`pyautogui.FAILSAFE = True`). Do not disable this.
