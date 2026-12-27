#!/bin/bash
# Sets up AIO Downloader on a Mac. In Terminal, type "bash " (with the space), drag this file into the
# window and press Return. Python packages go into a ".venv" folder next to it.
set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd -P)"
case "$ROOT" in *'$'*) echo "Please move this folder somewhere without a \$ in its name, then run setup again."; exit 1 ;; esac
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"

find_python() {
    PY=""
    for name in python3.13 python3.12 python3.11 python3.10 python3.14 python3; do
        found="$(command -v "$name" 2>/dev/null)" || continue
        # Apple's placeholder opens an "install developer tools" pop-up when those are missing
        [ "$found" = /usr/bin/python3 ] && ! xcode-select -p >/dev/null 2>&1 && continue
        # Apple's own python3 is too old, so ask each one
        if "$found" -c 'import sys, venv, ensurepip; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
            PY="$found"
            return
        fi
    done
}

need=""
find_python
[ -n "$PY" ] || need="python@3.13"
{ command -v ffmpeg && command -v ffprobe; } >/dev/null 2>&1 || need="$need ffmpeg"

if [ -n "$need" ]; then
    if ! command -v brew >/dev/null 2>&1; then
        echo "This needs Homebrew, a free installer for Mac programs."
        echo "Get it from https://brew.sh (run the command shown there), then run this setup again."
        exit 1
    fi
    echo "These are needed:  brew install $need"
    if [ "$(uname -m)" = "x86_64" ]; then
        echo "Note: on an Intel Mac, Homebrew may have to build these itself, which can take an hour or more."
    fi
    read -r -p "Run that now? (y/n) " answer
    case "$answer" in [Yy]*) brew install $need ;; *) echo "Nothing was installed."; exit 1 ;; esac
    find_python
    [ -n "$PY" ] || { echo "Python 3.10 or newer still wasn't found. Close Terminal, open it again and rerun this."; exit 1; }
fi

echo "Installing the Python packages (this can take a few minutes)..."
"$PY" -m venv --clear .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet colorama tqdm keyring pywebview certifi
.venv/bin/python -m pip install --quiet --upgrade adventuresinodyssey --no-deps

# An app made here, on this Mac, opens with a double-click and no security warning.
app="$HOME/Applications/AIO Downloader.app"
mkdir -p "$app/Contents/MacOS"
cat > "$app/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>AIO Downloader</string>
  <key>CFBundleExecutable</key><string>start</string>
  <key>CFBundleIdentifier</key><string>io.github.davk-418.aio-downloader</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
</dict></plist>
PLIST
printf '#!/bin/bash\nexec /bin/bash %q\n' "$ROOT/mac/start.sh" > "$app/Contents/MacOS/start"
chmod +x "$app/Contents/MacOS/start"

echo
echo "Done. Open \"AIO Downloader\" from the Applications folder in your home folder (or search Spotlight)."
echo "If you move this folder, run this setup again."
