import os

import objc
from AppKit import (
    NSApp,
    NSBackingStoreBuffered,
    NSButton,
    NSClickGestureRecognizer,
    NSClipView,
    NSColor,
    NSFont,
    NSImageLeft,
    NSImageView,
    NSModalResponseOK,
    NSOpenPanel,
    NSScrollView,
    NSStackView,
    NSTabView,
    NSTabViewItem,
    NSTextField,
    NSView,
    NSVisualEffectView,
    NSWindow,
    NSWindowCollectionBehaviorFullScreenPrimary,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskFullSizeContentView,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskResizable,
    NSWindowStyleMaskTitled,
    NSUserInterfaceLayoutOrientationVertical,
    NSLayoutAttributeLeading,
)
from Foundation import NSMakeRect, NSMakeSize, NSObject, NSURL
from PyObjCTools import AppHelper

from ui import uikit as ui
from ui.panes import (
    AboutPane,
    ActionsPane,
    AppSwitcherPane,
    ClickPane,
    DockPane,
    OverviewPane,
    PresetsPane,
    QuitPane,
    ScrollPane,
    VolumePane,
    WindowMovePane,
)


SIDEBAR_ITEMS = [
    ("overview", "Preview", "camera.viewfinder", "showOverview:"),
    ("click", "Click", "cursorarrow.click", "showClick:"),
    ("window_move", "Window Move", "macwindow.on.rectangle", "showWindowMove:"),
    ("dock", "Dock Cursor", "dock.rectangle", "showDock:"),
    ("scroll", "Scroll", "arrow.up.arrow.down", "showScroll:"),
    ("volume", "Volume", "speaker.wave.2", "showVolume:"),
    ("actions", "Actions", "hand.tap", "showActions:"),
    ("app_switcher", "App Switcher", "command.square", "showAppSwitcher:"),
    ("quit", "Quit App", "xmark.app", "showQuit:"),
    ("presets", "Presets", "slider.horizontal.3", "showPresets:"),
    ("about", "About", "info.circle", "showAbout:"),
]

PANE_CLASSES = [
    ("overview", OverviewPane),
    ("click", ClickPane),
    ("window_move", WindowMovePane),
    ("dock", DockPane),
    ("scroll", ScrollPane),
    ("volume", VolumePane),
    ("actions", ActionsPane),
    ("app_switcher", AppSwitcherPane),
    ("quit", QuitPane),
    ("presets", PresetsPane),
    ("about", AboutPane),
]


