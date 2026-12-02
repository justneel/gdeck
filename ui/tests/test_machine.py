#!/usr/bin/env python3
"""Headless tests for the Machine (home) screen's logic: python3 ui/tests/test_machine.py

Runs MachinePanel against comm.controllers.rts.fake.FakeController and checks what goes on the wire.
"""
import os
import struct
import sys
import tempfile
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, ROOT)

from comm.controllers.rts import protocol as P                       # noqa: E402
from comm.controllers.rts.fake import FakeController                 # noqa: E402
from comm.controllers.rts.machine import Machine                     # noqa: E402
from ui.machine.logic import JOG_LOCKED_JOB, MachinePanel, motor_error_rows   # noqa: E402
from ui.settings.store import Store                     # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


class Rig:
    """A fake controller, a Machine on it, a panel, and a way to let time pass."""

    def __init__(self, homed=False, connected=True, **store):
        self.fake = FakeController()
        self.clock = Clock()
        self.panel_events = []
        self.machine = Machine(self.fake, clock=self.clock, on_event=self._event) if connected \
            else None
        self.store = Store(tempfile.mkdtemp(prefix="gdeck-machine-"), rtsx_conf="/nonexistent")
        for k, v in store.items():
            self.store.set(k, v)
        self.panel = MachinePanel(lambda: self.machine, self.store)
        if self.machine:
            self.machine.start()
            if homed:
                self.fake.homed = [True] * 4
            self.run()

    def _event(self, kind, **info):
        self.panel_events.append(kind)
        self.panel.on_event(kind, **info)

    def run(self, steps=12):
        for _ in range(steps):
            self.clock.t += 0.1
            self.machine.poll()

    def sent(self, op):
        return self.fake.sent(op)

    def clear(self):
        self.fake.rx.clear()


class Decoders(unittest.TestCase):
    def test_motor_error_rows_like_rtsx_dialog(self):
        rows = motor_error_rows((True, False, False, True, False))
        self.assertEqual(rows, [("X", 0, True), ("Y1", 1, False), ("Y2", 2, False), ("Z", 3, True)])
        self.assertEqual([r[0] for r in motor_error_rows((False,) * 4 + (True,))][-1], "A")
        self.assertEqual(len(motor_error_rows(None, rotary=True)), 5)

    def test_homed_offsets_units_wcs(self):
        self.assertEqual(P.decode_homed(bytes([1, 0, 1, 0])), (True, False, True, False))
        self.assertIsNone(P.decode_homed(b"\x01"))
        self.assertEqual(P.decode_wcs_offsets(struct.pack("<4f", 1, 2, 3, 4)), (1, 2, 3, 4))
        self.assertIsNone(P.decode_wcs_offsets(b"\x00" * 8))
        self.assertEqual(P.decode_units(b"\x00"), "mm")
        self.assertEqual(P.decode_units(b"\x01"), "in")
        self.assertEqual(P.decode_current_wcs(b"\x02"), 2)
        self.assertIsNone(P.decode_current_wcs(b"\xff"))

    def test_jog_speed_frame(self):
        fr = P.set_jog_speed(1500.0)
        self.assertEqual(fr[3], 0x24)
        self.assertEqual(struct.unpack("<f", fr[4:8])[0], 1500.0)


