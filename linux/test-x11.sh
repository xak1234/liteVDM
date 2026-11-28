#!/usr/bin/env bash
# Runs against its own virtual X server so a developer's workspaces stay untouched.
set -euo pipefail
binary=$(realpath "${1:-../dist/liteVDM-linux-x86_64}")
if [[ ${2:-} != --isolated ]]; then
    "$binary" --version
    if XDG_SESSION_TYPE=wayland "$binary" >/dev/null 2>&1; then
        echo 'Expected an unsupported-session exit' >&2
        exit 1
    fi
    export XDG_SESSION_TYPE=x11
    unset WAYLAND_DISPLAY
    exec xvfb-run -a -s '-screen 0 1280x800x24 -nolisten tcp' bash "$0" "$binary" --isolated
fi

tmp=$(mktemp -d)
wm_pid='' app_pid='' client_pid=''
cleanup() {
    for pid in "$app_pid" "$client_pid" "$wm_pid"; do
        if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
    done
    rm -rf -- "$tmp"
}
trap cleanup EXIT
wait_for() {
    local attempts=70
    until "$@"; do
        if (( --attempts == 0 )); then echo "Timed out waiting for $*" >&2; return 1; fi
        sleep 0.1
    done
}
matches() { [[ $(xprop -root "$1") == *"= $2" ]]; }
openbox >"$tmp/wm.log" 2>&1 & wm_pid=$!
wm_ready() { [[ $(xprop -root _NET_SUPPORTING_WM_CHECK) == *0x* ]]; }
wait_for wm_ready
wmctrl -n 3
wait_for matches _NET_NUMBER_OF_DESKTOPS 3
"$binary" >"$tmp/app.log" 2>&1 & app_pid=$!
find_panel() { xdotool search --onlyvisible --class '^LiteVDM$' >"$tmp/panel"; }
wait_for find_panel
panel=$(head -1 "$tmp/panel")
click() { xdotool mousemove --sync --window "$panel" "$1" 28 click "$2"; }

click 140 1
wait_for matches _NET_CURRENT_DESKTOP 1
xmessage -name litevdm-test-client -title liteVDM-test-client -geometry 220x90+550+350 test >"$tmp/client.log" 2>&1 & client_pid=$!
find_client() { xdotool search --onlyvisible --name '^liteVDM-test-client$' >"$tmp/client"; }
wait_for find_client
client=$(head -1 "$tmp/client")
xdotool windowactivate --sync "$client"
is_active() { [[ $(xdotool getactivewindow) == "$client" ]]; }
wait_for is_active
click 55 3
moved() { [[ $(xprop -id "$client" _NET_WM_DESKTOP) == *'= 0' ]]; }
wait_for moved
wait_for matches _NET_CURRENT_DESKTOP 1

click 302 1
wait_for matches _NET_NUMBER_OF_DESKTOPS 4
click 320 2
wait_for matches _NET_NUMBER_OF_DESKTOPS 3
click 326 1
wait "$app_pid"
app_pid=''
echo 'PASS: workspace switch, active-window move, stay on desktop, add, remove and quit'
