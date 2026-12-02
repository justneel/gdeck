#!/usr/bin/env python3
"""Headless tests for the Settings screen's logic: python3 ui/tests/test_settings.py

Optional real-data checks (skipped when absent; RealTime's files are never in the repo):
  work/image-1.6.3/fs/home/rtcnc/.config/RealTime CNC/RTS-X.conf   factory config
  work/1.6.3/unpacked/RTS1                                         unpacked RTS-X (presets)
"""
import json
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
from comm.controllers.rts.settings import Hardware, Num              # noqa: E402
from ui.settings import presets                         # noqa: E402
from ui.settings.editor import Editor                   # noqa: E402
from ui.settings.rtsx_import import parse_value, read_rtsx_conf   # noqa: E402
from ui.settings.store import SCHEMA, Store             # noqa: E402

FACTORY_CONF = os.path.join(ROOT, "work", "image-1.6.3", "fs", "home", "rtcnc", ".config",
                            "RealTime CNC", "RTS-X.conf")
RTS1 = os.path.join(ROOT, "work", "1.6.3", "unpacked", "RTS1")

# A config in RTS-X's format (same encodings as the factory file, our own values).
SAMPLE_CONF = r"""[General]
axis_max_travel=800, 810, -150, 720
axis_microsteps=4, 4, 4, 0
axis_reversed=true, false, true, false
origin_prompt=false
probe_coarse=750
toolset_location=10.5, 20, -5
spindle_mode=@Variant(\0\0\0\x7f\0\0\0\tPyObject\0\0\0\0L\x80\x4\x95\x41\0\0\0\0\0\0\0\x8c\bbuiltins\x94\x8c\agetattr\x94\x93\x94\x8c\bSettings\x94\x8c\fSpindleModes\x94\x93\x94\x8c\x6output\x94\x86\x94R\x94.)
rapidchange_atc_parameters2=@Variant(\0\0\0\b\0\0\0\x2\0\0\0\x12\0\x66\0\x65\0\x65\0\x64\0_\0r\0\x61\0t\0\x65\0\0\0\x2\0\0\x3\xe8\0\0\0\x10\0l\0o\0\x61\0\x64\0_\0r\0p\0m\0\0\0\x2\0\0\a\b)
output_labels=Vacuum, Dust, OUT2, "Air, blast"
[Other]
probe_fine=1
"""


def tmpdir():
    return tempfile.mkdtemp(prefix="gdeck-settings-")


def write_conf(text):
    path = os.path.join(tmpdir(), "RTS-X.conf")
    with open(path, "w") as f:
        f.write(text)
    return path


def connected(hardware=None):
    fake = FakeController()
    fake.hardware = hardware
    events = []
    m = Machine(fake, on_event=lambda kind, **i: events.append((kind, i)))
    m.start()
    m.poll()
    return fake, m, events


def sent_settings(fake):
    """[(number, axis, int or float)] from the 0x82 frames the fake received."""
    out = []
    for payload in fake.sent(0x82):
        num, axis, raw = payload[0], payload[1], payload[2:6]
        out.append((num, axis, struct.unpack("<i", raw)[0], struct.unpack("<f", raw)[0]))
    return out


