#!/usr/bin/env bash
# Sets up AIO Downloader on Linux. Run from the program's folder:   bash linux/setup.sh
# Python packages go into a ".venv" folder here. System programs are only installed if you say yes.
set -e
cd "$(dirname "$(readlink -f "$0")")/.."
ROOT="$PWD"
case "$ROOT" in *'$'*) echo "Please move this folder somewhere without a \$ in its name, then run setup again."; exit 1 ;; esac

has() { command -v "$1" >/dev/null 2>&1; }
missing=()
{ has python3 && python3 -c 'import ensurepip, venv' >/dev/null 2>&1; } || missing+=(python)
{ has ffmpeg && has ffprobe; } || missing+=(ffmpeg)
has curl || missing+=(curl)
{ ldconfig -p 2>/dev/null || /sbin/ldconfig -p; } | grep -q 'libxcb-cursor\.so\.0' || missing+=(xcb)

if [ ${#missing[@]} -gt 0 ]; then
    if has apt-get;   then install="sudo apt-get install"; names="python=python3-venv ffmpeg=ffmpeg curl=curl xcb=libxcb-cursor0"
    elif has dnf;     then install="sudo dnf install";     names="python=python3 ffmpeg=ffmpeg-free curl=curl xcb=xcb-util-cursor"
    elif has pacman;  then install="sudo pacman -S --needed"; names="python=python ffmpeg=ffmpeg curl=curl xcb=xcb-util-cursor"
    elif has zypper;  then install="sudo zypper install";  names="python=python3 ffmpeg=ffmpeg curl=curl xcb=libxcb-cursor0"
    else
        echo "Please install these with your package manager, then run this again:"
        echo "  Python 3 with venv, FFmpeg, curl, and the xcb-cursor library"
        exit 1
    fi
    packages=()
    for m in "${missing[@]}"; do
        for pair in $names; do [ "${pair%%=*}" = "$m" ] && packages+=("${pair#*=}"); done
    done
    echo "These system packages are needed:  $install ${packages[*]}"
    read -r -p "Run that now? It will ask for your password. (y/n) " answer
    case "$answer" in [Yy]*) ;; *) echo "Nothing was installed."; exit 1 ;; esac
    if ! { has sudo && { ! has apt-get || sudo apt-get update; } && $install "${packages[@]}"; }; then
        echo
        echo "Installing did not work. If your account can't use sudo, run this as the administrator"
        echo "(type  su -  first), then run this setup again:"
        echo "    ${install#sudo } ${packages[*]}"
        exit 1
    fi
fi

echo "Installing the Python packages (a few hundred MB, this can take a while)..."
python3 -m venv --clear .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet colorama tqdm keyring 'pywebview[qt]'
.venv/bin/python -m pip install --quiet --upgrade adventuresinodyssey --no-deps

apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$apps"
# characters that are special inside a menu entry
safe=$(printf '%s' "$ROOT/linux/start.sh" | sed -e 's/\\/\\\\\\\\/g' -e 's/["`$]/\\\\&/g' -e 's/%/%%/g')
cat > "$apps/aio-downloader.desktop" <<ENTRY
[Desktop Entry]
Type=Application
Name=AIO Downloader
Comment=Download Adventures in Odyssey Club episodes
Exec=bash "$safe"
Icon=folder-music
Terminal=false
Categories=AudioVideo;Audio;
ENTRY
has update-desktop-database && update-desktop-database "$apps" >/dev/null 2>&1 || true

echo
echo "Done. Open \"AIO Downloader\" from your apps menu, or run:  bash linux/start.sh"
echo "If you move this folder, run this setup again."
