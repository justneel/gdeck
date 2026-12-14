"""A fake grblHAL for tests and desktop runs: speaks the text protocol, nothing more.

Use as a link: GrblMachine(FakeGrbl()). Lines are acknowledged when received (as grblHAL does when a
line enters the planner) and "executed" one per read() call, so a job shows Run for a few polls.
Checks the sender never overfills the receive buffer (`overflow` counts violations).
Not a G-code interpreter: it knows G0/G1 X/Y/Z (G90/G91), G10 L20, G38.x, $J=, $H, M0/M1, M3-M5,
M64/M65 and a few $ commands. A line with X999 answers error:33 (invalid target).
$H runs for `home_reads` reads (never ends while `home_stuck`), answers "ok" when done, as
grblHAL does; a reset during it gives ALARM:6, a feed hold is ignored (machine_limits.c).
"""
import re
from collections import deque

WELCOME = "GrblHAL 1.1f ['$' or '$HELP' for help]"
_WORD = re.compile(r"([A-Z])(-?\d*\.?\d+)")


class FakeGrbl:
    OUTPUT_PORT_BASE = 0                     # aux output number of OUT0 (GrblMachine's)

    def __init__(self, rx_size=256, lines_per_read=2):
        self.rx_size = rx_size
        self.lines_per_read = lines_per_read
        self.rxq = deque()                   # (line, bytes) received, not yet parsed
        self.out = deque()
        self.rx = []                         # every complete line received
        self.realtime = []                   # every real-time byte received
        self.overflow = 0
        self.pending = b""                   # bytes of the line being received
        self.motion = deque()                # (kind, data) to execute
        self.state, self.sub = "Idle", None
        self.pos = [0.0, 0.0, 0.0, 0.0]          # machine position
        self.g54 = [0.0, 0.0, 0.0, 0.0]          # work offset (G10 L20)
        self.tlo = 0.0                           # G43.1 tool length
        self.contacts = {}                       # axis index -> machine coordinate of a surface
        self.rpm = 0
        self.relative = False
        self.line = 0
        self.holding = False
        self.homed = False
        self.settings = {0: "10", 2: "7", 13: "0", 100: "125.000", 110: "5000.000"}
        self.outputs = [False] * 4
        self.alarm = None
        self.estop = False
        self.faults = 0
        self.home_reads = 3                      # reads a $H takes
        self.home_stuck = False                  # $H never finds the switch (moved while off)
        self.home_settings = []                  # $24 / $25 when each $H started
        self._home_left = None
        self._say(WELCOME)

    # ------------------------------------------------------------ link interface

    def write(self, data):
        for b in bytes(data):
            c = bytes([b])
            if c in (b"?", b"!", b"~", b"\x18") or b >= 0x80:
                self.realtime.append(c)
                self._realtime(c)
                continue
            self.pending += c
            if c == b"\n":
                line = self.pending.decode("ascii").strip()
                self.rxq.append((line, len(self.pending)))
                self.pending = b""
                self.rx.append(line)
                if sum(n for _l, n in self.rxq) > self.rx_size:
                    self.overflow += 1

    def read(self):
        for _ in range(self.lines_per_read):          # parse a few buffered lines (acks them)
            if not self.rxq:
                break
            line, _n = self.rxq.popleft()
            if line:
                self._line(line)
        self._step()
        data = "".join(s + "\r\n" for s in self.out).encode()
        self.out.clear()
        return data

    # ------------------------------------------------------------ behaviour

    def _say(self, text):
        self.out.append(text)

    def _status(self):
        st = self.state + (":%d" % self.sub if self.sub is not None else "")
        pins = "E" if self.estop else ""
        return "<%s|MPos:%s|FS:0,%d|WCO:%s|Ov:100,100,100|Pn:%s|Ln:%d>" % (
            st, ",".join("%.3f" % v for v in self.pos[:3]), self.rpm,
            ",".join("%.3f" % v for v in self.wco[:3]), pins, self.line)

    @property
    def wco(self):
        return [self.g54[0], self.g54[1], self.g54[2] + self.tlo, self.g54[3]]

    def _realtime(self, c):
        if c == b"?":
            self._say(self._status())
        elif c == b"!":
            if self.state in ("Run", "Jog"):         # not "Home": homing ignores a feed hold
                self.holding = True
                self.state, self.sub = "Hold", 0
        elif c == b"\x84":                  # safety door: park (Z to $58), spindle off
            if self.state in ("Run", "Hold", "Idle"):
                self.parked_from = (self.pos[2], self.rpm)
                self.pos[2] = float(self.settings.get(58, "-1"))
                self.rpm = 0
                self.holding = True
                self.state, self.sub = "Door", 0
        elif c == b"~" and self.state == "Door":
            self.pos[2], self.rpm = self.parked_from
            self.holding = False
            self.state, self.sub = ("Run", None) if self.motion else ("Idle", None)
        elif c == b"~":
            if self.state == "Hold":
                self.holding = False
                self.state, self.sub = ("Run", None) if self.motion else ("Idle", None)
        elif c == b"\x85":
            self.motion = deque(m for m in self.motion if m[0] != "jog")
            if self.state == "Jog":
                self.state = "Idle"
        elif c == b"\x18" and self.state == "Home":
            self.motion.clear()
            self.rxq.clear()
            self._home_left = None
            self.state, self.sub, self.alarm = "Alarm", None, 6
            self._say("ALARM:6")
            self._say(WELCOME)
        elif c == b"\x18":
            moving = self.state in ("Run", "Jog", "Home")
            if self.state == "Alarm" and self.alarm in (10, 17):
                self.motion.clear()
                self.rxq.clear()
                self._say(WELCOME)
                if (self.alarm == 10 and not self.estop) or (self.alarm == 17 and not self.faults):
                    # as RTS-CE on the RTS-2 (2026-12-14): back locked, no ALARM:N line
                    self.alarm = None
                    self._say("[MSG:'$H'|'$X' to unlock]")
                else:
                    self._say("ALARM:%d" % self.alarm)   # still there: announced again
                return
            self.motion.clear()
            self.rxq.clear()
            self.holding = False
            self._say(WELCOME)
            if moving:
                self.alarm = 3
                self.state, self.sub = "Alarm", None
                self._say("ALARM:3")
            elif self.state != "Alarm":
                self.state, self.sub = "Idle", None

    def _line(self, line):
        if "X999" in line:
            self._say("error:33")
            return
        if self.state == "Alarm" and line not in ("$X", "$H") and not line.startswith("$"):
            self._say("error:9")
            return
        if line.startswith("$"):
            self._dollar(line)
            return
        n = re.match(r"N(\d+)", line)
        lineno = int(n.group(1)) if n else None
        body = line[n.end():] if n else line
        self.motion.append(("g", (lineno, body)))
        self._say("ok")

    def _dollar(self, line):
        if line == "$I":
            self._say("[VER:1.1f.20240602:]")
            self._say("[OPT:VNMSL,35,%d,3,0]" % self.rx_size)
        elif line == "$G":
            self._say("[GC:G0 G54 G17 G21 G90 G94 G49 G98 G50 M5 M9 T0 F0 S0]")
        elif line == "$#":
            self._say("[G54:%s]" % ",".join("%.3f" % v for v in self.g54[:3]))
            self._say("[TLO:%.3f]" % self.tlo)
        elif line == "$$":
            for k in sorted(self.settings):
                self._say("$%d=%s" % (k, self.settings[k]))
        elif line == "$X":
            if self.state == "Alarm" and self.alarm in (1, 2, 10, 17):
                self._say("error:79")            # critical alarm: a soft reset first
                return
            if self.state == "Alarm":
                self.state, self.alarm = "Idle", None
        elif line.startswith("$H"):
            self.motion.append(("home", line[2:]))
            return                                   # "ok" once the cycle has finished
        elif line.startswith("$J="):
            if self.state not in ("Idle", "Jog"):
                self._say("error:8")
                return
            self.motion.append(("jog", line[3:]))
        elif re.match(r"\$\d+=", line):
            k, v = line[1:].split("=", 1)
            if self.state == "Alarm" and 100 <= int(k) < 140:
                self._say("error:9")             # as RTS-CE on the RTS-2 ($122, 2026-12-14)
                return
            self.settings[int(k)] = v
        elif line == "$DRVRESET":
            pass
        elif line == "$SDS":
            # faults: bit 0 X, 1 Y, 2 Y's second motor, 3 Z (as gDeck's motor_errors)
            first = "".join(a for a, bit in (("X", 0), ("Y", 1), ("Z", 3)) if self.faults >> bit & 1)
            second = "Y" if self.faults >> 2 & 1 else ""
            if first or second:                  # none: only "ok", as RTS-CE-gDeck
                self._say("[MOTORFAULT:%s%s]" % (first, "," + second if second else ""))
        elif not self._board_dollar(line):
            self._say("error:3")
            return
        self._say("ok")

    def _board_dollar(self, line):
        """A board's own $ command (subclasses); True when handled."""
        return False

    def _step(self):
        if self._home_left is not None:
            if not self.home_stuck:
                self._home_left -= 1
            if self._home_left <= 0:
                self._home_left = None
                self.pos = [0.0, 0.0, 0.0, 0.0]
                self.homed = True
                self.state = "Idle"
                self._say("ok")
            return
        if self.holding or self.state == "Alarm" or not self.motion:
            if not self.motion and self.state in ("Run", "Jog", "Home"):
                self.state = "Idle"
            return
        kind, data = self.motion.popleft()
        if kind == "jog":
            self.state = "Jog"
            words = dict((a, float(v)) for a, v in _WORD.findall(data.replace("G91", "")
                                                                    .replace("G21", "")))
            for i, a in enumerate("XYZA"):
                self.pos[i] += words.get(a, 0.0)
        elif kind == "home":
            self.state = "Home"
            self.home_settings.append((self.settings.get(24), self.settings.get(25)))
            self._home_left = self.home_reads
        else:
            lineno, body = data
            if lineno is not None:
                self.line = lineno
            self.state = "Run"
            self._gcode(body)

    def _gcode(self, body):
        words = _WORD.findall(body.upper())
        codes = [a + v for a, v in words if a in "GM"]
        vals = {a: float(v) for a, v in words if a not in "GMN"}
        if "G91" in codes:
            self.relative = True
        if "G90" in codes:
            self.relative = False
        if "G43.1" in codes:
            self.tlo = vals.get("Z", 0.0)
            return
        if "G10" in codes and vals.get("L") == 20:
            for i, a in enumerate("XYZA"):
                if a in vals:
                    self.g54[i] = self.pos[i] - vals[a] - (self.tlo if i == 2 else 0.0)
            return
        if "M3" in codes or "M4" in codes:
            self.rpm = int(vals.get("S", self.rpm))
        if "M5" in codes:
            self.rpm = 0
        if "M0" in codes or "M1" in codes or "M00" in codes:
            self.holding = True
            self.state, self.sub = "Hold", 0
            return
        if "M64" in codes or "M65" in codes:
            p = int(vals.get("P", 0)) - self.OUTPUT_PORT_BASE
            if 0 <= p <= 3:
                self.outputs[p] = "M64" in codes
            return
        target = list(self.pos)
        for i, a in enumerate("XYZA"):
            if a in vals:
                if "G53" in codes:
                    target[i] = vals[a]
                elif self.relative:
                    target[i] = self.pos[i] + vals[a]
                else:
                    target[i] = vals[a] + self.wco[i]
        if any(c.startswith("G38") for c in codes):
            hit = None
            for i in range(3):
                c = self.contacts.get(i)
                if c is not None and min(self.pos[i], target[i]) <= c <= max(self.pos[i], target[i]) \
                        and target[i] != self.pos[i]:
                    hit = (i, c)
            if hit:
                self.pos[hit[0]] = hit[1]
            else:
                self.pos = target
            self._say("[PRB:%s:%d]" % (",".join("%.3f" % v for v in self.pos[:3]), 1 if hit else 0))
            return
        self.pos = target

    def alarm_before_connect(self, code=10):
        """In Alarm already, as after a power-up E-stop: no ALARM:N will be said again."""
        self.state, self.alarm = "Alarm", code

    def trigger_estop(self):
        self.estop = True
        self.motion.clear()
        self.state, self.alarm = "Alarm", 10
        self._say("ALARM:10")

    def release_estop(self):
        self.estop = False

    def trigger_motor_fault(self, mask, pulse=False):
        """As RTS-CE-gDeck: a message naming the drivers, then ALARM:17. pulse: the driver's
        alarm line drops again at once (a stalled servo, 2026-12-14), so $SDS names nobody."""
        self.faults = 0 if pulse else mask
        self.motion.clear()
        names = [n for i, n in enumerate(("X", "Y1", "Y2", "Z", "A")) if mask >> i & 1]
        self._say("[MSG:Warning: Motor fault: driver %s]" % " ".join(names))
        self.state, self.alarm = "Alarm", 17
        self._say("ALARM:17")
