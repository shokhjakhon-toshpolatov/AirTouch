"""Settings-window detail panes. Each pane builds its own NSView subtree and
syncs from a GestureConfig. All sliders/switches are wired to the shared
_WindowTarget on the SettingsWindow."""

from abc import ABC, abstractmethod

from AppKit import (
    NSButton,
    NSColor,
    NSFont,
    NSImageScaleProportionallyUpOrDown,
    NSImageView,
    NSControlStateValueOn,
    NSControlStateValueOff,
    NSControlSizeRegular,
    NSControlSizeSmall,
    NSLayoutAttributeCenterY,
    NSPopUpButton,
    NSView,
)
from Foundation import NSMakeRect

_VCENTER = NSLayoutAttributeCenterY

from core.action_poses import ACTION_POSES, ACTION_POSES_BY_ID
from core.config import GestureConfig
from core.presets import PRESETS, identify_preset
from services.default_app_resolver import (
    default_app_for_url,
    default_app_for_file,
    COMMON_BROWSERS,
    COMMON_FILE_OPENERS,
)
from ui import uikit as ui

PREVIEW_W, PREVIEW_H = 480, 270


class BasePane(ABC):
    """A detail pane in the settings window.

    Subclasses build their NSView subtree in `_build()`. Each registers any
    sliders it owns so the shared sliderChanged_ handler can dispatch by
    sender lookup. switch_field, when set, names the GestureConfig boolean
    that the pane's enable switch controls (used by sync()).
    """

    switch_field: str | None = None

    def __init__(self, window):
        self.window = window
        self.controller = window.controller
        self._switch = None
        self._sliders: list[dict] = []
        self.view = self._build()

    @abstractmethod
    def _build(self):
        ...

    def _make_slider(self, field: str, lo: float, hi: float, fmt: str, *, is_int: bool = False):
        """Build a slider+value label, wire it to sliderChanged:, and register
        it on the window so sync() and the action handler can find it."""
        initial = float(getattr(self.controller.config.tuning, field))
        slider, val_label = ui.slider_with_value(
            initial, lo, hi, fmt, self.window.target, "sliderChanged:"
        )
        meta = {
            "slider": slider,
            "label": val_label,
            "fmt": fmt,
            "field": field,
            "is_int": is_int,
        }
        self._sliders.append(meta)
        self.window.register_slider(slider, meta)
        return slider, val_label

    def _make_custom_field(self, field: str, fmt: str, slider_meta: dict | None,
                           *, is_int: bool = False):
        """Build a text field + Set button for entering a value outside the slider range.
        slider_meta is the slider this custom field mirrors (so the slider visibly
        snaps to the typed value); pass None if there is no paired slider."""
        text_field = ui.editable_field("custom…", 70)
        btn = NSButton.buttonWithTitle_target_action_("Set", self.window.target, "customFieldSet:")
        btn.setControlSize_(NSControlSizeSmall)
        meta = {
            "field": field,
            "fmt": fmt,
            "is_int": is_int,
            "text_field": text_field,
            "slider_meta": slider_meta,
        }
        self.window.register_custom_field(btn, meta)
        return text_field, btn

    def _make_reset_btn(self):
        btn = NSButton.buttonWithTitle_target_action_(
            "Reset to Default", self.window.target, "resetPaneDefaults:"
        )
        btn.setControlSize_(NSControlSizeSmall)
        return btn

    def sync(self, cfg: GestureConfig):
        if self._switch is not None and self.switch_field is not None:
            on, off = NSControlStateValueOn, NSControlStateValueOff
            self._switch.setState_(on if getattr(cfg, self.switch_field) else off)
        for meta in self._sliders:
            value = float(getattr(cfg.tuning, meta["field"]))
            meta["slider"].setDoubleValue_(value)
            meta["label"].setStringValue_(meta["fmt"].format(value))


