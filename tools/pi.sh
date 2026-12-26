#!/bin/bash
# Test-session helper, run on the Mac: deploy gDeck to the Redline's Pi and drive it over SSH.
#
#   tools/pi.sh deploy            stage ui/ comm/ host/ (and launcher/ if you have it), compile-check, install into gDeck's folder (below),
#                                 turn remote control on, restart gDeck if the machine is idle
#   tools/pi.sh r <cmd> [k=v ...] gDeck remote control (ui/remote.py), e.g. r status, r raw line='$$'
#   tools/pi.sh shot [out.png]    screenshot of the touchscreen, copied back (default work/pi-screen.png)
#   tools/pi.sh log [n]           last n lines of launcher.log
#   tools/pi.sh fw-stage <bin>    copy a firmware image to ~/.config/gdeck/firmware/grblhal.bin and the
#                                 stock flash backup (STOCK_FLASH) if missing
#   tools/pi.sh fw-install        ask the launcher to flash that image at its next start, and restart gDeck
#                                 (needs the launcher, which isn't in this repo)
#   tools/pi.sh ssh <command>     anything else on the Pi
#
# The Pi's address: PI=user@host, or a line PI=user@host in tools/pi.local (git-ignored), which can
# also set STOCK_FLASH, the stock flash backup fw-stage copies (default work/stock-flash.bin).
# Where gDeck lives on the Pi depends on how it was installed:
#   --install=rtcnc       ~/rtcnc/gdeck (inside RealTime's folder)
#   --install=standalone  ~/gdeck (gDeck separate from rtcnc/)
# Without the flag (or GDECK_INSTALL=...), the Pi is asked: ~/rtcnc/gdeck if it exists, else ~/gdeck.
# The flag goes first: tools/pi.sh --install=standalone deploy
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENV_PI=${PI:-}
if [ -f "$ROOT/tools/pi.local" ]; then . "$ROOT/tools/pi.local"; fi
PI=${ENV_PI:-${PI:-}}
STOCK_FLASH=${STOCK_FLASH:-$ROOT/work/stock-flash.bin}
case "${1:-}" in ""|-h|--help) ;; *) : "${PI:?set PI=user@host, or put it in tools/pi.local}" ;; esac
SSH=(ssh -o ConnectTimeout=8 -o BatchMode=yes "$PI")

INSTALL=${GDECK_INSTALL:-}
case "${1:-}" in --install=*) INSTALL=${1#--install=}; shift ;; esac
gdeck_dir() {   # gDeck's folder on the Pi, relative to the home folder
    case "$INSTALL" in
        rtcnc) echo rtcnc/gdeck ;;
        standalone) echo gdeck ;;
        "") "${SSH[@]}" 'if [ -d ~/rtcnc/gdeck ]; then echo rtcnc/gdeck; else echo gdeck; fi' ;;
        *) echo "unknown --install=$INSTALL (rtcnc or standalone)" >&2; exit 2 ;;
    esac
}
case "${1:-}" in ""|-h|--help) ;; *) G=$(gdeck_dir) ;; esac

remote() {   # quote each argument for the remote shell
    local q=() a
    for a in "$@"; do q+=("$(printf '%q' "$a")"); done
    "${SSH[@]}" "cd ~/$G && python3 -m ui.remote ${q[*]}"
}

# Idle check before a restart: remote control if it's on, else the launcher log (see the
# restart-after-deploy rule: never restart during homing, a job or a jog).
idle_or_stopped() {
    "${SSH[@]}" 'cd ~/'"$G"'
        if ! pgrep -f "^/usr/bin/python3 -m [u]i.app" >/dev/null; then echo stopped; exit 0; fi
        if [ -S ~/.config/gdeck/remote.sock ]; then
            python3 -m ui.remote status 2>/dev/null | python3 -c "import json,sys
d=json.load(sys.stdin); st=(d.get(\"status\") or {}).get(\"state\")
print(\"idle\" if (not d.get(\"busy\") and not d.get(\"job_running\") and st in (\"IDLE\",\"SPINDLE_ERROR\",\"ALARM\",\"ESTOP\",None)) else \"busy:%s\" % st)"
            exit 0
        fi
        log=~/'"$G"'/launcher.log
        awk "/launch: starting custom UI/{s=\"\";a=0;b=0} /routine_start/{a++} /routine_done/{b++} /gdeck: state/{s=\$0} END{print (a==b && (s ~ /state=1( |$)/ || s ~ /state=20( |$)/ || s==\"\")) ? \"idle\" : \"busy:log\"}" "$log"'
}

restart_gdeck() {
    local s age
    # launch.sh counts an exit within FAST_FAIL (15 s) of the start as "gDeck failed to start" and
    # starts stock RTS-X instead (2026-12-14: that reflashed RealTime's firmware mid-install).
    # Let gDeck run at least 20 s before stopping it.
    age=$("${SSH[@]}" 'p=$(pgrep -of "^/usr/bin/python3 -m [u]i.app"); [ -n "$p" ] && ps -o etimes= -p "$p" | tr -d " " || echo 999')
    if [ "${age:-999}" -lt 20 ]; then
        echo "gDeck started ${age} s ago; waiting $((20 - age)) s so the launcher doesn't fall back to stock"
        sleep $((20 - age))
    fi
    s=$(idle_or_stopped)
    case "$s" in
        idle) "${SSH[@]}" 'pkill -TERM -f "^/usr/bin/python3 -m [u]i.app"'; echo "gDeck restarted (selector starts it again in ~5 s)" ;;
        stopped) echo "gDeck isn't running; the runner starts launch.sh within a minute" ;;
        *) echo "not restarting: machine $s. Installed; tap Exit on the screen or run: tools/pi.sh restart" ; return 1 ;;
    esac
}

