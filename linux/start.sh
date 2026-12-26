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

if ! "$ROOT/.venv/bin/python" -c 'import webview' >/dev/null 2>&1; then
    problem "AIO Downloader is not set up yet (or its folder was moved). Run mac/setup.sh again."
    exit 1
fi
if ! "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_gui.py"; then
    problem "AIO Downloader could not start. In Terminal, run mac/start.sh with bash to see why."
    exit 1
fi
