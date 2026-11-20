"""gDeck communication layer for the Redline (RealTime RTS-1) controller. See docs/comm-layer.md.

    protocol   wire framing, opcodes, reply decoding (no G-code)
    link       serial transport (termios, stdlib only)
    gcode/     THE G-code layer: parse, native dialect per firmware, modal state, extensions
    machine    what the UI uses: G-code in (mdi/run) + real-time controls, executor, status
    fake       fake controller for tests and desktop runs
"""