class Readiness(unittest.TestCase):
    def test_not_connected(self):
        v = Rig(connected=False).panel.view()
        self.assertEqual(v.state, "Not connected")
        self.assertFalse(v.ready)
        self.assertEqual([c.ok for c in v.checks], [False])
        self.assertFalse(v.can_move)
        self.assertFalse(v.can_jog)
        self.assertEqual(v.rows[0].work, "-")

    def test_unhomed_shows_question_marks_and_blocks_moves(self):
        rig = Rig()
        v = rig.panel.view()
        self.assertEqual(v.state, "Not homed")
        self.assertEqual(v.tone, "warn")
        self.assertFalse(v.blink)
        self.assertEqual([c.title for c in v.checks if not c.ok], ["Machine homed"])
        self.assertEqual([r.work for r in v.rows], ["?", "?", "?"])
        self.assertEqual(v.rows[0].machine, "0.000")
        self.assertFalse(v.can_move)
        self.assertEqual(rig.panel.zero("X"), "Home first")
        self.assertEqual(rig.sent(0x13), [])
        self.assertTrue(v.can_jog)                       # jogging allowed, any speed
        self.assertIn("soft limits", v.jog_note)

    def test_homed_is_ready(self):
        rig = Rig(homed=True)
        v = rig.panel.view()
        self.assertTrue(v.ready)
        self.assertEqual(v.state, "Ready")
        self.assertEqual(v.tone, "ready")
        self.assertEqual([r.work for r in v.rows], ["0.000"] * 3)
        self.assertTrue(v.can_move)

    def test_work_z_subtracts_tool_offset(self):
        # Owner's machine 2026-11-24: Zero all left Z reading +35.865 (= the tool offset). The
        # controller's work Z is machine Z - WCS Z - tool offset; X and Y have no tool offset.
        rig = Rig(homed=True)
        m = rig.panel.machine
        m.status["mpos"] = [311.296, 310.25, -134.35, 0.0]
        m.work_offset = (311.296, 310.25, -170.215, 0.0)
        m.tool_offset = 35.865
        self.assertEqual([r.work for r in rig.panel.view().rows], ["0.000"] * 3)
        m.tool_offset = None                              # not reported yet: no tool offset
        self.assertEqual(rig.panel.view().rows[2].work, "35.865")

    def test_estop_and_spindle_error(self):
        rig = Rig(homed=True)
        rig.fake.state = P.MachState.ESTOP
        rig.run(2)
        v = rig.panel.view()
        self.assertFalse(v.ready)
        self.assertEqual(v.tone, "bad")
        self.assertEqual(v.state, "E-stop")
        self.assertTrue(v.blink)
        self.assertEqual([c.title for c in v.checks if not c.ok], ["E-stop released"])
        self.assertFalse(v.can_jog)
        rig.fake.state = P.MachState.SPINDLE_ERROR
        rig.run(2)
        self.assertFalse(rig.panel.view().blink)
        bad = [c for c in rig.panel.view().checks if not c.ok]
        self.assertEqual(bad[0].title, "Spindle answering")
        self.assertIn("VFD", bad[0].fix)

    def test_not_homed_only_when_homing_is_all_that_is_left(self):
        rig = Rig()
        rig.fake.state = P.MachState.ESTOP                # E-stop wins over "Not homed"
        rig.run(2)
        self.assertEqual(rig.panel.view().state, "E-stop")
        rig.fake.state = P.MachState.SPINDLE_ERROR        # two checks left: plain "Not ready"
        rig.run(2)
        v = rig.panel.view()
        self.assertEqual(v.state, "Not ready")
        self.assertFalse(v.blink)

    def test_home_all_runs_the_homing_routine(self):
        rig = Rig()
        rig.clear()
        self.assertIsNone(rig.panel.home("all"))
        self.assertEqual(rig.panel.view().state, "Homing")
        self.assertEqual(rig.panel.jog_locked(), "Jogging disabled while homing runs")
        rig.run(200)
        self.assertEqual([p[0] for p in rig.sent(0x10)], [2, 2, 0, 0, 1, 1])
        self.assertTrue(rig.panel.view().ready)
        self.assertEqual(rig.panel.jog_locked(), "")

    def test_home_clears_work_zero_unless_kept(self):
        """Home popup checkbox "Keep previous work zero" (default off): off -> after a successful
        home, work = machine for the homed axes (G10 L20 P0 at the machine position -> 0x13)."""
        rig = Rig()
        rig.fake.offset = [295.52, 351.13, -165.1, 0.0]
        self.assertIsNone(rig.panel.home("all", keep_work=False))
        rig.run(200)
        sent = [(p[0], round(struct.unpack("<f", p[1:5])[0], 3)) for p in rig.sent(0x13)]
        self.assertEqual(sorted(sent), [(0, 0.0), (1, 0.0), (2, 0.0)])
        rig.run(10)
        self.assertEqual([r.work for r in rig.panel.view().rows][:3], ["0.000"] * 3)

    def test_home_keeps_work_zero_when_asked(self):
        rig = Rig()
        self.assertIsNone(rig.panel.home("Z", keep_work=True))
        rig.run(200)
        self.assertEqual(rig.sent(0x13), [])

    def test_home_one_axis_clears_only_that_axis(self):
        rig = Rig()
        self.assertIsNone(rig.panel.home("Z", keep_work=False))
        rig.run(200)
        self.assertEqual([p[0] for p in rig.sent(0x13)], [2])

    def test_vfd_starting_up_message_when_its_output_is_on(self):
        """Owner, 2026-11-24: output on but "VFD isn't answering. Turn it on" looked broken;
        a cold VFD takes ~40 s to 2 min to answer on RS-485 after its power output switches."""
        rig = Rig(homed=True)
        rig.fake.state = P.MachState.SPINDLE_ERROR
        rig.run(2)
        why = [c.fix for c in rig.panel.checks() if c.title == "Spindle answering"][0]
        self.assertIn("Turn it on", why)
        rig.machine.set_output(3, True)
        rig.run(12)
        why = [c.fix for c in rig.panel.checks() if c.title == "Spindle answering"][0]
        self.assertIn("Waiting for the VFD", why)

    def test_spindle_error_does_not_block_manual_moves(self):
        rig = Rig(homed=True)
        rig.fake.state = P.MachState.SPINDLE_ERROR
        rig.run(2)
        v = rig.panel.view()
        self.assertTrue(v.can_jog)
        self.assertTrue(v.can_move)
        self.assertIsNone(rig.panel.step(dx=1))

    def test_no_a_axis_in_this_version(self):
        rig = Rig(homed=True, rotary_enable=True)       # e.g. imported from RTS-X
        self.assertEqual([r.axis for r in rig.panel.view().rows], ["X", "Y", "Z"])

    def test_rotary_adds_a_when_supported(self):
        from ui import features
        rig = Rig(homed=True, rotary_enable=True)
        features.ROTARY = True
        try:
            self.assertEqual([r.axis for r in rig.panel.view().rows], ["X", "Y", "Z", "A"])
        finally:
            features.ROTARY = False


