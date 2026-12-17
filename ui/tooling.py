"""How the UI keeps track of the tool in the spindle, without GTK (unit-tested). Used by the Tools,
Run and Probe screens and the top bar, so the rules live in one place.

Setup > Tools > Tool tracking (owner's design, 2026-11-24; no ATC in this version): three switches,
any combination, all off = nothing tracked.
  Track tool number (tool_track_number): the program's T number says which tool goes in; an M6
      for the tool already in is skipped.
  Track tool name (tool_track_name): each tool has a name ("1/4 downcut"), shown instead of T3.
  Track tool diameter (tool_track_diameter): each tool has a diameter; "Use the diameter for
      probing" (tool_probe_diameter) lets X/Y probing use the loaded tool's.
One tool list ("tools": [{"number", "name", "diameter"}]); "number" is the T number when numbers
are tracked, otherwise a hidden id. Entry (Tools screen) asks for and shows only tracked fields.
At a tool change: numbers tracked -> "Done: T3 is in"; only name / diameter -> every M6 runs and
the card asks which tool from the list was put in; nothing tracked -> just "Done".

Units: diameters are stored in mm; display helpers take `imperial`.
"""
import time

from comm import params as PARAMS

from .card import Prompt

MAX_DIAMETER = PARAMS.BY_KEY["tool.max_diameter"].default     # default of Tooling.max_diameter()

MM_PER_IN = 25.4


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


def fmt_tool_dia(mm, unit=None, imperial=False):
    """A tool's diameter in the unit it was entered in ("in" / "mm"; None = the machine's):
    6.35 + "in" -> '1/4"' (a standard size, as in the picker), 5.0 + "in" -> '0.1969"'."""
    inch = unit == "in" or (unit is None and imperial)
    if not inch:
        return "%g mm" % round(mm, 3)
    for name, v in STANDARD_IN:
        if abs(v * MM_PER_IN - mm) < 0.001:
            return '%s"' % name
    return '%g"' % round(mm / MM_PER_IN, 4)


def same_diameter(a_mm, b_mm):
    return a_mm is not None and b_mm is not None and abs(a_mm - b_mm) < 0.001


def manual_to_mm(value, imperial):
    """A typed-in diameter in the picker's units -> mm."""
    return float(value) * (MM_PER_IN if imperial else 1.0)


