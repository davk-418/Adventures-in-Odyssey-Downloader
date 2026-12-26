#!/bin/bash
# The console version. Options are passed on, for example:   bash mac/console.sh --help
cd "$(dirname "$0")/.."
ROOT="$(pwd -P)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Run this first:  bash mac/setup.sh" >&2
    exit 1
fi
exec "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_downloader.py" "$@"