case "${1:-}" in
    deploy)
        stage=gdeck-stage
        DIRS=(ui comm host)
        if [ -d "$ROOT/launcher" ]; then DIRS+=(launcher); fi
        rsync -a --delete --exclude '__pycache__' --exclude 'tests/' \
            -e "ssh -o BatchMode=yes" "${DIRS[@]/#/$ROOT/}" "$PI:$stage/"
        "${SSH[@]}" "set -e; cd $stage
            chmod -R go-w ${DIRS[*]}
            chmod 755 ui/run.sh
            if [ -d launcher ]; then chmod 755 launcher/*.sh launcher/*.py; fi
            for f in ui/run.sh \$(ls launcher/*.sh 2>/dev/null); do bash -n \$f; done
            /usr/bin/python3 -m compileall -q ${DIRS[*]} >/dev/null
            /usr/bin/python3 -c 'import comm.controllers.rtsce.machine, ui.remote, comm.controllers.firmware'
            cd ~; G=$G; mkdir -p \$G; for d in ${DIRS[*]}; do rm -rf \$G/\$d.old; [ -d \$G/\$d ] && mv \$G/\$d \$G/\$d.old; mv $stage/\$d \$G/\$d; done
            rm -rf \$G/*.old $stage
            v=\"\$(date +%F) $(git -C "$ROOT" rev-parse --short HEAD) (tools/pi.sh)\"
            echo \"\$v\" > \$G/VERSION
            printf '{\"version\": \"%s\", \"commit\": \"%s\", \"time\": %s}' \"\$v\" $(git -C "$ROOT" log -1 --format='%H %ct') > \$G/release.json
            rm -f \$G/.update/trial
            mkdir -p ~/.config/gdeck && touch ~/.config/gdeck/remote_control"
        echo "installed in ~/$G; remote control flag set"
        restart_gdeck ;;
    restart) restart_gdeck ;;
    r) shift; remote "$@" ;;
    shot)
        out=${2:-$ROOT/work/pi-screen.png}
        remote screenshot path=/tmp/gdeck-screen.png >/dev/null
        scp -q -o BatchMode=yes "$PI:/tmp/gdeck-screen.png" "$out"
        echo "$out" ;;
    log) "${SSH[@]}" "tail -n ${2:-60} ~/$G/launcher.log" ;;
    fw-stage)
        bin=${2:?firmware .bin}
        "${SSH[@]}" 'mkdir -p ~/.config/gdeck/firmware'
        scp -q -o BatchMode=yes "$bin" "$PI:.config/gdeck/firmware/grblhal.bin"
        if ! "${SSH[@]}" 'test -s ~/.config/gdeck/firmware/stock-flash.bin'; then
            scp -q -o BatchMode=yes "$STOCK_FLASH" "$PI:.config/gdeck/firmware/stock-flash.bin"
            echo "stock flash backup copied"
        fi
        "${SSH[@]}" 'cd ~/'"$G"' && python3 -c "
import sys; sys.path.insert(0, \".\")
from comm.controllers import firmware as F
F.check_bootloader(open(F.STOCK_BACKUP, \"rb\").read())
import os; img = open(os.path.expanduser(\"~/.config/gdeck/firmware/grblhal.bin\"), \"rb\").read()
F.check_grblhal(img); print(\"firmware staged and checked:\", len(img), \"bytes\")"' ;;
    fw-install)
        "${SSH[@]}" 'touch ~/.config/gdeck/install_grblhal'
        echo "flag set; gDeck has to exit for launch.sh to run the install"
        restart_gdeck ;;
    ssh) shift; "${SSH[@]}" "$*" ;;
    *) sed -n '2,21p' "$0"; exit 2 ;;
esac
