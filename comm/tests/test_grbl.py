#!/usr/bin/env python3
"""Tests for the grblHAL backend (comm/controllers/grblhal/) against comm/controllers/grblhal/fake.py:
python3 comm/tests/test_grbl.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from comm import state as P                       # noqa: E402
from comm.gcode import GcodeError                    # noqa: E402
from comm.controllers.grblhal import protocol as G                  # noqa: E402
from comm.controllers.grblhal import settings as GS                 # noqa: E402
from comm.controllers.grblhal.fake import FakeGrbl                  # noqa: E402
from comm.controllers.grblhal.machine import GrblMachine            # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def connected(rx_size=256, setup=None, **kw):
    fake = FakeGrbl(rx_size=rx_size, **kw)
    clock = Clock()
    events = []
    m = GrblMachine(fake, clock=clock, on_event=lambda k, **i: events.append((k, i)))
    if setup is not None:
        m.set_up_on_connect(setup)
    m.start()
    run(m, clock, 5)
    return m, fake, clock, events


def run(m, clock, polls):
    for _ in range(polls):
        clock.t += 0.1
        m.poll()


def kinds(events):
    return [k for k, _i in events]


class Parsing(unittest.TestCase):
    def test_status_report(self):
        st = G.parse_status("<Hold:0|MPos:1.000,-2.5,3|FS:500,12000|WCO:10,20,30|Ov:110,100,90|"
                            "Pn:XZP|Ln:42|A:SF|H:1,7>")
        self.assertEqual(st["grbl_state"], "Hold")
        self.assertEqual(st["substate"], 0)
        self.assertEqual(st["MPos"], (1.0, -2.5, 3.0))
        self.assertEqual((st["feed"], st["rpm"]), (500.0, 12000.0))
        self.assertEqual(st["WCO"], (10.0, 20.0, 30.0))
        self.assertEqual(st["overrides"], (110, 90))
        self.assertEqual((st["pins"], st["line"], st["homed_flag"]), ("XZP", 42, 1))

    def test_reply_kinds(self):
        self.assertEqual(G.parse_line("ok"), ("ok", None))
        self.assertEqual(G.parse_line("error:20"), ("error", 20))
        self.assertEqual(G.parse_line("ALARM:10"), ("alarm", 10))
        self.assertEqual(G.parse_line("$110=5000.000"), ("setting", (110, "5000.000")))
        self.assertEqual(G.parse_line("[MSG:Caution: Unlocked]"), ("msg", "Caution: Unlocked"))
        self.assertEqual(G.parse_line("[PRB:1,2,3:1]"), ("bracket", ("PRB", "1,2,3:1")))
        self.assertEqual(G.parse_line("GrblHAL 1.1f ['$' or '$HELP' for help]")[0], "welcome")

    def test_states_map_conservatively(self):
        self.assertEqual(G.map_state("Idle")[0], P.MachState.IDLE)
        self.assertEqual(G.map_state("Alarm", alarm=10)[0], P.MachState.ESTOP)
        self.assertEqual(G.map_state("Alarm", alarm=17)[0], P.MachState.MOTOR_ERROR)
        # Any other alarm is "not ready", never a state that allows manual motion.
        self.assertEqual(G.map_state("Alarm", alarm=11)[0], P.MachState.TIMEOUT)
        self.assertEqual(G.map_state("Whatever")[0], P.MachState.TIMEOUT)

    def test_jog_line(self):
        self.assertEqual(G.jog_line(1.5, 0, -0.25, 0, 3000), "$J=G91G21X1.5Z-0.25F3000")


class Connect(unittest.TestCase):
    def test_reads_version_and_buffer_size(self):
        m, _f, _c, _e = connected(rx_size=1024)
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertIn("1.1f", m.ident)
        self.assertEqual(m.rx_size, 1023)

    def test_stock_firmware_on_the_controller_is_reported(self):
        from comm.controllers.rts.fake import FakeController
        clock = Clock()
        events = []
        m = GrblMachine(FakeController(), clock=clock, on_event=lambda k, **i: events.append(k))
        m.start()
        run(m, clock, 40)
        self.assertIn("wrong_firmware", events)
        self.assertIn("Controller firmware", m.motion_block)
        with self.assertRaises(RuntimeError):
            m.mdi("G0 X1")

    def test_stock_machine_reports_grblhal(self):
        from comm.controllers.rts.machine import Machine
        clock = Clock()
        events = []
        m = Machine(FakeGrbl(), clock=clock, on_event=lambda k, **i: events.append(k))
        m.start()
        run(m, clock, 5)
        self.assertIn("wrong_firmware", events)
        self.assertIn("grblHAL", m.motion_block)

    def test_motion_refused_until_settings_pushed(self):
        fake = FakeGrbl()
        clock = Clock()
        m = GrblMachine(fake, clock=clock)
        m.set_up_on_connect(["$100=125", "$110=5000"])
        m.start()
        self.assertTrue(m.setup_pending)
        with self.assertRaises(RuntimeError):
            m.mdi("G0 X1")
        run(m, clock, 5)
        self.assertFalse(m.setup_pending)
        self.assertEqual(fake.settings[100], "125")
        m.mdi("G0 X1")

    def test_settings_from_store(self):
        v = {"axis_reversed": [False, True, False, False],
             "axis_resolution": [125.0, 125.0, 400.0, 1.0],
             "axis_velocity": [5000.0, 5000.0, 2000.0, 1.0],
             "axis_acceleration": [750000.0, 750000.0, 360000.0, 1.0],
             "axis_min_travel": [0.0, 0.0, -160.0, 0.0],
             "axis_max_travel": [816.0, 816.0, 0.0, 0.0],
             "axis_home_coarse": [-2000.0, -2000.0, 2000.0, 0.0],
             "axis_home_fine": [-200.0, -200.0, 200.0, 0.0]}
        s = dict(GS.setup_settings(v))
        self.assertEqual((s[3], s[23]), ("2", "3"))          # Y reversed; X, Y home negative
        self.assertEqual((s[102], s[112], s[122]), ("400", "2000", "100"))
        self.assertEqual((s[130], s[132]), ("816", "160"))
        self.assertEqual((s[24], s[25]), ("200", "2000"))


class Streaming(unittest.TestCase):
    def test_job_never_overfills_the_receive_buffer(self):
        m, fake, clock, events = connected(rx_size=64)
        prog = ["G21 G90"] + ["G1 X%d Y%d F1000" % (i, i) for i in range(40)] + ["M30"]
        m.run(prog)
        run(m, clock, 100)
        self.assertEqual(fake.overflow, 0)
        self.assertIsNone(m.job)
        self.assertEqual(kinds(events).count("done"), 1)
        sent = [ln for ln in fake.rx if ln.startswith("N")]
        self.assertEqual(len(sent), len(prog))
        self.assertTrue(sent[1].startswith("N2"))            # source line numbers on the wire
        self.assertEqual(m.status["mpos"][:2], (39.0, 39.0))

    def test_error_stops_the_job_and_holds(self):
        m, fake, clock, events = connected()
        m.run(["G0 X1", "G0 X2", "G0 X999", "G0 X3"])
        run(m, clock, 20)
        errs = [i for k, i in events if k == "error"]
        self.assertEqual(errs[0]["line"], 3)
        self.assertIsNone(m.job)
        self.assertIn(b"!", fake.realtime)

    def test_program_errors_refused_before_sending(self):
        m, fake, _c, _e = connected()
        with self.assertRaises(GcodeError):
            m.run(["G0 X1", "G5.1 X1"])
        self.assertFalse(any(ln.startswith("N") for ln in fake.rx))

    def test_grblhal_native_codes_go_through(self):
        m, fake, clock, _e = connected()
        m.run(["G10 L20 P0 X0", "G38.2 Z-10 F100", "G81 X1 Y1 Z-2 R1 F100", "G80", "G92 X0"])
        run(m, clock, 30)
        self.assertIn("N1G10L20P0X0", fake.rx)
        self.assertIn("N2G38.2Z-10F100", fake.rx)

    def test_m0_pauses_and_resume_continues(self):
        m, fake, clock, events = connected()
        m.run(["G0 X1", "M0 (MSG, change bit)", "G0 X5"])
        run(m, clock, 10)
        self.assertEqual(m.m0_pause, (2, "change bit"))
        self.assertIsNotNone(m.job)
        m.resume()
        run(m, clock, 10)
        self.assertIsNone(m.job)
        self.assertIn("m0_resume", kinds(events))
        self.assertEqual(m.status["mpos"][0], 5.0)

    def test_mdi(self):
        m, fake, clock, events = connected()
        m.mdi("G0 X7")
        with self.assertRaises(RuntimeError):
            m.mdi("G0 X8")                                  # busy
        run(m, clock, 10)
        self.assertIsNone(m.job)
        self.assertEqual(m.status["mpos"][0], 7.0)


class Controls(unittest.TestCase):
    def test_hold_resume_overrides(self):
        m, fake, _c, _e = connected()
        m.feed_hold()
        m.resume()
        m.feed_override_up()
        m.reset_overrides()
        self.assertEqual(fake.realtime[-5:], [b"!", b"~", b"\x91", b"\x90", b"\x99"])

    def test_abort_while_running_holds_then_resets(self):
        m, fake, clock, events = connected(lines_per_read=1)
        m.run(["G0 X%d" % i for i in range(1, 30)])
        run(m, clock, 3)
        self.assertEqual(m.grbl_state, "Run")
        m.abort()
        self.assertEqual(fake.realtime[-1], b"!")            # hold first, not reset mid-move
        run(m, clock, 3)
        self.assertIn(b"\x18", fake.realtime)
        self.assertIn("aborted", kinds(events))
        self.assertNotEqual(fake.state, "Alarm")             # no "reset while moving" alarm

    def test_step_jog(self):
        m, fake, clock, _e = connected()
        m.jog_by(1.0, 0, 0, 0, 2000)
        run(m, clock, 5)
        self.assertIn("$J=G91G21X1F2000", fake.rx)
        self.assertEqual(m.status["mpos"][0], 1.0)

    def test_continuous_jog_is_short_slices_and_cancels(self):
        m, fake, clock, _e = connected()
        m.set_jog_speed(3000)
        m.jog_continuous(x=1.0)
        run(m, clock, 5)
        jogs = [ln for ln in fake.rx if ln.startswith("$J=")]
        self.assertTrue(jogs)
        self.assertEqual(jogs[0], "$J=G91G21X10F3000")       # 3000 mm/min for 0.2 s
        m.jog_stop()
        self.assertEqual(fake.realtime[-1], b"\x85")
        n = len(fake.rx)
        run(m, clock, 5)
        self.assertEqual(len([ln for ln in fake.rx[n:] if ln.startswith("$J=")]), 0)

    def test_outputs_and_spindle(self):
        m, fake, clock, events = connected()
        m.set_output(0, True)
        m.spindle_on(12000)
        m.spindle_off()
        run(m, clock, 5)
        self.assertIn("M64 P0", fake.rx)
        self.assertIn("M3 S12000", fake.rx)
        self.assertEqual(m.outputs[0], True)

    def test_alarm_from_before_connect_is_reset_and_unlocked(self):
        # RTS-CE on the RTS-2 (2026-12-14): in Alarm at connect with no ALARM:N to read, and $X
        # refused (error 79) until a soft reset. gDeck showed "controller error" for good.
        fake = FakeGrbl()
        fake.alarm_before_connect(17)
        fake.out.clear()
        clock = Clock()
        events = []
        m = GrblMachine(fake, clock=clock, on_event=lambda k, **i: events.append((k, i)))
        m.start()
        run(m, clock, 10)
        self.assertIn(b"\x18", fake.realtime)
        self.assertEqual(fake.rx.count("$X"), 1)
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertEqual(m.homed, (False,) * 4)
        run(m, clock, 10)
        self.assertEqual(fake.realtime.count(b"\x18"), 1)       # once only

    def test_alarm_still_there_after_the_reset_is_tried_once(self):
        fake = FakeGrbl()
        fake.alarm_before_connect(17)
        fake.faults = 0b1
        fake.out.clear()
        clock = Clock()
        m = GrblMachine(fake, clock=clock)
        m.start()
        run(m, clock, 20)
        self.assertEqual(fake.realtime.count(b"\x18"), 1)
        self.assertEqual(m.status["state"], P.MachState.MOTOR_ERROR)

    def test_output_shows_on_only_once_accepted(self):
        m, fake, clock, events = connected()
        fake.state, fake.alarm = "Alarm", 11              # homing required: G-code locked
        run(m, clock, 2)
        m.set_output(3, True)
        run(m, clock, 3)
        self.assertEqual(m.outputs[3], False)
        self.assertIn(("error", 9), [(k, i.get("code")) for k, i in events])
        m.unlock()
        run(m, clock, 5)
        self.assertEqual(fake.outputs[3], True)            # sent again once unlocked
        self.assertEqual(m.outputs[3], True)
        self.assertEqual(fake.rx.count("M64 P3"), 2)

    def test_estop_alarm(self):
        m, fake, clock, events = connected()
        m.run(["G0 X%d" % i for i in range(1, 30)])
        run(m, clock, 2)
        fake.trigger_estop()
        run(m, clock, 3)
        self.assertEqual(m.status["state"], P.MachState.ESTOP)
        self.assertIn("estop", kinds(events))
        self.assertIsNone(m.job)
        with self.assertRaises(RuntimeError):
            m.mdi("G0 X1")

    def test_homing_routine_becomes_dollar_h(self):
        from comm.controllers.rts.homing import Homing
        m, fake, clock, events = connected()
        r = Homing.__new__(Homing)
        r.home_all, r.axis = False, "Z"
        m.run_routine(r)
        self.assertTrue(m.busy)
        run(m, clock, 5)
        self.assertIn("$HZ", fake.rx)
        done = [i for k, i in events if k == "routine_done"]
        self.assertEqual(done, [{"name": "homing", "ok": True, "message": ""}])
        self.assertFalse(m.busy)

    def test_estop_release_recovers_like_stock(self):
        m, fake, clock, events = connected()
        fake.trigger_estop()
        run(m, clock, 3)
        self.assertEqual(m.status["state"], P.MachState.ESTOP)
        run(m, clock, 3)
        self.assertNotIn(b"\x18", fake.realtime)            # still pressed: no reset
        fake.release_estop()
        run(m, clock, 5)
        self.assertIn(b"\x18", fake.realtime)
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertIn("recovered", kinds(events))
        self.assertEqual(m.homed, (False,) * 4)

    def test_motor_fault_names_the_driver_and_resets(self):
        m, fake, clock, events = connected()
        fake.trigger_motor_fault(0b1000)                      # Z
        run(m, clock, 5)
        self.assertEqual(m.status["state"], P.MachState.MOTOR_ERROR)
        self.assertEqual(m.motor_errors, (False, False, False, True, False))
        fake.faults = 0                                       # driver cleared by the pulse
        m.reset_motor(3)
        run(m, clock, 5)
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertEqual(m.motor_errors, (False,) * 5)

    def test_motor_fault_with_empty_sds_asks_again(self):
        m, fake, clock, events = connected()
        real = fake._dollar
        answers = []

        def first_empty(line):
            if line == "$SDS" and not answers:
                answers.append(1)
                fake._say("ok")                  # raced the alarm: no axis yet
                return
            return real(line)
        fake._dollar = first_empty
        fake.trigger_motor_fault(0b0001)
        run(m, clock, 30)
        self.assertEqual(m.motor_errors, (True, False, False, False, False))

    def test_setting_push_during_motor_fault_finishes_after_reset(self):
        # gDeck started with alarm 17 active: grblHAL refused settings (error 9) and Reset all's
        # soft reset dropped the rest; the push never finished (2026-12-14).
        fake = FakeGrbl()
        fake.alarm_before_connect(17)
        fake.faults = 0b1
        fake.out.clear()
        clock = Clock()
        m = GrblMachine(fake, clock=clock)
        m.set_up_on_connect(GS.setup_lines(Routines.VALUES))
        m.start()
        run(m, clock, 20)
        self.assertTrue(m.setup_pending)
        fake.faults = 0
        m.reset_motors([0])
        self.assertTrue(until(m, clock, lambda: not m.setup_pending))
        self.assertEqual(fake.settings[122], "100")

    def test_homing_one_axis_marks_only_that_axis(self):
        # $HZ marked every axis homed, then the report's H:0,4 (Z only) cleared all (2026-12-14).
        m, fake, clock, events = connected()
        m.home("Z")
        run(m, clock, 40)
        self.assertEqual(m.homed[:3], (False, False, True))
        fake._say("<Idle|MPos:0.000,0.000,0.000,0.000|H:0,4>")
        run(m, clock, 3)
        self.assertEqual(m.homed[:3], (False, False, True))
        fake._say("<Idle|MPos:0.000,0.000,0.000,0.000|H:1,7>")
        run(m, clock, 3)
        self.assertEqual(m.homed[:3], (True, True, True))

    def test_motor_fault_named_by_message_when_sds_is_empty(self):
        # X stalled into wood: the alarm line dropped before $SDS, which named nobody (2026-12-14).
        m, fake, clock, events = connected()
        fake.trigger_motor_fault(0b0001, pulse=True)
        run(m, clock, 30)
        self.assertEqual(m.motor_errors, (True, False, False, False, False))
        m.reset_motors([0])
        self.assertTrue(until(m, clock, lambda: m.status.get("state") == P.MachState.IDLE))
        self.assertFalse(any(m.motor_errors))

    def test_motor_fault_nobody_named_tells_the_ui(self):
        # Message missed (gDeck restarted) and the alarm line already clear: after 3 empty $SDS
        # the UI is told so that it can offer Reset all.
        m, fake, clock, events = connected()
        fake.faults = 0
        fake.state, fake.alarm = "Alarm", 17
        fake._say("ALARM:17")
        run(m, clock, 60)
        self.assertTrue(any(e[0] == "motor_errors" and e[1].get("unknown") for e in events))

    def test_reset_all_motors_is_one_soft_reset(self):
        # all four drivers faulted after an E-stop release (RTS-2, 2026-12-14)
        m, fake, clock, events = connected()
        fake.trigger_motor_fault(0b1111)
        run(m, clock, 5)
        self.assertEqual(m.status["state"], P.MachState.MOTOR_ERROR)
        fake.faults = 0
        n = fake.realtime.count(b"\x18")
        m.reset_motors([0, 1, 2, 3])
        run(m, clock, 5)
        self.assertEqual(fake.realtime.count(b"\x18"), n + 1)
        self.assertEqual(m.status["state"], P.MachState.IDLE)

    def test_motor_fault_asks_sds_and_reads_the_second_y_motor(self):
        m, fake, clock, events = connected()
        fake.trigger_motor_fault(0b0101)                      # X and Y's second motor
        run(m, clock, 5)
        self.assertIn("$SDS", fake.rx)
        self.assertEqual(m.motor_errors, (True, False, True, False, False))

    def test_homing_sets_homed(self):
        m, fake, clock, events = connected()
        m.home()
        run(m, clock, 5)
        self.assertIn("$H", fake.rx)
        self.assertEqual(m.homed, (True,) * 4)


class Settings(dict):
    """Routine settings: ui.settings.store defaults plus overrides."""
    def __init__(self, **over):
        from ui.settings.store import SCHEMA
        super().__init__({k: v[1] for k, v in SCHEMA.items()})
        self.update(axis_min_travel=[0.0, 0.0, -150.0, 0.0], axis_max_travel=[800.0, 800.0, 0.0, 0.0],
                    probe_coarse=1000.0, probe_fine=100.0, probe_dimensions=[54.0, 54.0, 15.0])
        self.update(over)


def until(m, clock, cond, polls=400):
    for _ in range(polls):
        if cond():
            return True
        clock.t += 0.1
        m.poll()
    return cond()


def at(m, clock, fake, pos):
    fake.pos = list(pos) + [0.0] * (4 - len(pos))
    run(m, clock, 3)


class Routines(unittest.TestCase):
    """gDeck's own routines (comm/routines): their G-code goes to grblHAL as written."""

    def done(self, events):
        return [i for k, i in events if k == "routine_done"]

    def test_probe_z_sets_block_top(self):
        from comm.routines import Probing
        m, fake, clock, events = connected()
        at(m, clock, fake, [100.0, 100.0, -20.0])
        fake.contacts = {2: -50.0}
        m.run_routine(Probing(Settings(), mode="Z", source="block", tool_diameter=6.35))
        self.assertTrue(until(m, clock, lambda: self.done(events)))
        self.assertEqual(self.done(events)[0]["ok"], True, self.done(events))
        self.assertAlmostEqual(fake.g54[2], -65.0, places=3)     # Z work = 15 (block) at the top
        self.assertAlmostEqual(fake.pos[2], -50.0, places=3)     # stays at the touch height (above Z0 + safe_z)
        self.assertTrue(any("G38.3" in ln for ln in fake.rx))
        self.assertIsNone(m.routine)

    def test_probe_xyz_front_left(self):
        from comm.routines import Probing
        m, fake, clock, events = connected()
        at(m, clock, fake, [100.0, 100.0, -20.0])
        fake.contacts = {2: -50.0, 0: 110.0, 1: 110.0}
        m.run_routine(Probing(Settings(), mode="XYZ", source="block", corner="FL",
                              tool_diameter=6.0))
        self.assertTrue(until(m, clock, lambda: self.done(events)))
        self.assertEqual(self.done(events)[0]["ok"], True, self.done(events))
        # FL block: X / Y set so the touched faces read +(54 + 3) (probe_dimensions + radius).
        self.assertAlmostEqual(110.0 - fake.g54[0], 57.0, places=3)
        self.assertAlmostEqual(110.0 - fake.g54[1], 57.0, places=3)
        self.assertEqual(len([ln for ln in fake.rx if ln.startswith("G10 L20")]), 3)

    def test_probe_miss_fails(self):
        from comm.routines import Probing
        m, fake, clock, events = connected()
        at(m, clock, fake, [100.0, 100.0, -20.0])
        fake.contacts = {}
        m.run_routine(Probing(Settings(), mode="Z", tool_diameter=6.35))
        self.assertTrue(until(m, clock, lambda: self.done(events)))
        self.assertEqual(self.done(events)[0]["ok"], False)
        self.assertIn("probe block", self.done(events)[0]["message"])

    def test_tool_setter_sets_tool_length(self):
        from comm.routines import ToolSetter
        m, fake, clock, events = connected()
        at(m, clock, fake, [50.0, 50.0, -10.0])
        fake.contacts = {2: -80.0}
        st = Settings(toolset_location=[10.0, 20.0, -30.0], toolset_coarse=500.0, toolset_fine=100.0)
        m.run_routine(ToolSetter(st, purpose="tool", spindle_reference=70.0))
        self.assertTrue(until(m, clock, lambda: self.done(events)))
        self.assertEqual(self.done(events)[0]["ok"], True, self.done(events))
        run(m, clock, 5)
        self.assertAlmostEqual(fake.tlo, -10.0, places=3)        # 70 + (-80)
        self.assertAlmostEqual(m.tool_offset, -10.0, places=3)
        self.assertEqual(fake.pos[:2], [10.0, 20.0])
        self.assertAlmostEqual(fake.pos[2], 0.0, places=3)       # Z back up over the setter

    def test_work_offset_excludes_tool_length(self):
        m, fake, clock, _e = connected()
        fake.g54 = [10.0, 20.0, -30.0, 0.0]
        fake.tlo = -5.0
        m.tool_offset = -5.0
        run(m, clock, 3)
        self.assertEqual(m.work_offset[:3], (10.0, 20.0, -30.0))  # as stock reports it
        self.assertEqual(m.wco_raw[2], -35.0)

    def test_m6_in_a_job_runs_the_tool_change(self):
        from comm.routines import ManualToolChange
        m, fake, clock, events = connected()
        m.home()
        run(m, clock, 5)
        fake.contacts = {2: -80.0}
        m.run(["G0 X10", "T2 M6", "G0 X20"])
        self.assertTrue(until(m, clock, lambda: "toolchange_request" in kinds(events)))
        self.assertEqual(fake.pos[0], 10.0)                      # everything before M6 ran
        self.assertNotIn("M6", " ".join(ln for ln in fake.rx if ln.startswith("N")))
        req = [i for k, i in events if k == "toolchange_request"][0]
        self.assertEqual(req["tool"], 2)
        st = Settings(toolset_enable=True, toolset_location=[10.0, 20.0, -30.0],
                      manual_toolchange_location=[300.0, 10.0, -20.0])
        tc = ManualToolChange(st, next_tool=2, return_to=m.status["mpos"], spindle_reference=70.0)
        m.run_routine(tc, during_job=True)
        for _ in range(3):
            until(m, clock, lambda: tc.waiting or tc.finished)
            if tc.waiting:
                tc.confirm()
        self.assertTrue(until(m, clock, lambda: m.job is None))
        self.assertEqual(self.done(events)[-1]["ok"], True, self.done(events))
        self.assertEqual(fake.pos[0], 20.0)                      # the job carried on after M6
        self.assertIn("done", kinds(events))

    # ---- automatic homing after a parked shutdown (ui/autohome.py): slow speed + time limit

    VALUES = {"axis_reversed": [False] * 4, "axis_resolution": [125.0] * 4,
              "axis_velocity": [5000.0] * 4, "axis_acceleration": [360000.0] * 4,
              "axis_min_travel": [0.0, 0.0, -150.0, 0.0],
              "axis_max_travel": [800.0, 800.0, 0.0, 0.0],
              "axis_home_coarse": [-2000.0, -2000.0, 2000.0, 0.0],
              "axis_home_fine": [-200.0, -200.0, 200.0, 0.0], "params": {}}

    def slow_home(self, stuck=False):
        m, fake, clock, events = connected(setup=GS.setup_lines(self.VALUES))
        self.assertTrue(until(m, clock, lambda: not m.setup_pending))
        fake.home_stuck = stuck
        m.run_routine(m.homing_routine(self.VALUES, "all", slow_only=True))
        return m, fake, clock, events

    def test_slow_home_limit_from_the_slow_passes(self):
        # per axis 15 mm + 3 x 5 mm pull-off at 200 mm/min = 9 s; X, Y, Z one after the other; + 3 s
        self.assertAlmostEqual(GS.slow_home_limit_s(self.VALUES), 30.0)

    def test_slow_home_runs_dollar_h_at_the_slow_speed_and_restores_seek(self):
        m, fake, clock, events = self.slow_home()
        self.assertTrue(until(m, clock, lambda: m.routine is None))
        self.assertEqual(fake.home_settings, [("200", "200")])     # $25 = $24 during $H
        self.assertEqual(self.done(events)[-1]["ok"], True, self.done(events))
        run(m, clock, 5)
        self.assertEqual(fake.settings[25], "2000")                 # put back
        self.assertIsNone(m._seek_restore)

    def test_slow_home_stopped_by_reset_after_the_time_limit(self):
        m, fake, clock, events = self.slow_home(stuck=True)
        run(m, clock, 250)                                          # 25 s: still homing
        self.assertIsNotNone(m.routine)
        self.assertNotIn(b"\x18", fake.realtime)
        run(m, clock, 60)
        self.assertIsNone(m.routine)
        self.assertIn(b"\x18", fake.realtime)
        done = self.done(events)[-1]
        self.assertFalse(done["ok"])
        self.assertIn("Homing stopped after 30 s", done["message"])
        self.assertIn(6, [i["code"] for k, i in events if k == "alarm"])   # homing reset
        run(m, clock, 10)
        self.assertEqual(fake.settings[25], "2000")                 # restored
        self.assertIsNone(m._seek_restore)
        self.assertIn("$X", fake.rx)                                # alarm cleared: Home all works
        self.assertEqual(m.status["state"], P.MachState.IDLE)

    def test_abort_stops_grblhal_homing_with_a_reset(self):
        """A feed hold doesn't stop grblHAL's homing cycle: Abort resets at once."""
        m, fake, clock, events = self.slow_home(stuck=True)
        self.assertTrue(until(m, clock, lambda: m.grbl_state == "Home"))
        m.abort()
        run(m, clock, 10)
        self.assertNotIn(b"!", fake.realtime)
        self.assertIn(b"\x18", fake.realtime)
        self.assertIsNone(m.routine)
        self.assertEqual(fake.settings[25], "2000")
        self.assertIn("$X", fake.rx)
        self.assertEqual(m.status["state"], P.MachState.IDLE)

    def test_slow_home_needs_the_settings_pushed(self):
        m, fake, clock, events = connected()
        with self.assertRaises(RuntimeError):
            m.run_routine(m.homing_routine(self.VALUES, "all", slow_only=True))
        self.assertIsNone(m.routine)

    def test_settings_screen_change_becomes_dollar_lines(self):
        v = {"axis_reversed": [False] * 4, "axis_resolution": [125.0] * 4,
             "axis_velocity": [5000.0] * 4, "axis_acceleration": [360000.0] * 4,
             "axis_min_travel": [0.0, 0.0, -150.0, 0.0], "axis_max_travel": [800.0, 800.0, 0.0, 0.0],
             "axis_home_coarse": [-2000.0, -2000.0, 2000.0, 0.0],
             "axis_home_fine": [-200.0, -200.0, 200.0, 0.0]}
        m, fake, clock, _e = connected(setup=GS.setup_lines(v))
        self.assertTrue(until(m, clock, lambda: not m.setup_pending))
        self.assertEqual(fake.settings[22], "139")
        n = len(fake.rx)
        m.set_setting("axis_resolution", 200.0, 1)
        m.set_setting("axis_max_travel", 700.0, 0)
        m.set_setting("spindle_mode", 2)        # gDeck-side on grblHAL
        run(m, clock, 5)
        self.assertEqual(fake.rx[n:], ["$101=200", "$130=700"])
        self.assertEqual(fake.settings[101], "200")