class Wire(unittest.TestCase):
    def test_debug_switches_reset_on_restart(self):
        """A real cut must never start with the spindle left off from an earlier test."""
        d = tempfile.mkdtemp()
        st = Store(d, rtsx_conf="/nonexistent")
        for k in ("debug_no_spindle", "debug_no_coolant", "debug_trace"):
            st.set(k, True)
        st.set("trash_days", 3)
        st2 = Store(d, rtsx_conf="/nonexistent")
        self.assertEqual([st2.get(k) for k in ("debug_no_spindle", "debug_no_coolant",
                                               "debug_trace")], [False, False, False])
        self.assertEqual(st2.get("trash_days"), 3)                # normal settings still kept

    def test_controller_firmware_choice_is_kept(self):
        """Owner's choice (2026-11-30): a setting to switch between stock and grblHAL."""
        d = tempfile.mkdtemp()
        st = Store(d, rtsx_conf="/nonexistent")
        self.assertEqual(st.get("controller_firmware"), "stock")
        st.set("controller_firmware", "grblhal")
        self.assertEqual(Store(d, rtsx_conf="/nonexistent").get("controller_firmware"), "grblhal")

    def test_file_checks_follow_the_selected_controller(self):
        """The same file can pass on one controller and fail on another: every check goes through
        the selected controller's G-code layer (ui/controller.py)."""
        from comm.gcode import ModalState
        from ui.controller import gcode_layer
        st = Store(tempfile.mkdtemp(), rtsx_conf="/nonexistent")
        prog = ["#<depth> = -2", "G38.2 Z#<depth> F100", "G92 X0"]
        stock = gcode_layer(st).translate_program(prog, ModalState())
        st.set("controller_firmware", "grblhal")
        grbl = gcode_layer(st).translate_program(prog, ModalState())
        self.assertFalse(stock.ok)
        self.assertTrue(grbl.ok, grbl.errors)
        self.assertEqual(gcode_layer(st).dialect.firmware, "grblHAL RTS-2")

    def test_rtsx_macros_are_not_imported(self):
        """Owner's choice (2026-11-23): gDeck keeps its own macros. RTS-X's pickled macro list
        (name, PosixPath) must neither be imported nor cause a "couldn't be read" problem."""
        d = tempfile.mkdtemp()
        conf = os.path.join(d, "RTS-X.conf")
        with open(conf, "w") as f:
            f.write("[General]\nprobe_speed=500\n"
                    "macros=@Variant(\\0\\0\\0\\x7f\\0\\0\\0\\tPyObject\\0\\0\\0\\0\\x18\\x80"
                    "\\x4\\x95\\r\\0\\0\\0\\0\\0\\0\\0\\x8c\\x6Macro2\\x94N\\x86\\x94.)\n")
        st = Store(os.path.join(d, "s.json"))
        before = st.get("macros")
        st.import_rtsx(conf)
        self.assertEqual(st.get("macros"), before)
        self.assertEqual(st.problems, [])

    def test_modify_setting_matches_rtsx(self):
        # RTS-X: bytearray([130, num, axis]) + struct.pack('i'|'f', value), framed
        self.assertEqual(P.modify_setting(14, 0, 255).hex(" "), "01 0b 00 82 0e 00 ff 00 00 00 ff")
        self.assertEqual(P.modify_setting(4, 2, 7620.0)[4:-1], bytes([4, 2]) + struct.pack("<f", 7620.0))
        self.assertEqual(P.modify_setting(3, 1, True)[6:-1], struct.pack("<i", 1))
        with self.assertRaises(TypeError):
            P.modify_setting(3, 0, "1")

    def test_ident_hardware_and_json(self):
        fake, m, events = connected(hardware=Hardware.EXTERNAL)
        self.assertEqual(m.hardware, Hardware.EXTERNAL)
        self.assertIn(0x80, fake.opcodes())
        self.assertEqual(m.controller_settings["axis_velocity"], [15240.0, 15240.0, 7620.0, 21600.0])
        self.assertEqual(m.controller_settings["axis_reversed"], [True, True, True, False])
        self.assertEqual(m.controller_settings["spindle_mode"], 255)
        keys = [i["key"] for k, i in events if k == "setting"]
        self.assertIn("axis_resolution", keys)

    def test_text_ident_still_works(self):
        fake, m, _ = connected()
        self.assertTrue(m.ident.startswith("!I:Real Time Stepper"))
        self.assertIsNone(m.hardware)

    def test_microsteps_json_is_a_factor(self):
        fake, m, _ = connected()
        fake._reply(P.Reply.JSON, b'{"msgType":"settings","parameter":"microsteps","value":[1,2,16,64]}')
        m.poll()
        self.assertEqual(m.controller_settings["axis_microsteps"], [0, 1, 4, 6])

    def test_bad_json_ignored(self):
        fake, m, events = connected()
        fake._reply(P.Reply.JSON, b'{"msgType":"settings","parameter":"max_v","value":[1,2]}')
        fake._reply(P.Reply.JSON, b'not json')
        m.poll()
        self.assertIn("bad_setting", [k for k, _ in events])

    def test_set_setting_refused_while_busy(self):
        fake, m, _ = connected()
        m.mdi("G0 X1")
        with self.assertRaises(RuntimeError):
            m.set_setting(Num.SPINDLE_DELAY, 0, 3)


