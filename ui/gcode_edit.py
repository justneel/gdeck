"""Typing G-code on the touchscreen, shared by the MDI popup and Setup's job G-code. No GTK here.

type_key() is the keypad's editing rule (MDI and job G-code type the same way). The keyboard
choice (KEYBOARDS: G-code keypad or full keyboard) is one setting, "mdi_keyboard", so both use
whatever the owner picked last.

LinesModel edits several lines: Enter starts a new line under the current one, tapping a line
makes it current, ⌫ on an empty line removes it.

Job G-code (Setup > Preferences) is stored per block (comm.gcode.preprocess.MACRO_KEYS) in
"job_gcode" as either a list of lines (typed, or copied from a file once) or {"file": path}
(read again for every job, so edits to the file are picked up). resolve_job_gcode() turns that
into the lines a job runs.
"""
import os

MAX_LEN = 80                   # one line
MAX_LINES = 40
KEYBOARDS = (("gcode", "G-code keys"), ("full", "Full keyboard"))
KEYBOARD_KEY = "mdi_keyboard"

# The keypad: G-code letters on the left, a number pad on the right (rows of equal length).
LETTERS = [list("GMXYZ"), list("FSTPL"), list("IJKRQ"), list("HDNAE")]
DIGITS = [list("789"), list("456"), list("123"), ["-", "0", "."]]


def type_key(text, key, max_len=MAX_LEN):
    """Text after one keypad key: a letter / digit / '-' / '.', or 'space', 'back', 'clear'.
    A letter after a number starts a new word, so 'G0X10' types as 'G0 X10'."""
    if key == "back":
        return text[:-1]
    if key == "clear":
        return ""
    if key == "space":
        return text + " " if text and not text.endswith(" ") else text
    if len(text) >= max_len:
        return text
    if key.isalpha() and text and not text.endswith(" "):
        text += " "
    return text + key.upper()


def keyboard(store):
    k = store.get(KEYBOARD_KEY)
    return k if k in dict(KEYBOARDS) else "gcode"


def set_keyboard(store, kind):
    store.set(KEYBOARD_KEY, kind if kind in dict(KEYBOARDS) else "gcode")


class LinesModel:
    """Several G-code lines, one of them current (the one the keys type into)."""

    def __init__(self, lines=()):
        self.lines = [l for l in (x.strip() for x in lines) if l] or [""]
        self.cur = len(self.lines) - 1
        self.error = ""

    @property
    def text(self):
        return self.lines[self.cur]

    def _set(self, text):
        self.lines[self.cur] = text
        self.error = ""

    def press(self, key):
        """A keypad key (type_key), or 'enter'. ⌫ on an empty line removes it (not the last one)."""
        if key == "enter":
            if len(self.lines) < MAX_LINES:
                self.lines.insert(self.cur + 1, "")
                self.cur += 1
            self.error = ""
        elif key == "back" and not self.text and len(self.lines) > 1:
            del self.lines[self.cur]
            self.cur = max(0, self.cur - 1)
            self.error = ""
        else:
            self._set(type_key(self.text, key))

    def set_text(self, text):
        """The full keyboard's whole text for the current line after a key."""
        text = (text or "")[:MAX_LEN].upper()
        if text != self.text:
            self._set(text)

    def select(self, i):
        if 0 <= i < len(self.lines):
            self.cur = i

    def delete(self, i):
        """Remove line i (the last remaining line is emptied instead)."""
        if len(self.lines) == 1:
            self.lines, self.cur = [""], 0
        elif 0 <= i < len(self.lines):
            del self.lines[i]
            if self.cur > i:
                self.cur -= 1
            self.cur = min(self.cur, len(self.lines) - 1)
        self.error = ""

    def replace(self, lines):
        self.__init__(lines)

    def result(self):
        """The non-empty lines, spaces tidied."""
        return [" ".join(l.split()) for l in self.lines if l.strip()]


# ---------------------------------------------------------------- job G-code storage

def read_gcode_file(path):
    """(lines, error): a G-code file's lines without blank lines and '%' tape marks."""
    try:
        with open(path, errors="replace") as f:
            raw = f.read().splitlines()
    except OSError as e:
        return None, "Can't read %s: %s" % (os.path.basename(path), e.strerror or e)
    return [l.strip() for l in raw if l.strip() and l.strip() != "%"], None


def linked_file(value):
    """The path a job G-code block refers to, or None (typed lines)."""
    return value.get("file") if isinstance(value, dict) else None


def resolve_job_gcode(vals):
    """job_gcode setting -> ({key: [lines]}, [problems]). Linked files are read now."""
    out, problems = {}, []
    from comm.gcode.preprocess import JOB_DEFAULTS
    vals = {**JOB_DEFAULTS, **(vals or {})}
    for key, value in vals.items():
        path = linked_file(value)
        if path is None:
            out[key] = list(value or [])
            continue
        lines, err = read_gcode_file(path)
        if err:
            problems.append("Job G-code (%s): %s" % (key.replace("_", " "), err))
        else:
            out[key] = lines
    return out, problems