class OverviewPane(BasePane):
    def _build(self):
        t = ui.title("Preview")
        desc = ui.body(
            "The green rectangle is the safe range — only hand positions inside it map to "
            "cursor output. Tune it in the Dock Cursor section."
        )

        self.preview_view = NSImageView.alloc().initWithFrame_(
            NSMakeRect(0, 0, PREVIEW_W, PREVIEW_H)
        )
        self.preview_view.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        self.preview_view.setWantsLayer_(True)
        self.preview_view.layer().setCornerRadius_(10)
        self.preview_view.layer().setMasksToBounds_(True)
        self.preview_view.layer().setBackgroundColor_(NSColor.blackColor().CGColor())
        self.preview_view.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self.preview_view.widthAnchor().constraintEqualToConstant_(PREVIEW_W).setActive_(True)
        self.preview_view.heightAnchor().constraintEqualToConstant_(PREVIEW_H).setActive_(True)

        self.gesture_label = ui.label("Gesture: IDLE")
        self.gesture_label.setFont_(NSFont.monospacedSystemFontOfSize_weight_(13, ui.WEIGHT_REGULAR))
        self.fps_label = ui.label("-- fps")
        self.fps_label.setFont_(NSFont.monospacedSystemFontOfSize_weight_(12, ui.WEIGHT_REGULAR))
        self.fps_label.setTextColor_(NSColor.secondaryLabelColor())

        meta = ui.hstack([self.gesture_label, self.fps_label])
        meta.setDistribution_(ui.DIST_EQUAL_SPACING)
        meta.setTranslatesAutoresizingMaskIntoConstraints_(False)
        meta.widthAnchor().constraintEqualToConstant_(PREVIEW_W).setActive_(True)

        self._training_switch = ui.switch(
            self.controller.config.training_mode,
            self.window.target,
            "toggleTrainingMode:",
        )
        training_card = ui.card([
            ui.row("Training Mode", self._training_switch),
        ])
        training_help = ui.help_text(
            "Gestures are detected and shown as labels but no system actions are triggered. "
            "Use this to practice gestures before going live."
        )

        return ui.pane([t, desc, self.preview_view, meta, training_card, training_help])

    def update_status(self, gesture, fps):
        self.gesture_label.setStringValue_(f"Gesture: {gesture}")
        self.fps_label.setStringValue_(f"{fps:.0f} fps")

    def sync(self, cfg: GestureConfig):
        super().sync(cfg)
        state = NSControlStateValueOn if cfg.training_mode else NSControlStateValueOff
        self._training_switch.setState_(state)

    def update_image(self, frame):
        img = ui.bgr_to_nsimage(frame)
        if img is not None:
            self.preview_view.setImage_(img)


class ClickPane(BasePane):
    switch_field = "click"

    def _build(self):
        t = ui.title("Click")
        desc = ui.body(
            "Hold up just your pinky finger and tap it down then back up — "
            "the click fires on the way back up. Same pose as Dock Cursor; the "
            "brief curl-uncurl is what distinguishes a click from steering. "
            "After a click, dock cursor stays off for ~1 second so the cursor "
            "doesn't snap to the dock."
        )
        self._switch = ui.switch(
            self.controller.config.click, self.window.target, "toggleClick:"
        )
        slider, val_label = self._make_slider("click_window_ms", 100, 400, "{:.0f}", is_int=True)
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Tap window (ms)", slider, val_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "Maximum duration of the down-up tap. Shorter window = sharper tap "
            "required, but less chance of an accidental click while making a fist."
        )
        return ui.pane([t, desc, c, h])


class WindowMovePane(BasePane):
    switch_field = "window_move"

    def _build(self):
        t = ui.title("Window Move")
        desc = ui.body("Close your hand into a fist to grab the frontmost window and drag it.")
        self._switch = ui.switch(
            self.controller.config.window_move, self.window.target, "toggleWindowMove:"
        )
        hold_slider, hold_label = self._make_slider("fist_hold_ms", 100, 500, "{:.0f}", is_int=True)
        gain_slider, gain_label = self._make_slider("fist_drag_gain", 1.0, 3.0, "{:.2f}")
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Fist hold (ms)", hold_slider, hold_label),
            ui.row_slider("Drag gain", gain_slider, gain_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "Hold time = how long the fist must be held before it grabs. "
            "Drag gain amplifies hand movement."
        )
        return ui.pane([t, desc, c, h])


