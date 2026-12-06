"""#parameters and [expressions] on stock firmware (comm/gcode/ngc.py): worked out up front when
known, as a run-time step when they read the machine."""
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.controllers.grblhal.dialect import gcode_layer as grbl_layer  # noqa: E402
from comm.controllers.rts.dialect import gcode_layer as rts_layer       # noqa: E402
from comm.gcode import GcodeError, ModalState, ngc                     # noqa: E402
from comm.gcode.actions import Command, Deferred, Line, Sync           # noqa: E402
from comm.gcode.toolpath import build                                  # noqa: E402
sys.path.insert(0, os.path.dirname(__file__))
from test_comm import make, run_until                                   # noqa: E402


def lines_of(prog):
    return [(n, a.text) for n, acts in prog.steps for a in acts if isinstance(a, Line)]


def ev(*lines):
    e, out = ngc.Evaluator(), []
    for t in lines:
        plain, d = e.line(t, ModalState())
        out.append(plain if d is None else d)
    return out


class Expressions(unittest.TestCase):
    def one(self, expr):
        return float(ev("#1=" + expr, "X#1")[1][1:])

    def test_arithmetic_and_precedence(self):
        self.assertEqual(self.one("[1 + 2 * 3]"), 7)
        self.assertEqual(self.one("[[1 + 2] * 3]"), 9)
        self.assertEqual(self.one("[2 ** 3 * 2]"), 16)
        self.assertEqual(self.one("[10 - 4 - 3]"), 3)          # left to right
        self.assertEqual(self.one("[-2 * -3]"), 6)
        self.assertEqual(self.one("[7 MOD 3]"), 1)
        self.assertEqual(self.one("[-7 MOD 3]"), 2)            # LinuxCNC: never negative
        self.assertEqual(self.one("[1 + 1 EQ 2]"), 1)
        self.assertEqual(self.one("[2 GT 3 OR 1 LT 2]"), 1)
        self.assertEqual(self.one("[1 AND 0]"), 0)

    def test_functions_in_degrees(self):
        self.assertAlmostEqual(self.one("[COS[60]]"), 0.5)
        self.assertAlmostEqual(self.one("[ATAN[1]/[1]]"), 45)
        self.assertEqual(self.one("[SQRT[16] + ABS[-1]]"), 5)
        self.assertEqual(self.one("[FIX[-1.5]]"), -2)
        self.assertEqual(self.one("[FUP[1.2]]"), 2)
        self.assertEqual(self.one("[ROUND[-2.5]]"), -3)        # half away from zero

    def test_values_on_a_line_are_read_before_its_assignments(self):
        self.assertEqual(ev("#1=1", "#1=2 #2=#1", "X#2")[2], "X1")

    def test_named_parameters(self):
        out = ev("#<Flat Depth> = 0.5", "G1 Z[0 - #<flatdepth>] F500 (cut)")
        self.assertEqual(out, ["", "G1Z-0.5F500(cut)"])
        self.assertEqual(ev("#1=[EXISTS[#<nope>]]", "X#1")[1], "X0")

    def test_indirect_and_unset_numbered(self):
        self.assertEqual(ev("#5=7", "#1=5", "X##1 Y#9")[2], "X7Y0")

    def test_errors(self):
        for lines, msg in [(["X#<nope>"], "not set"), (["X[1/0]"], "division by zero"),
                           (["#5420=1"], "read-only"), (["#<_x>=1"], "read-only"),
                           (["X[1+2"], "']' missing"), (["o100 sub"], "O-codes"),
                           (["X#6000"], "isn't available"), (["G#<_x>"], "known before"),
                           (["X[SQRT[-1]]"], "can't be worked out")]:
            with self.assertRaises(GcodeError) as c:
                ev(*lines)
            self.assertIn(msg, str(c.exception), lines)

    def test_hash_in_a_comment_is_not_a_parameter(self):
        self.assertFalse(ngc.uses_ngc("G0 X1 (tool #3 [6mm])"))
        self.assertTrue(ngc.uses_ngc("G0 X#1"))