class SettingsWindow:
    def __init__(self, controller):
        self.controller = controller
        self.target = _WindowTarget.alloc().initWithOwner_(self)

        self._slider_meta = {}
        self._custom_field_meta = {}
        self._sidebar_buttons = {}
        self._sidebar_labels = {}
        self._sidebar_icons = {}
        self._sidebar_gestures = []
        self._panes = {}
        self._current_key = "overview"
        self._pause_button = None
        self._tab_view = None

        self._build()

    # ---- registration API for panes ----

    def register_slider(self, slider, meta):
        """Called by panes during construction so sliderChanged_ can dispatch."""
        self._slider_meta[slider] = meta

    def register_custom_field(self, button, meta):
        self._custom_field_meta[button] = meta

    # ---- construction ----

    def _build(self):
        self._build_window()

        container = NSView.alloc().init()
        self.window.setContentView_(container)

        sidebar = self._build_sidebar()
        container.addSubview_(sidebar)
        sidebar.topAnchor().constraintEqualToAnchor_(container.topAnchor()).setActive_(True)
        sidebar.leadingAnchor().constraintEqualToAnchor_(container.leadingAnchor()).setActive_(True)
        sidebar.bottomAnchor().constraintEqualToAnchor_(container.bottomAnchor()).setActive_(True)

        detail = self._build_detail_tab()
        detail.setTranslatesAutoresizingMaskIntoConstraints_(False)
        container.addSubview_(detail)
        detail.topAnchor().constraintEqualToAnchor_(container.topAnchor()).setActive_(True)
        detail.leadingAnchor().constraintEqualToAnchor_(sidebar.trailingAnchor()).setActive_(True)
        detail.trailingAnchor().constraintEqualToAnchor_(container.trailingAnchor()).setActive_(True)
        detail.bottomAnchor().constraintEqualToAnchor_(container.bottomAnchor()).setActive_(True)

        self.show_section("overview")

    def _build_window(self):
        mask = (
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable
            | NSWindowStyleMaskResizable
            | NSWindowStyleMaskFullSizeContentView
        )
        rect = NSMakeRect(220, 180, 880, 600)
        self.window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, mask, NSBackingStoreBuffered, False,
        )
        self.window.setTitle_("AirTouch")
        self.window.setTitlebarAppearsTransparent_(True)
        self.window.setTitleVisibility_(ui.WINDOW_TITLE_HIDDEN)
        self.window.setReleasedWhenClosed_(False)
        self.window.setDelegate_(self.target)
        # Allow the green traffic-light + drag-to-top to enter native
        # fullscreen / tiling. Without FullScreenPrimary the green button
        # only zooms (and Mission-Control tiling silently rejects).
        self.window.setCollectionBehavior_(NSWindowCollectionBehaviorFullScreenPrimary)
        # Lower bound has to fit:
        #   sidebar (200) + pane insets (24 left + 24 right) + card min (360)
        #   = 608 horizontally — small enough to tile to half-screen on a
        #   13" MacBook (half of 1280 = 640) without macOS rejecting the snap.
        self.window.setContentMinSize_(NSMakeSize(620, 520))

    def _build_sidebar(self):
        vibrancy = NSVisualEffectView.alloc().init()
        vibrancy.setMaterial_(ui.VE_MATERIAL_SIDEBAR)
        vibrancy.setBlendingMode_(ui.VE_BLEND_BEHIND)
        vibrancy.setState_(ui.VE_STATE_ACTIVE)
        vibrancy.setTranslatesAutoresizingMaskIntoConstraints_(False)
        vibrancy.widthAnchor().constraintEqualToConstant_(200).setActive_(True)

        stack = NSStackView.alloc().init()
        stack.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
        stack.setAlignment_(NSLayoutAttributeLeading)
        stack.setSpacing_(4)
        stack.setEdgeInsets_((0, 12, 16, 12))
        stack.setTranslatesAutoresizingMaskIntoConstraints_(False)

        stack.addView_inGravity_(ui.spacer(44), ui.GRAV_TOP)
        for item in SIDEBAR_ITEMS:
            stack.addView_inGravity_(self._sb_button(*item), ui.GRAV_TOP)

        self._pause_button = self._footer_button("Pause", "pause.fill", "clickPause:")
        quit_button = self._footer_button("Quit AirTouch", "power", "clickQuit:")
        stack.addView_inGravity_(self._pause_button, ui.GRAV_BOTTOM)
        stack.addView_inGravity_(quit_button, ui.GRAV_BOTTOM)

        vibrancy.addSubview_(stack)
        stack.topAnchor().constraintEqualToAnchor_(vibrancy.topAnchor()).setActive_(True)
        stack.leadingAnchor().constraintEqualToAnchor_(vibrancy.leadingAnchor()).setActive_(True)
        stack.trailingAnchor().constraintEqualToAnchor_(vibrancy.trailingAnchor()).setActive_(True)
        stack.bottomAnchor().constraintEqualToAnchor_(vibrancy.bottomAnchor()).setActive_(True)
        return vibrancy

    def _flat_button(self, title, symbol, selector):
        btn = NSButton.buttonWithTitle_target_action_(title, self.target, selector)
        btn.setBordered_(False)
        btn.setAlignment_(0)
        btn.setFont_(NSFont.systemFontOfSize_weight_(14, ui.WEIGHT_REGULAR))
        btn.setContentTintColor_(NSColor.labelColor())

        img = ui.sf_template_image(symbol, title, 16.0)
        if img is not None:
            btn.setImage_(img)
            btn.setImagePosition_(NSImageLeft)
            btn.setImageHugsTitle_(True)

        btn.setTranslatesAutoresizingMaskIntoConstraints_(False)
        return btn

    def _sb_button(self, key, title, symbol, selector):
        # Manual icon + label + click recognizer. Avoids NSButton's built-in image
        # rendering re-tinting template images based on window-key state.
        container = NSView.alloc().init()
        container.setWantsLayer_(True)
        container.layer().setCornerRadius_(8)
        container.layer().setMasksToBounds_(True)
        container.setTranslatesAutoresizingMaskIntoConstraints_(False)
        container.widthAnchor().constraintEqualToConstant_(176).setActive_(True)
        container.heightAnchor().constraintEqualToConstant_(34).setActive_(True)

        icon = NSImageView.alloc().init()
        icon_img = ui.sf_template_image(symbol, title, 16.0)
        if icon_img is not None:
            icon.setImage_(icon_img)
        icon.setContentTintColor_(NSColor.labelColor())
        icon.setTranslatesAutoresizingMaskIntoConstraints_(False)
        icon.widthAnchor().constraintEqualToConstant_(22).setActive_(True)
        icon.heightAnchor().constraintEqualToConstant_(22).setActive_(True)

        lbl = NSTextField.labelWithString_(title)
        lbl.setFont_(NSFont.systemFontOfSize_weight_(14, ui.WEIGHT_REGULAR))
        lbl.setTextColor_(NSColor.labelColor())
        lbl.setTranslatesAutoresizingMaskIntoConstraints_(False)

        container.addSubview_(icon)
        container.addSubview_(lbl)
        icon.leadingAnchor().constraintEqualToAnchor_constant_(container.leadingAnchor(), 12).setActive_(True)
        icon.centerYAnchor().constraintEqualToAnchor_(container.centerYAnchor()).setActive_(True)
        lbl.leadingAnchor().constraintEqualToAnchor_constant_(icon.trailingAnchor(), 10).setActive_(True)
        lbl.centerYAnchor().constraintEqualToAnchor_(container.centerYAnchor()).setActive_(True)

        recognizer = NSClickGestureRecognizer.alloc().initWithTarget_action_(self.target, selector)
        container.addGestureRecognizer_(recognizer)
        self._sidebar_gestures.append(recognizer)

        container.setToolTip_(title)
        if hasattr(container, "setAccessibilityLabel_"):
            container.setAccessibilityLabel_(title)
        if hasattr(container, "setAccessibilityRole_"):
            container.setAccessibilityRole_("AXButton")

        self._sidebar_buttons[key] = container
        self._sidebar_labels[key] = lbl
        self._sidebar_icons[key] = icon
        return container

    def _footer_button(self, title, symbol, selector):
        btn = self._flat_button(title, symbol, selector)
        btn.widthAnchor().constraintEqualToConstant_(176).setActive_(True)
        btn.heightAnchor().constraintEqualToConstant_(30).setActive_(True)
        return btn

    def _build_detail_tab(self):
        tab = NSTabView.alloc().init()
        tab.setTabViewType_(ui.TAB_NO_BORDER)
        for key, cls in PANE_CLASSES:
            pane = cls(self)
            self._panes[key] = pane
            item = NSTabViewItem.alloc().initWithIdentifier_(key)
            item.setView_(_wrap_in_scroll(pane.view))
            tab.addTabViewItem_(item)
        self._tab_view = tab
        return tab

    # ---- public API ----

    def show(self):
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    def hide(self):
        self.window.orderOut_(None)

    def is_visible(self):
        return bool(self.window.isVisible())

    def is_preview_active(self):
        return self.is_visible() and self._current_key == "overview"

    def show_section(self, key):
        if key not in self._panes:
            return
        self._tab_view.selectTabViewItemWithIdentifier_(key)
        self._current_key = key
        selected_bg = NSColor.whiteColor().colorWithAlphaComponent_(0.09).CGColor()
        clear_bg = NSColor.clearColor().CGColor()
        accent = NSColor.controlAccentColor()
        normal = NSColor.labelColor()
        for k, container in self._sidebar_buttons.items():
            selected = (k == key)
            container.layer().setBackgroundColor_(selected_bg if selected else clear_bg)
            icon = self._sidebar_icons.get(k)
            if icon is not None:
                icon.setContentTintColor_(accent if selected else normal)
            label = self._sidebar_labels.get(k)
            if label is not None:
                label.setTextColor_(accent if selected else normal)
        # Refresh whichever pane is now visible — config may have changed
        # (preset applied, slot edited from another control) while it was
        # off-screen. Stale dropdowns/sliders confuse users.
        self._panes[key].sync(self.controller.config)

    def update_preview(self, frame, gesture, fps):
        # Camera worker thread calls this; AppKit mutations must happen on
        # the main thread or AppKit silently corrupts views (or crashes).
        AppHelper.callAfter(self._update_preview_main, frame, gesture, fps)

    def _update_preview_main(self, frame, gesture, fps):
        if not self.is_visible():
            return
        overview = self._panes.get("overview")
        if overview is None:
            return
        overview.update_status(gesture, fps)
        if self._current_key == "overview":
            overview.update_image(frame)

    def sync(self):
        cfg = self.controller.config
        for pane in self._panes.values():
            pane.sync(cfg)
        if self._pause_button:
            is_paused = self.controller.paused
            self._pause_button.setTitle_("Resume" if is_paused else "Pause")
            img = ui.sf_template_image(
                "play.fill" if is_paused else "pause.fill",
                "Resume" if is_paused else "Pause",
                16.0,
            )
            if img is not None:
                self._pause_button.setImage_(img)