class Import(unittest.TestCase):
    def test_sample_conf(self):
        raw, problems = read_rtsx_conf(write_conf(SAMPLE_CONF))
        self.assertEqual(problems, [])
        self.assertEqual(raw["spindle_mode"], 1)                       # pickled enum, not unpickled
        self.assertEqual(raw["rapidchange_atc_parameters2"], {"feed_rate": 1000, "load_rpm": 1800})
        self.assertEqual(raw["output_labels"], ["Vacuum", "Dust", "OUT2", "Air, blast"])
        self.assertNotIn("probe_fine", raw)                            # other section

    def test_store_seeds_from_rtsx(self):
        d = tmpdir()
        s = Store(d, rtsx_conf=write_conf(SAMPLE_CONF))
        self.assertEqual(s.get("axis_max_travel"), [800.0, 810.0, -150.0, 720.0])
        self.assertEqual(s.get("axis_reversed"), [True, False, True, False])
        self.assertEqual(s.get("axis_microsteps"), [4, 4, 4, 0])
        self.assertFalse(s.get("origin_prompt"))
        self.assertEqual(s.get("probe_coarse"), 750.0)
        self.assertEqual(s.get("probe_fine"), 100.0)                   # not in [General]: default
        self.assertEqual(s.get("spindle_mode"), 1)
        self.assertEqual(s.atc(2)["feed_rate"], 1000)
        self.assertEqual(s.atc(2)["unload_rpm"], 2100)                 # default filled in
        # second start reads our own file, not RTS-X's again
        s.set("probe_coarse", 600.0)
        s2 = Store(d, rtsx_conf=write_conf(SAMPLE_CONF.replace("750", "999")))
        self.assertEqual(s2.get("probe_coarse"), 600.0)
        self.assertTrue(s2.imported_from)

    def test_no_rtsx_conf(self):
        s = Store(tmpdir(), rtsx_conf="/nonexistent")
        self.assertEqual(s.get("jog_speeds"), SCHEMA["jog_speeds"][1])
        self.assertIsNone(s.imported_from)

    def test_corrupt_own_file(self):
        d = tmpdir()
        with open(os.path.join(d, "settings.json"), "w") as f:
            f.write("{nope")
        s = Store(d, rtsx_conf="/nonexistent")
        self.assertTrue(s.problems)
        self.assertEqual(s.get("probe_fine"), 100.0)

    def test_bad_values_kept_default(self):
        d = tmpdir()
        with open(os.path.join(d, "settings.json"), "w") as f:
            json.dump({"jog_speeds": [1, 2], "probe_fine": "abc", "pwm_max": 5}, f)
        s = Store(d, rtsx_conf="/nonexistent")
        self.assertEqual(len(s.problems), 2)
        self.assertEqual(s.get("pwm_max"), 5)

    def test_plain_values(self):
        self.assertEqual(parse_value("1, 2, 3"), ["1", "2", "3"])
        self.assertEqual(parse_value("hello"), "hello")

    @unittest.skipUnless(os.path.exists(FACTORY_CONF), "factory RTS-X.conf not extracted")
    def test_factory_conf(self):
        s = Store(tmpdir(), rtsx_conf=FACTORY_CONF)
        self.assertEqual(s.problems, [])
        self.assertEqual(s.get("axis_max_travel"), [1227.0, 1228.0, -160.0, 720.0])
        self.assertEqual(s.get("axis_velocity"), [15240.0, 15240.0, 7620.0, 21600.0])
        self.assertEqual(s.get("spindle_mode"), 255)
        self.assertEqual(s.get("probe_coarse"), 500.0)
        self.assertEqual(s.atc(1)["load_rpm"], 1800)