class Stock(unittest.TestCase):
    def setUp(self):
        self.layer = rts_layer()

    def test_known_values_stream_as_plain_lines(self):
        prog = self.layer.translate_program(
            ["#<depth> = 0.5", "#1 = 2", "G0 Z5", "G1 Z[0 - #<depth>] F[#1 * 100]", "M30"],
            ModalState())
        self.assertTrue(prog.ok, prog.errors)
        self.assertEqual(lines_of(prog), [(3, "G0Z5"), (4, "G1Z-0.5F200"), (5, "M30")])
        self.assertEqual(prog.run_time, [])

    def test_modal_values_are_known_up_front(self):
        prog = self.layer.translate_program(["G20 G55", "X[#<_imperial> + #5220]",
                                             "Y#<_coord_system>"], ModalState())
        self.assertEqual(lines_of(prog)[1:], [(2, "X3"), (3, "Y550")])

    def test_machine_values_become_run_time_steps(self):
        prog = self.layer.translate_program(
            ["G20", "#1 = #<_z>", "G1 Z[#1 - 0.1] F10", "G1 X[#5420 + 1]", "G10 L20 P0 Z#<_z>"],
            ModalState())
        self.assertTrue(prog.ok, prog.errors)
        steps = {n: acts[0] for n, acts in prog.steps}
        self.assertEqual(prog.run_time, [2, 3, 4, 5])
        self.assertTrue(steps[2].sync and steps[4].sync and steps[5].sync)
        self.assertFalse(steps[3].sync)          # only reads #1, set by the run-time line before
        rt = SimpleNamespace(machine_mm=(254.0, 0.0, -50.8, 0.0),
                             work_offset_mm=(25.4, 0.0, -25.4, 0.0), tool_offset_mm=0.0)
        self.assertEqual(steps[2].resolve(rt), [])
        self.assertEqual(steps[3].resolve(rt), [Line("G1Z-1.1F10")])        # inches
        self.assertEqual(steps[4].resolve(rt), [Line("G1X10")])
        acts = steps[5].resolve(rt)
        self.assertIsInstance(acts[0], Sync)
        self.assertIsInstance(acts[1], Command)

    def test_tool_offset_is_part_of_work_z(self):
        prog = self.layer.translate_program(["G1 Z[#<_z>] F100", "G1 Z#<_abs_z>"], ModalState())
        rt = SimpleNamespace(machine_mm=(0, 0, -50.0, 0), work_offset_mm=(0, 0, -20.0, 0),
                             tool_offset_mm=5.0)
        self.assertEqual(prog.steps[0][1][0].resolve(rt), [Line("G1Z-35F100")])
        self.assertEqual(prog.steps[1][1][0].resolve(rt), [Line("G1Z-50")])

    def test_only_the_active_offset_can_be_read(self):
        prog = self.layer.translate_program(["X#5241"], ModalState())        # G55 X, in G54
        rt = SimpleNamespace(machine_mm=(0,) * 4, work_offset_mm=(1, 2, 3, 0), tool_offset_mm=0)
        with self.assertRaises(GcodeError):
            prog.steps[0][1][0].resolve(rt)
        prog = self.layer.translate_program(["X#5221"], ModalState())
        self.assertEqual(prog.steps[0][1][0].resolve(rt), [Line("X1")])

    def test_preflight_still_checks_run_time_lines(self):
        prog = self.layer.translate_program(["G1 X#<_x> Q1", "G81 Z#<_z> R1", "X#<nope>"],
                                            ModalState())
        self.assertEqual([e.line_no for e in prog.errors], [1, 2, 3])

    def test_job_gcode_and_errors_carry_their_place(self):
        prog = self.layer.translate_program(["G0 X1"], ModalState(),
                                            macros={"start": ["#<safe> = 10", "G0 Z#<safe>"],
                                                    "end": ["G0 Z[#<safe> + 1]"]})
        self.assertEqual([t for _, t in lines_of(prog)], ["G0Z10", "G0X1", "G0Z11"])

    def test_preview_uses_worked_out_values(self):
        src = self.layer.expand(["#1 = 3", "G1 X[#1 * 2] F100"])
        tp = build(src)
        self.assertEqual(tp.errors, 0)
        self.assertAlmostEqual(tp.hi[0], 6.0)

    def test_values_do_not_carry_over_between_programs(self):
        self.layer.translate_program(["#<a> = 1"], ModalState())
        prog = self.layer.translate_program(["X#<a>"], ModalState())
        self.assertFalse(prog.ok)

    def test_mdi_keeps_values_between_lines(self):
        st = ModalState()
        self.assertEqual(self.layer.translate("#<a> = 2", st), [])
        self.assertEqual(self.layer.translate("G0 X[#<a> + 1]", st), [Line("G0X3")])
        self.assertIsInstance(self.layer.translate("G0 X#<_x>", st)[0], Deferred)

    def test_grblhal_still_gets_the_line_as_written(self):
        prog = grbl_layer().translate_program(["#1 = 2", "G1 X#1 F100"], ModalState())
        self.assertEqual([t for _, t in lines_of(prog)], ["#1 = 2", "G1 X#1 F100"])


class StockMachine(unittest.TestCase):
    def test_run_time_line_waits_for_the_moves_before_it(self):
        m, fc, clock, ev_ = make()
        fc.offset = [0.0, 0.0, -20.0, 0.0]
        fc.mpos = [0.0, 0.0, -30.0, 0.0]          # work Z = -10
        prog = ["G21 G90", "G1 X5 F500", "G1 X10", "#<top> = #<_z>", "G1 Z[#<top> - 2]", "M30"]
        m.run(prog)
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.executed, ["G21G90", "G1X5F500", "G1X10", "G1Z-12", "M30"])
        at = [i for k, i in ev_ if k == "run_time_line"]
        self.assertEqual([i["line"] for i in at], [4, 5])
        self.assertEqual(ev_[-1], ("done", {"job": "program"}))

    def test_a_run_time_line_that_fails_stops_the_job(self):
        m, fc, clock, ev_ = make()
        m.run(["G1 X5 F500", "#1 = #<_z>", "G1 X[1 / [#1 - #1]]", "M30"])
        run_until(m, clock, lambda: not m.busy)
        err = [i for k, i in ev_ if k == "error"]
        self.assertEqual(len(err), 1)
        self.assertIn("division by zero", err[0]["text"])
        self.assertNotIn("M30", fc.executed)


if __name__ == "__main__":
    unittest.main()
