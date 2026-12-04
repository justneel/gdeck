"""What gDeck sends to the controller on every (re)connect, from gDeck's own settings.

Some controllers forget their settings at power-off and some keep them, but pushing them every
time keeps the controller on the machine values in gDeck's settings file, so Setup stays the one
place to change them. The selected controller package (comm/controllers/<name>/) says which store
keys it needs (CONNECT_KEYS) and builds what to send (connect_plan()).

Until the machine settings are this machine's (store "machine_set_up": an installer's import, a
preset, or confirmed in Setup), nothing is pushed and motion stays off.
"""
NOT_SET_UP = ("Machine settings aren't set up yet, so motion is off. In Setup, load your machine's "
              "preset or check the Motor, Spindle and I/O settings, then confirm them.")


def plan(store, ctl):
    """-> (what to send on connect or None, reason motion is blocked or None, note for the log).
    ctl: the controller package (comm.controllers.get(name))."""
    if not store.get("machine_set_up"):
        return None, NOT_SET_UP, "%s not set up: machine settings not confirmed" % ctl.NAME
    values = {k: store.get(k) for k in ctl.CONNECT_KEYS}
    from ..tooling import Tooling
    values["tool_diameter"] = Tooling(store).current_diameter() or 0.0    # mm; 0 = none loaded / unknown
    frames, note = ctl.connect_plan(values)
    return frames, None, note
