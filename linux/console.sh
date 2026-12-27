#!/usr/bin/env bash
# The console version. Options are passed on, for example:   bash linux/console.sh --help
ROOT="$(dirname "$(dirname "$(readlink -f "$0")")")"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Run this first:  bash linux/setup.sh" >&2
    exit 1
fi
exec "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_downloader.py" "$@"
