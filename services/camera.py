import sys
import time
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision


MODEL_PATH = str(Path(__file__).parent.parent / "assets" / "hand_landmarker.task")


class CameraSource:
    """Owns the webcam capture and the MediaPipe hand-landmarker.

    Each call to capture() returns the latest mirrored BGR frame and the
    MediaPipe HandLandmarkerResult, or None if the camera dropped a frame.
    """

    def __init__(self, model_path: str = MODEL_PATH, device_index: int = 0):
        self._model_path = model_path
        self._device_index = device_index
        self._cap = None
        self._landmarker = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *_):
        self.close()

    def is_open(self) -> bool:
        return self._cap is not None and self._landmarker is not None

    def open(self):
        """Acquire the webcam + landmarker. Idempotent."""
        if self.is_open():
            return
        # Open the cheap, failable resource (the camera) FIRST so we
        # don't end up holding an inference graph if the user denied
        # camera permission.
        self._cap = cv2.VideoCapture(self._device_index)
        if not self._cap.isOpened():
            self._cap = None
            print("ERROR: Could not open camera.")
            print("Grant access: System Settings → Privacy & Security → Camera")
            sys.exit(1)
        options = vision.HandLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=self._model_path),
            num_hands=1,
            min_hand_detection_confidence=0.7,
            min_hand_presence_confidence=0.6,
            min_tracking_confidence=0.6,
            running_mode=vision.RunningMode.VIDEO,
        )
        try:
            self._landmarker = vision.HandLandmarker.create_from_options(options)
        except Exception:
            # If the landmarker fails to build, release the camera so
            # we don't hold the device handle on the way out.
            self._cap.release()
            self._cap = None
            raise

    def capture(self):
        """Return (frame, result, now_ms) or None if no frame is available."""
        if self._cap is None or self._landmarker is None:
            return None
        ret, frame = self._cap.read()
        if not ret:
            return None
        frame = cv2.flip(frame, 1)
        now_ms = int(time.time() * 1000)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        result = self._landmarker.detect_for_video(mp_img, now_ms)
        return frame, result, now_ms

    def close(self):
        if self._cap is not None:
            self._cap.release()
            self._cap = None
        if self._landmarker is not None:
            self._landmarker.close()
            self._landmarker = None
