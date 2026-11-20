#!/bin/bash
# Entry point the launcher runs for "gDeck" (installed as gdeck/ui/run.sh). Exit 0 = back to the
# selector. gdeck/ holds both packages: gdeck/ui (this) and gdeck/comm (communication layer).
cd "$(dirname "$0")/.." || exit 1
exec /usr/bin/python3 -m ui.app "$@"
