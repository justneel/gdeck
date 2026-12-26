#!/bin/bash
# Run every test file, four at a time; the ones that measure time run alone afterwards.
#
#   tools/run_tests.sh             (needs a display: xvfb-run -a tools/run_tests.sh)
#
# A file that fails gets one more try on its own, and the output says so. PYTHON=... picks the Python.
cd "$(dirname "$0")/.." || exit 1
export PYTHON=${PYTHON:-python3}
ALONE="ui/tests/test_mainlock.py"
LOGS=$(mktemp -d)
export LOGS
trap 'rm -rf "$LOGS"' EXIT

run_one() {
    log=$LOGS/$(echo "$1" | tr / _).log
    if "$PYTHON" "$1" >"$log" 2>&1; then echo "ok    $1"; else echo "$1" >>"$LOGS/failed"; fi
}
export -f run_one

ls {comm,ui,host}/tests/test_*.py | grep -vxF "$ALONE" | xargs -P 4 -I{} bash -c 'run_one {}'
for t in $ALONE; do run_one "$t"; done
[ -f "$LOGS/failed" ] || exit 0

status=0
mv "$LOGS/failed" "$LOGS/again"
while read -r t; do
    echo "FAIL  $t (first try)"
    tail -n 40 "$LOGS/$(echo "$t" | tr / _).log"
    if "$PYTHON" "$t"; then echo "ok    $t (second try)"; else echo "FAIL  $t"; status=1; fi
done <"$LOGS/again"
exit $status
