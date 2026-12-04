"""On-screen keyboard logic (no GTK): pages, Shift and editing, laid out like Android's Gboard.

Pages:
  abc   q..p / a..l / Shift z..m Backspace / ?123 , Space .      (plus a digit row on top)
  ?123  1..0 / @ # $ _ & - + ( ) / / =\\< * " ' : ; ! ? Backspace / ABC , Space .
  =\\<   ~ ` | ^ ° × ÷ π √ • / £ € ¥ ¢ % = { } [ ] / ?123 \\ < > © ® ™ Backspace / ABC , Space .
Shift (abc page only): one tap = next letter upper case, then back to lower; a second tap while
on = caps lock; a tap in caps lock = off (Gboard).

Special keys are named "shift", "back", "space", "page:<name>". Everything else inserts itself.
ui.widgets.Keyboard draws this; tests drive it directly.
"""

PAGES = {
    "abc": [
        list("1234567890"),
        list("qwertyuiop"),
        list("asdfghjkl"),
        ["shift"] + list("zxcvbnm") + ["back"],
        ["page:?123", ",", "space", ".", "-"],
    ],
    "?123": [
        list("1234567890"),
        list("@#$_&-+()/"),
        ["page:=\\<"] + list("*\"':;!?") + ["back"],
        ["page:abc", ",", "space", ".", "%"],
    ],
    "=\\<": [
        list("~`|^°×÷π√•"),
        list("£€¥¢%={}[]"),
        ["page:?123"] + list("\\<>©®™") + ["back"],
        ["page:abc", ",", "space", ".", "§"],
    ],
}

LABELS = {"shift": "⇧", "back": "⌫", "space": "Space", "page:?123": "?123", "page:abc": "ABC",
          "page:=\\<": "=\\<"}


class KeyboardModel:
    """Text with a cursor: keys insert at it, ⌫ deletes before it. It starts at the end, and moves
    with move() / set_cursor() (the on-screen keyboard's ◀ ▶ and a tap in the text). Setting
    `text` from outside puts it at the end."""

    def __init__(self, initial="", max_len=None):
        self._text = initial or ""
        self.cursor = len(self._text)
        self.max_len = max_len
        self.page = "abc"
        self.shift = "off"            # off | once | lock

    @property
    def text(self):
        return self._text

    @text.setter
    def text(self, value):
        self._text = value
        self.cursor = len(value)

    def set_cursor(self, pos):
        self.cursor = max(0, min(int(pos), len(self._text)))

    def move(self, delta):
        self.set_cursor(self.cursor + delta)

    def rows(self):
        return PAGES[self.page]

    def label(self, key):
        if key in LABELS:
            if key == "shift":
                return {"off": "⇧", "once": "⬆", "lock": "⇪"}[self.shift]
            return LABELS[key]
        if self.page == "abc" and self.shift != "off" and key.isalpha():
            return key.upper()
        return key

    def is_special(self, key):
        return key in ("shift", "back", "space") or key.startswith("page:")

    def press(self, key):
        """Apply one key. Returns True when the key labels or layout changed (redraw needed)."""
        if key == "shift":
            self.shift = {"off": "once", "once": "lock", "lock": "off"}[self.shift]
            return True
        if key.startswith("page:"):
            self.page = key[5:]
            return True
        if key == "back":
            c = self.cursor
            if c:
                self._text = self._text[:c - 1] + self._text[c:]
                self.cursor = c - 1
            return False
        ch = " " if key == "space" else self.label(key)
        if self.max_len is None or len(self._text) < self.max_len:
            c = self.cursor
            self._text = self._text[:c] + ch + self._text[c:]
            self.cursor = c + 1
        if self.shift == "once" and key.isalpha():
            self.shift = "off"
            return True
        return False
