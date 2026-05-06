"""Reusable AppKit primitives for the settings window. No business logic here."""

import objc
from AppKit import (
    NSBox,
    NSColor,
    NSFont,
    NSImage,
    NSImageSymbolConfiguration,
    NSLayoutAttributeCenterY,
    NSLayoutAttributeLeading,
    NSPopUpButton,
    NSSlider,
    NSStackView,
    NSSwitch,
    NSTextField,
    NSUserInterfaceLayoutOrientationHorizontal,
    NSUserInterfaceLayoutOrientationVertical,
    NSView,
    NSControlStateValueOn,
    NSControlStateValueOff,
)
from Foundation import NSData, NSMakeRect

import cv2

# AppKit constants that aren't always cleanly exposed
TAB_NO_BORDER = 6
DIST_FILL = 0
DIST_FILL_EQUAL = 1
DIST_EQUAL_SPACING = 3
BOX_SEPARATOR = 2
WEIGHT_REGULAR = 0.0
WEIGHT_MEDIUM = 0.23
WEIGHT_SEMIBOLD = 0.3
VE_MATERIAL_SIDEBAR = 7
VE_BLEND_BEHIND = 0
VE_STATE_ACTIVE = 1
WINDOW_TITLE_HIDDEN = 1
GRAV_TOP = 1     # NSStackViewGravityTop
GRAV_BOTTOM = 3  # NSStackViewGravityBottom


def sf_template_image(symbol, description, point_size):
    img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, description)
    if img is None:
        return None
    img.setTemplate_(True)

    size_config = NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        point_size, WEIGHT_REGULAR
    )
    sized = img.imageWithSymbolConfiguration_(size_config)
    if sized is not None:
        img = sized
        img.setTemplate_(True)

    # Force monochrome rendering so symbols with baked-in multicolor variants
    # (camera.viewfinder, etc.) don't fall back to their tinted rendition.
    mono_selector = "configurationPreferringMonochrome"
    if NSImageSymbolConfiguration.respondsToSelector_(mono_selector):
        mono_config = NSImageSymbolConfiguration.configurationPreferringMonochrome()
        mono = img.imageWithSymbolConfiguration_(mono_config)
        if mono is not None:
            img = mono
            img.setTemplate_(True)
    else:
        hier_config = NSImageSymbolConfiguration.configurationWithHierarchicalColor_(
            NSColor.labelColor()
        )
        hier = img.imageWithSymbolConfiguration_(hier_config)
        if hier is not None:
            img = hier
            img.setTemplate_(True)

    return img


def bgr_to_nsimage(frame):
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    if not ok:
        return None
    b = buf.tobytes()
    data = NSData.dataWithBytes_length_(b, len(b))
    return NSImage.alloc().initWithData_(data)


def label(text):
    return NSTextField.labelWithString_(text)


def title(text):
    tf = NSTextField.labelWithString_(text)
    tf.setFont_(NSFont.systemFontOfSize_weight_(22, WEIGHT_SEMIBOLD))
    return tf


class _WrappingLabel(NSTextField):
    """Wrapping label that re-wraps as its width changes. NSTextField only
    wraps at preferredMaxLayoutWidth, which is normally a fixed constant —
    this overrides layout() to keep that value in sync with the actual
    bounds, so text reflows when the window resizes instead of clipping."""

    def layout(self):
        width = self.bounds().size.width
        if width > 0 and abs(self.preferredMaxLayoutWidth() - width) > 0.5:
            self.setPreferredMaxLayoutWidth_(width)
        objc.super(_WrappingLabel, self).layout()


def _wrapping_label(text: str) -> NSTextField:
    tf = _WrappingLabel.alloc().init()
    tf.setStringValue_(text)
    tf.setEditable_(False)
    tf.setSelectable_(False)
    tf.setBezeled_(False)
    tf.setBordered_(False)
    tf.setDrawsBackground_(False)
    cell = tf.cell()
    if cell is not None:
        cell.setWraps_(True)
        cell.setLineBreakMode_(0)  # NSLineBreakByWordWrapping
    tf.setPreferredMaxLayoutWidth_(360)  # initial; layout() updates this
    return tf


def body(text):
    tf = _wrapping_label(text)
    tf.setTextColor_(NSColor.secondaryLabelColor())
    return tf


