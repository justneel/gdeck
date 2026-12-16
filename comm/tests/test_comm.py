#!/usr/bin/env python3
"""Headless tests for the communication layer: python3 comm/tests/test_comm.py"""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from comm.controllers.rts.dialect import gcode_layer as rts_layer  # noqa: E402
from comm.controllers.rts import protocol as P                               # noqa: E402
from comm.controllers.rts.fake import FakeController                         # noqa: E402
from comm.gcode import GcodeError, GcodeLayer, ModalState, parse   # noqa: E402
from comm.controllers.rts import dialect
from comm.gcode import extensions                   # noqa: E402
from comm.gcode.actions import Command, Line, Sync           # noqa: E402
from comm.controllers.rts.machine import Machine                             # noqa: E402


class Protocol(unittest.TestCase):
    def test_frames_match_rtsx(self):
        self.assertEqual(P.ident(), bytes([1, 5, 0, 1, 0xFF]))
        # docs/protocol.md example: set Z to 15.0 mm
        self.assertEqual(P.set_axis_position(2, 15.0).hex(" "), "01 0a 00 13 02 00 00 70 41 ff")
        self.assertEqual(P.mdi("G53G0Z0"), b"\x01\x0d\x00\x40>G53G0Z0\xff")

    def test_reader_resyncs(self):
        r = P.FrameReader()
        good = bytes([1, 5, 0xA1, 65, 0xFF])
        out = r.feed(b"\x00\x01\x02junk" + good[:3])
        self.assertEqual(out, [])
        self.assertEqual(r.feed(good[3:] + good), [(0xA1, b"A"), (0xA1, b"A")])

    def test_status_lite(self):
        data = bytes([1, 1]) + struct.pack("<4f", 1, 2, 3, 4) + struct.pack("<2f", 5, 6) + b"\x01"
        st = P.decode_status_lite(data)
        self.assertEqual(st["state"], P.MachState.IDLE)
        self.assertEqual(st["mpos"], (1, 2, 3, 4))
        self.assertTrue(st["spindle_on"])

    def test_status_lite_from_capture(self):
        # Real payloads, USB capture 2026-11-16 (docs/protocol.md "Seen in a USB capture").
        seek = bytes.fromhex("0805 00000000 00000000 3d0ae7bf 00000000 00c02845 0020ee45 00")
        st = P.decode_status_lite(seek)                       # Z homing seek (0x20)
        self.assertEqual((st["state"], st["sysmode"]), (P.MachState.SYSTEM_CTRL, P.SysMode.JOG_DISTANCE))
        self.assertAlmostEqual(st["mpos"][2], -1.805, places=3)
        self.assertEqual(st["feed"], 2700.0)
        jog = bytes.fromhex("0806 e3a51b3f 8fc2753d" + "00" * 8 + "00004843 00004843 00")
        self.assertEqual(P.decode_status_lite(jog)["sysmode"], P.SysMode.JOG_SPEED)   # joystick (0x21)
        homing = bytes([8, 1]) + bytes(25)                    # right after 0x0A 01
        self.assertEqual(P.decode_status_lite(homing)["sysmode"], P.SysMode.HOMING)
        self.assertEqual(int(P.SysMode.HOMING), int(P.SystemMode.HOMING))
        estop = bytes([10, 0]) + bytes(25)
        st = P.decode_status_lite(estop)
        self.assertEqual((st["state"], st["sysmode"]), (P.MachState.ESTOP, P.SysMode.IDLE))


