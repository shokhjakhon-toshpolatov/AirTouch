import objc
from AppKit import (
    NSImage,
    NSImageSymbolConfiguration,
    NSStatusBar,
    NSMenu,
    NSMenuItem,
    NSSquareStatusItemLength,
    NSControlStateValueOn,
    NSControlStateValueOff,
)
from Foundation import NSObject

# macOS menubar icons are conventionally rendered around 16pt; without an
# explicit symbol configuration the same SF Symbol can render at different
# sizes depending on the system default.
_MENUBAR_SYMBOL_PT = 16.0


def _menubar_symbol(name: str) -> NSImage | None:
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, "AirTouch")
    if img is None:
        return None
    img.setTemplate_(True)
    config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        _MENUBAR_SYMBOL_PT, 0.0
    )
    sized = img.imageWithSymbolConfiguration_(config)
    if sized is not None:
        sized.setTemplate_(True)
        return sized
    return img


class MenuBar:
    def __init__(self, controller):
        self.controller = controller
        self._target = _MenuTarget.alloc().initWithController_menuBar_(controller, self)

        self.status_item = NSStatusBar.systemStatusBar().statusItemWithLength_(
            NSSquareStatusItemLength
        )
        button = self.status_item.button()
        image = _menubar_symbol("hand.raised.fill")
        if image is not None:
            button.setImage_(image)
        else:
            button.setTitle_("AT")
        button.setToolTip_("AirTouch")

        menu = NSMenu.alloc().init()
        self._add(menu, "Open AirTouch…", "openWindow:")
        menu.addItem_(NSMenuItem.separatorItem())
        self.pause_item = self._add(menu, "Pause", "togglePause:")
        menu.addItem_(NSMenuItem.separatorItem())
        self.click_item = self._add(menu, "Click", "toggleClick:")
        self.win_item = self._add(menu, "Window move", "toggleWindowMove:")
        self.dock_item = self._add(menu, "Dock mode", "toggleDockMode:")
        self.scroll_item = self._add(menu, "Scroll", "toggleScroll:")
        self.app_switcher_item = self._add(menu, "App switcher (⌘ Tab)", "toggleAppSwitcher:")
        self.quit_gesture_item = self._add(menu, "Quit gesture", "toggleQuitGesture:")
        menu.addItem_(NSMenuItem.separatorItem())
        self._add(menu, "Quit AirTouch", "quitApp:")

        self.status_item.setMenu_(menu)
        self.sync()

    def _add(self, menu, title, selector):
        item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, selector, "")
        item.setTarget_(self._target)
        menu.addItem_(item)
        return item

    def sync(self):
        on, off = NSControlStateValueOn, NSControlStateValueOff
        cfg = self.controller.config
        self.click_item.setState_(on if cfg.click else off)
        self.win_item.setState_(on if cfg.window_move else off)
        self.dock_item.setState_(on if cfg.dock_mode else off)
        self.scroll_item.setState_(on if cfg.scroll_mode else off)
        self.app_switcher_item.setState_(on if cfg.app_switcher else off)
        self.quit_gesture_item.setState_(on if cfg.quit_gesture else off)
        self.pause_item.setTitle_("Resume" if self.controller.paused else "Pause")
        symbol = "pause.fill" if self.controller.paused else "hand.raised.fill"
        image = _menubar_symbol(symbol)
        button = self.status_item.button()
        if image is not None:
            button.setImage_(image)
        else:
            button.setTitle_("AT‖" if self.controller.paused else "AT")


class _MenuTarget(NSObject):
    # ObjC ivars — see comment in app.py:_Tick.
    controller = objc.ivar()
    menu_bar = objc.ivar()

    def initWithController_menuBar_(self, controller, menu_bar):
        self = objc.super(_MenuTarget, self).init()
        if self is None:
            return None
        self.controller = controller
        self.menu_bar = menu_bar
        return self

    def openWindow_(self, sender):
        self.controller.show_window()

    def togglePause_(self, sender):
        self.controller.toggle_pause()

    def toggleClick_(self, sender):
        self.controller.toggle_gesture("click")

    def toggleWindowMove_(self, sender):
        self.controller.toggle_gesture("window_move")

    def toggleDockMode_(self, sender):
        self.controller.toggle_gesture("dock_mode")

    def toggleScroll_(self, sender):
        self.controller.toggle_gesture("scroll_mode")

    def toggleAppSwitcher_(self, sender):
        self.controller.toggle_gesture("app_switcher")

    def toggleQuitGesture_(self, sender):
        self.controller.toggle_gesture("quit_gesture")

    def quitApp_(self, sender):
        self.controller.quit()