class DockPane(BasePane):
    switch_field = "dock_mode"

    def _build(self):
        t = ui.title("Dock Cursor")
        desc = ui.body(
            "Hold up just your pinky finger (other fingers curled) and move "
            "your hand left/right to steer the cursor along the Dock. A brief "
            "curl-uncurl tap on the same pose fires a click."
        )
        self._switch = ui.switch(
            self.controller.config.dock_mode, self.window.target, "toggleDockMode:"
        )
        sm_slider, sm_label = self._make_slider("smoothing_alpha", 0.05, 0.5, "{:.2f}")
        mx_slider, mx_label = self._make_slider("frame_margin_x", 0.0, 0.3, "{:.2f}")
        my_slider, my_label = self._make_slider("frame_margin_y", 0.0, 0.3, "{:.2f}")
        dz_slider, dz_label = self._make_slider("dead_zone", 0.0, 0.05, "{:.3f}")
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Smoothing", sm_slider, sm_label),
            ui.row_slider("Safe margin X", mx_slider, mx_label),
            ui.row_slider("Safe margin Y", my_slider, my_label),
            ui.row_slider("Dead zone", dz_slider, dz_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "Smoothing: higher = more responsive / jitterier. Safe margin crops the tracking "
            "area — your finger must stay inside it. Dead zone suppresses micro-movements."
        )
        return ui.pane([t, desc, c, h])


class QuitPane(BasePane):
    switch_field = "quit_gesture"

    def _build(self):
        t = ui.title("Quit App")
        desc = ui.body("Hold an open palm to quit the front app. Drop and re-raise to quit another.")
        self._switch = ui.switch(
            self.controller.config.quit_gesture, self.window.target, "toggleQuitGesture:"
        )
        hold_slider, hold_label = self._make_slider("quit_hold_ms", 500, 3000, "{:.0f}", is_int=True)
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Hold time (ms)", hold_slider, hold_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text("Shorter hold = faster but riskier.")
        return ui.pane([t, desc, c, h])


class VolumePane(BasePane):
    switch_field = "volume_gesture"

    def _build(self):
        t = ui.title("Volume")
        desc = ui.body(
            "Make a fist then point your thumb up to raise volume, or down to lower it. "
            "Hold the pose to keep adjusting."
        )
        self._switch = ui.switch(
            self.controller.config.volume_gesture, self.window.target, "toggleVolume:"
        )
        repeat_slider, repeat_label = self._make_slider(
            "volume_repeat_ms", 150, 800, "{:.0f}", is_int=True
        )
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Repeat delay (ms)", repeat_slider, repeat_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "Repeat delay: how often volume changes while the pose is held. "
            "Lower = faster."
        )
        return ui.pane([t, desc, c, h])


_UNASSIGNED_LABEL = "— pick gesture —"

_TYPE_LABELS = ["App", "Link", "File", "Custom"]
_TYPE_VALUES = ["app", "link", "file", "custom"]
_OTHER_LABEL = "Other…"


def _type_index(value: str) -> int:
    if value in _TYPE_VALUES:
        return _TYPE_VALUES.index(value)
    return 0  # default to App


def _open_with_options(slot) -> tuple[list[str], list[str], int]:
    """Build (display_labels, value_ids, selected_index) for the Open With
    popup based on the slot's target type and current selection.
    The first option is always Default — <resolved name>; followed by a
    common-app shortlist for the type; and ending with Other…"""
    if slot.target_type == "link":
        default_app = default_app_for_url(slot.target) or "system default"
        commons = list(COMMON_BROWSERS)
    elif slot.target_type == "file":
        default_app = default_app_for_file(slot.target) or "system default"
        commons = list(COMMON_FILE_OPENERS)
    else:
        return ([], [], 0)

    labels = [f"Default — {default_app}"]
    ids = [""]
    seen = set()
    for app in commons:
        if app in seen or app == default_app:
            continue
        seen.add(app)
        labels.append(app)
        ids.append(app)
    # Include the slot's currently chosen app even if it's outside the list.
    if slot.open_with and slot.open_with not in ids:
        labels.append(slot.open_with)
        ids.append(slot.open_with)
    labels.append(_OTHER_LABEL)
    ids.append(_OTHER_LABEL)
    selected = ids.index(slot.open_with) if slot.open_with in ids else 0
    return (labels, ids, selected)