class Parse(unittest.TestCase):
    def test_words_comments(self):
        b = parse("n10 g1 x1.5 (move) y-2 f300 ; trailing")
        self.assertEqual(b.codes, ["G1"])
        self.assertEqual(b.words, {"X": 1.5, "Y": -2.0, "F": 300.0})
        self.assertEqual(b.clean, "G1X1.5Y-2F300")
        self.assertEqual(b.comment, "trailing move")

    def test_decimal_codes(self):
        self.assertEqual(parse("G38.2 Z-10").codes, ["G38.2"])
        self.assertEqual(parse("G59.1").codes, ["G59.1"])

    def test_errors(self):
        for bad in ["G1 X1 X2", "G1 (open", "#1=2", "G1 X[1+2]", "O100 sub", "G1 Q?"]:
            with self.assertRaises(GcodeError, msg=bad):
                parse(bad)

    def test_brackets_inside_comments(self):
        """Fusion: "(ROUGHING OUT RECESS (3))" ran on stock RTS-X (owner's bowl file, 2026-11-24)."""
        b = parse("(ROUGHING OUT RECESS (3))")
        self.assertTrue(b.empty)
        self.assertEqual(b.comment, "ROUGHING OUT RECESS (3)")
        b = parse("G0 X1 (a (b) c) Y2")
        self.assertEqual((b.codes, b.words), (["G0"], {"X": 1.0, "Y": 2.0}))
        with self.assertRaises(GcodeError):
            parse("(open (inner)")

    def test_empty(self):
        self.assertTrue(parse("(just a comment)").empty)
        self.assertTrue(parse("%").empty)


class Layer(unittest.TestCase):
    def setUp(self):
        self.g = rts_layer()

    def test_native_passthrough(self):
        st = ModalState()
        self.assertEqual(self.g.translate("g0 x10 (c)", st), [Line("G0X10")])
        self.g.translate("G20 G91 G55", st)
        self.assertEqual((st.units, st.distance, st.wcs), ("in", "inc", 1))

    def test_unsupported_is_rejected_not_sent(self):
        with self.assertRaisesRegex(GcodeError, "G38.2 not supported"):
            self.g.translate("G38.2 Z-10 F100", ModalState())
        with self.assertRaisesRegex(GcodeError, "word Q"):
            self.g.translate("G1 X1 Q3", ModalState())

    def test_g10_l20_active_wcs_mm(self):
        acts = self.g.translate("G10 L20 P0 X0 Z1.5", ModalState())
        self.assertIsInstance(acts[0], Sync)
        self.assertEqual([a.build(None) for a in acts[1:]],
                         [P.set_axis_position(0, 0.0), P.set_axis_position(2, 1.5)])
        self.assertTrue(acts[-1].refresh_offsets)

    def test_g10_l20_inches(self):
        st = ModalState(units="in")
        acts = self.g.translate("G10 L20 P1 Y1", st)     # P1 = G54 = active
        self.assertEqual(acts[1].build(None), P.set_axis_position(1, 25.4))

    def test_g10_l20_other_wcs_uses_mpos(self):
        acts = self.g.translate("G10 L20 P2 X5", ModalState())   # G55, G54 active

        class RT:
            mpos_mm = (100.0, 0, 0, 0)
        self.assertEqual(acts[1].build(RT), P.set_work_offset(1, 0, 95.0))

    def test_g10_l20_other_wcs_z_subtracts_tool_offset(self):
        acts = self.g.translate("G10 L20 P2 Z0", ModalState())

        class RT:
            mpos_mm = (0, 0, -134.35, 0)
            tool_offset_mm = 35.865
        frame = acts[1].build(RT)
        self.assertEqual(frame, P.set_work_offset(1, 2, -134.35 - 35.865))

    def test_g10_l2(self):
        acts = self.g.translate("G10 L2 P3 X-12.5 A90", ModalState(units="in"))
        self.assertEqual([a.build(None) for a in acts[1:]],
                         [P.set_work_offset(2, 0, -12.5 * 25.4), P.set_work_offset(2, 3, 90.0)])

    def test_g10_errors(self):
        for bad in ["G10 L1 P1 Z5", "G10 L20 X0", "G10 L20 P7 X0", "G10 L20 P1",
                    "G10 L20 P1 X0 G0", "G10 L20 P1 X0 F100"]:
            with self.assertRaises(GcodeError, msg=bad):
                self.g.translate(bad, ModalState())

    def test_program_preflight_collects_all_errors(self):
        prog = self.g.translate_program(["G21", "G38.2 Z-5", "G1 X1 F100", "G1 X1 X2"], ModalState())
        self.assertEqual([e.line_no for e in prog.errors], [2, 4])
        self.assertIn("line 2", str(prog.errors[0]))

    def test_program_state_is_simulated(self):
        st = ModalState()
        prog = self.g.translate_program(["G20", "G10 L2 P1 X1"], st)
        self.assertEqual(st.units, "mm")                     # caller's state untouched
        self.assertEqual(prog.end_state.units, "in")
        self.assertEqual(prog.steps[1][1][1].build(None), P.set_work_offset(0, 0, 25.4))