class Edits(unittest.TestCase):
    def setUp(self):
        self.store = Store(tmpdir(), rtsx_conf="/nonexistent")
        self.fake, self.m, _ = connected(hardware=Hardware.STEPPER)
        self.units = "mm"
        self.ed = Editor(self.store, self.m, units=lambda: self.units)

    def test_probe_reverse_spin_needs_a_vfd(self):
        self.store.set("spindle_mode", 1)                    # relay output: can't reverse
        self.assertIn("VFD", self.ed.set_probe_reverse_spin(True))
        self.assertFalse(self.store.get("probe_reverse_spin"))
        self.store.set("spindle_mode", 2)                    # Redline VFD
        self.assertIsNone(self.ed.set_probe_reverse_spin(True))
        self.assertTrue(self.store.get("probe_reverse_spin"))
        self.assertIsNotNone(self.ed.set_probe_reverse_rpm(500))
        self.assertIsNone(self.ed.set_probe_reverse_rpm(8000))
        self.assertEqual(self.store.get("probe_reverse_rpm"), 8000)

    def test_probe_and_jog_in_inches(self):
        self.units = "in"
        self.assertIsNone(self.ed.set_probe_speed(False, False, 10))
        self.assertAlmostEqual(self.store.get("probe_coarse"), 254.0)
        self.assertEqual(self.ed.set_probe_speed(True, True, 0), "Speed must be positive")
        self.ed.set_probe_dimension(2, 0.5)
        self.assertAlmostEqual(self.store.get("probe_dimensions")[2], 12.7)
        self.ed.set_jog_distance(True, 1, -0.02)                         # abs, inches list
        self.assertEqual(self.store.get("jog_dist_imperial")[1], 0.02)
        self.assertEqual(self.ed.fmt_speed(254.0), "10.000 in/min")
        self.assertEqual(self.fake.sent(0x82), [])                       # all Pi-side

    def test_inputs_bitmask(self):
        self.ed.set_input_inverted(3, True)
        self.ed.set_input_inverted(0, True)
        self.ed.set_input_inverted(3, False)
        self.assertEqual(self.store.get("input_inverted"), 1)
        self.assertEqual([(n, v) for n, _, v, _ in sent_settings(self.fake)],
                         [(Num.INPUT_INVERTED, 8), (Num.INPUT_INVERTED, 9), (Num.INPUT_INVERTED, 1)])

    def test_toolchange_needs_setter(self):
        self.assertIn("Tool setter", self.ed.set_toolchange_mode(2))
        self.assertEqual(self.store.get("toolchange_mode"), 0)
        self.ed.set_toolset_enable(True)
        self.assertIsNone(self.ed.set_toolchange_mode(2))
        msg = self.ed.set_toolset_enable(False)
        self.assertIn("disabled", msg)
        self.assertEqual(self.store.get("toolchange_mode"), 0)
        self.assertEqual([(n, v) for n, _, v, _ in sent_settings(self.fake)],
                         [(19, 1), (16, 2), (19, 0), (16, 0)])

    def test_spindle_limits(self):
        self.assertEqual(self.ed.set_spindle_delay(300), "Maximum delay is 255 seconds.")
        self.assertEqual(self.ed.set_pwm_frequency(20000), "Maximum frequency is 10kHz.")
        self.assertIsNone(self.ed.set_pwm_max(65535))
        self.assertIsNone(self.ed.set_spindle_mode(2))
        self.assertEqual(self.store.get("spindle_mode"), 2)
        self.assertEqual([(n, v) for n, _, v, _ in sent_settings(self.fake)], [(21, 65535), (14, 2)])
        self.assertEqual(self.fake.settings["spindle_mode"], 2)

    def test_motor_units_and_wire_types(self):
        self.units = "in"
        self.ed.per_minute = False
        self.assertIsNone(self.ed.set_max_velocity(0, 10))              # 10 in/s
        self.assertAlmostEqual(self.store.get("axis_velocity")[0], 15240.0)
        self.assertIsNone(self.ed.set_resolution(1, 3175))              # steps/in
        self.assertAlmostEqual(self.store.get("axis_resolution")[1], 125.0)
        self.assertIsNone(self.ed.set_acceleration(3, 100))             # A: deg/s^2, no inch conversion
        self.assertAlmostEqual(self.store.get("axis_acceleration")[3], 360000.0)
        self.assertIsNone(self.ed.set_max_travel(2, -6))
        self.assertAlmostEqual(self.store.get("axis_max_travel")[2], -152.4)
        sent = sent_settings(self.fake)
        self.assertEqual([(n, a) for n, a, _, _ in sent], [(4, 0), (11, 1), (5, 3), (10, 2)])
        self.assertAlmostEqual(sent[0][3], 15240.0)                      # float32 on the wire
        self.assertEqual(self.ed.fmt_velocity(0), "10.000 in/s")

    def test_currents_microsteps_stall(self):
        self.assertIsNone(self.ed.set_current(0, True, 2.5))
        self.assertEqual(self.store.get("run_current")[0], 128)
        self.assertIn("between", self.ed.set_current(0, False, 6))
        self.assertIsNone(self.ed.set_microsteps(1, 4))
        self.assertIn("between", self.ed.set_stall_threshold(0, True, 5000))
        self.assertIsNone(self.ed.set_stall_threshold(0, True, 300))
        self.assertEqual([(n, a, v) for n, a, v, _ in sent_settings(self.fake)],
                         [(26, 0, 128), (2, 1, 16)])                     # stall: Pi-side only

    def test_step_rate(self):
        self.store.set("axis_resolution", [125.0, 125.0, 200.0, 38.889])
        self.store.set("axis_velocity", [15240.0, 15240.0, 7620.0, 21600.0])
        self.store.set("axis_microsteps", [0, 0, 6, 0])
        self.assertEqual(self.ed.step_rate(0), ("31.8 kHz", False))
        self.assertEqual(self.ed.step_rate(2), ("1625.6 kHz", True))
        self.m.hardware = Hardware.EXTERNAL                              # microsteps don't apply
        self.assertEqual(self.ed.step_rate(2), ("25.4 kHz", False))

    def test_offline_and_busy(self):
        ed = Editor(self.store, None)
        self.assertIn("not connected", ed.set_spindle_mode(1))
        self.assertEqual(self.store.get("spindle_mode"), 255)
        self.assertIsNone(ed.set_probe_speed(False, False, 300))       # Pi-side works offline
        self.m.mdi("G0 X1")
        self.assertIn("busy", self.ed.set_max_velocity(0, 100))
        self.assertEqual(self.store.get("axis_velocity")[0], 5000.0)

    def test_controller_wins(self):
        for key, value in self.m.controller_settings.items():
            self.ed.from_controller(key, value)
        self.assertEqual(self.store.get("axis_max_travel"), [1227.0, 1228.0, -160.0, 720.0])

    def test_tool_tracking_switches(self):
        ed, st = self.ed, self.store
        self.assertEqual([st.get(k) for k in ("tool_track_number", "tool_track_name",
                                              "tool_track_diameter", "tool_probe_diameter")],
                         [True, True, True, True])                  # as RTS-X: tool table
        for what in ("number", "name", "diameter"):
            ed.set_track(what, False)
        self.assertFalse(any(st.get(k) for k in ("tool_track_number", "tool_track_name",
                                                  "tool_track_diameter")))
        ed.set_probe_with_diameter(False)
        self.assertFalse(st.get("tool_probe_diameter"))

    def test_atc(self):
        self.units = "in"
        self.ed.set_atc_value(3, "engage_height", -2)
        self.ed.set_atc_value(3, "load_rpm", 1900.7)
        self.ed.set_atc_slot(3, 2, 1, 1)
        p = self.store.atc(3)
        self.assertAlmostEqual(p["engage_height"], -50.8)
        self.assertEqual(p["load_rpm"], 1900)
        self.assertAlmostEqual(p["coordinates"][2][1], 25.4)
        self.assertEqual(self.store.atc(1)["load_rpm"], 1800)


