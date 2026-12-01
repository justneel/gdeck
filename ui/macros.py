"""Macros: RTS-X's model (MacroWidget / MacroEditDialog): 12 slots, each a name and a G-code
file; running one streams the file like a short program. No GTK here.

RTS-X keeps them in its settings as [[name, path or None], ...]; ours use the same format (and
are imported from RTS-X's config on first start). New macro files the user writes go to
~/gcode/macros/.
"""
import os

from comm.gcode import GcodeError

SLOTS = 12


def macro_dir(job_dir):
    return os.path.join(job_dir, "macros")


class Macros:
    def __init__(self, store, machine, job_dir):
        self.store, self._machine, self.job_dir = store, machine, job_dir

    def all(self):
        """[(index, name, path or None, exists)]"""
        out = []
        vals = self.store.get("macros")
        for i in range(SLOTS):
            name, path = (vals[i] if i < len(vals) else ["Macro%d" % (i + 1), None])[:2]
            out.append((i, name, path, bool(path) and os.path.exists(path)))
        return out

    def assigned(self):
        return [m for m in self.all() if m[2]]

    def _set(self, index, name, path):
        vals = self.store.get("macros")
        while len(vals) < SLOTS:
            vals.append(["Macro%d" % (len(vals) + 1), None])
        vals[index] = [name, path]
        self.store.set("macros", vals)

    def rename(self, index, name):
        name = name.strip()
        if not name:
            return "Give the macro a name."
        self._set(index, name, self.all()[index][2])
        return None

    def assign(self, index, path):
        self._set(index, self.all()[index][1], path)

    def clear(self, index):
        self._set(index, "Macro%d" % (index + 1), None)

    def write(self, index, name, gcode_lines):
        """Save typed G-code as ~/gcode/macros/<name>.nc and assign it. Returns error or None."""
        name = name.strip() or self.all()[index][1]
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip() or "macro"
        os.makedirs(macro_dir(self.job_dir), exist_ok=True)
        path = os.path.join(macro_dir(self.job_dir), safe + ".nc")
        with open(path, "w") as f:
            f.write("\n".join(gcode_lines) + "\n")
        self._set(index, name, path)
        return None

    def check(self, gcode_lines):
        """None, or why these lines can't run as a macro (the selected controller's G-code
        layer)."""
        from comm.gcode import ModalState
        from ui.controller import gcode_layer
        m = self._machine() if callable(self._machine) else self._machine
        prog = gcode_layer(self.store, m).translate_program(list(gcode_lines), ModalState())
        if prog.errors:
            return "\n".join(str(e) for e in prog.errors[:4])
        return None

    def save_typed(self, index, gcode_lines):
        """The line editor's Save: checked, then written as the macro's own file. [] = clear."""
        lines = [l for l in gcode_lines if l.strip()]
        if not lines:
            self.clear(index)
            return None
        why = self.check(lines)
        if why:
            return "Not saved:\n" + why
        return self.write(index, self.all()[index][1], lines)

    def link(self, index, path):
        """"Always use file": the macro runs this file (re-read every time). Checked now."""
        from .gcode_edit import read_gcode_file
        lines, err = read_gcode_file(path)
        if err:
            return err
        why = self.check(lines)
        if why:
            return "Not used (%s):\n%s" % (os.path.basename(path), why)
        self.assign(index, path)
        return None

    def lines(self, index):
        path = self.all()[index][2]
        with open(path, errors="replace") as f:
            return f.read().splitlines()

    def run(self, index):
        """Run macro `index` now. Returns None or a message for the user."""
        m = self._machine()
        _i, name, path, exists = self.all()[index]
        if not path:
            return "Macro not assigned. Tap Edit to choose a file."
        if not exists:
            return "Unable to find the macro file:\n%s" % path
        if m is None:
            return "Not connected"
        try:
            m.run(self.lines(index))
        except GcodeError as e:
            return "%s can't run:\n%s" % (name, e)
        except (RuntimeError, OSError) as e:
            return "Execute macro failed: %s" % e
        return None