def help_text(text):
    tf = _wrapping_label(text)
    tf.setFont_(NSFont.systemFontOfSize_(11))
    tf.setTextColor_(NSColor.tertiaryLabelColor())
    return tf


def switch(checked, target, selector):
    sw = NSSwitch.alloc().init()
    sw.setState_(NSControlStateValueOn if checked else NSControlStateValueOff)
    sw.setTarget_(target)
    sw.setAction_(selector)
    return sw


def hstack(views):
    stack = NSStackView.stackViewWithViews_(views)
    stack.setOrientation_(NSUserInterfaceLayoutOrientationHorizontal)
    stack.setSpacing_(10)
    return stack


def vstack(views):
    stack = NSStackView.stackViewWithViews_(views)
    stack.setOrientation_(NSUserInterfaceLayoutOrientationVertical)
    stack.setSpacing_(10)
    stack.setAlignment_(NSLayoutAttributeLeading)
    # NSStackViewDistributionFill: pack arranged subviews tightly along the
    # axis honoring setSpacing, instead of GravityAreas which would float
    # them apart based on gravity-area assignment.
    stack.setDistribution_(1)
    return stack


def pane(views):
    stack = vstack(views)
    stack.setSpacing_(20)
    stack.setEdgeInsets_((36, 24, 28, 24))
    # Center pane contents horizontally so cards/text don't drift to the
    # left edge with a wide empty gutter on the right when the window is
    # resized large or enters full-screen.
    from AppKit import NSLayoutAttributeCenterX
    stack.setAlignment_(NSLayoutAttributeCenterX)
    return stack


def divider():
    box = NSBox.alloc().init()
    box.setBoxType_(BOX_SEPARATOR)
    box.setTranslatesAutoresizingMaskIntoConstraints_(False)
    box.heightAnchor().constraintEqualToConstant_(1).setActive_(True)
    return box


def spacer(height):
    v = NSView.alloc().init()
    v.setTranslatesAutoresizingMaskIntoConstraints_(False)
    v.heightAnchor().constraintEqualToConstant_(height).setActive_(True)
    return v


def row(label_text, control):
    lbl = label(label_text)
    spc = NSView.alloc().init()
    spc.setTranslatesAutoresizingMaskIntoConstraints_(False)
    r = hstack([lbl, spc, control])
    r.setDistribution_(DIST_FILL)
    r.setAlignment_(NSLayoutAttributeCenterY)
    r.setEdgeInsets_((14, 16, 14, 16))
    return r


def row_slider(label_text, slider, value_label):
    lbl = label(label_text)
    r = hstack([lbl, slider, value_label])
    r.setDistribution_(DIST_FILL)
    r.setAlignment_(NSLayoutAttributeCenterY)
    r.setSpacing_(12)
    r.setEdgeInsets_((14, 16, 14, 16))
    return r


class _CardView(NSView):
    """NSView whose background follows the current effectiveAppearance.
    Cached CGColor values don't track light/dark mode toggles, so we
    refresh on viewDidChangeEffectiveAppearance."""

    def initWithFrame_(self, frame):
        self = objc.super(_CardView, self).initWithFrame_(frame)
        if self is None:
            return None
        self.setWantsLayer_(True)
        self._refresh_bg()
        return self

    def viewDidChangeEffectiveAppearance(self):
        self._refresh_bg()

    def mouseDown_(self, event):
        # End any active text-field editing when the user clicks on
        # non-interactive card areas (backgrounds, labels). Interactive
        # controls (buttons, popups) handle their own mouseDown and
        # never bubble up to here.
        w = self.window()
        if w is not None:
            w.makeFirstResponder_(None)
        objc.super(_CardView, self).mouseDown_(event)

    def _refresh_bg(self):
        layer = self.layer()
        if layer is None:
            return
        layer.setCornerRadius_(10)
        layer.setBackgroundColor_(
            NSColor.controlBackgroundColor().colorWithAlphaComponent_(0.95).CGColor()
        )


