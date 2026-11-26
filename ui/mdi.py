"""MDI: type one line of G-code on the Machine screen and run it now. No GTK here.

The line goes through Machine.mdi(), i.e. the same G-code layer as jobs (comm/gcode), so the
extensions work (G10 L2 / L20, G52) and anything the controller can't do is refused before
anything is sent, with the reason shown under the line. Rewriting extensions (drill cycles)
refuse MDI.

Like Zero / Go / Park, a line is only sent while the machine is idle and homed (an unhomed G0
has no soft limits). Sent lines go to a history (newest first, no repeats, HISTORY_MAX kept,
remembered in the store as "mdi_history"); tapping one puts it back in the line to edit or
resend. Typing uses either the G-code keypad (KEYBOARDS "gcode") or the full on-screen keyboard
("full", caps lock on), remembered as "mdi_keyboard". Anything that moves the machine gets an air-cut test with the spindle unplugged before
real use.
"""
from comm import protocol as P
from comm.gcode import GcodeError

HISTORY_MAX = 20
MAX_LEN = 80

# The keypad: G-code letters on the left, a number pad on the right (rows of equal length).
LETTERS = [list("GMXYZ"), list("FSTPL"), list("IJKRQ"), list("HDNAE")]
DIGITS = [list("789"), list("456"), list("123"), ["-", "0", "."]]
KEYBOARDS = (("gcode", "G-code keys"), ("full", "Full keyboard"))


class MdiModel:
    """panel: ui.machine.logic.MachinePanel (machine, idle / homed checks). store: Store."""

    def __init__(self, panel, store):
        self.panel, self.store = panel, store
        self.text = ""
        self.error = ""
        self.last = ""                 # last line sent (shown while it runs)

    # ------------------------------------------------------------ editing

    def press(self, key):
        """A keypad key: a letter / digit / '-' / '.', or 'space', 'back', 'clear'.
        A letter after a number starts a new word, so 'G0X10' types as 'G0 X10'."""
        self.error = ""
        if key == "back":
            self.text = self.text[:-1]
        elif key == "clear":
            self.text = ""
        elif key == "space":
            if self.text and not self.text.endswith(" "):
                self.text += " "
        elif len(self.text) < MAX_LEN:
            if key.isalpha() and self.text and not self.text.endswith(" "):
                self.text += " "
            self.text += key.upper()

    def keyboard(self):
        k = self.store.get("mdi_keyboard")
        return k if k in dict(KEYBOARDS) else "gcode"

    def set_keyboard(self, kind):
        self.store.set("mdi_keyboard", kind if kind in dict(KEYBOARDS) else "gcode")

    def set_text(self, text):
        """The full keyboard's whole text after a key (it edits its own copy)."""
        text = (text or "")[:MAX_LEN].upper()
        if text != self.text:
            self.text, self.error = text, ""

    def recall(self, line):
        """A history entry tapped: back into the line, to edit or send again."""
        self.text, self.error = line, ""

    def history(self):
        return list(self.store.get("mdi_history") or [])

    def _remember(self, line):
        hist = [h for h in self.history() if h != line]
        self.store.set("mdi_history", ([line] + hist)[:HISTORY_MAX])

    # ------------------------------------------------------------ sending

    def line(self):
        return " ".join(self.text.split())

    def unavailable(self):
        """Why a line can't be sent now, or ""."""
        ok, why = self.panel._can_move()
        return "" if ok else why

    def running(self):
        m = self.panel.machine
        return m is not None and (
            (m.job is not None and m.job.kind == "mdi")
            or m.status.get("state") == P.MachState.MDI_EXECUTING)

    def send(self):
        """Run the typed line. Returns None or the reason (also kept in .error); on success the line
        joins the history and the entry clears."""
        line = self.line()
        if not line:
            return None
        why = self.unavailable()
        if not why:
            try:
                self.panel.machine.mdi(line)
            except GcodeError as e:
                why = str(e)
            except RuntimeError as e:
                why = str(e)
        if why:
            self.error = why
            return why
        self._remember(line)
        self.last, self.text, self.error = line, "", ""
        return None

    def stop(self):
        """Abort the running line (0x03: the controller drops the move)."""
        m = self.panel.machine
        if m is not None:
            m.abort()

    def status(self):
        """One line under the entry: the error, what runs, or why nothing can be sent."""
        if self.error:
            return self.error
        if self.running():
            return "Running: " + self.last
        why = self.unavailable()
        return "Can't send: " + why if why else ""
