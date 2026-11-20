"""Touch widgets for the gdeck UI (GTK 3, the Pi's system Python, no extra packages).

Popups are drawn inside the main window (a Gtk.Overlay layer), never as separate dialogs: one
full-screen window, nothing for the window manager to misplace, and they work offscreen in tests.
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

CSS = b"""
window, .screen { background-color: #16191d; color: #e8ecef; }
label { color: #e8ecef; font-size: 30px; }
.small, .small label { font-size: 24px; }
.hint { color: #9aa7b2; font-size: 24px; }
.title { font-size: 40px; font-weight: bold; }
.danger { color: #ff6b5e; }
.ok-text { color: #6fd58a; }
frame > border { border: 2px solid #cfd6dc; border-radius: 6px; }
frame > label { font-size: 30px; }
notebook > header { background-color: #1d2227; }
notebook > header tab { padding: 18px 10px; min-width: 120px; background-color: #2a3036;
                        border: 1px solid #3a424a; }
notebook > header tab label { font-size: 28px; color: #c9d1d8; }
notebook > header tab:checked { background-color: #4a535c; }
notebook > header tab:checked label { color: #ffffff; }
notebook > stack { background-color: #16191d; }
button { background-image: none; background-color: #2c3a46; color: #e8ecef;
         border: 2px solid #3a4b59; border-radius: 6px; padding: 14px; box-shadow: none; }
button label { font-size: 30px; }
button:active, button:checked { background-color: #1f6f5c; }
button.value { background-color: #305578; border-color: #305578; min-height: 64px; }
button.value label { font-size: 32px; }
button.value:disabled { background-color: #263646; }
button.value:disabled label { color: #7f8c97; }
button.selected { background-color: #138a6a; border-color: #138a6a; }
button.big label { font-size: 36px; }
button.key { min-width: 80px; min-height: 90px; padding: 6px; }
button.key label { font-size: 38px; }
button.nav { border-radius: 0; min-height: 96px; }
button.nav label { font-size: 32px; }
button.nav.selected { background-color: #4a535c; }
checkbutton, radiobutton { padding: 10px 4px; }
checkbutton label, radiobutton label { font-size: 30px; }
checkbutton check, radiobutton radio { min-width: 40px; min-height: 40px; }
checkbutton:disabled label, radiobutton:disabled label { color: #6f7b86; }
combobox button { background-color: #305578; min-height: 64px; }
combobox cellview, combobox label, menuitem label, menu menuitem { font-size: 32px; }
.popup-shade { background-color: rgba(0, 0, 0, 0.72); }
.popup { background-color: #22282e; border: 3px solid #5d6b77; border-radius: 10px; padding: 24px; }
.display { background-color: #0d0f12; border: 2px solid #3a4b59; padding: 16px; }
.display label, label.display { font-size: 48px; }
.banner { background-color: #2a2f35; padding: 10px 16px; }
.banner.warn { background-color: #5a3d16; }
.pill { padding: 6px 18px; border-radius: 6px; font-weight: bold; font-size: 30px; }
.pill.ready { background-color: #138a6a; color: #ffffff; }
.pill.busy { background-color: #305578; color: #ffffff; }
.pill.warn { background-color: #c98a1b; color: #2b1d03; }
.pill.bad { background-color: #b3362c; color: #ffffff; }
.topbar { background-color: #1d2227; padding: 10px 16px; }
.section { border: 2px solid #2f3840; border-radius: 8px; padding: 12px; }
.section.attention { border-color: #c98a1b; background-color: #221d14; }
.check-ok { color: #6fd58a; }
.check-bad { color: #ffb547; }
.axis { font-size: 44px; font-weight: bold; color: #9aa7b2; }
.pos { font-size: 48px; font-family: monospace; }
.mpos { font-size: 30px; font-family: monospace; color: #9aa7b2; }
.colhead { font-size: 24px; color: #9aa7b2; }
button.cell { min-height: 62px; padding: 4px; }
button.cell label { font-size: 28px; }
button.ovr { min-width: 128px; min-height: 104px; padding: 0; }
button.ovr label { font-size: 56px; font-weight: bold; }
button:disabled { background-color: #1f252b; border-color: #262d34; }
button:disabled label { color: #5f6b75; }
button.jog { min-width: 190px; min-height: 116px; background-color: #2a3036; border-color: #2a3036; }
button.jog label { font-size: 44px; }
button.jog.compact { min-width: 150px; min-height: 92px; }
button.jog.compact label { font-size: 38px; }
button.stop { background-color: #b3362c; border-color: #b3362c; }
button.stop label { font-size: 32px; font-weight: bold; }
button.seg { min-height: 64px; padding: 6px 28px; }
button.seg label { font-size: 28px; }
button.home-all { background-color: #138a6a; border-color: #138a6a; min-height: 76px; }
button.home-all label { font-size: 38px; font-weight: bold; }
button.go { background-color: #138a6a; border-color: #138a6a; min-height: 120px; }
button.go label { font-size: 40px; font-weight: bold; }
button.hold { background-color: #c98a1b; border-color: #c98a1b; min-height: 120px; }
button.hold label { font-size: 40px; font-weight: bold; color: #2b1d03; }
button.abort { background-color: #b3362c; border-color: #b3362c; min-height: 120px; }
button.abort label { font-size: 40px; font-weight: bold; }
button.go:disabled, button.hold:disabled, button.abort:disabled { background-color: #1f252b;
    border-color: #262d34; }
.jog-cover { background-color: rgba(10, 12, 14, 0.82); border-radius: 8px; }
.jog-cover-text { font-size: 38px; font-weight: bold; color: #ffb547; }
.big-num { font-size: 64px; font-weight: bold; font-family: monospace; }
.card { background-color: #1d2227; border: 2px solid #3a4b59; border-radius: 10px; }
.card.active { border-color: #6fd58a; }
.step-done { color: #6fd58a; }
.step-now { color: #ffffff; font-weight: bold; }
.step-todo { color: #6f7b86; }
progressbar trough { min-height: 28px; background-color: #0d0f12; border-radius: 6px; }
progressbar progress { min-height: 28px; background-color: #138a6a; border-radius: 6px; }
"""


def section(child, *classes):
    """A bordered box around `child` (margins inside)."""
    box = style(Gtk.EventBox(), "section", *classes)
    for m in ("top", "bottom", "start", "end"):
        getattr(child, "set_margin_" + m)(14)
    box.add(child)
    return box


def vbox(spacing=10):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)


def margins(widget, n=16, sides=("start", "end")):
    for m in sides:
        getattr(widget, "set_margin_" + m)(n)
    return widget


def install_css():
    css = Gtk.CssProvider()
    css.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def style(widget, *classes):
    ctx = widget.get_style_context()
    for c in classes:
        ctx.add_class(c)
    return widget


def label(text, *classes, xalign=0.0, wrap=False):
    lbl = Gtk.Label(label=text)
    lbl.set_xalign(xalign)
    if wrap:
        lbl.set_line_wrap(True)
        lbl.set_max_width_chars(40)
    return style(lbl, *classes)


def button(text, on_click=None, *classes):
    b = Gtk.Button(label=text)
    style(b, *classes)
    if on_click:
        b.connect("clicked", lambda _b: on_click())
    return b


def set_class(widget, cls, on):
    ctx = widget.get_style_context()
    (ctx.add_class if on else ctx.remove_class)(cls)


class Popups:
    """One modal popup at a time over `overlay` (a Gtk.Overlay holding the whole screen)."""

    def __init__(self, overlay):
        self.overlay = overlay
        self.current = None

    # ------------------------------------------------------------ plumbing

    def _show(self, content):
        self.close()
        shade = style(Gtk.EventBox(), "popup-shade")
        box = style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18), "popup")
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        box.set_size_request(900, -1)
        box.pack_start(content, False, False, 0)
        shade.add(box)
        self.overlay.add_overlay(shade)
        shade.show_all()
        self.current = shade
        return box

    def close(self):
        if self.current is not None:
            self.overlay.remove(self.current)
            self.current.destroy()
            self.current = None

    def _buttons(self, *pairs):
        row = Gtk.Box(spacing=18, homogeneous=True)
        for text, fn, cls in pairs:
            row.pack_start(button(text, fn, "big", *cls), True, True, 0)
        return row

    # ------------------------------------------------------------ message / confirm

    def message(self, title, text, on_close=None):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(label(text, wrap=True), False, False, 0)

        def ok():
            self.close()
            if on_close:
                on_close()
        v.pack_start(self._buttons(("OK", ok, ())), False, False, 0)
        self._show(v)

    def confirm(self, title, text, on_yes, yes="Yes", no="No"):
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(label(text, wrap=True), False, False, 0)

        def go():
            self.close()
            on_yes()
        v.pack_start(self._buttons((no, self.close, ()), (yes, go, ("value",))), False, False, 0)
        self._show(v)

    # ------------------------------------------------------------ number pad

    def number(self, title, prompt, on_value, initial="", integer=False, negative=True, check=None,
               positive=False):
        """on_value(float or int) after OK with a valid number; the popup closes first.
        check: a checkbox label under the pad (starts off); then on_value(value, checked).
        positive: 0 isn't accepted."""
        pad = NumberPad(initial, integer=integer, negative=negative)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(label(prompt, wrap=True), False, False, 0)
        v.pack_start(pad, False, False, 0)
        box = None
        if check:
            box = Gtk.CheckButton(label=check)
            box.set_active(False)
            v.pack_start(box, False, False, 0)

        def ok():
            val = pad.value()
            if val is None or (positive and val <= 0):
                pad.flash_error()
                return
            self.close()
            if box is not None:
                on_value(val, box.get_active())
            else:
                on_value(val)
        v.pack_start(self._buttons(("Cancel", self.close, ()), ("OK", ok, ("value",))), False, False, 0)
        self._show(v)
        return pad

    # ------------------------------------------------------------ list of choices

    def choose(self, title, prompt, options):
        """options: [(label, fn)]; tapping one closes the popup and calls fn()."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        v.pack_start(label(title, "title"), False, False, 0)
        if prompt:
            v.pack_start(label(prompt, wrap=True), False, False, 0)
        grid = Gtk.Grid(row_spacing=12, column_spacing=12, column_homogeneous=True)
        for i, (text, fn) in enumerate(options):
            grid.attach(button(text, lambda fn=fn: (self.close(), fn()), "big"), i % 2, i // 2, 1, 1)
        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(1100)
        sw.add(grid)
        v.pack_start(sw, False, False, 0)
        v.pack_start(self._buttons(("Cancel", self.close, ())), False, False, 0)
        self._show(v)

    # ------------------------------------------------------------ keyboard

    def text(self, title, prompt, on_text, initial="", max_len=None):
        kb = Keyboard(initial, max_len=max_len)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(label(prompt, wrap=True), False, False, 0)
        v.pack_start(kb, False, False, 0)

        def ok():
            self.close()
            on_text(kb.text)
        v.pack_start(self._buttons(("Cancel", self.close, ()), ("OK", ok, ("value",))), False, False, 0)
        self._show(v)
        return kb


class NumberPad(Gtk.Box):
    KEYS = [["7", "8", "9"], ["4", "5", "6"], ["1", "2", "3"], ["±", "0", "."]]

    def __init__(self, initial="", integer=False, negative=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.integer, self.negative = integer, negative
        self.text = str(initial)
        self.fresh = True                       # first key replaces the initial value
        self.display = label(self.text or " ", xalign=1.0)
        frame = style(Gtk.EventBox(), "display")
        frame.add(self.display)
        self.pack_start(frame, False, False, 0)
        grid = Gtk.Grid(row_spacing=10, column_spacing=10, column_homogeneous=True)
        for r, row in enumerate(self.KEYS):
            for c, k in enumerate(row):
                b = button(k, lambda k=k: self.press(k), "key")
                if (k == "±" and not negative) or (k == "." and integer):
                    b.set_sensitive(False)
                grid.attach(b, c, r, 1, 1)
        grid.attach(button("⌫", lambda: self.press("back"), "key"), 0, 4, 2, 1)
        grid.attach(button("C", lambda: self.press("clear"), "key"), 2, 4, 1, 1)
        self.pack_start(grid, False, False, 0)

    def press(self, k):
        if self.fresh and k not in ("±", "back"):
            self.text = ""
        self.fresh = False
        if k == "back":
            self.text = self.text[:-1]
        elif k == "clear":
            self.text = ""
        elif k == "±":
            self.text = self.text[1:] if self.text.startswith("-") else "-" + self.text
        elif k == ".":
            if "." not in self.text:
                self.text += "." if self.text not in ("", "-") else "0."
        else:
            self.text += k
        self.display.set_text(self.text or " ")
        set_class(self.display, "danger", False)

    def value(self):
        try:
            v = int(self.text) if self.integer else float(self.text)
        except ValueError:
            return None
        if v < 0 and not self.negative:
            return None
        return v

    def flash_error(self):
        set_class(self.display, "danger", True)


class Keyboard(Gtk.Box):
    ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm-_"]

    def __init__(self, initial="", max_len=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.text, self.max_len, self.shift = initial, max_len, False
        self.display = label(self.text or " ", xalign=0.0)
        frame = style(Gtk.EventBox(), "display")
        frame.add(self.display)
        self.pack_start(frame, False, False, 0)
        self.keys = []
        for row in self.ROWS:
            box = Gtk.Box(spacing=6, homogeneous=True)
            for ch in row:
                b = button(ch, lambda ch=ch: self.press(ch), "key")
                self.keys.append((b, ch))
                box.pack_start(b, True, True, 0)
            self.pack_start(box, False, False, 0)
        last = Gtk.Box(spacing=6)
        last.pack_start(button("Shift", lambda: self.press("shift"), "key"), False, False, 0)
        last.pack_start(button("Space", lambda: self.press(" "), "key"), True, True, 0)
        last.pack_start(button("⌫", lambda: self.press("back"), "key"), False, False, 0)
        self.pack_start(last, False, False, 0)

    def press(self, k):
        if k == "shift":
            self.shift = not self.shift
            for b, ch in self.keys:
                b.set_label(ch.upper() if self.shift else ch)
            return
        if k == "back":
            self.text = self.text[:-1]
        elif self.max_len is None or len(self.text) < self.max_len:
            self.text += k.upper() if self.shift else k
        self.display.set_text(self.text or " ")
