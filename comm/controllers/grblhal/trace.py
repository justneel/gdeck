"""Traffic log lines for Setup > Debug > Log controller traffic (comm.link.TraceLink): Grbl's text
lines as written, real-time bytes in hex, leaving out the status polls ("?") and reports ("<...>")."""


def trace_lines(data, outgoing):
    out = []
    text = data.decode("latin-1")
    for line in text.replace("\r", "\n").split("\n"):
        if not line:
            continue
        if outgoing and line == "?":
            continue
        if not outgoing and line.startswith("<"):
            continue
        out.append("".join(c if 32 <= ord(c) < 127 else "<%02x>" % ord(c) for c in line))
    return out
