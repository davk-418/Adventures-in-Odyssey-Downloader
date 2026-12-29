#!/bin/bash
# The window version. The AIO Downloader app runs this.
cd "$(dirname "$0")/.."
ROOT="$(pwd -P)"
# apps opened from Finder don't see Homebrew's programs (ffmpeg) without this
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

problem() {
    echo "$1" >&2
    [ -t 2 ] && return
    osascript -e 'on run words' -e 'display alert "AIO Downloader" message (item 1 of words)' -e 'end run' "$1"
}

certs="$("$ROOT/.venv/bin/python" -c 'import certifi; print(certifi.where())' 2>/dev/null)" && export SSL_CERT_FILE="$certs"
if ! "$ROOT/.venv/bin/python" -c 'import webview' >/dev/null 2>&1; then
    problem "AIO Downloader is not set up yet (or its folder was moved). Run mac/setup.sh again."
    exit 1
fi
run() { "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_gui.py" "$@"; }
# started from a menu or app there is no terminal, so keep any error in a file
if [ ! -t 2 ]; then mkdir -p "$ROOT/data"; exec 2>"$ROOT/data/start.log"; fi
if ! run "$@"; then
    problem "AIO Downloader could not start. The reason is in data/start.log in its folder."
    exit 1
fi
