"""Job G-code, drill cycles, G52 and M0 messages / pauses (comm/gcode/preprocess.py, extensions)."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.controllers.rts.dialect import gcode_layer as rts_layer  # noqa: E402
from comm.controllers.rts import protocol as P  # noqa: E402
from comm.gcode import GcodeLayer, ModalState, m0_message  # noqa: E402
from comm.gcode.toolpath import build  # noqa: E402
from comm.tests.test_comm import make, run_until  # noqa: E402


def wire(lines, macros=None):
    """[(line, wire text)] the controller would get."""
    p = rts_layer().translate_program(lines, ModalState(), macros=macros)
    assert p.ok, p.errors
    return [(n, a.text) for n, acts in p.steps for a in acts if hasattr(a, "text")]


def texts(lines, macros=None):
    return [t for _n, t in wire(lines, macros)]


def errors(lines, macros=None):
    return [str(e) for e in rts_layer().translate_program(lines, ModalState(), macros=macros).errors]


class DrillCycles(unittest.TestCase):
    def test_g81_modal_holes_and_g98_retract(self):
        out = wire(["G21 G90", "G0 Z5", "G98 G81 X10 Y10 Z-3 R1 F200", "X20", "G80", "G0 X0"])
        self.assertEqual(out, [
            (1, "G21G90"), (2, "G0Z5"),
            (3, "G0X10Y10"), (3, "G0Z1"), (3, "G1Z-3F200"), (3, "G0Z5"),
            (4, "G0X20Y10"), (4, "G0Z1"), (4, "G1Z-3F200"), (4, "G0Z5"),
            (6, "G0X0")])

    def test_g99_retracts_to_r_and_z_goes_up_to_r_first(self):
        out = texts(["G0 Z-1", "G99 G81 X1 Y1 Z-3 R2 F100"])
        self.assertEqual(out, ["G0Z-1", "G0Z2", "G0X1Y1", "G0Z2", "G1Z-3F100", "G0Z2"])

    def test_g82_dwell_and_g85_feed_out(self):
        self.assertEqual(texts(["G0 Z5", "G82 X0 Y0 Z-2 R1 P0.5 F50"])[-3:],
                         ["G1Z-2F50", "G4P0.5", "G0Z5"])
        self.assertEqual(texts(["G0 Z5", "G85 X0 Y0 Z-2 R1 F50"])[-3:],
                         ["G1Z-2F50", "G1Z1F50", "G0Z5"])

    def test_g83_pecks_back_to_r(self):
        out = texts(["G0 Z5", "G83 X0 Y0 Z-2.5 R0 Q1 F60"])
        self.assertEqual(out[3:], ["G1Z-1F60", "G0Z0", "G0Z-0.746", "G1Z-2F60", "G0Z0",
                                   "G0Z-1.746", "G1Z-2.5F60", "G0Z5"])

    def test_g73_chip_break(self):
        out = texts(["G0 Z5", "G73 X0 Y0 Z-2 R0 Q1 F60"])
        self.assertEqual(out[3:], ["G1Z-1F60", "G0Z-0.746", "G1Z-2F60", "G0Z5"])

    def test_inches_and_incremental_with_l(self):
        out = texts(["G20 G90 G0 Z0.5 X0 Y0", "G91 G98 G81 X1 Z-0.3 R-0.4 L2 F10", "G90 G0 X0"])
        self.assertEqual(out, ["G20G90G0Z0.5X0Y0", "G91", "G90",
                               "G0X1Y0", "G0Z0.1", "G1Z-0.2F10", "G0Z0.5",
                               "G0X2Y0", "G0Z0.1", "G1Z-0.2F10", "G0Z0.5", "G91", "G90G0X0"])

    def test_refusals(self):
        self.assertIn("start height isn't known", errors(["G81 X0 Y0 Z-1 R1 F10"])[0])
        self.assertIn("needs a feed rate", errors(["G0 Z5", "G81 X0 Y0 Z-1 R1"])[0])
        self.assertIn("below R", errors(["G0 Z5", "G81 X0 Y0 Z2 R1 F10"])[0])
        self.assertIn("XY plane", errors(["G0 Z5", "G18", "G81 X0 Y0 Z-1 R1 F10"])[0])
        self.assertIn("peck depth Q", errors(["G0 Z5", "G83 X0 Y0 Z-1 R1 F10"])[0])
        self.assertIn("own line", errors(["G0 Z5", "G81 X0 Y0 Z-1 R1 F10 M8"])[0])

    def test_mdi(self):
        layer, st = rts_layer(), ModalState()
        self.assertEqual(layer.translate("G80", st), [])
        with self.assertRaisesRegex(Exception, "not as a single MDI line"):
            layer.translate("G81 X0 Y0 Z-1 R1 F10", st)

    def test_preview_draws_the_holes(self):
        lines = ["G21 G90", "G0 Z5", "G81 X10 Y10 Z-3 R1 F200", "X20", "G80"]
        tp = build(rts_layer().expand(lines), total=len(lines))
        self.assertAlmostEqual(tp.lo[2], -3.0, places=3)
        self.assertEqual(sorted(set(tp.line)), [2, 3, 4])
        self.assertEqual(len(tp.line_seconds), len(lines))
        self.assertGreater(tp.seconds_until(4), tp.seconds_until(3))


class LocalOffset(unittest.TestCase):
    def test_g52_shifts_absolute_moves_only(self):
        out = texts(["G21 G90", "G52 X100 Y-5", "G0 X1 Y1", "G2 X2 Y1 I0.5 J0", "G91 G0 X1",
                     "G90", "G53 G0 Z0", "G52 X0 Y0", "G0 X1"])
        self.assertEqual(out, ["G21G90", "G0X101Y-4", "G2X102Y-4I0.5J0", "G91G0X1", "G90",
                               "G53G0Z0", "G0X1"])

    def test_g52_in_inches_and_with_drill_cycle(self):
        out = texts(["G20 G90", "G52 X1", "G0 Z0.2", "G81 X0.5 Y0 Z-0.1 R0.05 F5", "G80"])
        self.assertIn("G0X1.5Y0", out)

    def test_g10_while_g52_refused(self):
        self.assertIn("G52", errors(["G52 X1", "G10 L20 P0 X0"])[0])


def rot(lines, deg=0.0):
    p = rts_layer().translate_program(lines, ModalState(), rotation=deg)
    return [s.text for s in p.source], [str(e) for e in p.errors]


class Rotation(unittest.TestCase):
    """G68 / G69 and the measured stock rotation (comm/gcode/rotation.py)."""

    def test_stock_rotation_turns_positions_about_x0_y0(self):
        out, err = rot(["G21 G90", "G0 X10 Y0", "G1 X10 Y10 F100", "G0 Z5", "G53 G0 Z0"], 90)
        self.assertEqual(err, [])
        self.assertEqual(out, ["G21 G90", "G0X0Y10", "G1X-10Y10F100", "G0 Z5", "G53 G0 Z0"])

    def test_small_angle_and_a_line_with_only_x_moves_y_too(self):
        out, _ = rot(["G0 X0 Y0", "G1 X300 F500"], 0.412)
        self.assertEqual(out[1], "G1X299.9922Y2.1572F500")

    def test_arc_centre_and_incremental_steps_turn_as_vectors(self):
        out, err = rot(["G0 X10 Y10", "G2 X20 Y10 I5 J0", "G91 G1 X5", "G90"], 90)
        self.assertEqual(err, [])
        self.assertEqual(out[1:3], ["G2X-10Y20I0J5", "G91G1X0Y5"])

    def test_inch_program(self):
        self.assertEqual(rot(["G20", "G0 X1 Y0"], 90)[0], ["G20", "G0X0Y1"])

    def test_g68_in_the_program_about_its_centre_until_g69(self):
        out, err = rot(["G0 X10 Y0", "G68 X10 Y0 R90", "G1 X20 Y0", "G69", "G1 X20 Y0"])
        self.assertEqual(err, [])
        self.assertEqual(out, ["G0 X10 Y0", "G1X10Y10", "G1 X20 Y0"])

    def test_g68_then_stock_rotation_on_top(self):
        out, _ = rot(["G68 X10 Y0 R90", "G0 X20 Y0"], 90)
        self.assertEqual(out, ["G0X-10Y10"])

    def test_g52_offset_is_turned_too(self):
        out, _ = rot(["G52 X5 Y0", "G0 X5 Y0"], 90)
        self.assertEqual(out, ["G0X0Y10"])

    def test_drill_cycle_holes_are_turned(self):
        out, err = rot(["G0 X0 Y0 Z5", "G81 X10 Y0 Z-1 R1 F100", "G80"], 90)
        self.assertEqual(err, [])
        self.assertIn("G0X0Y10", out)

    def test_refused_while_rotated(self):
        self.assertIn("both X and Y", rot(["G0 X1"], 1)[1][0])
        self.assertIn("G18", rot(["G0 X1 Y1", "G18 G2 X2 Z1 I1 K0"], 1)[1][0])
        self.assertIn("G10", rot(["G0 X1 Y1", "G10 L20 P0 X0"], 1)[1][0])
        self.assertIn("R, the angle", rot(["G68 X1"])[1][0])

    def test_no_rotation_leaves_lines_alone(self):
        self.assertEqual(rot(["G0 X1", "G18 G2 X2 Z1 I1 K0"])[0], ["G0 X1", "G18 G2 X2 Z1 I1 K0"])

    def test_preview_follows_the_turned_job(self):
        src = rts_layer().expand(["G0 X0 Y0", "G1 X100 Y0 F500"], rotation=90)
        tp = build(src)
        self.assertAlmostEqual(tp.hi[1], 100, 3)
        self.assertAlmostEqual(tp.hi[0], 0, 3)


class JobGcode(unittest.TestCase):
    MAC = {"start": ["M64 P2"], "tool_before": ["M65 P1"], "tool_after": ["M64 P1"],
           "end": ["G21 G53 G0 Z0"]}

    def test_blocks_go_around_the_file(self):
        out = wire(["G20", "G0 X1", "T2 M6", "G1 X2 F10", "M30"], self.MAC)
        self.assertEqual(out, [(1, "M64P2"), (1, "G20"), (2, "G0X1"), (3, "M65P1"),
                               (3, "T2"), (3, "M6"), (3, "M64P1"),
                               (4, "G1X2F10"), (5, "G21G53G0Z0"), (5, "G20"), (5, "M30")])

    def test_end_block_after_last_line_without_m30(self):
        self.assertEqual(texts(["G0 X1"], {"end": ["M65 P2"]}), ["G0X1", "M65P2"])

    def test_modes_put_back_after_a_block(self):
        out = texts(["G20 G90", "M6", "G0 X1"], {"tool_after": ["G21 G91", "G0 Z5"]})
        self.assertEqual(out[out.index("M6") + 1:], ["G21G91", "G0Z5", "G20G90", "G0X1"])

    def test_errors_name_the_block(self):
        e = errors(["G0 X1"], {"start": ["G0 X1", "G41"]})
        self.assertEqual(len(e), 1)
        self.assertIn("Start G-code line 2", e[0])

    def test_no_macros_no_change(self):
        lines = ["G21", "G0 X1", "M6", "M30"]
        self.assertEqual(texts(lines, {}), texts(lines))


class M0(unittest.TestCase):
    def test_messages(self):
        self.assertEqual(m0_message("MSG, flip the board"), "flip the board")
        self.assertEqual(m0_message("msg,x"), "x")
        self.assertEqual(m0_message("change clamps"), "change clamps")
        p = rts_layer().translate_program(["(Flip the part)", "M0", "M00 (MSG, again)", "G0 X1",
                                            "M0"], ModalState())
        self.assertEqual(p.messages, {2: "Flip the part", 3: "again", 5: ""})

    def test_program_waits_at_m0_until_resume(self):
        m, fc, clock, ev = make(nack_every=2)
        prog = ["G21", "G0 X1", "M0 (MSG, Turn the board over)"] + ["G1 X%d F500" % i for i in range(8)] + ["M30"]
        m.run(prog)
        run_until(m, clock, lambda: m.m0_pause is not None)
        self.assertEqual(m.m0_pause, (3, "Turn the board over"))
        self.assertIn(("m0_pause", {"line": 3, "message": "Turn the board over"}), ev)
        for _ in range(100):                     # waits: nothing after the M0 runs on its own
            clock.t += 0.02
            m.poll()
        self.assertEqual(fc.executed[-1], "M0")
        self.assertTrue(m.busy)
        m.resume()
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.executed[-1], "M30")
        self.assertEqual(ev[-1], ("done", {"job": "program"}))

    def test_two_m0s(self):
        m, fc, clock, ev = make()
        m.run(["M0", "G0 X1", "M0", "G0 X2"])
        run_until(m, clock, lambda: m.m0_pause is not None)
        self.assertEqual(m.m0_pause[0], 1)
        m.resume()
        run_until(m, clock, lambda: m.m0_pause is not None)
        self.assertEqual(m.m0_pause[0], 3)
        self.assertEqual(fc.executed, ["M0", "G0X1", "M0"])
        m.resume()
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.executed[-1], "G0X2")

    def test_abort_while_paused(self):
        m, fc, clock, ev = make()
        m.run(["M0", "G0 X1"])
        run_until(m, clock, lambda: m.m0_pause is not None)
        m.abort()
        self.assertIsNone(m.m0_pause)
        self.assertFalse(m.busy)


class SpindleLoad(unittest.TestCase):
    def test_decode(self):
        self.assertEqual(P.decode_spindle_load(struct.pack(">Hh", 18000, -425)), 42.5)
        self.assertIsNone(P.decode_spindle_load(b"\x46\x50"))

    def test_machine_reads_it(self):
        m, fc, clock, _ = make()
        fc.spindle_load = 37.5
        fc.write(P.request_spindle_current())       # the real one pushes 0xD3 unasked
        m.poll()
        self.assertEqual(m.spindle["load"], 37.5)


if __name__ == "__main__":
    unittest.main(verbosity=1)
