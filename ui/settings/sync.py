"""Setting up the controller on connect, as stock RTS-X does every time it connects.

The controller doesn't keep its settings: after power-up it runs on firmware defaults (USB capture,
2026-11-16: steps Y 20 / Z 50, max travel Y 400 / Z -190 ...) until the screen pushes the real ones.
RTS-X 1.6.3 pushes 39 settings from RTS-X.conf, then the tool length offset (0x52) and spindle
reference (0x77) from RTS-StateTracker.conf. plan() builds the same frames from our store.

Keeping the two apps from drifting apart:
  - RTS-X.conf is the source for machine settings. When it changed since our last import (someone
    edited settings in stock RTS-X), refresh_from_rtsx() copies its controller settings again.
  - Tool offset and spindle reference come from whichever app used the machine last: our store
    (offsets_time) or RTS-StateTracker.conf (its file time).
  - Our store was never filled from RTS-X: nothing is pushed and motion stays off, because our
    built-in defaults are not this machine's settings.
Nothing here writes RTS-X's files.
"""
import os
import time

from comm.controllers.rts import protocol as P
from comm.controllers.rts import settings as S

from .rtsx_import import read_rtsx_conf
from .store import coerce, rtsx_conf_path

NOT_LOADED = ("Machine settings were never loaded from RTS-X, so motion is off. Run stock RTS-X once "
              "(its settings file is missing), then restart.")


def tracker_path():
    return os.path.join(os.path.dirname(rtsx_conf_path()), "RTS-StateTracker.conf")


def refresh_from_rtsx(store, conf=None):
    """Copy RTS-X.conf's controller settings into the store if the file changed since our last
    import (or was never imported). Returns the keys that changed."""
    conf = conf or rtsx_conf_path()
    if not conf or not os.path.exists(conf):
        return []
    mtime = os.path.getmtime(conf)
    if store.imported_from and mtime <= store.imported_mtime:
        return []
    before = {k: store.get(k) for k in S.CONNECT_KEYS}
    if not store.imported_from:
        store.import_rtsx(conf)
    else:
        raw, problems = read_rtsx_conf(conf, only=set(S.CONNECT_KEYS))
        store.problems.extend(problems)
        for k in S.CONNECT_KEYS:
            if k in raw:
                try:
                    store.set(k, coerce(k, raw[k]), save=False)
                except (TypeError, ValueError) as e:
                    store.problems.append("RTS-X %s" % e)
        store.imported_mtime = mtime
        store.save()
    return [k for k in S.CONNECT_KEYS if store.get(k) != before[k]]


def offsets(store, tracker=None, now=time.time):
    """(tool offset, spindle reference, source) to push: RTS-X's saved state if RTS-X ran after our
    values were last current, else ours. Adopted values are written to the store."""
    tracker = tracker or tracker_path()
    try:
        t_mtime = os.path.getmtime(tracker)
    except OSError:
        t_mtime = None
    if t_mtime is not None and t_mtime > store.get("offsets_time"):
        raw, _problems = read_rtsx_conf(tracker)
        try:
            tool = float(raw.get("tool_offset", 0.0))
            ref = float(raw.get("spindle_offset", 0.0))
        except (TypeError, ValueError):
            tool = None
        if tool is not None:
            store.set("tool_offset", tool, save=False)
            store.set("spindle_reference", ref, save=False)
            store.set("offsets_time", now())
            return tool, ref, "RTS-X"
    return store.get("tool_offset"), store.get("spindle_reference"), "gdeck"


def plan(store, tracker=None):
    """-> (frames to send on IDENT or None, reason motion is blocked or None, note for the log)."""
    if not store.imported_from:
        return None, NOT_LOADED, "controller not set up: settings never imported from RTS-X"
    values = {k: store.get(k) for k in S.CONNECT_KEYS}
    frames = [P.modify_setting(n, a, v) for n, a, v in S.connect_settings(values)]
    tool, ref, source = offsets(store, tracker)
    frames += [P.set_tool_offset(float(tool)), P.set_spindle_offset(float(ref))]
    note = "controller set-up: %d settings, tool offset %.3f mm, spindle reference %.3f mm (from %s)" % (
        len(frames) - 2, tool, ref, source)
    return frames, None, note


def plan_grbl(store):
    """grblHAL: -> (lines to push on connect or None, block reason or None, note). Same rule as
    plan(): nothing is pushed and motion stays off until settings were imported from RTS-X."""
    from comm.controllers.grblhal import settings as GS
    if not store.imported_from:
        return None, NOT_LOADED, "grblHAL not set up: settings never imported from RTS-X"
    lines = GS.setup_lines({k: store.get(k) for k in GS.KEYS})
    return lines, None, "grblHAL set-up: %d settings" % len(lines)


# controller name (comm.controllers) -> what to push on connect
PLANS = {"stock": plan, "grblhal": plan_grbl}
