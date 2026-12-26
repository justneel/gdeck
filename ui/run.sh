#!/bin/bash
# Starts gDeck (installed as gdeck/ui/run.sh). Exit 0 = back to whatever started this. gdeck/ holds the
# packages: gdeck/ui (this), gdeck/comm (communication layer), gdeck/host (this computer).
#
# After an update, .update/trial is there until the new version has run for a while (host/update/). If
# that version fails, hangs until the power is cut, or was only half swapped in, the previous one is put
# back here, with its own copy of the restore code. Keep this short: a release replaces it too.
cd "$(dirname "$0")/.." || exit 1
trial=.update/trial
if [ -f "$trial" ]; then
    if [ "$(cat "$trial")" = new ]; then
        echo started >"$trial"
        /usr/bin/python3 -m ui.app "$@"
        rc=$?
        [ -f "$trial" ] || exit $rc                              # it ran long enough and was kept
        if [ $rc -eq 0 ]; then echo new >"$trial"; exit 0; fi    # closed early, but by the user
    fi
    echo "$(date '+%F %T') update: the new version didn't start; putting the previous one back"
    root=$PWD
    (cd .update/previous && exec /usr/bin/python3 -m host.update.install restore "$root") || exit 1
fi
exec /usr/bin/python3 -m ui.app "$@"
