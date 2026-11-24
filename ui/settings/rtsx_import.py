"""Read RTS-X's settings file (~/.config/RealTime CNC/RTS-X.conf, a Qt QSettings INI file) without Qt.

Handles what RTS-X 1.6.3 writes: plain values, comma lists ("1227, 1228, -160, 720") and
@Variant(...) blobs (QDataStream: lists, maps, strings, numbers). Enum settings (spindle_mode,
toolchange_mode) are stored as pickled Python objects; we never unpickle them, we only read the
enum's class and member names from the pickle's string opcodes.

Read-only: nothing here writes RTS-X's file.
"""
import re
import struct

# RTS-X enum (class, member) -> stored int (comm.settings.SpindleMode / ToolChangeMode).
ENUMS = {
    ("SpindleModes", "ignore"): 255, ("SpindleModes", "manual"): 0, ("SpindleModes", "output"): 1,
    ("SpindleModes", "redline"): 2, ("SpindleModes", "laser_pwm"): 3, ("SpindleModes", "huanyang"): 4,
    ("ToolChangeModes", "disabled"): 0, ("ToolChangeModes", "manual"): 1,
    ("ToolChangeModes", "rapid_change"): 2,
}

_OCT = "01234567"
_HEX = "0123456789abcdefABCDEF"
_SIMPLE = {"a": 7, "b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, '"': 34, "'": 39, "?": 63,
           "\\": 92, ";": 59, ",": 44, "=": 61}


def unescape(s):
    """QSettings INI escapes -> list of code points (Qt: \\x hex and \\0 octal are greedy)."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c != "\\" or i + 1 >= len(s):
            out.append(ord(c))
            i += 1
            continue
        n = s[i + 1]
        if n == "x":
            j = i + 2
            while j < len(s) and s[j] in _HEX:
                j += 1
            out.append(int(s[i + 2:j] or "0", 16))
            i = j
        elif n in _OCT:
            j = i + 1
            while j < len(s) and s[j] in _OCT:
                j += 1
            out.append(int(s[i + 1:j], 8))
            i = j
        else:
            out.append(_SIMPLE.get(n, ord(n)))
            i += 2
    return out


class _Stream:
    """Minimal QDataStream reader. QSettings streams variants with version Qt_4_0: big-endian,
    Qt 4 type ids, and no is-null byte after the type."""

    def __init__(self, data):
        self.d, self.i = data, 0

    def take(self, n):
        if self.i + n > len(self.d):
            raise ValueError("truncated QDataStream")
        b = self.d[self.i:self.i + n]
        self.i += n
        return b

    def u8(self):
        return self.take(1)[0]

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def qstring(self):
        n = self.u32()
        if n == 0xFFFFFFFF:
            return None
        return self.take(n).decode("utf-16-be")

    def variant(self):
        t = self.u32()
        if t == 1:
            return bool(self.u8())
        if t == 2:
            return struct.unpack(">i", self.take(4))[0]
        if t == 3:
            return self.u32()
        if t == 4:
            return struct.unpack(">q", self.take(8))[0]
        if t == 6:
            return struct.unpack(">d", self.take(8))[0]
        if t == 38:
            return struct.unpack(">f", self.take(4))[0]
        if t == 8:                                 # QVariantMap
            return {self.qstring(): self.variant() for _ in range(self.u32())}
        if t == 9:                                 # QVariantList
            return [self.variant() for _ in range(self.u32())]
        if t == 10:
            return self.qstring()
        if t == 11:                                # QStringList
            return [self.qstring() for _ in range(self.u32())]
        if t == 12:
            return bytes(self.take(self.u32()))
        if t == 0x7F:                              # user type: name, then the type's own data
            name = self.take(self.u32()).rstrip(b"\0").decode("ascii", "replace")
            if name == "PyObject":
                return _PickledEnum(bytes(self.take(self.u32())))
            raise ValueError("unsupported user type %s" % name)
        raise ValueError("unsupported QVariant type %d" % t)


class _PickledEnum:
    """A pickled RTS-X value: an enum member, or a macro slot (name, PosixPath | None). Only its
    string opcodes are read; it is never unpickled."""

    def __init__(self, data):
        self.strings = []
        i = 0
        while i < len(data):
            op = data[i]
            if op == 0x8C and i + 1 < len(data):           # SHORT_BINUNICODE
                n = data[i + 1]
                self.strings.append(data[i + 2:i + 2 + n].decode("utf-8", "replace"))
                i += 2 + n
            else:
                i += 1

    def value(self):
        for cls, member in zip(self.strings, self.strings[1:]):
            if (cls, member) in ENUMS:
                return ENUMS[(cls, member)]
        s = self.strings
        # Macro slot: (name, PosixPath('/', 'home', ..., 'file.ngc')) or (name, None).
        if len(s) >= 4 and s[1:3] == ["pathlib", "PosixPath"]:
            parts = s[3:]
            path = parts[0] + "/".join(parts[1:]) if parts[0] == "/" else "/".join(parts)
            return [s[0], path]
        if len(s) == 1:
            return [s[0], None]
        raise ValueError("unknown pickled value %r" % s)


def parse_value(raw):
    """One INI value (text after '=') -> Python value (str, list of str, or decoded variant)."""
    raw = raw.strip()
    if raw.startswith("@Variant(") and re.search(r"\),\s*@Variant\(", raw):
        # A list of variants (RTS-X macros: 12 pickled (name, path) pairs).
        return [parse_value(p if p.endswith(")") else p + ")")
                for p in re.split(r"(?<=\)),\s*(?=@Variant\()", raw)]
    if raw.startswith("@Variant(") and raw.endswith(")"):
        data = bytes(c & 0xFF for c in unescape(raw[len("@Variant("):-1]))
        v = _Stream(data).variant()
        return v.value() if isinstance(v, _PickledEnum) else v
    parts, cur, quoted, i = [], [], False, 0
    while i < len(raw):
        c = raw[i]
        if c == '"':
            quoted = not quoted
        elif c == "\\" and i + 1 < len(raw):
            cur.append(raw[i:i + 2])
            i += 1
        elif c == "," and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    vals = ["".join(chr(c) for c in unescape(p.strip())) for p in parts]
    return vals if len(vals) > 1 else vals[0]


def read_rtsx_conf(path, only=None):
    """-> ({key: value}, [problems]). Only the [General] section (where RTS-X keeps everything);
    with `only`, only those keys are decoded (so a value we don't use can't produce a problem)."""
    out, problems, section = {}, [], None
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line.strip() or line.lstrip().startswith(";"):
                continue
            m = re.match(r"^\s*\[(.*)\]\s*$", line)
            if m:
                section = m.group(1)
                continue
            if section != "General" or "=" not in line:
                continue
            key, raw = line.split("=", 1)
            key = key.strip()
            if only is not None and key not in only:
                continue
            try:
                out[key] = parse_value(raw)
            except (ValueError, UnicodeDecodeError) as e:
                problems.append("RTS-X %s: %s" % (key, e))
    return out, problems
