from typing import TYPE_CHECKING

from ui.floating_recorder import FloatingRecorder
from ui.menubar import MenuBar
from ui.window import SettingsWindow

if TYPE_CHECKING:
    from app import AirTouch


class UIController:
    def __init__(self, controller: "AirTouch"):
        self._controller = controller
        self.menu = None
        self.window: SettingsWindow | None = None
        self.recorder: FloatingRecorder | None = None

    def build(self):
        self.menu = MenuBar(self._controller)
        self.window = SettingsWindow(self._controller)
        self.recorder = FloatingRecorder(self._controller)

    def show_window(self):
        if self.window:
            self.window.show()

    def hide_window(self):
        if self.window:
            self.window.hide()

    def sync(self):
        if self.menu:
            self.menu.sync()
        if self.window:
            self.window.sync()

    def is_preview_active(self) -> bool:
        return bool(self.window and self.window.is_preview_active())

    def update_preview(self, frame, gesture, fps):
        if self.window:
            self.window.update_preview(frame, gesture, fps)

    def open_recorder(self, slot_idx: int):
        if self.recorder is not None:
            self.recorder.open(slot_idx)

    def close_recorder(self):
        if self.recorder is not None:
            self.recorder.close()
