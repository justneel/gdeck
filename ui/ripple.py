"""Tap feedback on every button: an Android-style ripple (owner, 2026-12-14).

A translucent circle grows from where the finger touched until it covers the button, stays
while the finger is down, then fades. A quick tap still plays the whole ripple, so a tap that
changes nothing else on screen (Reset all with a motor still faulted) still shows it landed.

Ripple (no GTK, unit-tested) is the timing; install() hooks every Gtk.Button (and subclasses:
toggle, check, radio) once for the whole app with an emission hook on button-press-event /
button-release-event, so buttons made anywhere get it. The touchscreen reaches GTK as an emulated
mouse (ui/touch.py), so those events are what a finger produces.
"""
import math
import time

EXPAND_S = 0.30          # circle grows to cover the button (ease-out)
QUICK_EXPAND_S = 0.15    # after an early release the rest of the growth goes this fast
FADE_S = 0.25            # fade after release (or after the growth, whichever is later)
ALPHA = 0.24             # white over the button colour
CORNER_PX = 6            # buttons' border-radius (ui/widgets.CSS)


def _ease_out(p):
    return 1.0 - (1.0 - p) ** 3


class Ripple:
    """One ripple on a w x h button, touched at (x, y) at time t0."""

    def __init__(self, x, y, w, h, t0):
        self.x, self.y, self.w, self.h, self.t0 = x, y, w, h, t0
        self.full = max(math.hypot(cx - x, cy - y) for cx in (0, w) for cy in (0, h))
        self.released = None

    def release(self, t):
        if self.released is None:
            self.released = t

    def _progress(self, t):
        p = (t - self.t0) / EXPAND_S
        if self.released is not None:
            p_rel = (self.released - self.t0) / EXPAND_S
            if p_rel < 1.0:
                p = max(p, p_rel + (t - self.released) / QUICK_EXPAND_S)
        return min(1.0, max(0.0, p))

    def _grown_at(self):
        """When the circle reaches full size (None while it waits on the finger)."""
        if self.released is None:
            return self.t0 + EXPAND_S
        p_rel = (self.released - self.t0) / EXPAND_S
        if p_rel >= 1.0:
            return self.t0 + EXPAND_S
        return self.released + (1.0 - p_rel) * QUICK_EXPAND_S

    def state(self, t):
        """(radius, alpha) at time t; alpha 0 = finished."""
        radius = self.full * _ease_out(self._progress(t))
        if self.released is None:
            return radius, ALPHA
        fade_from = max(self.released, self._grown_at())
        if t <= fade_from:
            return radius, ALPHA
        return radius, max(0.0, ALPHA * (1.0 - (t - fade_from) / FADE_S))

    def done(self, t):
        return self.state(t)[1] <= 0.0


# ------------------------------------------------------------------ GTK

_installed = False
_ripples = {}            # button -> Ripple (one at a time per button)
_drawn = set()           # buttons with our draw handler


def install():
    """Once, after Gtk is loaded: ripple on every button press in the app."""
    global _installed
    if _installed:
        return
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GObject, Gtk
    GObject.add_emission_hook(Gtk.Button, "button-press-event", _on_press)
    GObject.add_emission_hook(Gtk.Button, "button-release-event", _on_release)
    _installed = True


def _button_of(widget):
    from gi.repository import Gtk
    return widget if isinstance(widget, Gtk.Button) else None


def _on_press(widget, event, *_a):
    try:
        b = _button_of(widget)
        # A Gdk.Event union here, not a Gdk.EventButton: read it with the accessors.
        ok_b, button = event.get_button()
        ok_c, x, y = event.get_coords()
        if b is not None and ok_b and ok_c and button == 1 and b.get_sensitive():
            start(b, x, y)
    except Exception:            # tap feedback must never break a tap
        pass
    return True                  # keep the hook


def _on_release(widget, event, *_a):
    try:
        r = _ripples.get(widget)
        if r is not None:
            r.release(time.monotonic())
    except Exception:
        pass
    return True


def start(button, x, y):
    """Start a ripple at (x, y) in the button's coordinates (also for tests / remote)."""
    a = button.get_allocation()
    _ripples[button] = Ripple(x, y, a.width, a.height, time.monotonic())
    if button not in _drawn:
        _drawn.add(button)
        button.connect_after("draw", _draw)
        button.connect("destroy", _forget)
    button.add_tick_callback(_tick)
    button.queue_draw()


def _forget(button):
    _ripples.pop(button, None)
    _drawn.discard(button)


def _tick(button, _clock):
    r = _ripples.get(button)
    button.queue_draw()
    if r is None or r.done(time.monotonic()):
        _ripples.pop(button, None)
        return False
    return True


def _draw(button, cr):
    r = _ripples.get(button)
    if r is None:
        return False
    radius, alpha = r.state(time.monotonic())
    if alpha <= 0.0:
        return False
    a = button.get_allocation()
    w, h, c = a.width, a.height, min(CORNER_PX, a.width / 2.0, a.height / 2.0)
    cr.save()
    cr.new_path()                                   # rounded-rectangle clip, like the button
    cr.arc(w - c, c, c, -math.pi / 2, 0)
    cr.arc(w - c, h - c, c, 0, math.pi / 2)
    cr.arc(c, h - c, c, math.pi / 2, math.pi)
    cr.arc(c, c, c, math.pi, 3 * math.pi / 2)
    cr.close_path()
    cr.clip()
    cr.set_source_rgba(1.0, 1.0, 1.0, alpha)
    cr.arc(r.x, r.y, radius, 0, 2 * math.pi)
    cr.fill()
    cr.restore()
    return False
