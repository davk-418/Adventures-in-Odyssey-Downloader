#!/bin/bash
# The console version. Options are passed on, for example:   bash mac/console.sh --help
cd "$(dirname "$0")/.."
ROOT="$(pwd -P)"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    echo "Run this first:  bash mac/setup.sh" >&2
    exit 1
fi
certs="$("$ROOT/.venv/bin/python" -c 'import certifi; print(certifi.where())' 2>/dev/null)" && export SSL_CERT_FILE="$certs"
exec "$ROOT/.venv/bin/python" -B "$ROOT/app/aio_downloader.py" "$@"