class NativeWins(unittest.TestCase):
    """The removal rule: once firmware does a code natively, the extension stops being used."""

    def test_extension_switches_off_when_native(self):
        from comm.gcode.dialect import Dialect
        base = dialect.load("1.6.3")
        self.assertIn("G10", extensions.for_dialect(base, dialect.EXTENSIONS))
        newer = Dialect("9.9", base.native | {"G10"}, base.words | {"L"}, 127, 6)
        self.assertNotIn("G10", extensions.for_dialect(newer, dialect.EXTENSIONS))
        acts = GcodeLayer(newer, dialect.EXTENSIONS).translate("G10 L20 P0 X0", ModalState())
        self.assertEqual(acts, [Line("G10L20P0X0")])

    def test_every_extension_follows_contract(self):
        for ext in extensions.load_all() + dialect.EXTENSIONS:
            self.assertTrue(ext.CLAIMS and callable(ext.translate) and ext.__doc__, ext.__name__)

    def test_describe(self):
        self.assertEqual(rts_layer().describe(),
                         {"firmware": "1.6.3", "extensions": {
                             "canned_cycles": ["G73", "G80", "G81", "G82", "G83", "G85", "G89",
                                               "G98", "G99"],
                             "g10_offsets": ["G10"], "g52_local_offset": ["G52"],
                         "g68_rotation": ["G68", "G69"]}})


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def make(**kw):
    fc, clock, events = FakeController(**kw), Clock(), []
    m = Machine(fc, clock=clock, on_event=lambda k, **i: events.append((k, i)))
    m.start()
    m.poll()
    return m, fc, clock, events


def run_until(m, clock, cond, limit=500):
    for _ in range(limit):
        if cond():
            return
        clock.t += 0.02
        m.poll()
    raise AssertionError("timed out")