def _preset_options_for(slot, used_ids: set[str]) -> tuple[list[str], list[str], int]:
    """Build the (labels, ids, selected_index) tuple for a slot's gesture popup.
    Always includes the slot's current preset_id even if it would otherwise be
    'used', plus all unused presets, plus a leading '— pick gesture —' option."""
    labels = [_UNASSIGNED_LABEL]
    ids = [""]
    for pose in ACTION_POSES:
        if pose.id == slot.preset_id or pose.id not in used_ids:
            labels.append(pose.label)
            ids.append(pose.id)
    selected = ids.index(slot.preset_id) if slot.preset_id in ids else 0
    return labels, ids, selected


class ActionSlotRow:
    """View+state for one ActionSlot in the Actions pane.

    Layout (rows shown/hidden by target_type):
      Header
      Name field
      Gesture dropdown
      Type dropdown (App / Link / File / Custom)
      Target (one of: Choose App / Link text field / Choose File / Record button)
      Open With (Link/File only)
      Enabled switch
      Delete button
    """

    def __init__(self, pane: "ActionsPane", index: int, slot, *, collapsed: bool = True):
        self.pane = pane
        self.window = pane.window
        self.index = index
        self.slot = slot
        self._preset_ids: list[str] = []
        self._open_with_ids: list[str] = []
        self._collapsed = collapsed
        self.view = self._build()
        self._apply_visibility()
        self._apply_collapsed()

    def _gesture_display_text(self) -> str:
        if self.slot.preset_id:
            pose = ACTION_POSES_BY_ID.get(self.slot.preset_id)
            return pose.label if pose else self.slot.preset_id
        return "No gesture"

    def _build(self):
        target = self.window.target

        # ---- collapsed summary row ----------------------------------------
        self.name_label_collapsed = ui.label(self.slot.name or "Unnamed")
        self.gesture_label_collapsed = ui.label(self._gesture_display_text())
        self.gesture_label_collapsed.setTextColor_(NSColor.secondaryLabelColor())

        self.edit_btn = NSButton.buttonWithTitle_target_action_(
            "Edit", target, "actionEdit:"
        )
        self.edit_btn.setTag_(self.index)
        self.edit_btn.setBezelStyle_(4)
        self.edit_btn.setControlSize_(NSControlSizeSmall)

        self.remove_btn = NSButton.buttonWithTitle_target_action_(
            "Remove", target, "actionDelete:"
        )
        self.remove_btn.setTag_(self.index)
        self.remove_btn.setBezelStyle_(4)
        self.remove_btn.setControlSize_(NSControlSizeSmall)

        collapsed_spacer = NSView.alloc().init()
        collapsed_spacer.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self._row_collapsed = ui.hstack([
            self.name_label_collapsed,
            self.gesture_label_collapsed,
            collapsed_spacer,
            self.edit_btn,
            self.remove_btn,
        ])
        self._row_collapsed.setSpacing_(10)
        self._row_collapsed.setAlignment_(_VCENTER)
        self._row_collapsed.setEdgeInsets_((12, 16, 12, 16))

        # ---- header row controls ------------------------------------------
        self.name_field = ui.editable_field_with_action(
            self.slot.name, 220, target, "actionNameChanged:", tag=self.index
        )
        self.name_field.setPlaceholderString_("Name this action…")

        used_ids = self._used_ids()
        p_labels, p_ids, p_sel = _preset_options_for(self.slot, used_ids)
        self._preset_ids = p_ids
        self.preset_popup = ui.popup_button(
            p_labels, p_sel, self.index, target, "actionPresetChanged:"
        )

        self.enabled_switch = ui.switch(
            self.slot.enabled, target, "actionEnabledToggled:"
        )
        self.enabled_switch.setTag_(self.index)

        self.save_btn = NSButton.buttonWithTitle_target_action_(
            "Save", target, "actionSave:"
        )
        self.save_btn.setTag_(self.index)
        self.save_btn.setBezelStyle_(4)  # NSRoundedBezelStyle (standard button)
        self.save_btn.setControlSize_(NSControlSizeRegular)

        self.delete_btn = NSButton.buttonWithTitle_target_action_(
            "", target, "actionDelete:"
        )
        delete_img = ui.sf_template_image("xmark.circle.fill", "Delete action", 14.0)
        if delete_img is not None:
            self.delete_btn.setImage_(delete_img)
            self.delete_btn.setImagePosition_(2)  # NSImageOnly
        else:
            self.delete_btn.setTitle_("Delete")
        self.delete_btn.setTag_(self.index)
        self.delete_btn.setBezelStyle_(11)  # NSBezelStyleCircular
        self.delete_btn.setControlSize_(NSControlSizeSmall)
        self.delete_btn.setToolTip_("Delete this action")
        self.delete_btn.setBordered_(False)
        cell = self.delete_btn.cell()
        if cell is not None and hasattr(cell, "accessibilitySetOverrideValue_forAttribute_"):
            cell.accessibilitySetOverrideValue_forAttribute_("Delete action", "AXLabel")

        # ---- target row controls ------------------------------------------
        self.type_popup = ui.popup_button(
            _TYPE_LABELS, _type_index(self.slot.target_type or "app"),
            self.index, target, "actionTypeChanged:",
        )

        self.app_chooser_btn = NSButton.buttonWithTitle_target_action_(
            self._choose_app_title(), target, "actionChooseApp:"
        )
        self.app_chooser_btn.setTag_(self.index)

        self.link_field = ui.editable_field_with_action(
            self.slot.target if self.slot.target_type == "link" else "",
            300, target, "actionLinkSet:", tag=self.index,
        )
        self.link_field.setPlaceholderString_("https://example.com")

        self.file_chooser_btn = NSButton.buttonWithTitle_target_action_(
            self._choose_file_title(), target, "actionChooseFile:"
        )
        self.file_chooser_btn.setTag_(self.index)

        self.record_btn = NSButton.buttonWithTitle_target_action_(
            self._record_btn_title(), target, "actionRecord:"
        )
        self.record_btn.setTag_(self.index)

        # ---- open-with row controls ---------------------------------------
        ow_labels, ow_ids, ow_sel = _open_with_options(self.slot)
        self._open_with_ids = ow_ids
        self.open_with_popup = ui.popup_button(
            ow_labels or [""], max(ow_sel, 0), self.index,
            target, "actionOpenWithChanged:",
        )
        self.open_with_label = ui.label("Open with")
        self.open_with_label.setTextColor_(NSColor.secondaryLabelColor())

        # ---- assemble rows ------------------------------------------------
        # Use the same edgeInsets and the same starting element width
        # everywhere so left edges line up across all rows.
        ROW_INSETS = (12, 16, 12, 16)

        # Header: [Name field] [spacer] [Gesture popup] [Enabled] [✕]
        spacer1 = NSView.alloc().init()
        spacer1.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self._row_header = ui.hstack([
            self.name_field, spacer1,
            self.preset_popup, self.enabled_switch, self.delete_btn,
        ])
        self._row_header.setSpacing_(12)
        self._row_header.setAlignment_(_VCENTER)
        self._row_header.setEdgeInsets_(ROW_INSETS)

        # Target: [Type popup] [one of: chooser button / link field / record btn]
        # All target widgets live as siblings in the same hstack; we toggle
        # which one is visible via setHidden_, which removes the hidden ones
        # from the layout instead of leaving holder stubs.
        self._row_target = ui.hstack([
            self.type_popup,
            self.app_chooser_btn,
            self.link_field,
            self.file_chooser_btn,
            self.record_btn,
        ])
        self._row_target.setSpacing_(12)
        self._row_target.setAlignment_(_VCENTER)
        self._row_target.setEdgeInsets_(ROW_INSETS)

        # Open with: [label] [popup]
        self._row_openw = ui.hstack([self.open_with_label, self.open_with_popup])
        self._row_openw.setSpacing_(12)
        self._row_openw.setAlignment_(_VCENTER)
        self._row_openw.setEdgeInsets_(ROW_INSETS)

        save_spacer = NSView.alloc().init()
        save_spacer.setTranslatesAutoresizingMaskIntoConstraints_(False)
        self._row_save = ui.hstack([save_spacer, self.save_btn])
        self._row_save.setAlignment_(NSLayoutAttributeCenterY)
        self._row_save.setEdgeInsets_((10, 16, 10, 16))

        return ui.card([
            self._row_collapsed,
            self._row_header,
            self._row_target,
            self._row_openw,
            self._row_save,
        ])

    def _apply_collapsed(self):
        c = self._collapsed
        self._row_collapsed.setHidden_(not c)
        self._row_header.setHidden_(c)
        self._row_target.setHidden_(c)
        self._row_openw.setHidden_(c)
        self._row_save.setHidden_(c)

    def set_collapsed(self, collapsed: bool):
        self._collapsed = collapsed
        self._apply_collapsed()

    def _apply_visibility(self):
        t = (self.slot.target_type or "app")
        # Show only the widget matching the current target type.
        self.app_chooser_btn.setHidden_(t != "app")
        self.link_field.setHidden_(t != "link")
        self.file_chooser_btn.setHidden_(t != "file")
        self.record_btn.setHidden_(t != "custom")
        self._row_openw.setHidden_(t not in ("link", "file"))

    def _choose_app_title(self) -> str:
        if self.slot.target_type == "app" and self.slot.target:
            return f"{self.slot.target} — change…"
        return "Choose App…"

    def _choose_file_title(self) -> str:
        if self.slot.target_type == "file" and self.slot.target:
            import os
            base = os.path.basename(self.slot.target) or self.slot.target
            return f"{base} — change…"
        return "Choose File…"

    def _used_ids(self) -> set[str]:
        return {
            s.preset_id for i, s in enumerate(self.pane.controller.config.actions)
            if s.preset_id and i != self.index
        }

    def _record_btn_title(self) -> str:
        ctrl = self.pane.controller
        recording_slot = (
            ctrl.macro_recording_slot() if hasattr(ctrl, "macro_recording_slot") else None
        )
        if recording_slot == self.index:
            return "Stop recording"
        return "Re-record" if self.slot.events else "Record"

    def preset_id_at(self, popup_index: int) -> str:
        if 0 <= popup_index < len(self._preset_ids):
            return self._preset_ids[popup_index]
        return ""

    def open_with_id_at(self, popup_index: int) -> str:
        if 0 <= popup_index < len(self._open_with_ids):
            return self._open_with_ids[popup_index]
        return ""

    def type_value_at(self, popup_index: int) -> str:
        if 0 <= popup_index < len(_TYPE_VALUES):
            return _TYPE_VALUES[popup_index]
        return "app"

    def reindex_widget_tags(self, idx: int):
        """All ObjC tags on this row's controls carry the slot index so the
        shared dispatch handler can find the right slot. When rows shift in
        the list (mid-list deletion), update them in place."""
        self.edit_btn.setTag_(idx)
        self.remove_btn.setTag_(idx)
        self.name_field.setTag_(idx)
        self.preset_popup.setTag_(idx)
        self.enabled_switch.setTag_(idx)
        self.save_btn.setTag_(idx)
        self.delete_btn.setTag_(idx)
        self.type_popup.setTag_(idx)
        self.app_chooser_btn.setTag_(idx)
        self.link_field.setTag_(idx)
        self.file_chooser_btn.setTag_(idx)
        self.record_btn.setTag_(idx)
        self.open_with_popup.setTag_(idx)

    def sync(self, slot):
        self.slot = slot
        # Don't clobber the name field if the user is currently typing in
        # it — committing on sync() would steal focus and erase mid-edit.
        window = self.name_field.window() if hasattr(self.name_field, "window") else None
        first_responder = window.firstResponder() if window is not None else None
        editing_name = (
            first_responder is not None
            and hasattr(first_responder, "delegate")
            and first_responder.delegate() is self.name_field
        )
        if not editing_name:
            self.name_field.setStringValue_(slot.name)

        used_ids = self._used_ids()
        labels, ids, sel = _preset_options_for(slot, used_ids)
        self._preset_ids = ids
        self.preset_popup.removeAllItems()
        self.preset_popup.addItemsWithTitles_(labels)
        self.preset_popup.selectItemAtIndex_(sel)

        self.type_popup.selectItemAtIndex_(_type_index(slot.target_type or "app"))
        self.app_chooser_btn.setTitle_(self._choose_app_title())
        self.file_chooser_btn.setTitle_(self._choose_file_title())
        self.link_field.setStringValue_(
            slot.target if slot.target_type == "link" else ""
        )

        ow_labels, ow_ids, ow_sel = _open_with_options(slot)
        self._open_with_ids = ow_ids
        self.open_with_popup.removeAllItems()
        if ow_labels:
            self.open_with_popup.addItemsWithTitles_(ow_labels)
            self.open_with_popup.selectItemAtIndex_(max(ow_sel, 0))

        state = NSControlStateValueOn if slot.enabled else NSControlStateValueOff
        self.enabled_switch.setState_(state)
        self.record_btn.setTitle_(self._record_btn_title())

        self.name_label_collapsed.setStringValue_(slot.name or "Unnamed")
        self.gesture_label_collapsed.setStringValue_(self._gesture_display_text())

        self._apply_visibility()
        self._apply_collapsed()


