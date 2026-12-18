"""Touch widgets for the gdeck UI (GTK 3, the Pi's system Python, no extra packages).

Popups are drawn inside the main window (a Gtk.Overlay layer), never as separate dialogs: one
full-screen window, nothing for the window manager to misplace, and they work offscreen in tests.
"""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .help import COMMON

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
button.yes { background-color: #138a6a; border-color: #138a6a; min-height: 64px; }
button.yes label { font-size: 32px; font-weight: bold; }
button.yes:disabled { background-color: #1f252b; border-color: #1f252b; }
button.yes:disabled label { color: #7f8c97; }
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
.popup.help-tip { border: 2px solid #8a9aa8; padding: 14px 18px; }
.popup.dropdown { border: 2px solid #8a9aa8; border-radius: 0 0 10px 10px; padding: 6px; }
.display { background-color: #0d0f12; border: 2px solid #3a4b59; padding: 16px; }
.display label, label.display { font-size: 48px; }
.banner { background-color: #2a2f35; padding: 10px 16px; }
.banner.warn { background-color: #5a3d16; }
.pill { padding: 6px 18px; border-radius: 6px; font-weight: bold; font-size: 30px; }
.pill.ready { background-color: #138a6a; color: #ffffff; }
.pill.busy { background-color: #305578; color: #ffffff; }
.pill.warn { background-color: #c98a1b; color: #2b1d03; }
.pill.bad { background-color: #b3362c; color: #ffffff; }
@keyframes pill-blink { 0% { background-color: #e0382b; } 49% { background-color: #e0382b; }
                        50% { background-color: #4a1612; } 100% { background-color: #4a1612; } }
.pill.bad.blink { animation: pill-blink 1s linear infinite; }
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
/* Setup: category rail, sections, rows, switches (gDeck's own look) */
.rail { background-color: #1d2227; }
button.railitem { background-color: #1d2227; border: none; border-left: 6px solid #1d2227;
                  border-radius: 0; min-height: 84px; padding: 0 18px; }
button.railitem label { font-size: 28px; color: #c9d1d8; }
button.railitem.selected { background-color: #2a3036; border-left-color: #138a6a; }
button.railitem.selected label { color: #ffffff; }
.sechead { font-size: 24px; font-weight: bold; color: #9aa7b2; }
.setrow { border-bottom: 1px solid #262d34; }
.badge { font-size: 22px; color: #9aa7b2; border: 1px solid #3a4b59; border-radius: 6px;
         padding: 2px 10px; }
.note { font-size: 24px; color: #ffb547; }
.changed { color: #ffb547; }
button.setval { background-color: #2c3a46; border-color: #2c3a46; min-height: 60px; min-width: 200px;
                padding: 2px 16px; }
button.setval label { font-size: 30px; }
button.setval.cellval { min-width: 0; }
button.setval.cellval label { font-size: 28px; }
button.setval:disabled { background-color: #1f252b; }
button.choice { min-height: 64px; }
button.choice label { font-size: 28px; }
switch { background-color: #3a444d; border: none; border-radius: 22px; min-width: 96px;
         min-height: 44px; }
switch:checked { background-color: #138a6a; }
switch slider { background-color: #e8ecef; border: none; border-radius: 20px; min-width: 40px;
                min-height: 40px; margin: 2px; }
switch:disabled { background-color: #262d34; }
button.seg { min-height: 64px; padding: 6px 28px; }
.draghandle { background-color: #2a3036; border-radius: 6px; }
.draghandle label { font-size: 36px; color: #9aa7b2; }
.dropgap { border: 2px dashed #4a5865; border-radius: 8px; background-color: #1a1f24; }
.lifted { background-color: #2c3a46; border: 2px solid #138a6a; border-radius: 8px; padding: 0 8px;
          box-shadow: 0 10px 24px rgba(0, 0, 0, 0.7); }
button.seg label { font-size: 28px; }
button.home-all { background-color: #138a6a; border-color: #138a6a; min-height: 76px; }
button.home-all label { font-size: 38px; font-weight: bold; }
button.go { background-color: #138a6a; border-color: #138a6a; min-height: 120px; }
button.go label { font-size: 40px; font-weight: bold; }
button.hold { background-color: #c98a1b; border-color: #c98a1b; min-height: 120px; }
button.hold label { font-size: 40px; font-weight: bold; color: #2b1d03; }
button.abort { background-color: #b3362c; border-color: #b3362c; min-height: 120px; }
button.abort label { font-size: 40px; font-weight: bold; }
button.abort.calm { background-color: #2c3a46; border-color: #3a4b59; }
button.abort.calm label { font-weight: normal; }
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
.dia-hl { background-color: #305578; border-radius: 6px; padding: 4px 16px; font-weight: bold;
          font-size: 30px; color: #ffffff; }
.dia-hl.big { font-size: 40px; padding: 6px 22px; background-color: #1f6f5c; }
.rot-chip { background-color: #5a4200; color: #ffd77a; border-radius: 6px; padding: 4px 16px;
            font-size: 28px; font-weight: bold; }
.rot-banner { background-color: #3a2e10; border: 2px solid #c98a1b; border-radius: 8px;
              padding: 6px 12px; }
.rot-banner label { color: #ffd77a; }
.popup.warn-card { border-color: #c98a1b; background-color: #2a2414; }
.warn-title { color: #ffd77a; }
.big-angle { font-size: 56px; font-weight: bold; }
button.warn-yes { background-color: #c98a1b; border-color: #c98a1b; min-height: 64px; }
button.warn-yes label { font-size: 32px; font-weight: bold; color: #2b1d03; }
.chip { background-color: #2a3036; border-radius: 6px; padding: 4px 16px; font-size: 28px;
        color: #c9d1d8; }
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


_help_popups = None          # the app's Popups (set_help_popups): where long-press help shows
LONG_PRESS_FACTOR = 1.0      # GTK's long-press delay x this (about half a second)


def set_help_popups(popups):
    global _help_popups
    _help_popups = popups


def _long_press_help(b):
    """Holding a button shows what it does (ui/help.py); the tap that would follow is cancelled
    (the gesture claims the press, so the button's own click never fires)."""
    g = Gtk.GestureLongPress.new(b)
    g.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    g.set_property("delay-factor", LONG_PRESS_FACTOR)

    def pressed(gesture, _x, _y):
        if _help_popups is None:
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        from .help import GENERIC, clean
        _help_popups.help(clean(b.get_label()) or "Help", getattr(b, "help_text", None) or GENERIC,
                          anchor=b)
    g.connect("pressed", pressed)
    b._long_press = g            # PyGObject: keep the gesture alive with the button


def set_help(b, text):
    """What a long press on this button says. Set by the screen that owns the button (never looked
    up from its label: two buttons with the same label can do different things)."""
    b.help_text = text
    return b


def button(text, on_click=None, *classes, help=None):
    b = Gtk.Button(label=text)
    style(b, *classes)
    set_help(b, help)
    if on_click:
        b.connect("clicked", lambda _b: on_click())
    _long_press_help(b)
    return b


def hide_cursor(win):
    """No mouse pointer on the touchscreen (owner, 2026-11-24): a blank cursor on the toplevel;
    child windows inherit it. Call after the window is realized (shown)."""
    gw = win.get_window()
    if gw is not None:
        gw.set_cursor(Gdk.Cursor.new_for_display(gw.get_display(), Gdk.CursorType.BLANK_CURSOR))


DRAG_SCROLL_PX = 14   # a finger that moves this far is scrolling, not tapping


def drag_scroll(sw):
    """One-finger scrolling for a Gtk.ScrolledWindow. A touchscreen may reach GTK as a
    mouse, so a finger drag is a mouse drag (no scrolling) and only a two-finger swipe scrolled
    (owner, 2026-11-24). Once a press moves DRAG_SCROLL_PX vertically the drag scrolls the page and
    is claimed, which cancels the press on the button underneath (no accidental tap)."""
    g = Gtk.GestureDrag.new(sw)
    g.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    state = {"start": 0.0, "active": False}

    def begin(gesture, _x, _y):
        state["start"] = sw.get_vadjustment().get_value()
        state["active"] = False
        state["skip"] = False
        # A drag that starts on a widget marked no_drag_scroll (a reorder handle) is that
        # widget's, not the page's.
        ev = gesture.get_last_event(gesture.get_current_sequence())
        w = Gtk.get_event_widget(ev) if ev is not None else None
        while w is not None and w is not sw:
            if getattr(w, "no_drag_scroll", False):
                state["skip"] = True
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            w = w.get_parent()

    def update(gesture, _dx, dy):
        if state.get("skip") or getattr(sw, "drag_scroll_paused", False):
            return                  # (paused: a list row is being dragged to reorder)
        if not state["active"]:
            if abs(dy) < DRAG_SCROLL_PX:
                return
            state["active"] = True
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        adj = sw.get_vadjustment()
        top = max(adj.get_lower(), adj.get_upper() - adj.get_page_size())
        adj.set_value(min(max(state["start"] - dy, adj.get_lower()), top))

    def end(_g, _dx, _dy):
        state["active"] = False
    g.connect("drag-begin", begin)
    g.connect("drag-update", update)
    g.connect("drag-end", end)
    sw._drag_scroll = g        # PyGObject: keep the gesture alive as long as the window
    return sw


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

    HELP_WIDTH = 520
    HELP_FADE_S = 0.4

    @staticmethod
    def help_seconds(text):
        """How long a help tip stays: a couple of seconds, plus reading time for longer text."""
        return 2.5 + len(text) / 14.0

    def help(self, title, text, anchor=None):
        """A small help tip near `anchor` (the long-pressed button): no buttons, stays a while
        (longer for longer text), then fades. A tap anywhere (inside or outside it) fades it now.
        It sits above whatever is showing, so an open dialog stays open underneath."""
        self.help_dismiss(now=True)
        shade = Gtk.EventBox()
        shade.set_visible_window(False)
        shade.set_above_child(True)
        shade.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.TOUCH_MASK)
        card = style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), "popup", "help-tip")
        card.set_size_request(self.HELP_WIDTH, -1)
        card.pack_start(label(title, "title"), False, False, 0)
        card.pack_start(label(text, wrap=True), False, False, 0)
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)
        card.show_all()                      # (so its height can be measured)
        x, y = self._help_position(card, anchor)
        card.set_margin_start(x)
        card.set_margin_top(y)
        shade.add(card)
        shade.connect("button-press-event", lambda *_: self.help_dismiss() or True)
        self.overlay.add_overlay(shade)
        shade.show_all()
        self.help_current = shade
        self._help_timer = GLib.timeout_add(int(self.help_seconds(text) * 1000), self._help_fade)

    def _help_position(self, card, anchor):
        """Top-left of the tip in overlay coordinates: under the button (above it when there's no
        room), kept on screen."""
        ow, oh = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        w = self.HELP_WIDTH
        _min, h = card.get_preferred_height_for_width(w)
        if anchor is None or oh <= 1:
            return max(0, (ow - w) // 2), max(0, (oh - h) // 3)
        pos = anchor.translate_coordinates(self.overlay, 0, 0)
        ax, ay = pos if pos else (0, 0)
        aw, ah = anchor.get_allocated_width(), anchor.get_allocated_height()
        x = min(max(8, ax + aw // 2 - w // 2), max(8, ow - w - 8))
        y = ay + ah + 10
        if y + h > oh - 8:
            y = max(8, ay - h - 10)
        return int(x), int(y)

    def _help_fade(self):
        """Start fading the tip (timer fired or tapped)."""
        self._help_timer = None
        shade = getattr(self, "help_current", None)
        if shade is None:
            return False
        steps = max(1, int(self.HELP_FADE_S / 0.03))
        state = {"i": 0}

        def tick():
            state["i"] += 1
            shade.set_opacity(max(0.0, 1.0 - state["i"] / steps))
            if state["i"] >= steps:
                self._help_remove(shade)
                return False
            return True
        self._help_fading = GLib.timeout_add(30, tick)
        return False

    def help_dismiss(self, now=False):
        """Fade the tip away (now=True: remove it at once)."""
        t = getattr(self, "_help_timer", None)
        if t is not None:
            GLib.source_remove(t)
            self._help_timer = None
        if getattr(self, "help_current", None) is None or getattr(self, "_help_fading", None):
            if now:
                self._help_remove(getattr(self, "help_current", None))
            return
        if now:
            self._help_remove(self.help_current)
        else:
            self._help_fade()

    def _help_remove(self, shade):
        f = getattr(self, "_help_fading", None)
        if f is not None:
            GLib.source_remove(f)
            self._help_fading = None
        if shade is None:
            return
        if shade.get_parent() is self.overlay:
            self.overlay.remove(shade)
        shade.destroy()
        if getattr(self, "help_current", None) is shade:
            self.help_current = None

    def close(self):
        if self.current is not None:
            self.overlay.remove(self.current)
            self.current.destroy()
            self.current = None

    def _buttons(self, *pairs):
        """pairs: (text, fn, classes[, help]), left to right. Convention (owner, 2026-12-03): the
        negative button (Cancel / No / Stop) on the left, the positive one on the right, and in a
        confirming dialog that right one is green ("yes"); never highlight Cancel."""
        row = Gtk.Box(spacing=18, homogeneous=True)
        for text, fn, cls, *h in pairs:
            row.pack_start(button(text, fn, "big", *cls, help=h[0] if h else None), True, True, 0)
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
        v.pack_start(self._buttons(("OK", ok, (), COMMON["ok"])), False, False, 0)
        self._show(v)

    def confirm(self, title, text, on_yes, yes="Yes", no="No", extra=None, yes_help=None,
                no_help=None):
        """extra: a widget shown under the text (e.g. a checkbox the caller reads in on_yes)."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(label(text, wrap=True), False, False, 0)
        if extra is not None:
            v.pack_start(extra, False, False, 0)

        def go():
            self.close()
            on_yes()
        v.pack_start(self._buttons((no, self.close, (), no_help or COMMON["no"]),
                                   (yes, go, ("yes",), yes_help or COMMON["yes"])), False, False, 0)
        self._show(v)

    def card(self, title, content, on_yes, yes="Yes", no="Cancel", yes_help=None, no_help=None):
        """A popup with your own widget under the title and No / Yes buttons."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        v.pack_start(label(title, "title"), False, False, 0)
        v.pack_start(content, False, False, 0)

        def go():
            self.close()
            on_yes()
        v.pack_start(self._buttons((no, self.close, (), no_help or COMMON["no"]),
                                   (yes, go, ("yes",), yes_help or COMMON["yes"])), False, False, 0)
        self._show(v)

    # ------------------------------------------------------------ number pad

    def number(self, title, prompt, on_value, initial="", integer=False, negative=True, check=None,
               positive=False, on_cancel=None):
        """on_value(float or int) after OK with a valid number; the popup closes first.
        check: a checkbox label under the pad (starts off); then on_value(value, checked).
        positive: 0 isn't accepted. on_cancel: fn() after Cancel (e.g. show the card it came from)."""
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
        def cancel():
            self.close()
            if on_cancel is not None:
                on_cancel()
        v.pack_start(self._buttons(("Cancel", cancel, (), COMMON["cancel"]),
                                   ("OK", ok, ("yes",), COMMON["ok_value"])), False, False, 0)
        self._show(v)
        return pad

    # ------------------------------------------------------------ list of choices

    def choose(self, title, prompt, options):
        """options: [(label, fn) or (label, fn, help)]; tapping one closes the popup and calls fn()."""
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        v.pack_start(label(title, "title"), False, False, 0)
        if prompt:
            v.pack_start(label(prompt, wrap=True), False, False, 0)
        grid = Gtk.Grid(row_spacing=12, column_spacing=12, column_homogeneous=True)
        for i, (text, fn, *h) in enumerate(options):
            grid.attach(button(text, lambda fn=fn: (self.close(), fn()), "big",
                               help=h[0] if h else COMMON["choice"]), i % 2, i // 2, 1, 1)
        sw = drag_scroll(Gtk.ScrolledWindow())
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_propagate_natural_height(True)
        sw.set_max_content_height(1100)
        sw.add(grid)
        v.pack_start(sw, False, False, 0)
        v.pack_start(self._buttons(("Cancel", self.close, (), COMMON["cancel"])), False, False, 0)
        self._show(v)

    # ------------------------------------------------------------ drop-down under a button

    def dropdown(self, anchor, options, current=None):
        """A list right below `anchor` (its width, flipped above when there's no room).
        options: [(key, label, fn) or (key, label, fn, help)]; tapping one closes it and calls
        fn(); `current` (a key) shows selected. A tap outside just closes it."""
        self.close()
        shade = Gtk.EventBox()
        shade.set_visible_window(False)
        shade.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.TOUCH_MASK)
        shade.connect("button-press-event", lambda *_: self.close() or True)
        card = style(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), "popup", "dropdown")
        for key, text, fn, *h in options:
            b = button(text, lambda fn=fn: (self.close(), fn()), "seg", help=h[0] if h else None)
            set_class(b, "selected", key == current)
            card.pack_start(b, False, False, 0)
        card.set_halign(Gtk.Align.START)
        card.set_valign(Gtk.Align.START)
        ow, oh = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        pos = anchor.translate_coordinates(self.overlay, 0, 0) or (0, 0)
        aw, ah = anchor.get_allocated_width(), anchor.get_allocated_height()
        card.set_size_request(aw, -1)
        card.show_all()                      # (so its height can be measured)
        _min, h = card.get_preferred_height_for_width(aw)
        y = pos[1] + ah
        if oh > 1 and y + h > oh - 8:
            y = max(8, pos[1] - h)
        card.set_margin_start(max(0, int(pos[0])))
        card.set_margin_top(int(y))
        shade.add(card)
        self.overlay.add_overlay(shade)
        shade.show_all()
        self.current = shade

    # ------------------------------------------------------------ diameter picker

    def diameter(self, title, prompt, on_mm, initial_mm=0.0, imperial=False, allow_none=True,
                 check=None, with_unit=False, none_label="None"):
        """Standard bit sizes (in or mm, switchable), Other... (number pad in the chosen unit) and
        optionally None (0 = not set). on_mm(mm) or, with `check` (checkbox label), on_mm(mm, on);
        with_unit: on_mm(mm, unit) with unit "in" or "mm", the one it was picked or typed in."""
        from . import tooling as T
        state = {"imperial": bool(imperial)}
        box = Gtk.CheckButton(label=check) if check else None

        def done(mm):
            self.close()
            if box is not None:
                on_mm(mm, box.get_active())
            elif with_unit:
                on_mm(mm, "in" if state["imperial"] else "mm")
            else:
                on_mm(mm)

        def other():
            unit = "in" if state["imperial"] else "mm"
            init = ("%g" % round(initial_mm / (T.MM_PER_IN if state["imperial"] else 1.0), 4)) \
                if initial_mm else ""
            checked = box.get_active() if box is not None else False

            def typed(v):
                mm = T.manual_to_mm(v, state["imperial"])
                if box is not None:
                    on_mm(mm, checked)
                elif with_unit:
                    on_mm(mm, "in" if state["imperial"] else "mm")
                else:
                    on_mm(mm)
            self.number(title, "Diameter in %s:" % unit, typed, initial=init, negative=False,
                        positive=True)

        def build():
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
            head = Gtk.Box(spacing=12)
            head.pack_start(label(title, "title"), True, True, 0)
            for text, imp in (("mm", False), ("in", True)):
                b = button(text, lambda imp=imp: (state.update(imperial=imp), build()), "seg",
                           help="Shows the diameters in %s." % ("inches" if imp else "millimetres"))
                set_class(b, "selected", state["imperial"] == imp)
                head.pack_start(b, False, False, 0)
            v.pack_start(head, False, False, 0)
            if prompt:
                v.pack_start(label(prompt, wrap=True), False, False, 0)
            grid = Gtk.Grid(row_spacing=12, column_spacing=12, column_homogeneous=True)
            opts = [(lbl, (lambda mm=mm: done(mm)), T.same_diameter(mm, initial_mm))
                    for lbl, mm in T.standard_diameters(state["imperial"])]
            opts.append(("Other…", other, False))
            if allow_none:
                opts.append((none_label, lambda: done(0.0), not initial_mm))
            for i, (text, fn, sel) in enumerate(opts):
                b = button(text, fn, "big", help=(
                    "Another diameter: type it in." if text == "Other…" else
                    "No diameter." if text == none_label else "Uses this diameter."))
                set_class(b, "selected", sel)
                grid.attach(b, i % 3, i // 3, 1, 1)
            v.pack_start(grid, False, False, 0)
            if box is not None:
                if box.get_parent() is not None:      # rebuilt for the other unit: move it over
                    box.get_parent().remove(box)
                v.pack_start(box, False, False, 0)
            v.pack_start(self._buttons(("Cancel", self.close, (), COMMON["cancel"])), False, False, 0)
            self._show(v)
        build()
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
        v.pack_start(self._buttons(("Cancel", self.close, (), COMMON["cancel"]),
                                   ("OK", ok, ("yes",), COMMON["ok_value"])), False, False, 0)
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
                b = button(k, lambda k=k: self.press(k), "key", help=(
                    "Changes the sign of the number." if k == "±" else
                    "Adds a decimal point." if k == "." else "Types this digit."))
                if (k == "±" and not negative) or (k == "." and integer):
                    b.set_sensitive(False)
                grid.attach(b, c, r, 1, 1)
        grid.attach(button("⌫", lambda: self.press("back"), "key", help=COMMON["backspace"]), 0, 4, 2, 1)
        grid.attach(button("C", lambda: self.press("clear"), "key", help=COMMON["clear"]), 2, 4, 1, 1)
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
    """Android-style keyboard (ui.keyboard.KeyboardModel): letters, ?123 and =\\< symbol pages."""
    UNITS = 20                    # grid width: a normal key is 2 units, ⇧/⌫/page keys 3
    KEY_HELP = {"shift": "Capital letters for the next letter. Tap twice to keep them on.",
                "back": COMMON["backspace"], "space": "Types a space.",
                "page:?123": "Shows numbers and common symbols.",
                "page:=\\<": "Shows more symbols.",
                "page:abc": "Back to the letters."}

    def __init__(self, initial="", max_len=None, on_change=None, display=True, caps=False):
        """on_change(text) after every key; display=False leaves out the text line (the caller
        shows the text itself); caps: start in caps lock."""
        from .keyboard import KeyboardModel
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.model = KeyboardModel(initial, max_len=max_len)
        if caps:
            self.model.shift = "lock"
        self.on_change = on_change
        self.show_cursor = display
        self.display = label(self.model.text or " ", xalign=0.0)
        self.display.set_use_markup(True)
        if display:
            frame = style(Gtk.EventBox(), "display")
            row = Gtk.Box(spacing=8)
            self.display.set_hexpand(True)
            row.pack_start(self.display, True, True, 0)
            for text, d, tip in (("◀", -1, "Moves the cursor one character left."),
                                 ("▶", 1, "Moves the cursor one character right.")):
                row.pack_start(button(text, lambda d=d: self._move(d), "key", help=tip), False, False, 0)
            frame.add(row)
            frame.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            frame.connect("button-press-event", self._tap)
            self.pack_start(frame, False, False, 0)
            self._show()
        else:
            self.display.set_use_markup(False)
        self.grid = None
        self._build()

    @property
    def text(self):
        return self.model.text

    CURSOR = "│"

    def _show(self):
        """The text with the cursor drawn in it (a thin bar, in the accent colour)."""
        m = self.model
        if not self.show_cursor:
            self.display.set_text(m.text or " ")
            return
        esc = GLib.markup_escape_text
        self.display.set_markup("%s<span foreground=\"#2bd49a\">%s</span>%s" % (
            esc(m.text[:m.cursor]), self.CURSOR, esc(m.text[m.cursor:])))

    def _move(self, d):
        self.model.move(d)
        self._show()

    def _tap(self, _w, ev):
        """A tap in the text puts the cursor at the nearest gap between characters."""
        if ev.window is not None and ev.x is not None:
            a = self.display.get_allocation()
            lx, ly = self.display.get_layout_offsets()
            x = (ev.x - a.x) * Pango.SCALE - lx * Pango.SCALE
            _inside, idx, trailing = self.display.get_layout().xy_to_index(int(x), 0)
            shown = self.model.text[:self.model.cursor] + self.CURSOR + self.model.text[self.model.cursor:]
            ci = len(shown.encode()[:idx].decode(errors="ignore"))
            pos = ci + trailing
            self.model.set_cursor(pos if pos <= self.model.cursor else pos - 1)
            self._show()
        return True

    def _width(self, key):
        if key == "space":
            return 10 if self.model.page == "abc" else 10
        return 3 if self.model.is_special(key) else 2

    def _build(self):
        if self.grid is not None:
            self.remove(self.grid)
            self.grid.destroy()
        self.grid = Gtk.Grid(row_spacing=8, column_spacing=6, column_homogeneous=True)
        for r, row in enumerate(self.model.rows()):
            total = sum(self._width(k) for k in row)
            col = (self.UNITS - total) // 2
            for k in row:
                w = self._width(k)
                b = button(self.model.label(k), lambda k=k: self.press(k), "key",
                           help=self.KEY_HELP.get(k, COMMON["key"]))
                if k == "shift" and self.model.shift != "off":
                    set_class(b, "selected", True)
                self.grid.attach(b, col, r, w, 1)
                col += w
        self.pack_start(self.grid, False, False, 0)
        self.grid.show_all()

    def press(self, k):
        if self.model.press(k):
            self._build()
        self._show()
        if self.on_change:
            self.on_change(self.model.text)
