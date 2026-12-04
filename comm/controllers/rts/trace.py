"""Traffic log lines for Setup > Debug > Log controller traffic (comm.link.TraceLink): one hex line
per frame, leaving out the 10/s status polls and their replies."""

# Opcodes left out of the traffic log.
QUIET = {0xB0, 0xB1, 0xB2, 0xBA, 0xBC, 0xBF, 0xD2, 0xD3, 0xD8}


def frames(data, host):
    """Split bytes into frames: host 01 LEN_lo LEN_hi OP .. FF, controller 01 LEN OP .. FF."""
    out, i = [], 0
    while i < len(data):
        if data[i] == 0x01 and i + 3 < len(data):
            n = data[i + 1] | (data[i + 2] << 8) if host else data[i + 1]
            if n >= 4 and i + n <= len(data) and data[i + n - 1] == 0xFF:
                out.append(bytes(data[i:i + n]))
                i += n
                continue
        out.append(bytes(data[i:i + 1]))
        i += 1
    return out


def trace_lines(data, outgoing):
    out = []
    for f in frames(data, outgoing):
        op = f[3] if outgoing and len(f) > 3 else f[2] if len(f) > 2 else None
        if op not in QUIET:
            out.append(f.hex(" "))
    return out