class ActionsPane(BasePane):
    def _build(self):
        t = ui.title("Actions")
        desc = ui.body(
            "Bind a recorded sequence (open app, navigate, hotkeys…) to a hand pose. "
            "Click + Add Action, give it a name, pick a gesture, then hit Record to "
            "capture the steps. Hold the pose for ~0.4 s to fire."
        )
        self._rows: list = []
        self._slots_container = ui.vstack([])
        self._slots_container.setSpacing_(16)
        # Pack cards top-to-bottom honoring setSpacing instead of letting
        # NSStackView's default distribution stretch them apart.
        # 1 = NSStackViewDistributionFill
        self._slots_container.setDistribution_(1)
        for i, slot in enumerate(self.controller.config.actions):
            row = ActionSlotRow(self, i, slot, collapsed=True)
            self._rows.append(row)
            self._slots_container.addArrangedSubview_(row.view)
        add_btn = NSButton.buttonWithTitle_target_action_(
            "+ Add Action", self.window.target, "addActionSlot:"
        )
        h = ui.help_text(
            "Available gestures: Rock 🤘, OK 👌, L-shape, Pinky+Ring. "
            "Each gesture can be bound to one action at a time."
        )
        return ui.pane([t, desc, self._slots_container, add_btn, h])

    def sync(self, cfg: GestureConfig):
        # Reuse existing row views in place — full rebuild on every sync()
        # caused flicker and lost focus on the field the user was typing in
        # (sync runs on every slider drag, switch toggle, etc.).
        new_slots = cfg.actions
        # Trim extra rows from the tail.
        while len(self._rows) > len(new_slots):
            row = self._rows.pop()
            self._slots_container.removeArrangedSubview_(row.view)
            row.view.removeFromSuperview()
        # Update rows that still exist; index may have shifted if a
        # mid-list row was removed elsewhere, so reapply tags on widgets.
        for i, row in enumerate(self._rows):
            row.index = i
            row.reindex_widget_tags(i)
            row.sync(new_slots[i])
        # Append new rows at the tail — start expanded so user can fill them in.
        for i in range(len(self._rows), len(new_slots)):
            row = ActionSlotRow(self, i, new_slots[i], collapsed=False)
            self._rows.append(row)
            self._slots_container.addArrangedSubview_(row.view)