# ---- action target ----


class _WindowTarget(NSObject):
    # Declared as an ObjC ivar — see comment in app.py:_Tick.
    owner = objc.ivar()

    def initWithOwner_(self, owner):
        self = objc.super(_WindowTarget, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def windowShouldClose_(self, sender):
        self.owner.hide()
        return False

    def windowWillUseStandardFrame_defaultFrame_(self, window, default_frame):
        # macOS asks the delegate where the green-button "zoom" should go.
        # Without this override, AppKit picks a frame that fits the content's
        # intrinsic max size (sidebar 200 + card max 720 ≈ 968 wide) — so
        # the zoom only widens the window slightly. Returning the screen's
        # visibleFrame makes zoom fill the whole usable screen area.
        screen = window.screen()
        if screen is None:
            return default_frame
        return screen.visibleFrame()

    def _end_editing(self):
        """Commit any active text field before switching context."""
        self.owner.window.endEditingFor_(None)

    # sidebar
    def showOverview_(self, sender): self._end_editing(); self.owner.show_section("overview")
    def showClick_(self, sender): self._end_editing(); self.owner.show_section("click")
    def showWindowMove_(self, sender): self._end_editing(); self.owner.show_section("window_move")
    def showDock_(self, sender): self._end_editing(); self.owner.show_section("dock")
    def showScroll_(self, sender): self._end_editing(); self.owner.show_section("scroll")
    def showVolume_(self, sender): self._end_editing(); self.owner.show_section("volume")
    def showActions_(self, sender): self._end_editing(); self.owner.show_section("actions")
    def showAppSwitcher_(self, sender): self._end_editing(); self.owner.show_section("app_switcher")
    def showQuit_(self, sender): self._end_editing(); self.owner.show_section("quit")
    def showPresets_(self, sender): self._end_editing(); self.owner.show_section("presets")
    def showAbout_(self, sender): self._end_editing(); self.owner.show_section("about")

    # switches
    def toggleClick_(self, sender):
        self.owner.controller.set_gesture_enabled("click", bool(sender.state()))

    def toggleWindowMove_(self, sender):
        self.owner.controller.set_gesture_enabled("window_move", bool(sender.state()))

    def toggleDockMode_(self, sender):
        self.owner.controller.set_gesture_enabled("dock_mode", bool(sender.state()))

    def toggleScroll_(self, sender):
        self.owner.controller.set_gesture_enabled("scroll_mode", bool(sender.state()))

    def toggleShortFormScroll_(self, sender):
        self.owner.controller.set_gesture_enabled("short_form_scroll", bool(sender.state()))

    def toggleAppSwitcher_(self, sender):
        self.owner.controller.set_gesture_enabled("app_switcher", bool(sender.state()))

    def toggleQuitGesture_(self, sender):
        self.owner.controller.set_gesture_enabled("quit_gesture", bool(sender.state()))

    def toggleVolume_(self, sender):
        self.owner.controller.set_gesture_enabled("volume_gesture", bool(sender.state()))

    def toggleTrainingMode_(self, sender):
        self.owner.controller.set_gesture_enabled("training_mode", bool(sender.state()))

    # actions
    def actionRecord_(self, sender):
        slot = int(sender.tag())
        ctrl = self.owner.controller
        if ctrl.is_macro_recording():
            ctrl.stop_macro_recording()
        else:
            ctrl.start_macro_recording(slot)

    def actionSave_(self, sender):
        idx = int(sender.tag())
        pane = self._actions_pane_for_idx(idx)
        if pane is None:
            return
        row = pane._rows[idx]
        # Collapse before committing so every sync() that fires during save
        # sees _collapsed=True and doesn't re-expand the row.
        row.set_collapsed(True)
        name = str(row.name_field.stringValue()).strip()
        if name != row.slot.name:
            self.owner.controller.set_action_name(idx, name)
        self._commit_pending_target(row, idx)
        self.owner.controller.on_config_changed()

    def actionEdit_(self, sender):
        idx = int(sender.tag())
        pane = self._actions_pane_for_idx(idx)
        if pane is None:
            return
        pane._rows[idx].set_collapsed(False)

    def actionDelete_(self, sender):
        self.owner.controller.delete_action(int(sender.tag()))

    def actionEnabledToggled_(self, sender):
        self.owner.controller.set_action_enabled(int(sender.tag()), bool(sender.state()))

    def actionPresetChanged_(self, sender):
        idx = int(sender.tag())
        # The pane row owns the popup_index → preset_id mapping (since the
        # available list is filtered per row to exclude already-used ids).
        pane = self._actions_pane_for_idx(idx)
        if pane is None:
            return
        row = pane._rows[idx]
        preset_id = row.preset_id_at(sender.indexOfSelectedItem())
        self.owner.controller.set_action_preset(idx, preset_id)

    def actionNameChanged_(self, sender):
        slot = int(sender.tag())
        name = str(sender.stringValue())
        self.owner.controller.set_action_name(slot, name)

    def addActionSlot_(self, sender):
        self.owner.controller.add_action()

    def actionTypeChanged_(self, sender):
        idx = int(sender.tag())
        pane = self._actions_pane_for_idx(idx)
        if pane is None:
            return
        row = pane._rows[idx]
        target_type = row.type_value_at(sender.indexOfSelectedItem())
        ctrl = self.owner.controller
        # Don't clobber what the user typed; switching types just changes
        # which field is shown. They can clear the field themselves if
        # they want to start over.
        ctrl.set_action_target_type(idx, target_type)

    def actionChooseApp_(self, sender):
        idx = int(sender.tag())
        path = _run_open_panel(directory="/Applications",
                               allowed_types=("app",),
                               title="Choose an app")
        if path:
            name = _app_name_from_path(path)
            if name:
                self.owner.controller.set_action_target(idx, name)

    def actionChooseFile_(self, sender):
        idx = int(sender.tag())
        path = _run_open_panel(directory=None, allowed_types=None,
                               title="Choose a file")
        if path:
            self.owner.controller.set_action_target(idx, path)

    def actionLinkSet_(self, sender):
        idx = int(sender.tag())
        url = str(sender.stringValue()).strip()
        self.owner.controller.set_action_target(idx, url)

    def actionOpenWithChanged_(self, sender):
        idx = int(sender.tag())
        pane = self._actions_pane_for_idx(idx)
        if pane is None:
            return
        row = pane._rows[idx]
        # Commit any in-flight link-field edit before changing open_with —
        # the field's action only fires on Enter/blur, so a popup click
        # would otherwise sync() and overwrite the user's typing.
        self._commit_pending_target(row, idx)
        chosen = row.open_with_id_at(sender.indexOfSelectedItem())
        if chosen == "Other…":
            path = _run_open_panel(directory="/Applications",
                                   allowed_types=("app",),
                                   title="Choose an app to open with")
            if path:
                name = _app_name_from_path(path)
                if name:
                    self.owner.controller.set_action_open_with(idx, name)
                    return
            # Cancelled — revert popup to the slot's current value.
            self.owner.sync()
            return
        self.owner.controller.set_action_open_with(idx, chosen)

    def _actions_pane_for_idx(self, idx: int):
        for pane in self.owner._panes.values():
            if pane.__class__.__name__ == "ActionsPane" and 0 <= idx < len(pane._rows):
                return pane
        return None

    def _commit_pending_target(self, row, idx: int):
        """Read the link field's current visible text and persist it as
        the slot's target before any other config change runs sync()."""
        if row.slot.target_type != "link":
            return
        current = str(row.link_field.stringValue()).strip()
        if current and current != row.slot.target:
            self.owner.controller.set_action_target(idx, current)

    # custom fields
    def customFieldSet_(self, sender):
        meta = self.owner._custom_field_meta.get(sender)
        if not meta:
            return
        text = str(meta["text_field"].stringValue()).strip()
        if not text:
            return
        try:
            value = int(text) if meta["is_int"] else float(text)
        except ValueError:
            return
        self.owner.controller.set_tuning(meta["field"], value)
        sm = meta.get("slider_meta")
        if sm is not None:
            sm["slider"].setDoubleValue_(value)
            sm["label"].setStringValue_(meta["fmt"].format(value))
        meta["text_field"].setStringValue_("")

    # sliders
    def sliderChanged_(self, sender):
        meta = self.owner._slider_meta.get(sender)
        if not meta:
            return
        value = sender.doubleValue()
        stored = int(value) if meta["is_int"] else value
        meta["label"].setStringValue_(meta["fmt"].format(value))
        self.owner.controller.set_tuning(meta["field"], stored)

    # reset
    def resetPaneDefaults_(self, sender):
        from core.config import GestureTuning
        pane = self.owner._panes.get(self.owner._current_key)
        if pane is None or not getattr(pane, "_sliders", []):
            return
        defaults = GestureTuning()
        ctrl = self.owner.controller
        for meta in pane._sliders:
            ctrl.set_tuning(meta["field"], getattr(defaults, meta["field"]))
        self.owner.sync()

    # presets
    def applyPreset_(self, sender):
        ident = sender.identifier()
        name = str(ident) if ident is not None else sender.title()
        self.owner.controller.apply_preset(name)

    # bottom bar
    def clickPause_(self, sender):
        self.owner.controller.toggle_pause()

    def clickQuit_(self, sender):
        self.owner.controller.quit()


class _FlippedClipView(NSClipView):
    """NSClipView whose origin is the top-left, so the document view's
    topAnchor pins to the visual top instead of the visual bottom."""

    def isFlipped(self):
        return True


def _wrap_in_scroll(content: NSView) -> NSScrollView:
    """Wrap a pane's content view in a vertical scroll view so long panes
    (Actions with many slots) don't clip below the window."""
    scroll = NSScrollView.alloc().init()
    scroll.setHasVerticalScroller_(True)
    scroll.setHasHorizontalScroller_(False)
    scroll.setAutohidesScrollers_(True)
    scroll.setBorderType_(0)  # NSNoBorder
    scroll.setDrawsBackground_(False)
    # NSTabView sizes its tab item view via autoresizing masks, not Auto
    # Layout — keep translatesAutoresizingMaskIntoConstraints on so the
    # scroll view fills the tab.
    scroll.setAutoresizingMask_(2 | 16)  # NSViewWidthSizable | NSViewHeightSizable

    clip = _FlippedClipView.alloc().init()
    clip.setDrawsBackground_(False)
    scroll.setContentView_(clip)

    content.setTranslatesAutoresizingMaskIntoConstraints_(False)
    scroll.setDocumentView_(content)
    # Pin width + top so the document fills horizontally and starts at
    # the visible top of the scroll view.
    content.widthAnchor().constraintEqualToAnchor_(clip.widthAnchor()).setActive_(True)
    content.topAnchor().constraintEqualToAnchor_(clip.topAnchor()).setActive_(True)
    content.leadingAnchor().constraintEqualToAnchor_(clip.leadingAnchor()).setActive_(True)
    return scroll


def _run_open_panel(directory: str | None, allowed_types: tuple | None,
                    title: str) -> str | None:
    """Synchronous NSOpenPanel — returns the selected absolute path or None."""
    panel = NSOpenPanel.openPanel()
    panel.setCanChooseFiles_(True)
    panel.setCanChooseDirectories_(False)
    panel.setAllowsMultipleSelection_(False)
    if title:
        panel.setMessage_(title)
    if directory:
        panel.setDirectoryURL_(NSURL.fileURLWithPath_(directory))
    if allowed_types:
        panel.setAllowedFileTypes_(list(allowed_types))
    response = panel.runModal()
    if response != NSModalResponseOK:
        return None
    urls = panel.URLs()
    if not urls or len(urls) == 0:
        return None
    return str(urls[0].path() or "")


def _app_name_from_path(path: str) -> str:
    """For "/Applications/Google Chrome.app" → "Google Chrome"."""
    if not path:
        return ""
    base = os.path.basename(path)
    if base.endswith(".app"):
        base = base[:-4]
    return base
