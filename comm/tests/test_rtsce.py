#!/usr/bin/env python3
"""RealTime's RTS-CE (comm/controllers/rtsce/) on top of generic grblHAL, against its fake:
python3 comm/tests/test_rtsce.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from comm import controllers                                        # noqa: E402
from comm.gcode import GcodeError                                    # noqa: E402
from comm.controllers import rtsce as R                             # noqa: E402
from comm.controllers.rtsce.machine import NOT_RTSCE                # noqa: E402
from comm.tests.test_grbl import Clock, Settings, at, run, until    # noqa: E402


def connected(fake=None):
    fake = fake or R.fake_link()
    clock = Clock()
    events = []
    m = R.machine_class()(fake, clock=clock, on_event=lambda k, **i: events.append((k, i)))
    m.start()
    run(m, clock, 5)
    return m, fake, clock, events


def kinds(events):
    return [k for k, _i in events]


class Package(unittest.TestCase):
    def test_registered(self):
        self.assertIs(controllers.get("rtsce"), R)
        self.assertIn("rtsce", controllers.CONTROLLERS)

    def test_face(self):
        for name in ("NAME", "LABEL", "HINT", "USB_IDS", "SPINDLE_MODES", "CONNECT_KEYS",
                     "SLOW_HOME_FROM_PARK", "machine_class", "fake_link", "find_port",
                     "connect_plan", "gcode_layer", "home_ends", "trace_lines"):
            self.assertTrue(hasattr(R, name), name)
        self.assertEqual(R.USB_IDS, (("0483", "5740"),))

    def test_reads_version_and_probes_from_i(self):
        m, _fake, _clock, events = connected()
        self.assertEqual(m.version, "1.0.0")
        self.assertEqual(m.probes, 3)
        self.assertIsNone(m.motion_block)
        self.assertNotIn("wrong_firmware", kinds(events))

    def test_other_grblhal_blocks_motion(self):
        fake = R.fake_link()
        fake.plugin = None                                 # e.g. another grblHAL build
        m, _fake, _clock, events = connected(fake)
        self.assertEqual(m.motion_block, NOT_RTSCE)
        self.assertIn("wrong_firmware", kinds(events))
        with self.assertRaises(RuntimeError):
            m.home()


class GdeckBuild(unittest.TestCase):
    """The owner's build (github.com/justneel/rts-ce, 1.0.0-gdeck1): NGC expressions and servo
    driver alarms."""

    def test_expr_switches_to_controller_ngc(self):
        m, _fake, _clock, events = connected(_gdeck_fake())
        self.assertEqual(m.version, "1.0.0-gdeck2")
        self.assertTrue(m.expressions)
        self.assertTrue(m.gcode.dialect.ngc)
        self.assertIsNone(m.motion_block)
        self.assertTrue(m.driver_faults)

    def test_parameters_sent_as_written(self):
        m, fake, clock, events = connected(_gdeck_fake())
        m.home()
        run(m, clock, 5)
        m.run(["#<depth> = -2", "G1 Z#<depth> F100"])
        self.assertTrue(until(m, clock, lambda: m.job is None))
        sent = [ln.replace(" ", "") for ln in fake.rx if ln.startswith("N")]
        self.assertTrue(any("#<depth>=-2" in ln for ln in sent), sent)
        self.assertTrue(any("Z#<depth>" in ln for ln in sent), sent)

    def test_realtime_build_keeps_gdeck_ngc(self):
        m, _fake, _clock, _e = connected()
        self.assertFalse(m.expressions)
        self.assertFalse(m.gcode.dialect.ngc)
        self.assertFalse(m.driver_faults)

    def test_servo_alarm_names_the_driver(self):
        from comm import state as P
        m, fake, clock, events = connected(_gdeck_fake())
        fake.trigger_motor_fault(0b0100)                    # Y2
        run(m, clock, 5)
        self.assertEqual(m.status["state"], P.MachState.MOTOR_ERROR)
        self.assertIn("$SDS", fake.rx)
        self.assertEqual(m.motor_errors, (False, False, True, False, False))
        fake.faults = 0                                     # the firmware's EN pulse cleared it
        m.reset_motor(2)
        run(m, clock, 5)
        self.assertEqual(m.status["state"], P.MachState.IDLE)
        self.assertEqual(m.motor_errors, (False,) * 5)

    def test_rts_report_has_driver_faults(self):
        m, fake, clock, _e = connected(_gdeck_fake())
        fake.faults = 0b1000                                # Z
        m.query_board()
        run(m, clock, 5)
        self.assertEqual(m.board["driver_faults"], "0x08")


def _gdeck_fake():
    from comm.controllers.rtsce.fake import FakeRtsce
    return FakeRtsce(gdeck_build=True)


class Spindle(unittest.TestCase):
    """$395 (which spindle) and $30 (max RPM) from Setup > Spindle; $395 only at start-up."""

    def values(self, mode=2, rpm=24000):
        from comm.tests.test_grbl import Routines
        return dict(Routines.VALUES, spindle_mode=mode, spindle_max_rpm=rpm)

    def push(self, fake, values):
        lines, _note = R.connect_plan(values)
        clock = Clock()
        events = []
        m = R.machine_class()(fake, clock=clock, on_event=lambda k, **i: events.append((k, i)))
        m.set_up_on_connect(lines)
        m.start()
        self.assertTrue(until(m, clock, lambda: not m.setup_pending))
        run(m, clock, 30)                                  # past RESTART_DELAY_S
        return m, events

    def setUp(self):
        from comm.controllers.rtsce import machine as RM
        RM._spindle_restarts[0] = 0

    def test_connect_plan_has_spindle_lines(self):
        lines, _ = R.connect_plan(self.values())
        self.assertIn("$30=24000", lines)
        self.assertIn("$395=2", lines)
        lines, _ = R.connect_plan(self.values(mode=0))       # manual: $395 left alone
        self.assertFalse(any(ln.startswith("$395") for ln in lines))
        self.assertIn("spindle_max_rpm", R.CONNECT_KEYS)

    def test_changed_spindle_restarts_the_controller_once(self):
        fake = R.fake_link()                                 # RealTime's default: PWM, $30=1000
        m, events = self.push(fake, self.values())
        self.assertEqual(fake.settings[395], "2")
        self.assertEqual(fake.settings[30], "24000")
        self.assertEqual(fake.reboots, 1)
        self.assertTrue(m.restarting)
        # next connect (after the restart): same value, no restart
        m2, _e = self.push(fake, self.values())
        self.assertEqual(fake.reboots, 1)
        self.assertEqual(m2.spindle_running, "2")

    def test_gives_up_after_two_restarts(self):
        fake = R.fake_link()
        for _ in range(4):
            fake.settings[395] = "0"                         # came back with the old spindle
            m, events = self.push(fake, self.values())
        self.assertEqual(fake.reboots, 2)
        self.assertTrue(any("still starts with its old spindle" in i.get("text", "")
                            for k, i in events if k == "message"))

    def test_setup_screen_change(self):
        fake = R.fake_link()
        fake.settings[395] = "2"
        m, events = self.push(fake, self.values())
        self.assertEqual(fake.reboots, 0)
        m.set_setting("spindle_max_rpm", 18000)
        m.set_setting("spindle_mode", 3)                     # PWM
        run(m, m.clock, 30)
        self.assertEqual(fake.settings[30], "18000")
        self.assertEqual(fake.settings[395], "0")
        self.assertEqual(fake.reboots, 1)


class Gcode(unittest.TestCase):
    def setUp(self):
        self.layer = R.gcode_layer()

    def test_no_ngc_on_the_controller(self):
        self.assertFalse(self.layer.dialect.ngc)

    def test_unsupported_codes(self):
        from comm.gcode import ModalState
        for line in ("M7", "M67 E0 Q1", "M68 E0 Q1"):
            with self.assertRaises(GcodeError, msg=line):
                self.layer.translate(line, ModalState())
        self.layer.translate("M8", ModalState())           # accepted (drives nothing)

    def test_parameters_worked_out_by_gdeck(self):
        m, fake, clock, events = connected()
        m.home()
        run(m, clock, 5)
        m.run(["#<depth> = -2", "G1 Z#<depth> F100"])
        self.assertTrue(until(m, clock, lambda: m.job is None))
        sent = [ln for ln in fake.rx if ln.startswith("N")]
        self.assertFalse(any("#" in ln for ln in sent), sent)
        self.assertIn("N2G1Z-2F100", [ln.replace(" ", "") for ln in sent])

    def test_line_reading_the_machine_runs_after_the_moves_before_it(self):
        m, fake, clock, events = connected()
        m.home()
        run(m, clock, 5)
        m.run(["G90 G0 X12.5", "G0 Y[#5420 + 1]"])          # #5420 = current X (work)
        self.assertTrue(until(m, clock, lambda: m.job is None))
        self.assertIn("run_time_line", kinds(events))
        self.assertAlmostEqual(fake.pos[1], 13.5, places=3)


class Board(unittest.TestCase):
    def test_tool_setter_probes_with_p1(self):
        from comm.routines import ToolSetter
        m, fake, clock, events = connected()
        at(m, clock, fake, [50.0, 50.0, -10.0])
        fake.toolsetter_contacts = {2: -80.0}              # only the tool setter is there
        st = Settings(toolset_location=[10.0, 20.0, -30.0], toolset_coarse=500.0,
                      toolset_fine=100.0)
        m.run_routine(ToolSetter(st, purpose="tool", spindle_reference=70.0))
        done = lambda: [i for k, i in events if k == "routine_done"]        # noqa: E731
        self.assertTrue(until(m, clock, done))
        self.assertEqual(done()[0]["ok"], True, done())
        probes = [ln for ln in fake.rx if "G38" in ln]
        self.assertTrue(probes and all(ln.endswith(" P1") for ln in probes), probes)
        self.assertAlmostEqual(m.tool_offset, -10.0, places=3)

    def test_plate_probing_has_no_p_word(self):
        from comm.routines import Probing
        m, fake, clock, events = connected()
        at(m, clock, fake, [100.0, 100.0, -20.0])
        fake.contacts = {2: -50.0}
        m.run_routine(Probing(Settings(), mode="Z", source="block", tool_diameter=6.35))
        self.assertTrue(until(m, clock, lambda: m.routine is None))
        probes = [ln for ln in fake.rx if "G38" in ln]
        self.assertTrue(probes and not any("P" in ln for ln in probes), probes)

    def test_outputs_are_aux_ports_0_to_3(self):
        m, fake, clock, _e = connected()
        m.set_output(0, True)
        m.set_output(3, True)
        run(m, clock, 5)
        self.assertIn("M64 P0", fake.rx)
        self.assertIn("M64 P3", fake.rx)
        self.assertEqual(fake.outputs, [True, False, False, True])

    def test_no_motor_fault_query(self):
        m, fake, clock, _e = connected()
        m.reset_motor()
        run(m, clock, 5)
        self.assertNotIn("$SDS", fake.rx)

    def test_rts_report(self):
        m, fake, clock, events = connected()
        m.query_board()
        run(m, clock, 5)
        self.assertEqual(m.board["board"], "RTS-2")
        self.assertEqual(m.board["board_ok"], "1")
        self.assertEqual(m.board["vm_ok"], "1")
        self.assertIn("board", kinds(events))


class GenericGrblhal(unittest.TestCase):
    def test_board_without_probe_selection_gets_no_p_word(self):
        """No PROBES= in $I: the tool-setter G38 goes out as written."""
        from comm.controllers import grblhal
        from comm.routines import ToolSetter
        fake = grblhal.fake_link()
        clock = Clock()
        events = []
        m = grblhal.machine_class()(fake, clock=clock,
                                         on_event=lambda k, **i: events.append((k, i)))
        m.start()
        run(m, clock, 5)
        self.assertIsNone(m.probes)
        at(m, clock, fake, [50.0, 50.0, -10.0])
        fake.contacts = {2: -80.0}
        st = Settings(toolset_location=[10.0, 20.0, -30.0], toolset_coarse=500.0,
                      toolset_fine=100.0)
        m.run_routine(ToolSetter(st, purpose="tool", spindle_reference=70.0))
        self.assertTrue(until(m, clock, lambda: m.routine is None))
        probes = [ln for ln in fake.rx if "G38" in ln]
        self.assertTrue(probes and not any(ln.endswith("P1") for ln in probes), probes)


if __name__ == "__main__":
    unittest.main()
