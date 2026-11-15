#!/bin/bash
# Entry point the launcher runs for "Custom UI" (installed as rcnc/ui/run.sh). Exit 0 = back to the
# selector. rcnc/ holds both packages: rcnc/ui (this) and rcnc/redline (communication layer).
cd "$(dirname "$0")/.." || exit 1
exec /usr/bin/python3 -m ui.app "$@"