class Positions(unittest.TestCase):
    def test_work_is_machine_minus_offset(self):
        rig = Rig(homed=True)
        rig.fake.mpos = [100.0, 50.0, -10.0, 0.0]
        rig.fake.offset = [40.0, 0.0, -12.5, 0.0]
        rig.run(6)
        v = rig.panel.view()
        self.assertEqual([r.work for r in v.rows], ["60.000", "50.000", "2.500"])
        self.assertEqual([r.machine for r in v.rows], ["100.000", "50.000", "-10.000"])

    def test_inches(self):
        rig = Rig(homed=True)
        rig.machine.modal.units = "in"
        rig.fake.mpos = [25.4, 0, 0, 0]
        rig.run(6)
        v = rig.panel.view()
        self.assertEqual(v.rows[0].machine, "1.0000")
        self.assertEqual(v.units, "in")
        self.assertEqual(v.distances, ['0.005"', '0.05"', '0.5"', '5"'])

    def test_zero_sends_g10_l20_and_display_follows(self):
        rig = Rig(homed=True)
        rig.fake.mpos = [120.0, 80.0, -5.0, 0.0]
        rig.run(6)
        self.assertIsNone(rig.panel.zero("XY"))
        rig.run(8)
        sets = [(p[0], struct.unpack("<f", p[1:5])[0]) for p in rig.sent(0x13)]
        self.assertEqual(sets, [(0, 0.0), (1, 0.0)])
        v = rig.panel.view()
        self.assertEqual([r.work for r in v.rows][:2], ["0.000", "0.000"])

    def test_go_zero_and_park(self):
        rig = Rig(homed=True)
        self.assertIsNone(rig.panel.go_zero("XY"))
        rig.run(6)
        self.assertIn(">G90G0X0Y0", [p.decode() for p in rig.sent(0x40)])
        rig.clear()
        self.assertIsNone(rig.panel.park())
        rig.run(12)
        self.assertEqual([p.decode() for p in rig.sent(0x40)], [">G53G0Z0", ">G53G0X0Y0"])

    def _park(self, mpos):
        rig = Rig(homed=True)
        rig.fake.mpos = list(mpos)
        rig.run(4)
        rig.clear()
        got = []
        self.assertIsNone(rig.panel.park_near_home(lambda ok, msg: got.append((ok, msg))))
        rig.run(20)
        return rig, got, [p.decode() for p in rig.sent(0x40)]

    def test_park_near_home_lifts_z_first_and_remembers(self):
        """Exit > Park near home first: 5 mm (homing's coarse back-off) from each home end."""
        rig, got, sent = self._park([50.0, 50.0, -50.0, 0.0])
        self.assertEqual(sent, [">G53G0Z-5", ">G53G0X5Y5"])
        self.assertEqual(got, [(True, "Parked")])
        self.assertEqual(rig.store.get("parked_axes"), "XYZ")
        self.assertEqual([round(v, 3) for v in rig.fake.mpos[:3]], [5.0, 5.0, -5.0])

    def test_home_ends_follow_the_selected_controller(self):
        """Stock: fixed. grblHAL: the sign of axis_home_coarse, and its pull-off."""
        rig = Rig(homed=True)
        self.assertEqual(rig.panel.park_clearance(), 5.0)
        flipped = [2000.0, -2000.0, -2000.0, 0.0]      # X and Z reversed vs RTS-X's defaults
        rig.store.set("axis_home_coarse", flipped)
        self.assertEqual(rig.panel.park_targets(), rig.panel.park_targets())
        stock = rig.panel.park_targets()
        rig.store.set("controller_firmware", "grblhal")
        grbl = rig.panel.park_targets()
        self.assertNotEqual(stock[0], grbl[0])      # X now parks at the high end
        self.assertNotEqual(stock[2], grbl[2])      # Z at the low end
        self.assertEqual(stock[1], grbl[1])

    def test_park_near_home_lowers_z_last(self):
        _rig, got, sent = self._park([50.0, 50.0, 0.0, 0.0])    # Z at the very top
        self.assertEqual(sent, [">G53G0X5Y5", ">G53G0Z-5"])
        self.assertEqual(got, [(True, "Parked")])

    def test_park_near_home_needs_homing_and_cancel_forgets(self):
        rig = Rig(homed=False)
        got = []
        self.assertEqual(rig.panel.park_unavailable(), "Home first")   # Exit greys the checkbox
        self.assertEqual(rig.panel.park_near_home(lambda *a: got.append(a)), "Home first")
        self.assertEqual(got, [])
        rig = Rig(homed=True)
        rig.fake.mpos = [50.0, 50.0, -50.0, 0.0]
        rig.run(4)
        self.assertEqual(rig.panel.park_unavailable(), "")
        self.assertIsNone(rig.panel.park_near_home(lambda *a: got.append(a)))
        rig.panel.cancel_park()
        rig.run(10)
        self.assertEqual(got, [(False, "Parking cancelled")])
        self.assertEqual(rig.store.get("parked_axes"), "")

    def test_home_after_park_uses_the_slow_pass_once(self):
        rig = Rig(homed=False, parked_axes="XYZ")
        self.assertIsNone(rig.panel.home("X"))
        self.assertEqual(rig.machine.routine.parked, {"X"})
        self.assertEqual(rig.store.get("parked_axes"), "YZ")
        rig = Rig(homed=False, parked_axes="YZ")
        rig.fake.homed = [False, True, False, False]    # Y still homed: not trusted as parked
        rig.run(30)
        self.assertTrue(rig.panel.homed("Y"))
        self.assertIsNone(rig.panel.home("all"))
        self.assertEqual(rig.machine.routine.parked, {"Z"})
        self.assertEqual(rig.store.get("parked_axes"), "")

    def test_confirm_follows_preferences(self):
        rig = Rig(homed=True)
        self.assertIsNotNone(rig.panel.confirm_text("zero", "X"))
        rig.store.set("wcs_zero_prompt", False)
        self.assertIsNone(rig.panel.confirm_text("zero", "X"))
        rig.store.set("origin_prompt", False)
        self.assertIsNone(rig.panel.confirm_text("park"))