class ScrollPane(BasePane):
    switch_field = "scroll_mode"

    def _build(self):
        t = ui.title("Scroll")
        desc = ui.body(
            "Pump your fingers to scroll. Each curl-and-back-up cycle fires one event:\n"
            "•  Index + middle together  →  scroll up\n"
            "•  Index alone (middle curled)  →  scroll down"
        )
        self._switch = ui.switch(
            self.controller.config.scroll_mode, self.window.target, "toggleScroll:"
        )
        clicks_slider, clicks_label = self._make_slider("scroll_per_pump", 5, 30, "{:.0f}", is_int=True)
        custom_field, custom_btn = self._make_custom_field(
            "scroll_per_pump", "{:.0f}", self._sliders[-1], is_int=True
        )
        self._short_form_switch = ui.switch(
            self.controller.config.short_form_scroll, self.window.target, "toggleShortFormScroll:"
        )
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Lines per pump", clicks_slider, clicks_label),
            ui.row_custom_field("Custom value", custom_field, custom_btn),
            ui.row("Short-form video (1 line)", self._short_form_switch),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "How many scroll lines each pump fires. Higher = faster scrolling per "
            "pump but coarser control. Use the custom field to go below 5 or above 30.\n"
            "Short-form video: when enabled, automatically uses 1 line per pump on "
            "YouTube Shorts, TikTok, Instagram Reels, and Snapchat Spotlight so each "
            "pump advances exactly one video."
        )
        return ui.pane([t, desc, c, h])


