"""How the UI keeps track of the tool in the spindle, without GTK (unit-tested). Used by the Tools,
Run and Probe screens and the top bar, so the rules live in one place.

Setup > Tool > Manual tool changes (owner's design, 2026-11-16; no ATC in this version):

  "When changing tools, ask for" (store key tool_select):
    table     Which tool goes in, from the tool table (as RTS-X). Each tool can have a name, shown
              instead of "T3", and a diameter. A program's M6 with the tool already in is skipped.
    diameter  Only the new bit's diameter, picked from a list set in Setup (tool_diameters). Asked
              at the "change the tool" step, every time, even for the same diameter. Every M6
              runs the change: tool numbers aren't tracked.
    none      Nothing: every tool change just runs (move, change, measure). No diameter.
  "Track tool diameter" (tool_track_diameter): table mode keeps diameters in the tool table;
    off hides them (and makes "diameter" mode unavailable).
  "Use tool diameter for probing" (tool_probe_diameter, needs tracking): X/Y probing uses the
    loaded tool's diameter. If it has none, the Probe screen asks for one; in table / diameter mode
    a checkbox (default off) also saves it to the tool. Off: the Probe screen's typed-in diameter.

Units: diameters are stored in mm; display helpers take `imperial`.
"""
from .card import Prompt

MM_PER_IN = 25.4
MODES = (("table", "Which tool, from the tool table (T1, T2 or their names)"),
         ("diameter", "Only the new bit's diameter, from the list below"),
         ("none", "Nothing: just run the tool change"))
MAX_DIAMETER = 100.0


def fmt_dia(mm, imperial):
    """6.35 -> '6.35 mm' or '0.25 in' (no trailing zeros)."""
    if imperial:
        return "%g in" % round(mm / MM_PER_IN, 4)
    return "%g mm" % round(mm, 3)


# Standard router bit diameters for the diameter picker: (label, mm).
STANDARD_IN = [("1/32", 1 / 32), ("1/16", 1 / 16), ("1/8", 1 / 8), ("3/16", 3 / 16), ("1/4", 1 / 4),
               ("5/16", 5 / 16), ("3/8", 3 / 8), ("1/2", 1 / 2), ("5/8", 5 / 8), ("3/4", 3 / 4),
               ("1", 1.0)]
STANDARD_MM = [1, 1.5, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20]


def standard_diameters(imperial):
    """[(button label, mm)] for the picker in the given units."""
    if imperial:
        return [('%s"' % name, inch * MM_PER_IN) for name, inch in STANDARD_IN]
    return [("%g mm" % d, float(d)) for d in STANDARD_MM]


def same_diameter(a_mm, b_mm):
    return a_mm is not None and b_mm is not None and abs(a_mm - b_mm) < 0.001


def manual_to_mm(value, imperial):
    """A typed-in diameter in the picker's units -> mm."""
    return float(value) * (MM_PER_IN if imperial else 1.0)


