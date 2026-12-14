#!/bin/bash
# Test-session helper, run on the Mac: deploy gDeck to the Redline's Pi and drive it over SSH.
#
#   tools/pi.sh deploy            stage ui/ comm/ host/ launcher/, compile-check, install into ~/rtcnc/gdeck,
#                                 turn remote control on, restart gDeck if the machine is idle
#   tools/pi.sh r <cmd> [k=v ...] gDeck remote control (ui/remote.py), e.g. r status, r raw line='$$'
#   tools/pi.sh shot [out.png]    screenshot of the touchscreen, copied back (default work/pi-screen.png)
#   tools/pi.sh log [n]           last n lines of ~/rtcnc/gdeck/launcher.log
#   tools/pi.sh fw-stage <bin>    copy a firmware image to ~/.config/gdeck/firmware/grblhal.bin and the
#                                 stock flash backup (from work/) if missing
#   tools/pi.sh fw-install        flag install_grblhal and restart gDeck: launch.sh flashes before the
#                                 selector (stock -> RealTime's bootloader -> jump image -> ROM DFU, or a
#                                 controller already in ROM DFU after SW1), see docs/install.md
#   tools/pi.sh ssh <command>     anything else on the Pi
#
# Set PI=user@host to the Pi's address.
set -euo pipefail
PI=${PI:?set PI=user@host}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SSH=(ssh -o ConnectTimeout=8 -o BatchMode=yes "$PI")

remote() {   # quote each argument for the remote shell
    local q=() a
    for a in "$@"; do q+=("$(printf '%q' "$a")"); done
    "${SSH[@]}" "cd ~/rtcnc/gdeck && python3 -m ui.remote ${q[*]}"
}

# Idle check before a restart: remote control if it's on, else the launcher log (see the
# restart-after-deploy rule: never restart during homing, a job or a jog).
idle_or_stopped() {
    "${SSH[@]}" 'cd ~/rtcnc/gdeck
        if ! pgrep -f "^/usr/bin/python3 -m [u]i.app" >/dev/null; then echo stopped; exit 0; fi
        if [ -S ~/.config/gdeck/remote.sock ]; then
            python3 -m ui.remote status 2>/dev/null | python3 -c "import json,sys
d=json.load(sys.stdin); st=(d.get(\"status\") or {}).get(\"state\")
print(\"idle\" if (not d.get(\"busy\") and not d.get(\"job_running\") and st in (\"IDLE\",\"SPINDLE_ERROR\",\"ALARM\",\"ESTOP\",None)) else \"busy:%s\" % st)"
            exit 0
        fi
        log=~/rtcnc/gdeck/launcher.log
        awk "/launch: starting custom UI/{s=\"\";a=0;b=0} /routine_start/{a++} /routine_done/{b++} /gdeck: state/{s=\$0} END{print (a==b && (s ~ /state=1( |$)/ || s ~ /state=20( |$)/ || s==\"\")) ? \"idle\" : \"busy:log\"}" "$log"'
}

restart_gdeck() {
    local s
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
        rsync -a --delete --exclude '__pycache__' --exclude 'tests/' \
            -e "ssh -o BatchMode=yes" "$ROOT/ui" "$ROOT/comm" "$ROOT/host" "$ROOT/launcher" "$PI:$stage/"
        "${SSH[@]}" "set -e; cd $stage
            chmod -R go-w ui comm host launcher
            chmod 755 launcher/*.sh ui/run.sh launcher/selector.py launcher/hold_controller.py launcher/stock_firmware.py launcher/install_grblhal.py launcher/import_stock.py
            for f in launcher/*.sh ui/run.sh; do bash -n \$f; done
            /usr/bin/python3 -m compileall -q ui comm host launcher >/dev/null
            /usr/bin/python3 -c 'import comm.controllers.rtsce.machine, ui.remote, comm.controllers.firmware'
            cd ~; G=rtcnc/gdeck; for d in ui comm host launcher; do rm -rf \$G/\$d.old; [ -d \$G/\$d ] && mv \$G/\$d \$G/\$d.old; mv $stage/\$d \$G/\$d; done
            rm -rf \$G/*.old $stage
            echo \"\$(date +%F) $(git -C "$ROOT" rev-parse --short HEAD) (tools/pi.sh)\" > \$G/VERSION
            mkdir -p ~/.config/gdeck && touch ~/.config/gdeck/remote_control"
        echo "installed in ~/rtcnc/gdeck; remote control flag set"
        restart_gdeck ;;
    restart) restart_gdeck ;;
    r) shift; remote "$@" ;;
    shot)
        out=${2:-$ROOT/work/pi-screen.png}
        remote screenshot path=/tmp/gdeck-screen.png >/dev/null
        scp -q -o BatchMode=yes "$PI:/tmp/gdeck-screen.png" "$out"
        echo "$out" ;;
    log) "${SSH[@]}" "tail -n ${2:-60} ~/rtcnc/gdeck/launcher.log" ;;
    fw-stage)
        bin=${2:?firmware .bin}
        "${SSH[@]}" 'mkdir -p ~/.config/gdeck/firmware'
        scp -q -o BatchMode=yes "$bin" "$PI:.config/gdeck/firmware/grblhal.bin"
        if ! "${SSH[@]}" 'test -s ~/.config/gdeck/firmware/stock-flash.bin'; then
            scp -q -o BatchMode=yes "$ROOT/work/stock-flash.bin" "$PI:.config/gdeck/firmware/stock-flash.bin"
            echo "stock flash backup copied"
        fi
        "${SSH[@]}" 'cd ~/rtcnc/gdeck && python3 -c "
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
    *) sed -n '2,20p' "$0"; exit 2 ;;
esac