class AppSwitcherPane(BasePane):
    switch_field = "app_switcher"

    def _build(self):
        t = ui.title("App Switcher")
        desc = ui.body(
            "Raise your index, middle, and ring fingers together (pinky stays down). "
            "Swipe the wrist right to open ⌘ Tab and advance one app; "
            "keep swiping right/left to cycle through apps. "
            "Curl all three fingers closed to confirm the selected app."
        )
        self._switch = ui.switch(
            self.controller.config.app_switcher, self.window.target, "toggleAppSwitcher:"
        )
        step_slider, step_label = self._make_slider("app_switcher_step", 0.03, 0.20, "{:.2f}")
        c = ui.card([
            ui.row("Enabled", self._switch),
            ui.row_slider("Step distance", step_slider, step_label),
            ui.row("", self._make_reset_btn()),
        ])
        h = ui.help_text(
            "Step distance = how far the wrist must travel to advance one app. "
            "Smaller = easier to cycle, but more accidental advances."
        )
        return ui.pane([t, desc, c, h])


class PresetsPane(BasePane):
    def _build(self):
        t = ui.title("Presets")
        desc = ui.body("Apply a full tuning profile. Sliders still adjustable afterward.")
        buttons = []
        for name in PRESETS.keys():
            btn = NSButton.buttonWithTitle_target_action_(name, self.window.target, "applyPreset:")
            btn.setIdentifier_(name)
            btn.setControlSize_(NSControlSizeRegular)
            buttons.append(btn)
        btn_row = ui.hstack(buttons)
        btn_row.setDistribution_(ui.DIST_FILL_EQUAL)
        btn_row.setSpacing_(10)
        self.status_label = ui.body("Current: —")
        c = ui.card([btn_row, ui.row("Active", self.status_label)])
        h = ui.help_text(
            "Default — balanced.  Sensitive — faster / larger thresholds.  "
            "Relaxed — slower / fewer accidental triggers."
        )
        return ui.pane([t, desc, c, h])

    def sync(self, cfg: GestureConfig):
        super().sync(cfg)
        name = identify_preset(cfg.tuning)
        self.status_label.setStringValue_(name or "Custom")


class AboutPane(BasePane):
    def _build(self):
        t = ui.title("AirTouch")
        tagline = ui.body("Hands-free macOS control via hand gestures.")
        gestures = ui.body(
            "•  Dock Cursor — pinky up, hand left/right\n"
            "•  Click — pinky tap (curl + uncurl)\n"
            "•  Scroll up — index + middle pump\n"
            "•  Scroll down — index pump\n"
            "•  App Switcher — 3 fingers up (index+middle+ring), swipe right/left; curl all closed to confirm\n"
            "•  Window Move — closed fist drag\n"
            "•  Quit App — open palm hold"
        )
        tech = ui.body(
            "Built with MediaPipe and AppKit. Settings auto-save to "
            "~/Library/Application Support/AirTouch/."
        )
        return ui.pane([t, tagline, gestures, tech])