class Tooling:
    def __init__(self, store):
        self.store = store

    # ------------------------------------------------------------ settings

    def mode(self):
        m = self.store.get("tool_select")
        if m not in ("table", "diameter", "none"):
            return "table"
        if m == "diameter" and not self.tracks_diameter():
            return "none"
        return m

    def tracks_diameter(self):
        return bool(self.store.get("tool_track_diameter"))

    def probe_uses_diameter(self):
        """X/Y probing takes the loaded tool's diameter (else the Probe screen's typed-in one)."""
        return self.tracks_diameter() and bool(self.store.get("tool_probe_diameter"))

    def diameters(self):
        """The Setup list for "diameter" mode, mm, smallest first."""
        return sorted(float(d) for d in self.store.get("tool_diameters"))

    # ------------------------------------------------------------ tool table

    def table(self):
        return sorted(self.store.get("tools"), key=lambda t: t.get("number", 0))

    def tool(self, n):
        for t in self.store.get("tools"):
            if t.get("number") == n:
                return t
        return None

    def label(self, n):
        """What the UI calls tool n: its name if it has one, else "T3"."""
        t = self.tool(n)
        name = (t.get("name") or "").strip() if t else ""
        return name or "T%d" % n

    def save_tool(self, number, diameter=0.0, name=""):
        """diameter 0 = not set. Returns None or a message."""
        if number < 1 or number > 255:
            return "Tool number must be 1 to 255."
        diameter = float(diameter or 0.0)
        if diameter < 0 or diameter > MAX_DIAMETER:
            return "Diameter must be 0 to 100 mm."
        tools = [t for t in self.store.get("tools") if t.get("number") != number]
        tools.append({"number": int(number), "diameter": diameter, "name": (name or "").strip()})
        self.store.set("tools", tools)
        return None

    def delete_tool(self, number):
        self.store.set("tools", [t for t in self.store.get("tools") if t.get("number") != number])

    # ------------------------------------------------------------ the loaded tool

    def current_tool(self):
        return self.store.get("current_tool")

    def current_diameter(self):
        """Diameter of the loaded tool in mm, or None if not known (or not tracked)."""
        if not self.tracks_diameter():
            return None
        mode = self.mode()
        if mode == "table":
            t = self.tool(self.current_tool())
            d = float(t.get("diameter") or 0.0) if t else 0.0
        elif mode == "diameter":
            d = self.store.get("current_diameter")
        else:
            d = 0.0
        return d if d > 0 else None

    def current_text(self, imperial):
        """For the top bar: 'T3', '1/4 downcut', '⌀6.35 mm', '' (none mode)."""
        mode = self.mode()
        if mode == "table":
            n = self.current_tool()
            return self.label(n) if n else "no tool"
        if mode == "diameter":
            d = self.current_diameter()
            return "⌀" + fmt_dia(d, imperial) if d else "⌀ unknown"
        return ""

    def can_save_diameter(self):
        """Whether a diameter typed at probing time can be saved to the loaded tool."""
        mode = self.mode()
        if not self.tracks_diameter():
            return False
        return mode == "diameter" or (mode == "table" and self.current_tool() > 0)

    def save_current_diameter(self, mm):
        """Give the loaded tool this diameter (table: its tool table entry; diameter mode: the
        loaded diameter). Returns None or a message."""
        if not self.can_save_diameter():
            return "No tool to save the diameter to."
        if mm <= 0 or mm > MAX_DIAMETER:
            return "Diameter must be more than 0 and at most 100 mm."
        if self.mode() == "diameter":
            self.store.set("current_diameter", float(mm))
            return None
        n = self.current_tool()
        t = self.tool(n) or {"name": ""}
        return self.save_tool(n, mm, t.get("name", ""))

    def set_current_tool(self, n):
        """Table mode: which tool is in the spindle (no motion)."""
        if n < 0 or n > 255:
            return "Tool number must be 0 (none) to 255."
        self.store.set("current_tool", int(n))
        return None

    def set_current_diameter(self, mm):
        """Diameter mode: which diameter is in the spindle (no motion). 0 = unknown."""
        if mm < 0 or mm > MAX_DIAMETER:
            return "Diameter must be 0 to 100 mm."
        self.store.set("current_diameter", float(mm))
        return None

    # ------------------------------------------------------------ tool changes

    def skip_program_change(self, tool):
        """A program's M6 Tn with Tn already in: skip it (RTS-X). Only when tracking tool numbers;
        in the other modes every M6 runs the change."""
        return self.mode() == "table" and tool == self.current_tool()

    def change_labels(self, next_tool):
        """(next_label, current_label) for ManualToolChange."""
        if self.mode() == "table":
            cur = self.current_tool()
            return self.label(next_tool), (self.label(cur) if cur else "the tool")
        return "the new bit", "the bit"

    def changed(self, tc):
        """A tool change finished: record what's in the spindle now."""
        self.store.set("current_tool", int(tc.next_tool))
        if self.mode() == "diameter":
            self.store.set("current_diameter", float(tc.chosen_diameter or 0.0))

    def lost(self):
        """A tool change failed half-way: we don't know what's in the spindle."""
        self.store.set("current_tool", 0)
        self.store.set("current_diameter", 0.0)

    def done_text(self, tc, imperial):
        if self.mode() == "table":
            return "%s is in." % self.label(tc.next_tool)
        if self.mode() == "diameter" and tc.chosen_diameter:
            return "%s bit is in." % fmt_dia(tc.chosen_diameter, imperial)
        return "Tool changed."

    STEPS = ["Raise Z, spindle off", "Move to the change position", "Change the tool",
             "Measure the tool", "Back to the job"]

    def prompt(self, tc, imperial, abort_label="Abort job", steps=True):
        """The tool-change card for routine `tc` (in a job or from the Tools screen)."""
        mode = self.mode()
        title = ("Tool change: %s" % self.label(tc.next_tool)) if mode == "table" else "Tool change"
        text = tc.status or "Working..."
        buttons = []
        if tc.waiting == "clear":
            buttons = [("tc_ok", "Machine is clear: move", "go")]
        elif tc.waiting == "change":
            dias = self.diameters() if mode == "diameter" else []
            if dias:
                text = "Put in the new bit, then tap its diameter."
                buttons = [("tc_dia:%r" % d, fmt_dia(d, imperial), "go") for d in dias]
            elif mode == "table":
                buttons = [("tc_ok", "Done: %s is in" % self.label(tc.next_tool), "go")]
            else:
                buttons = [("tc_ok", "Done: new bit is in", "go")]
        buttons.append(("abort", abort_label, "abort"))
        rows = []
        if steps:
            order = self.STEPS if tc.return_to is not None else self.STEPS[:4]
            idx = {"IDLE": 0, "SAFE_Z": 0, "SPINDLE_SAFE": 0, "WAIT_CLEAR": 1, "GOTO_POS": 1,
                   "WAIT_POS": 1, "WAIT_LOWER": 1, "WAIT_USER": 2, "CHANGED": 3,
                   "TOOLSET": 3}.get(tc.state, 4)
            rows = [(t, "done" if i < idx else "now" if i == idx else "todo")
                    for i, t in enumerate(order)]
        return Prompt("toolchange", title, text, buttons, rows)

    def press(self, tc, button):
        """A tool-change card button (not abort). Returns True if it was one of ours."""
        if button == "tc_ok":
            tc.confirm()
            return True
        if button.startswith("tc_dia:"):
            if tc.waiting == "change":
                tc.chosen_diameter = float(button.split(":", 1)[1])
            tc.confirm()
            return True
        return False