class Parameters(unittest.TestCase):
    """Setup > Parameters (comm/params.py) through the editor."""

    def setUp(self):
        self.store = Store(tmpdir(), rtsx_conf="/nonexistent")
        self.units = "mm"
        self.ed = Editor(self.store, None, units=lambda: self.units)

    def test_defaults_shown_and_nothing_stored(self):
        self.assertEqual(self.ed.param_text("probe.backoff"), "2 mm")
        self.assertEqual(self.ed.param_text("retract.feed"), "300 mm/min")
        self.assertEqual(self.ed.param_text("idle.countdown_s"), "30 s")
        self.assertEqual(self.ed.param_text("mdi.history"), "20")
        self.assertEqual(self.store.get("params"), {})
        self.assertFalse(self.ed.param_changed("probe.backoff"))

    def test_set_in_inches_stores_mm_and_survives_restart(self):
        self.units = "in"
        self.assertIsNone(self.ed.set_param("probe.safe_z", 0.5))
        self.assertAlmostEqual(self.store.get("params")["probe.safe_z"], 12.7)
        self.assertEqual(self.ed.param_text("probe.safe_z"), "0.5 in")
        self.assertTrue(self.ed.param_changed("probe.safe_z"))
        again = Store(self.store.dir, rtsx_conf="/nonexistent")
        self.assertAlmostEqual(again.get("params")["probe.safe_z"], 12.7)

    def test_range_and_cross_checks_refuse(self):
        self.assertIn("to", self.ed.set_param("probe.backoff", 50))
        self.assertIn("less than", self.ed.set_param("probe.backoff", 3))
        self.assertIn("less than", self.ed.set_param("home.fine_xy", 4))
        self.assertEqual(self.store.get("params"), {})

    def test_setting_the_default_or_reset_clears_it(self):
        self.ed.set_param("probe.safe_z", 15)
        self.ed.set_param("home.fine_xy", 20)
        self.ed.set_param("probe.safe_z", 10)
        self.assertEqual(self.store.get("params"), {"home.fine_xy": 20.0})
        self.ed.set_param("probe.safe_z", 15)
        self.ed.reset_params("Homing")
        self.assertEqual(self.store.get("params"), {"probe.safe_z": 15.0})
        self.ed.reset_params()
        self.assertEqual(self.store.get("params"), {})