class Retract(unittest.TestCase):
    def test_load_retract_uses_parking(self):
        from comm.routines.retract import LoadRetract
        m, fake, clock, events = connected(lines_per_read=1)
        m.home()
        run(m, clock, 5)
        m.run(["M3 S12000", "G1 Z-5 F300"] + ["G1 X%d F500" % i for i in range(1, 40)])
        run(m, clock, 4)
        m.feed_hold()
        run(m, clock, 2)
        r = LoadRetract(Settings(), spindle_rpm=12000)
        m.run_routine(r, during_job=True)
        self.assertTrue(until(m, clock, lambda: r.waiting == "resume"))
        self.assertEqual((fake.pos[2], fake.rpm), (-1.0, 0))      # raised, spindle off
        r.confirm()
        self.assertTrue(until(m, clock, lambda: m.routine is None))
        self.assertEqual([i["ok"] for k, i in events if k == "routine_done"][-1], True)
        self.assertEqual((fake.pos[2], fake.rpm), (-5.0, 12000))  # back in the cut, spindle on
        m.resume()
        self.assertTrue(until(m, clock, lambda: m.job is None))


class Ngc(unittest.TestCase):
    def test_parameters_and_o_codes_go_through(self):
        m, fake, clock, _e = connected()
        m.run(["#<depth> = -2", "G1 Z#<depth> F100", "O100 if [#<depth> LT 0]", "O100 endif"])
        run(m, clock, 10)
        self.assertIn("N1#<depth> = -2", fake.rx)
        self.assertIn("N3O100 if [#<depth> LT 0]", fake.rx)


if __name__ == "__main__":
    unittest.main()


class HomeEnds(unittest.TestCase):
    def test_pull_off_pushed_and_ends_follow_the_setting(self):
        from comm.controllers.grblhal import home_ends
        from comm.controllers.grblhal import settings as S
        v = {"axis_home_coarse": [-2000.0, 2000.0, -2000.0], "axis_reversed": [0, 0, 0],
             "axis_resolution": [1, 1, 1], "axis_velocity": [1, 1, 1], "axis_acceleration": [1, 1, 1],
             "axis_min_travel": [0, 0, -100], "axis_max_travel": [800, 800, 0],
             "axis_home_fine": [100, 100, 100]}
        self.assertIn((27, "5"), S.setup_settings(v))
        self.assertEqual(home_ends(v), {"X": (-1, 5.0), "Y": (1, 5.0), "Z": (-1, 5.0)})
        from comm.controllers import rts
        self.assertEqual(rts.home_ends(v), {"X": (-1, 5.0), "Y": (-1, 5.0), "Z": (1, 5.0)})