class Jogging(unittest.TestCase):
    def test_step_uses_distance_and_medium_speed(self):
        rig = Rig(homed=True)
        rig.fake.mpos = [50.0, 50.0, -50.0, 0.0]         # mid-travel: no clamping
        rig.run(2)
        rig.panel.set_distance(2)                        # 10 mm
        self.assertIsNone(rig.panel.step(dx=1, dy=-1))   # diagonal
        x, y, z, a, speed = struct.unpack("<5f", rig.sent(0x20)[-1])
        self.assertEqual((x, y, z, a), (10.0, -10.0, 0.0, 0.0))
        self.assertEqual(speed, rig.store.get("jog_speeds")[1])

    def test_step_stops_at_end_of_travel_without_a_message(self):
        """RTS-X clamps homed steps to the travel; at the end nothing is sent and nothing shown
        (owner, 2026-11-23: Z+ at the top got "travel exceeded" and jammed the step queue)."""
        rig = Rig(homed=True)                            # Z at machine 0 = top (travel 0..-100)
        rig.panel.set_distance(2)                        # 10 mm
        self.assertIsNone(rig.panel.step(dz=1))
        self.assertEqual(rig.sent(0x20), [])
        rig.fake.mpos = [0.0, 0.0, -4.0, 0.0]
        rig.run(2)
        self.assertIsNone(rig.panel.step(dz=1))          # only the 4 mm left
        self.assertAlmostEqual(struct.unpack("<5f", rig.sent(0x20)[-1])[2], 4.0, places=4)
        rig.run(20)
        self.assertIsNone(rig.panel.step(dz=-1))         # and back down works
        self.assertAlmostEqual(struct.unpack("<5f", rig.sent(0x20)[-1])[2], -10.0, places=4)

    def test_rejected_step_does_not_jam_the_queue(self):
        rig = Rig()                                      # not homed: no clamping
        orig = rig.fake._handle

        def reject_first(op, payload, state={"n": 0}):
            if op == 0x20 and state["n"] == 0:
                state["n"] += 1
                rig.fake.rx.append((op, payload))
                rig.fake.state = P.MachState.SYSTEM_CTRL     # what the real one does
                rig.fake._reply(P.Reply.ERROR_CODE, bytes([4, 0, 0, 0, 0]))
                return
            orig(op, payload)
        rig.fake._handle = reject_first
        rig.panel.step(dz=1)
        rig.panel.step(dz=-1)                            # queued behind the rejected one
        rig.run(3)
        self.assertIn(0x0B, rig.fake.opcodes())          # left the stuck system mode
        self.assertEqual(rig.machine.steps_pending, 0)
        rig.fake.state = P.MachState.IDLE
        rig.run(3)
        self.assertIsNone(rig.panel.step(dz=-1))
        self.assertEqual(len(rig.sent(0x20)), 2)

    def test_idle_with_stale_jog_mode_is_not_jogging(self):
        rig = Rig(homed=True)
        rig.fake.sysmode = P.SysMode.JOG_DISTANCE        # state IDLE, mode byte left at 5
        rig.run(2)
        self.assertNotEqual(rig.panel.view().state, "Jogging")

    def test_jogging_keeps_ready_and_buttons(self):
        """Owner: the label must not flip to "Jogging" and Zero/Go/Park must not dim on every step."""
        rig = Rig(homed=True)
        rig.fake.mpos = [50.0, 50.0, -50.0, 0.0]
        rig.run(2)
        rig.panel.set_distance(3)                        # 100 mm: still moving after a poll
        rig.panel.step(dx=1)
        rig.machine.poll()
        self.assertTrue(rig.panel.jogging())
        v = rig.panel.view()
        self.assertEqual(v.state, "Ready")
        self.assertTrue(v.can_move)
        self.assertEqual(rig.panel.zero("X"), "Wait for the jog to finish.")

    def test_unhomed_step_not_capped(self):
        rig = Rig()
        rig.panel.step(dz=1)
        speed = struct.unpack("<5f", rig.sent(0x20)[-1])[4]
        self.assertEqual(speed, rig.store.get("jog_speeds")[rig.panel.speed_level])

    def test_step_never_jogs_continuously(self):
        rig = Rig(homed=True)
        rig.fake.mpos = [80.0, 50.0, -50.0, 0.0]
        rig.run(2)
        for i in range(4):
            rig.panel.set_distance(i)
            self.assertIsNone(rig.panel.step(dx=-1))
        self.assertEqual(len(rig.sent(0x20)), 1)          # one at a time: the rest wait
        v = rig.panel.view()
        self.assertEqual(v.state, "Ready")            # jogging keeps "Ready" (owner)
        self.assertIn("3 more steps queued", v.jog_note)
        rig.run(60)
        moves = [round(struct.unpack("<5f", p)[0], 3) for p in rig.sent(0x20)]
        self.assertEqual(moves, [-0.1, -79.9])             # queued taps merged; clamped at X min 0
        v = rig.panel.view()
        self.assertEqual((v.state, v.jog_note), ("Ready", ""))
        self.assertEqual(rig.sent(0x21), [])              # no velocity jog from Step mode

    def test_stick_sends_fractions_on_change_only(self):
        rig = Rig(homed=True)
        rig.panel.set_speed_level(2)                     # Fast
        rig.panel.stick(x=0.5, y=0.25)
        self.assertEqual(struct.unpack("<f", rig.sent(0x24)[-1])[0], rig.store.get("jog_speeds")[2])
        self.assertEqual(struct.unpack("<4f", rig.sent(0x21)[-1]), (0.5, 0.25, 0.0, 0.0))
        n = len(rig.sent(0x21))
        rig.panel.stick(x=0.5, y=0.25)                   # unchanged: nothing sent
        self.assertEqual(len(rig.sent(0x21)), n)
        rig.panel.stick(z=-1.5)                          # clamped
        self.assertEqual(struct.unpack("<4f", rig.sent(0x21)[-1]), (0.5, 0.25, -1.0, 0.0))
        rig.panel.stick(x=0, y=0, z=0)                   # released: stop
        self.assertEqual(struct.unpack("<4f", rig.sent(0x21)[-1]), (0.0, 0.0, 0.0, 0.0))
        self.assertIsNone(rig.panel.stick_speeds())

    def test_stick_ignores_a_without_rotary(self):
        rig = Rig(homed=True)
        rig.panel.stick(a=1.0)
        self.assertEqual(rig.sent(0x21), [])

    def test_unhomed_stick_not_capped(self):
        rig = Rig()
        rig.panel.set_speed_level(2)
        rig.panel.stick(x=1.0)
        self.assertEqual(struct.unpack("<f", rig.sent(0x24)[-1])[0], rig.store.get("jog_speeds")[2])

    def test_jog_choices_are_remembered(self):
        rig = Rig(homed=True)
        rig.panel.set_mode("joystick")
        rig.panel.set_speed_level(2)
        rig.panel.set_distance(3)
        again = MachinePanel(lambda: rig.machine, rig.store)
        self.assertEqual((again.mode, again.speed_level, again.distance_index), ("joystick", 2, 3))

    def test_every_stick_jog_resends_the_speed(self):
        rig = Rig(homed=True)
        rig.panel.set_speed_level(2)
        rig.panel.stick(x=1.0)
        rig.panel.stick(x=0.0)
        rig.machine.jog_speed = rig.store.get("jog_speeds")[2]      # what we think it is
        rig.fake.jog_speed = 123.0                                  # what a job left behind
        rig.panel.stick(x=1.0)
        self.assertEqual(rig.fake.jog_speed, rig.store.get("jog_speeds")[2])

    def test_no_jog_or_speed_change_while_program_runs(self):
        rig = Rig(homed=True)
        rig.machine.run(["G1 X%d F100" % i for i in range(200)])
        rig.run(3)
        rig.clear()
        self.assertEqual(rig.panel.view().jog_locked, JOG_LOCKED_JOB)
        self.assertEqual(rig.panel.step(dx=1), JOG_LOCKED_JOB)
        self.assertEqual(rig.panel.stick(x=1), JOG_LOCKED_JOB)
        rig.panel.set_speed_level(0)
        self.assertEqual(rig.sent(0x20) + rig.sent(0x21) + rig.sent(0x24), [])

    def test_no_jog_in_estop(self):
        rig = Rig(homed=True)
        rig.fake.state = P.MachState.ESTOP
        rig.run(2)
        rig.clear()
        self.assertIsNotNone(rig.panel.step(dx=1))
        self.assertIsNotNone(rig.panel.stick(x=1))
        self.assertEqual(rig.sent(0x20) + rig.sent(0x21), [])


try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk
    from ui.topbar import TopBar
except (ImportError, ValueError):
    TopBar = None


@unittest.skipUnless(TopBar is not None, "needs PyGObject + GTK 3")
class PillTap(unittest.TestCase):
    def tearDown(self):
        TopBar.on_pill = None

    def test_tapping_the_pill_hands_the_view_to_the_app(self):
        tapped = []
        TopBar.on_pill = tapped.append
        bar = TopBar(on_exit=lambda: None)
        bar.pill_box.emit("button-release-event", Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE))
        self.assertEqual(tapped, [])                      # nothing shown yet: nothing to act on
        v = Rig().panel.view()
        bar.refresh(v)
        self.assertEqual(bar.pill.get_text(), "Not homed")
        bar.pill_box.emit("button-release-event", Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE))
        self.assertEqual([t.state for t in tapped], ["Not homed"])


if __name__ == "__main__":
    unittest.main()