class Presets(unittest.TestCase):
    def setUp(self):
        self.dir = tmpdir()
        os.environ["GDECK_RTS1_DIR"] = self.dir
        self.pdir = os.path.join(self.dir, "_internal", "defaults", "onefinity")
        os.makedirs(self.pdir)

    def tearDown(self):
        os.environ.pop("GDECK_RTS1_DIR", None)

    def write(self, name, data):
        with open(os.path.join(self.pdir, name), "w") as f:
            json.dump(data, f)

    def axis(self, name, **extra):
        a = {"axis": name, "axis_reversed": True, "axis_microsteps": 16, "axis_resolution": 125,
             "axis_velocity": 9000, "axis_acceleration": 1000000, "axis_min_travel": 0,
             "axis_max_travel": 500, "axis_home_coarse": -1500, "axis_home_fine": -150,
             "axis_home_position": 0}
        a.update(extra)
        return a

    def test_buttons_and_missing_files(self):
        ps = presets.available_presets()
        self.assertEqual(len(ps), 9)
        self.assertFalse(any(p.available for p in ps))
        self.assertEqual(len(presets.available_presets(show_rotary=False)), 8)

    def test_apply_stepper(self):
        self.write("apprentice.json", {
            "machine_name": "test",
            "motor_settings": [self.axis("X", hold_current=1.0, run_current=2.5,
                                         stall_threshold_coarse=200),
                               self.axis("Z", axis_max_travel=-100)],
            "jog_settings": {"slow_jog": 400, "ultra_jog": 8000}})
        store = Store(tmpdir(), rtsx_conf="/nonexistent")
        fake, m, _ = connected(hardware=Hardware.STEPPER)
        ed = Editor(store, m)
        p = presets.available_presets()[0]
        self.assertTrue(p.available)
        self.assertEqual(ed.apply_preset(p), [])
        self.assertEqual(store.get("axis_microsteps")[0], 4)            # factor 16 -> index 4
        self.assertEqual(store.get("axis_max_travel")[2], -100.0)
        self.assertEqual(store.get("hold_current")[0], 51)
        self.assertEqual(store.get("stall_threshold_coarse")[0], 200)
        self.assertEqual(store.get("jog_speeds"), [400.0, 2000.0, 5000.0, 8000.0])
        sent = [(n, a, i) for n, a, i, _ in sent_settings(fake)]
        self.assertIn((Num.MICROSTEPS, 0, 16), sent)
        self.assertIn((Num.HOLD_CURRENT, 0, 51), sent)
        self.assertIn((Num.RUN_CURRENT, 0, 128), sent)
        self.assertNotIn(Num.STALL_THRESHOLD, [n for n, _, _ in sent])

    def test_external_drivers_skip_driver_settings(self):
        self.write("elite_journeyman.json", {"motor_settings": [self.axis("Y")]})
        store = Store(tmpdir(), rtsx_conf="/nonexistent")
        fake, m, _ = connected(hardware=Hardware.EXTERNAL)
        p = [p for p in presets.available_presets() if p.label.startswith("Journeyman 48")][0]
        self.assertEqual(Editor(store, m).apply_preset(p), [])
        nums = [n for n, _, _, _ in sent_settings(fake)]
        self.assertNotIn(Num.MICROSTEPS, nums)
        self.assertEqual(nums, [3, 11, 4, 5, 9, 10, 13])                 # RTS-X's order
        self.assertEqual(fake.settings["max_v"][1], 9000.0)

    def test_incomplete_file_sends_nothing(self):
        bad = self.axis("X")
        del bad["axis_velocity"]
        self.write("apprentice.json", {"motor_settings": [self.axis("Y"), bad]})
        store = Store(tmpdir(), rtsx_conf="/nonexistent")
        fake, m, _ = connected()
        msgs = Editor(store, m).apply_preset(presets.available_presets()[0])
        self.assertEqual(msgs, ["Missing axis_velocity parameter in defaults"])
        self.assertEqual(fake.sent(0x82), [])
        self.write("apprentice.json", {"motor_settings": [self.axis("A")]})
        self.assertIn("rotary", Editor(store, m).apply_preset(presets.available_presets()[0])[0])

    @unittest.skipUnless(os.path.isdir(RTS1), "RTS-X not unpacked")
    def test_real_presets_parse(self):
        os.environ["GDECK_RTS1_DIR"] = RTS1
        for p in presets.available_presets():
            self.assertTrue(p.available, p.path)
            self.assertTrue(p.plan(), p.label)


if __name__ == "__main__":
    unittest.main()