class Tooling:
    def __init__(self, store):
        self.store = store

    def max_diameter(self):
        """Largest diameter accepted, mm (Setup > Parameters > tool.max_diameter)."""
        return PARAMS.value("tool.max_diameter", self.store)

    # ------------------------------------------------------------ settings

    def tracks_number(self):
        return bool(self.store.get("tool_track_number"))

    def tracks_name(self):
        return bool(self.store.get("tool_track_name"))

    def tracks_diameter(self):
        return bool(self.store.get("tool_track_diameter"))

    def tracks_any(self):
        return self.tracks_number() or self.tracks_name() or self.tracks_diameter()

    def mode(self):
        """'number' (the T number decides), 'pick' (choose from the list at the change) or 'none'."""
        if self.tracks_number():
            return "number"
        return "pick" if self.tracks_any() else "none"

    def probe_uses_diameter(self):
        """X/Y probing takes the loaded tool's diameter (else the Probe screen's typed-in one)."""
        return self.tracks_diameter() and bool(self.store.get("tool_probe_diameter"))

    # ------------------------------------------------------------ tool list

    def table(self):
        """Tracking numbers: sorted by T number. Otherwise the owner's order (drag to reorder on
        the Tools screen), which is the order stored."""
        tools = self.store.get("tools")
        if self.tracks_number():
            return sorted(tools, key=lambda t: t.get("number", 0))
        return tools

    def move_tool(self, n, index):
        """Put tool n at position `index` of the list (0 = top). Returns None or a message."""
        tools = self.store.get("tools")
        pos = next((i for i, t in enumerate(tools) if t.get("number") == n), None)
        if pos is None:
            return "That tool isn't in the list."
        t = tools.pop(pos)
        tools.insert(max(0, min(int(index), len(tools))), t)
        self.store.set("tools", tools)
        return None

    def tool(self, n):
        for t in self.store.get("tools"):
            if t.get("number") == n:
                return t
        return None

    def next_id(self):
        return max([t.get("number", 0) for t in self.store.get("tools")] + [0]) + 1

    def label(self, n, imperial=False):
        """Short name for tool n: its name (if tracked and set), T3 (numbers), its diameter, or
        "Tool"."""
        t = self.tool(n) or {}
        name = (t.get("name") or "").strip()
        if self.tracks_name() and name:
            return name
        if self.tracks_number():
            return "T%d" % n
        d = t.get("diameter") or 0.0
        if self.tracks_diameter() and d:
            return "⌀" + fmt_tool_dia(d, t.get("unit"), imperial)
        return name or "Tool"

    def full_label(self, n, imperial=False):
        """Every tracked field: 'T3 · 1/4 downcut · ⌀6.35 mm'."""
        t = self.tool(n) or {}
        bits = []
        if self.tracks_number():
            bits.append("T%d" % n)
        if self.tracks_name():
            bits.append((t.get("name") or "").strip() or ("no name" if not self.tracks_number() else ""))
        if self.tracks_diameter():
            d = t.get("diameter") or 0.0
            bits.append("⌀" + fmt_tool_dia(d, t.get("unit"), imperial) if d else "no diameter")
        return "  ·  ".join(b for b in bits if b) or "Tool"

    def save_tool(self, number, diameter=0.0, name="", unit=None):
        """diameter 0 = not set (mm); unit: "in" / "mm" it was entered in (kept for display; None =
        keep the tool's, or the machine's units). Returns None or a message."""
        if number < 1 or number > 255:
            return "Tool number must be 1 to 255."
        diameter = float(diameter or 0.0)
        top = self.max_diameter()
        if diameter < 0 or diameter > top:
            return "Diameter must be 0 to %g mm." % top
        old = self.tool(number) or {}
        unit = unit if unit in ("in", "mm") else old.get("unit")
        entry = {"number": int(number), "diameter": diameter, "name": (name or "").strip()}
        if unit:
            entry["unit"] = unit
        if old.get("run_s"):
            entry["run_s"] = old["run_s"]           # editing keeps the tool's run time
        tools = self.store.get("tools")
        pos = next((i for i, t in enumerate(tools) if t.get("number") == number), None)
        if pos is None:
            tools.append(entry)                 # new tools go to the bottom
        else:
            tools[pos] = entry                  # edited in place: keeps its spot in the list
        self.store.set("tools", tools)
        return None

    # ------------------------------------------------------------ run time (forum request)

    def add_run_time(self, n, seconds):
        """Time tool n spent in a running job with the spindle on (worn-bit tracking)."""
        tools = self.store.get("tools")
        for t in tools:
            if t.get("number") == n:
                t["run_s"] = float(t.get("run_s") or 0.0) + max(0.0, float(seconds))
                self.store.set("tools", tools)
                return True
        return False

    def run_time(self, n):
        return float((self.tool(n) or {}).get("run_s") or 0.0)

    def reset_run_time(self, n):
        tools = self.store.get("tools")
        for t in tools:
            if t.get("number") == n:
                t.pop("run_s", None)
        self.store.set("tools", tools)

    def delete_tool(self, number):
        self.store.set("tools", [t for t in self.store.get("tools") if t.get("number") != number])

    # ------------------------------------------------------------ the loaded tool

    def current_tool(self):
        return self.store.get("current_tool")

    def current_diameter(self):
        """Diameter of the loaded tool in mm, or None if not known (or not tracked)."""
        if not self.tracks_diameter():
            return None
        if not self.current_tool() and self.is_unknown():
            d = float(self.store.get("current_unknown_dia") or 0.0)
            return d if d > 0 else None
        t = self.tool(self.current_tool())
        d = float(t.get("diameter") or 0.0) if t else 0.0
        return d if d > 0 else None

    def is_unknown(self):
        """A tool that isn't in the list is in the spindle (picked "Not in the list" at a change, or
        a change failed half-way), as opposed to no tool."""
        return not self.current_tool() and bool(self.store.get("current_tool_unknown"))

    def set_unknown(self, diameter=0.0, unit=None):
        """An unknown tool is in the spindle; `diameter` (mm, 0 = not given) if the owner entered it."""
        self.store.set("current_tool", 0)
        self.store.set("current_tool_unknown", True)
        self.store.set("current_unknown_dia", float(diameter or 0.0))
        self.store.set("current_unknown_unit", unit if unit in ("in", "mm") and diameter else "")

    def unknown_text(self, imperial=False):
        """'Unknown tool', or 'Unknown 1/4" tool' when its diameter was entered (and is tracked)."""
        d = float(self.store.get("current_unknown_dia") or 0.0)
        if self.tracks_diameter() and d > 0:
            return "Unknown %s tool" % fmt_tool_dia(d, self.store.get("current_unknown_unit") or None,
                                                    imperial)
        return "Unknown tool"

    def current_text(self, imperial):
        """For the top bar: every tracked field like the rest of the UI ('T3  ·  downcut  ·  ⌀6.35 mm',
        owner 2026-12-17), 'Unknown 1/4" tool', 'no tool', '' (nothing tracked)."""
        if not self.tracks_any():
            return ""
        n = self.current_tool()
        if n:
            return self.full_label(n, imperial)
        return self.unknown_text(imperial) if self.is_unknown() else "no tool"

    def can_save_diameter(self):
        """Whether a diameter typed at probing time can be saved to the loaded tool."""
        return self.tracks_diameter() and self.current_tool() > 0

    def tool_unit(self, n):
        """"in" / "mm" the tool's diameter was entered in, or None."""
        if not n and self.is_unknown():
            return self.store.get("current_unknown_unit") or None
        return (self.tool(n) or {}).get("unit")

    def save_current_diameter(self, mm):
        """Give the loaded tool this diameter. Returns None or a message."""
        if not self.can_save_diameter():
            return "No tool to save the diameter to."
        if mm <= 0 or mm > self.max_diameter():
            return "Diameter must be more than 0 and at most %g mm." % self.max_diameter()
        n = self.current_tool()
        t = self.tool(n) or {"name": ""}
        return self.save_tool(n, mm, t.get("name", ""))

    def set_current_tool(self, n):
        """Which tool is in the spindle (no motion). 0 = none (set_unknown for one not in the list)."""
        if n < 0 or n > 255:
            return "Tool number must be 0 (none) to 255."
        if n and not self.tracks_number() and self.tool(n) is None:
            return "That tool isn't in the list."
        self.store.set("current_tool", int(n))
        self.store.set("current_tool_unknown", False)
        self.store.set("current_unknown_dia", 0.0)
        self.store.set("current_unknown_unit", "")
        return None

    # ------------------------------------------------------------ tool changes

    def skip_program_change(self, tool):
        """A program's M6 Tn with Tn already in: skip it. Only when tracking tool numbers;
        otherwise every M6 runs the change."""
        return self.tracks_number() and tool == self.current_tool()

    def change_labels(self, next_tool):
        """(next_label, current_label) for ManualToolChange."""
        cur = self.current_tool()
        now = self.label(cur) if cur and self.tracks_any() else "the tool"
        if self.tracks_number():
            return self.label(next_tool), now
        return "the new bit", now

    def changed(self, tc):
        """A tool change finished: record what's in the spindle now."""
        if self.tracks_number():
            self.store.set("current_tool", int(tc.next_tool))
        else:
            n = int(getattr(tc, "chosen_tool", 0) or 0)
            if n or not self.tracks_any():
                self.set_current_tool(n)
            else:                                   # "Not in the list": an unknown tool
                self.set_unknown(getattr(tc, "unknown_dia", 0.0), getattr(tc, "unknown_unit", None))

    def lost(self):
        """A tool change failed half-way: we don't know what's in the spindle."""
        self.set_unknown()

    def done_text(self, tc, imperial):
        if self.tracks_number():
            return "%s is in." % self.label(tc.next_tool, imperial)
        chosen = getattr(tc, "chosen_tool", 0)
        if self.tracks_any() and chosen:
            return "%s is in." % self.full_label(chosen, imperial)
        if self.tracks_any():
            d = float(getattr(tc, "unknown_dia", 0.0) or 0.0)
            if self.tracks_diameter() and d > 0:
                return "Unknown %s tool is in." % fmt_tool_dia(d, getattr(tc, "unknown_unit", None),
                                                               imperial)
            return "An unknown tool is in."
        return "Tool changed."

    STEPS = ["Raise Z, spindle off", "Move to the change position", "Change the tool",
             "Measure the tool", "Back to the job"]

    def prompt(self, tc, imperial, abort_label="Cancel", steps=True):
        """The tool-change card for routine `tc` (in a job or from the Tools screen)."""
        mode = self.mode()
        title = ("Tool change: %s" % self.label(tc.next_tool, imperial)) if mode == "number" \
            else "Tool change"
        text = tc.status or "Working..."
        buttons = []
        if tc.waiting == "clear":
            buttons = [("tc_ok", "Machine is clear: move", "go")]
        elif tc.waiting == "change":
            if mode == "number":
                buttons = [("tc_ok", "Done: %s is in" % self.label(tc.next_tool, imperial), "go")]
            elif mode == "pick" and self._pick_wait(tc) > 0:
                text = "Change the bit now."       # animation only; the tool list follows
            elif mode == "pick":
                text = "Put in the new bit, then tap which one it is."
                buttons = [("tc_tool:%d" % t["number"], self.full_label(t["number"], imperial), "go")
                           for t in self.table()]
                buttons.append(("tc_tool:0", "Unknown tool", "go"))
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

    def _pick_wait(self, tc):
        """Seconds left before the tool list may show: it comes pick_delay_s after the machine
        reached the change position (first seen waiting for the change)."""
        now = time.monotonic()
        since = getattr(tc, "_change_since", None)
        if since is None:
            since = tc._change_since = now
        return PARAMS.value("toolchange.pick_delay_s", self.store) - (now - since)

    def asks_unknown_diameter(self, button):
        """Pressing "Not in the list" while diameters are tracked first asks (optionally) for the
        new tool's diameter: the screen shows the picker, then press()es with the answer."""
        return button == "tc_tool:0" and self.tracks_diameter()

    def press(self, tc, button, diameter=None, unit=None):
        """A tool-change card button (not abort). Returns True if it was one of ours.
        diameter (mm) / unit: for "Not in the list", what the owner entered (None / 0 = skipped)."""
        if button == "tc_ok":
            tc.confirm()
            return True
        if button.startswith("tc_tool:"):
            if tc.waiting == "change":
                tc.chosen_tool = int(button.split(":", 1)[1])
                tc.unknown_dia = float(diameter or 0.0) if not tc.chosen_tool else 0.0
                tc.unknown_unit = unit if tc.unknown_dia else None
            tc.confirm()
            return True
        return False