class MachineTests(unittest.TestCase):
    # ---- set-up on connect (what RTS-X pushes; USB capture 2026-11-16)

    OWNER = {"probe_speed": 1000.0, "probe_dimensions": [54.0, 54.0, 15.0], "toolchange_mode": 0,
             "spindle_mode": 2, "spindle_delay": 0, "pwm_frequency": 1000, "pwm_max": 1000,
             "axis_reversed": [False, True, True, False],
             "axis_resolution": [125.0, 200.0, 200.0, 38.889],
             "axis_velocity": [15240.0, 9525.0, 7620.0, 21600.0],
             "axis_acceleration": [1800000.0, 1800000.0, 1800000.0, 750000.0],
             "axis_min_travel": [0.0, 0.0, 0.0, -720.0], "axis_max_travel": [816.0, 816.0, -160.0, 720.0],
             "axis_home_position": [0.0] * 4, "rotary_enable": False, "input_inverted": 0}
    # (number, axis, raw 4 value bytes) exactly as RTS-X sent them to the owner's controller.
    CAPTURED = [(23, 0, "00007a44"), (6, 0, "00005842"), (7, 0, "00005842"), (8, 0, "00007041"),
                (16, 0, "00000000"), (14, 0, "02000000"), (15, 0, "00000000"), (20, 0, "e8030000"),
                (21, 0, "e8030000"), (3, 0, "00000000"), (3, 1, "01000000"), (3, 2, "01000000"),
                (3, 3, "00000000"), (11, 0, "0000fa42"), (11, 1, "00004843"), (11, 2, "00004843"),
                (11, 3, "568e1b42"), (4, 0, "00206e46"), (4, 1, "00d41446"), (4, 2, "0020ee45"),
                (4, 3, "00c0a846"), (5, 0, "00badb49"), (5, 1, "00badb49"), (5, 2, "00badb49"),
                (5, 3, "001b3749"), (9, 0, "00000000"), (9, 1, "00000000"), (9, 2, "00000000"),
                (9, 3, "000034c4"), (10, 0, "00004c44"), (10, 1, "00004c44"), (10, 2, "000020c3"),
                (10, 3, "00003444"), (13, 0, "00000000"), (13, 1, "00000000"), (13, 2, "00000000"),
                (13, 3, "00000000"), (22, 0, "00000000"), (28, 0, "00000000")]

    def test_connect_settings_match_rtsx_byte_for_byte(self):
        from comm.controllers.rts import settings as S
        got = [P.modify_setting(n, a, v) for n, a, v in S.connect_settings(self.OWNER)]
        want = [P.frame(0x82, bytes([n, a]) + bytes.fromhex(h)) for n, a, h in self.CAPTURED]
        self.assertEqual(got, want)

    def test_setup_is_sent_on_ident_and_blocks_motion_until_then(self):
        fc, clock, ev = FakeController(), Clock(), []
        m = Machine(fc, clock=clock, on_event=lambda k, **i: ev.append((k, i)))
        frames = [P.modify_setting(11, 1, 200.0), P.set_tool_offset(35.29), P.set_spindle_offset(158.04)]
        m.set_up_on_connect(frames)                  # the fake starts with offsets 0, like a fresh controller
        m.start()
        self.assertTrue(m.setup_pending)
        with self.assertRaises(RuntimeError):
            m.jog_by(1, 0, 0, 0, 0)
        self.assertEqual(fc.sent(0x82) + fc.sent(0x52), [])    # nothing before IDENT is answered
        m.poll()                                     # IDENT reply arrives
        self.assertFalse(m.setup_pending)
        ops = [op for op, _ in fc.rx]
        self.assertLess(ops.index(0x01), ops.index(0x82))
        self.assertEqual(fc.sent(0x82), [bytes([11, 1]) + struct.pack("<f", 200.0)])
        run_until(m, clock, lambda: m.tool_offset is not None and m.spindle_offset is not None)
        self.assertAlmostEqual(m.tool_offset, 35.29, places=4)
        self.assertAlmostEqual(m.spindle_offset, 158.04, places=4)
        self.assertNotIn(("tool_offset", {"mm": 0.0}), ev)  # the stale 0 was never reported
        self.assertIn(("controller_setup", {"frames": 3}), ev)
        m.jog_by(1, 0, 0, 0, 0)                      # now allowed

    # ---- polling (real RTS-2 fw 1.6.3 on the owner's machine, 2026-11-23)

    def test_idle_polling_never_sends_requests_the_controller_rejects(self):
        fc, clock, ev = FakeController(), Clock(), []
        m = Machine(fc, clock=clock, on_event=lambda k, **i: ev.append((k, i)))
        m.set_up_on_connect([P.modify_setting(11, 1, 200.0), P.set_tool_offset(35.86),
                             P.set_spindle_offset(158.04)])
        m.start()
        for _ in range(300):                         # 6 s idle
            clock.t += 0.02
            m.poll()
        self.assertNotIn(0xB1, fc.opcodes())         # both answered with "unsupported command" (253)
        self.assertNotIn(0xDA, fc.opcodes())
        self.assertAlmostEqual(m.spindle_offset, 158.04, places=4)   # from the 0x77 echo
        self.assertFalse([e for e in ev if e[0] == "error"], ev)

    def test_overrides_follow_pushed_replies(self):
        m, fc, clock, ev = make()
        m.feed_override_up()
        m.spindle_override_down()
        run_until(m, clock, lambda: m.overrides == (110, 90))
        m.reset_overrides()
        self.assertEqual(m.overrides, (100, 100))

    def test_connect_leaves_a_stale_system_mode(self):
        fc, clock, ev = FakeController(), Clock(), []
        fc.state, fc.sysmode = P.MachState.SYSTEM_CTRL, P.SysMode.JOG_DISTANCE
        m = Machine(fc, clock=clock, on_event=lambda k, **i: ev.append((k, i)))
        m.start()
        run_until(m, clock, lambda: m.status["state"] is not None)
        self.assertIn(0x0B, fc.opcodes())

    # ---- motor errors (stock RTS-X after an X crash, USB capture 2026-11-23)

    def test_driver_alarm_without_a_state_change_is_still_reported(self):
        # Owner, 2026-12-14: a loose Y plug lit the driver's red light, the controller stayed
        # IDLE and pushed nothing. The slow poll asks for the mask, so it still shows.
        m, fc, clock, ev = make()
        run_until(m, clock, lambda: m.status["state"] is not None)
        fc.motor_errors = 1 << 1                     # Y1, silently
        run_until(m, clock, lambda: m.motor_errors and m.motor_errors[1])
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertIn(("motor_errors", {"errors": (False, True, False, False, False)}), ev)

    def test_motor_error_reported_and_reset_like_rtsx(self):
        m, fc, clock, ev = make()
        fc.homed = [True, True, True, False]
        fc.crash(0)                                  # X
        run_until(m, clock, lambda: m.status["state"] == P.MachState.MOTOR_ERROR)
        self.assertEqual(list(m.motor_errors), [True, False, False, False, False])
        self.assertIn(("motor_errors", {"errors": (True, False, False, False, False)}), ev)
        m.reset_motor(0)
        self.assertEqual(fc.sent(0x07), [b"\x00"])
        run_until(m, clock, lambda: m.status["state"] == P.MachState.IDLE)
        self.assertFalse(any(m.motor_errors))
        self.assertEqual(fc.homed, [False] * 4)      # must home again

    def test_reset_all_motors_sends_one_reset_per_motor(self):
        m, fc, clock, ev = make()
        fc.crash(0)
        fc.crash(3)
        run_until(m, clock, lambda: m.status["state"] == P.MachState.MOTOR_ERROR)
        m.reset_motors([0, 3])
        self.assertEqual(fc.sent(0x07), [b"\x00", b"\x03"])
        run_until(m, clock, lambda: m.status["state"] == P.MachState.IDLE)
        self.assertFalse(any(m.motor_errors))

    # ---- E-stop (RTS-X: cycle stop + abort on ESTOP; + '>G5x' when back to IDLE)

    def test_estop_stops_the_job_and_recovery_reselects_wcs(self):
        m, fc, clock, ev = make()
        m.modal.wcs = 1                                 # G55 active
        m.run(["G1 X10 F100"] * 50)
        run_until(m, clock, lambda: m.job is not None and fc.buffer)
        fc.rx.clear()
        fc.state = P.MachState.ESTOP
        run_until(m, clock, lambda: m.job is None)
        ops = [op for op, _ in fc.rx]
        self.assertIn(0x05, ops)
        self.assertIn(0x03, ops)
        self.assertIn(("estop", {}), ev)
        self.assertIn(("aborted", {}), ev)
        fc.rx.clear()
        fc.state = P.MachState.IDLE                     # E-stop released
        run_until(m, clock, lambda: fc.sent(0x40))
        self.assertEqual(fc.sent(0x40), [b">G55"])
        ops = [op for op, _ in fc.rx]
        self.assertLess(ops.index(0x05), ops.index(0x40))
        self.assertLess(ops.index(0x03), ops.index(0x40))
        self.assertIn(("recovered", {"previous": P.MachState.ESTOP}), ev)

    def test_spindle_error_to_idle_at_power_on_resyncs_like_rtsx(self):
        m, fc, clock, ev = make()
        fc.state = P.MachState.SPINDLE_ERROR             # state 20 until the VFD answers
        run_until(m, clock, lambda: m.status["state"] == P.MachState.SPINDLE_ERROR)
        fc.rx.clear()
        fc.state = P.MachState.IDLE
        run_until(m, clock, lambda: fc.sent(0x40))
        self.assertEqual(fc.sent(0x40), [b">G54"])

    # ---- pre-buffering (RTS-X: lines until the first NACK, then Cycle Start)

    def test_cycle_start_after_buffer_full(self):
        m, fc, clock, _ = make()
        m.run(["G1 X%d F500" % i for i in range(300)])
        run_until(m, clock, lambda: fc.sent(0x06))
        ops = [op for op, _ in fc.rx]
        before = ops[:ops.index(0x06)].count(0x41)
        self.assertEqual(before, fc.capacity + 1)       # 80 accepted + the NACKed one
        run_until(m, clock, lambda: m.job is None, limit=5000)
        self.assertEqual(len(fc.executed), 300)

    def test_short_program_starts_when_lines_run_out(self):
        m, fc, clock, _ = make()
        m.run(["G1 X%d F500" % i for i in range(10)])
        run_until(m, clock, lambda: fc.sent(0x06))
        ops = [op for op, _ in fc.rx]
        self.assertEqual(ops[:ops.index(0x06)].count(0x41), 10)

    def test_motion_block_refuses_motion(self):
        m, fc, clock, _ = make()
        m.motion_block = "settings not loaded"
        for call in (lambda: m.jog_by(1, 0, 0, 0, 0), lambda: m.mdi("G0 X1"), lambda: m.home("X")):
            with self.assertRaises(RuntimeError) as cm:
                call()
            self.assertIn("settings not loaded", str(cm.exception))

    # ---- step jogs (USB capture 2026-11-16: the controller ignores a step sent before it's IDLE)

    def test_fake_drops_a_step_sent_while_moving(self):
        fc = FakeController()
        fc.write(P.jog_distance(10, 0, 0, 0, 0))
        fc.write(P.jog_distance(10, 0, 0, 0, 0))      # too early: ignored, no reply
        for _ in range(5):
            fc.write(P.request_status_lite())
        self.assertEqual(fc.mpos[0], 10.0)

    def test_quick_steps_are_queued_not_lost(self):
        m, fc, clock, ev = make()
        for _ in range(7):
            m.jog_by(10, 0, 0, 0, 0)                  # seven quick taps, as in the capture
        self.assertEqual(len(fc.sent(0x20)), 1)
        self.assertEqual(m.steps_pending, 7)
        run_until(m, clock, lambda: m.steps_pending == 0)
        # the six taps made while the first step moved go out as one 60 mm move (one stop, not six)
        self.assertEqual([struct.unpack("<5f", p)[0] for p in fc.sent(0x20)], [10.0, 60.0])
        self.assertAlmostEqual(fc.mpos[0], 70.0)
        self.assertIn(("steps_done", {}), ev)

    def test_next_step_goes_out_right_after_the_stop(self):
        """Owner: a quick double tap halted between moves. On STEPPERS_STOPPED with steps waiting,
        status is requested at once instead of at the next 100 ms poll."""
        m, fc, clock, _ = make()
        m.jog_by(10, 0, 0, 0, 0)
        m.jog_by(10, 0, 0, 0, 0)
        n = len(fc.rx)
        run_until(m, clock, lambda: len(fc.sent(0x20)) == 2)
        ops = [op for op, _ in fc.rx[n:]]
        i = len(ops) - 1 - ops[::-1].index(0x20)
        self.assertIn(0xB0, ops[max(0, i - 2):i])     # a status request right before the send

    def test_diagonal_and_long_steps_queue(self):
        m, fc, clock, _ = make()
        m.jog_by(100, 0, 0, 0, 0)                     # several polls of motion
        m.jog_by(5, -5, 0, 0, 0)
        run_until(m, clock, lambda: m.steps_pending == 0)
        self.assertEqual((fc.mpos[0], fc.mpos[1]), (105.0, -5.0))

    def test_stop_clears_queued_steps(self):
        m, fc, clock, _ = make()
        for _ in range(5):
            m.jog_by(0, 0, 1, 0, 0)
        m.jog_stop()                                  # Stop: the moving step finishes, no more
        run_until(m, clock, lambda: m.steps_pending == 0)
        self.assertEqual(len(fc.sent(0x20)), 1)
        self.assertAlmostEqual(fc.mpos[2], 1.0)

    def test_step_queue_is_bounded(self):
        m, fc, clock, _ = make()
        m.jog_by(1, 0, 0, 0, 0)
        for _ in range(20):
            m.jog_by(1, 0, 0, 0, 0)
        with self.assertRaises(RuntimeError):
            m.jog_by(1, 0, 0, 0, 0)

    def test_step_that_never_moves_does_not_block(self):
        m, fc, clock, _ = make()
        fc.state = P.MachState.SPINDLE_ERROR          # manual motion allowed, but the fake won't step
        m.poll()
        clock.t += 0.2
        m.poll()
        m.jog_by(1, 0, 0, 0, 0)
        m.jog_by(1, 0, 0, 0, 0)
        fc.state = P.MachState.IDLE
        run_until(m, clock, lambda: m.steps_pending == 0)
        self.assertEqual(len(fc.sent(0x20)), 2)       # first counted done after STEP_NO_MOTION_S

    def test_mdi_native(self):
        m, fc, clock, ev = make()
        m.mdi("g53 g0 z0")
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.sent(0x40), [b">G53G0Z0"])
        self.assertEqual(ev[-1], ("done", {"job": "mdi"}))

    def test_mdi_zero_axis_is_gcode_to_opcode(self):
        m, fc, clock, _ = make()
        m.mdi("G10 L20 P0 X0")
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.sent(0x40), [])                 # never reaches the controller as text
        self.assertEqual(fc.sent(0x13), [bytes([0]) + struct.pack("<f", 0.0)])
        self.assertIn(0x17, fc.opcodes())                    # offsets refreshed

    def test_mdi_rejects_unsupported_without_sending(self):
        m, fc, clock, _ = make()
        before = len(fc.rx)
        with self.assertRaises(GcodeError):
            m.mdi("G38.2 Z-10")
        self.assertEqual(len(fc.rx), before)
        self.assertFalse(m.busy)

    def test_program_streams_and_finishes(self):
        m, fc, clock, ev = make(nack_every=3)
        prog = ["%", "G21 G90", "(roughing)", "G0 Z5"] + [f"G1 X{i} F500" for i in range(20)] + ["M30"]
        m.run(prog)
        run_until(m, clock, lambda: not m.busy)
        native = [parse(l).clean for l in prog if not parse(l).empty]
        self.assertEqual(fc.executed, native)               # every line once, in order, NACKs resent
        self.assertIn(0x06, fc.opcodes())
        self.assertEqual(ev[-1], ("done", {"job": "program"}))

    def test_strip_codes(self):
        from comm.gcode import strip_codes
        sk = {"M3", "M4", "M8", "M9"}
        self.assertEqual(strip_codes("M3 S12000 G1 X10", sk), "S12000G1X10")
        self.assertEqual(strip_codes("M8", sk), "")
        self.assertEqual(strip_codes("M30", sk), "M30")           # not M3
        self.assertEqual(strip_codes("M03 S100 (spindle)", sk), "S100")
        self.assertEqual(strip_codes("G0 X1", sk), "G0 X1")       # untouched lines stay as they are

    def test_debug_skip_leaves_spindle_and_coolant_out(self):
        """Setup > Debug: keep the spindle off / ignore M8 M9 (owner, 2026-11-24)."""
        m, fc, clock, ev = make()
        prog = ["G21", "M3 S12000", "M8", "G1 X5 F500", "M9", "M5", "M30"]
        m.run(prog, skip={"M3", "M4", "M8", "M9"})
        run_until(m, clock, lambda: not m.busy)
        self.assertEqual(fc.executed, ["G21", "S12000", "G1X5F500", "M5", "M30"])

    def test_program_with_g10_waits_for_motion(self):
        m, fc, clock, _ = make()
        m.run(["G0 X10", "G0 Y10", "G10 L20 P0 X0 Y0", "G0 X5"])
        run_until(m, clock, lambda: not m.busy)
        ops = fc.opcodes()
        i13 = ops.index(0x13)
        # both moves were executed by the controller before the offset changed
        idx_exec = [i for i, (op, _) in enumerate(fc.rx) if op == 0xB0]
        self.assertTrue(any(i < i13 for i in idx_exec))
        self.assertEqual(fc.executed, ["G0X10", "G0Y10", "G0X5"])
        lines_before = [p for op, p in fc.rx[:i13] if op == 0x41]
        self.assertEqual(lines_before, [b"N1G0X10", b"N2G0Y10"])
        self.assertEqual(ops.count(0x06), 2)                 # cycle start before and after the sync

    def test_program_with_errors_sends_nothing(self):
        m, fc, clock, _ = make()
        before = len(fc.rx)
        with self.assertRaisesRegex(GcodeError, "line 2"):
            m.run(["G0 X1", "G41 D1", "G0 X2"])
        self.assertEqual(len(fc.rx), before)

    def test_busy_and_not_ready(self):
        m, fc, clock, _ = make()
        m.run(["G0 X1"])
        with self.assertRaises(RuntimeError):
            m.mdi("G0 X2")
        m.abort()
        self.assertFalse(m.busy)
        fc.state = P.MachState.ESTOP
        clock.t += 1
        m.poll()
        m.poll()
        with self.assertRaisesRegex(RuntimeError, "not ready"):
            m.mdi("G0 X2")

    def test_abort_sends_cycle_stop_then_abort(self):
        # RTS-X cancels with 0x05 + 0x03; a bare 0x03 did nothing during the spindle spin-up.
        m, fc, clock, _ = make()
        m.run(["G0 X1"])
        before = len(fc.rx)
        m.abort()
        self.assertEqual([op for op, _ in fc.rx[before:]][:2], [0x05, 0x03])

    def test_controller_error_stops_job(self):
        m, fc, clock, ev = make()
        m.run(["G0 X1", "G0 X2"])
        m.poll()                                             # line 1 goes out
        fc.out.clear()
        fc._reply(P.Reply.ERROR_CODE, bytes([6]))
        m.poll()
        self.assertFalse(m.busy)
        self.assertIn(("error", {"code": 6, "text": "unsupported G-code", "line": 1, "jog": False}), ev)

    def test_realtime_controls_bypass_gcode(self):
        m, fc, clock, _ = make()
        m.jog_increment("Z", -1.0, 500)
        m.feed_hold()
        m.cycle_start()
        m.home("X")
        self.assertEqual(fc.sent(0x20), [struct.pack("<5f", 0, 0, -1, 0, 500)])
        self.assertEqual(fc.sent(0x10), [b"\x00"])
        self.assertEqual(fc.sent(0x40) + fc.sent(0x41), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
