#!/usr/bin/env bash
# The window version.
ROOT="$(dirname "$(dirname "$(readlink -f "$0")")")"
export PYWEBVIEW_GUI=qt

problem() {
    echo "$1" >&2
    [ -t 2 ] && return
    if command -v zenity >/dev/null 2>&1; then zenity --error --no-markup --title="AIO Downloader" --text="$1"
    elif command -v kdialog >/dev/null 2>&1; then kdialog --error "$1"
    elif command -v notify-send >/dev/null 2>&1; then notify-send "AIO Downloader" "$1"
    fi
}

if ! "$ROOT/.venv/bin/python" -c 'import webview' >/dev/null 2>&1; then
    problem "AIO Downloader is not set up yet (or its folder was moved). In a terminal, run: bash linux/setup.sh"
    exit 1
fi
run() { "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_gui.py" "$@"; }
# started from a menu or app there is no terminal, so keep any error in a file
if [ ! -t 2 ]; then mkdir -p "$ROOT/data"; exec 2>"$ROOT/data/start.log"; fi
if ! run "$@"; then
    problem "AIO Downloader could not start. The reason is in data/start.log in its folder."
    exit 1
fi
