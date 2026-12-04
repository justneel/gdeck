"""gDeck communication layer: controller-neutral G-code, routines and states, plus one package per
controller in comm/controllers/. See docs/comm-layer.md.

    protocol   wire framing, opcodes, reply decoding (no G-code)
    link       serial transport (termios, stdlib only)
    gcode/     THE G-code layer: parse, native dialect per firmware, modal state, extensions
    machine    what the UI uses: G-code in (mdi/run) + real-time controls, executor, status
    fake       fake controller for tests and desktop runs
"""