def card(rows):
    items = []
    for i, r in enumerate(rows):
        if i > 0:
            items.append(divider())
        items.append(r)
    stack = vstack(items)
    stack.setSpacing_(0)
    stack.setAlignment_(NSLayoutAttributeLeading)
    stack.setTranslatesAutoresizingMaskIntoConstraints_(False)

    container = _CardView.alloc().init()
    container.setTranslatesAutoresizingMaskIntoConstraints_(False)
    container.addSubview_(stack)
    stack.topAnchor().constraintEqualToAnchor_(container.topAnchor()).setActive_(True)
    stack.leadingAnchor().constraintEqualToAnchor_(container.leadingAnchor()).setActive_(True)
    stack.trailingAnchor().constraintEqualToAnchor_(container.trailingAnchor()).setActive_(True)
    stack.bottomAnchor().constraintEqualToAnchor_(container.bottomAnchor()).setActive_(True)
    # Wider max-width so the right side of the window doesn't look empty
    # at large sizes; min stays low enough that the card still fits when
    # the user shrinks the window to its minimum width.
    container.widthAnchor().constraintLessThanOrEqualToConstant_(720).setActive_(True)
    container.widthAnchor().constraintGreaterThanOrEqualToConstant_(360).setActive_(True)
    return container


def editable_field(placeholder: str, width: float):
    tf = NSTextField.alloc().init()
    tf.setPlaceholderString_(placeholder)
    tf.setEditable_(True)
    tf.setBezeled_(True)
    tf.setDrawsBackground_(True)
    tf.setFont_(NSFont.systemFontOfSize_(13))
    tf.setUsesSingleLineMode_(True)
    cell = tf.cell()
    if cell is not None:
        cell.setLineBreakMode_(5)  # NSLineBreakByTruncatingTail
    tf.setTranslatesAutoresizingMaskIntoConstraints_(False)
    tf.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
    return tf


def row_custom_field(label_text, text_field, button):
    lbl = label(label_text)
    r = hstack([lbl, text_field, button])
    r.setDistribution_(DIST_FILL)
    r.setAlignment_(NSLayoutAttributeCenterY)
    r.setSpacing_(12)
    r.setEdgeInsets_((14, 16, 14, 16))
    return r


def editable_field_with_action(initial_text: str, width: float, target, selector: str, tag: int = 0):
    tf = NSTextField.alloc().init()
    tf.setStringValue_(initial_text)
    tf.setEditable_(True)
    tf.setBezeled_(True)
    tf.setDrawsBackground_(True)
    tf.setFont_(NSFont.systemFontOfSize_(13))
    tf.setUsesSingleLineMode_(True)
    cell = tf.cell()
    if cell is not None:
        cell.setLineBreakMode_(5)  # NSLineBreakByTruncatingTail
        cell.setSendsActionOnEndEditing_(True)
    tf.setTarget_(target)
    tf.setAction_(selector)
    tf.setTag_(tag)
    tf.setTranslatesAutoresizingMaskIntoConstraints_(False)
    tf.widthAnchor().constraintEqualToConstant_(width).setActive_(True)
    return tf


def popup_button(items: list[str], selected_idx: int, tag: int, target, selector: str):
    pb = NSPopUpButton.alloc().initWithFrame_pullsDown_(
        NSMakeRect(0, 0, 0, 0), False
    )
    for item in items:
        pb.addItemWithTitle_(item)
    pb.selectItemAtIndex_(selected_idx)
    pb.setTag_(tag)
    pb.setTarget_(target)
    pb.setAction_(selector)
    pb.setTranslatesAutoresizingMaskIntoConstraints_(False)
    pb.widthAnchor().constraintGreaterThanOrEqualToConstant_(190).setActive_(True)
    return pb


def slider_with_value(initial: float, lo: float, hi: float, fmt: str, target, selector: str):
    """Build (slider, value_label). The slider is wired to target/selector."""
    sl = NSSlider.sliderWithValue_minValue_maxValue_target_action_(
        initial, lo, hi, target, selector
    )
    sl.setContinuous_(True)
    sl.setTranslatesAutoresizingMaskIntoConstraints_(False)
    sl.widthAnchor().constraintEqualToConstant_(220).setActive_(True)

    val_label = label(fmt.format(initial))
    val_label.setFont_(NSFont.monospacedSystemFontOfSize_weight_(12, WEIGHT_REGULAR))
    val_label.setTextColor_(NSColor.secondaryLabelColor())
    val_label.setTranslatesAutoresizingMaskIntoConstraints_(False)
    val_label.widthAnchor().constraintEqualToConstant_(56).setActive_(True)
    return sl, val_label
