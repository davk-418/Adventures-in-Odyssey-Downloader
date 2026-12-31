#!/usr/bin/env python3
r"""
AIO Downloader (console)  -  Windows 10/11.  Start it with "AIO Downloader (console).bat".

Type what you want in plain words (an episode number, a title, an album, a Club season, a series, a
collection), or paste links from the Club website: episodes, albums, series, collections and playlists.
A .aiopl playlist file works too (drag it into the window). Type h while running for the full list.

Signing in: if you already signed in with the window version ("Stay signed in"), this uses that sign-in.
Otherwise it asks for a cURL copied from the Club website. Your password is never asked for.

Files are saved as MP3 (V0) with cover art and these tags: title, artist, album artist, album, track
number and genre. --format m4a keeps the Club's original audio without converting; also m4b and opus.

Unattended use:
    python aio_downloader.py --select "886-897" --curl-file session.txt --dir D:\AIO --log run.txt
    python aio_downloader.py --select "club season 8" --dry-run        (lists files, downloads nothing)

q (several downloads) or Ctrl+C cancels without closing the window.

Folders: this file and catalog.json (the episode list) are in "app"; your settings, saved sign-in and
cover cache are in "data". "update" refreshes the episode list from the Club.

Needs: Python 3, ffmpeg + ffprobe on PATH (curl.exe ships with Windows), and  pip install colorama tqdm
"""

# HOW THIS FILE IS LAID OUT, top to bottom:
#   settings and start-up checks
#   printing, the log, cancelling, and pacing requests to the Club
#   saved settings and typed input (folders, cURL text)
#   the catalog: loading it, tidying it, looking things up
#   file names and tags
#   downloading, cover art, and converting with ffmpeg
#   signing in and asking the Club for download links
#   search: turning typed words into episodes
#   pasted links, playlists, and updating from the Club
#   running downloads (one at a time or several together)
#   the console program itself: the commands and the main loop
#
# THE MAIN IDEA
#   A "record" (often written rec or e) is a dictionary describing one episode: number,
#   suffix (the letter in 731a), title, audio_path, id, cover pictures and "collection"
#   (the album or season it belongs to). "also" lists other collections that repeat it.
#   The window version (aio_gui.py) imports this file and uses the same functions.
#
import argparse
import base64
import difflib
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse, urlsplit, urlunsplit

# ——— Settings you may want to change ————————————————————————————————————
# Values here are the defaults. The ones a person can change while the program runs are
# copied into CONFIG and OPTIONS further down.
ARTIST = "Adventures in Odyssey"   # set to "" to leave the artist tag empty
OUTPUT_FORMAT = "mp3"              # "mp3" or "m4a" (m4a keeps the original AAC audio: no re-encode)
MP3_QUALITY = "V0"                 # "V0" (best variable bitrate), "V2", or a fixed bitrate such as "320k"
GENRE = "Audio Drama"              # set to "" to leave the genre empty
TARGET_LONG_SIDE = 800             # cover: longest side in pixels
UPSCALE_SMALL_COVERS = True        # False = never enlarge a cover, only shrink
PREFERRED_MAX_COVER_BYTES = 500_000
HARD_MAX_COVER_BYTES = 1_000_000
QSCALE_STEPS = [3, 5, 8, 12, 16, 24]   # ffmpeg JPEG quality, best first
MIN_AUDIO_BYTES = 50_000
API_BASE = "https://fotf.my.site.com/aio/services/apexrest/v1"
APP_ORIGIN = "https://app.adventuresinodyssey.com"
API_DELAY_SECONDS = 2.0            # pause between API lookups (one at a time, like normal use)
CONFIRM_ABOVE = 20                 # ask before a selection larger than this
ALLOWED_MEDIA_DOMAINS = ("adventuresinodyssey.com",)   # only download from the Club's own media host
DEFAULT_WORKERS = 3                # episodes downloaded at the same time ("t 4" changes it)
MAX_WORKERS = 6
CATALOG_STALE_DAYS = 60            # warn when catalog.json is older than this
EXPECTED_CATALOG_VERSION = 2
DURATION_TOLERANCE_SECONDS = 3.0   # a finished file may be this much shorter than the download
STALE_PART_SECONDS = 600           # leftover temp files older than this are removed at startup
ONE_FOLDER = "Adventures in Odyssey"   # the single subfolder of the "one" choice below
# folders: "each" = a subfolder per album/season/series, "one" = a single subfolder, "none" = no subfolder
# CONFIG is what will be saved (file type, quality, folder style). OPTIONS is how to behave
# (replace existing files? only pretend? allowed to ask questions?).
CONFIG = {"format": OUTPUT_FORMAT, "quality": MP3_QUALITY, "folders": "each"}
FOLDER_CHOICES = {"each": "a folder per album or season", "one": f'everything in one "{ONE_FOLDER}" folder',
                  "none": "no subfolders"}
VERSION = "V9.9"                    # raise this with every released change (Vx.x); see CHANGELOG.md

# Output formats, and the quality choices of each (the first is the default). The source is AAC 256k, so
# nothing sounds better than m4a "original"; the other choices trade size or compatibility.
FORMATS = {
    "mp3":  ["V0", "V1", "V2", "V4", "V6", "320k", "256k", "192k", "128k", "96k", "64k"],
    "m4a":  ["original", "192k", "128k", "96k", "64k"],
    "m4b":  ["original", "192k", "128k", "96k", "64k"],          # audiobook players remember the position
    "opus": ["128k", "96k", "64k", "48k", "32k"],
}
OPTIONS = {"overwrite": False, "dry_run": False, "interactive": True}

WINDOWS = os.name == "nt"
CURL_COPY = "Copy as cURL (Windows)" if WINDOWS else "Copy as cURL"      # what the browser's menu calls it
MAC = sys.platform == "darwin"
SETUP_COMMAND = "bash mac/setup.sh" if MAC else "bash linux/setup.sh"
WINDOW_APP = "AIO Downloader.pyw" if WINDOWS else "the AIO Downloader app" if MAC else "linux/start.sh"

# ——— Pre-req checks ————————————————————————————————————————————————————
# Stop early, with the command that fixes it, if something the program needs is not installed.
# This has to happen before colorama and tqdm are imported below.
missing_modules = []
for _mod in ("colorama", "tqdm"):
    try:
        __import__(_mod)
    except ImportError:
        missing_modules.append(_mod)
missing_tools = [t for t in ("curl", "ffmpeg", "ffprobe") if shutil.which(t) is None]
if missing_modules or missing_tools:
    if missing_modules:
        print("Missing Python packages: " + ", ".join(missing_modules))
        print("  Fix: " + ("pip install " + " ".join(missing_modules) if WINDOWS else SETUP_COMMAND))
    if missing_tools:
        print("Not found on PATH: " + ", ".join(missing_tools))
        if not WINDOWS:
            print(f"  Fix: {SETUP_COMMAND}")
        elif "curl" in missing_tools:
            print("  curl.exe ships with Windows 10 (1803+) and 11.")
        if WINDOWS and ("ffmpeg" in missing_tools or "ffprobe" in missing_tools):
            print("  Fix: winget install Gyan.FFmpeg   (then reopen cmd)")
    sys.exit(1)

from colorama import Fore, init as colorama_init  # noqa: E402
from tqdm import tqdm  # noqa: E402

colorama_init(autoreset=True)
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")   # never crash on characters cmd cannot print
    except Exception:
        pass


# The folder the program is in. "frozen" means it was packaged as a .exe, which keeps its
# files next to the .exe.
def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir(base=None):
    """Where personal files live: "data" next to "app" (or the same folder if there is no "app")."""
    base = Path(base) if base else app_dir()
    if base.name.lower() != "app":
        return base
    data = base.parent / "data"
    try:
        data.mkdir(exist_ok=True)
        for name in ("aio_settings.json", "aio_gui_session.json", "cover_cache", "aio_client.json"):
            # Move files an older version left one folder up into "data", without overwriting newer ones.
            old = base.parent / name                    # where versions before V8.0 kept them
            if old.exists() and not (data / name).exists():
                old.rename(data / name)
    except OSError:
        # If the folder cannot be created or written to, keep everything next to the program.
        return base
    return data


# Several downloads run at once on separate "threads". A lock lets only one of them at a
# time do something, so that lines of text or shared lists do not get mixed up.
PRINT_LOCK = threading.Lock()
EXTERNAL_CANCEL = threading.Event()  # set by another program (the window version) to cancel a batch
ACTIVE = set()                      # running curl/ffmpeg processes, so a cancel can stop them
ACTIVE_LOCK = threading.Lock()

try:
    import msvcrt                   # Windows only: lets "q" cancel a running batch without Enter
except ImportError:
    msvcrt = None


# Raised to get out of a conversion when the person cancels.
class Cancelled(Exception):
    pass


# ANSI_RE matches color codes, which are removed before writing to the log file.
LOG_FH = None
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def open_log(path):
    global LOG_FH
    try:
        LOG_FH = open(path, "a", encoding="utf-8", buffering=1)
        LOG_FH.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} AIO Downloader ===\n")
    except OSError as e:
        print(f"Could not open the log file: {e}")


def _write_log(text):                   # caller holds PRINT_LOCK
    if LOG_FH:
        try:
            LOG_FH.write(f"{datetime.now():%H:%M:%S} {ANSI_RE.sub('', text)}\n")
        except OSError:
            pass


# Writes the full details of an unexpected error to the log (not to the screen).
def log_exception():
    with PRINT_LOCK:
        _write_log(traceback.format_exc())


# Every message goes through here: to the screen, and to the log if --log was given.
# info, good, warn and bad differ only in color.
def _say(text):
    with PRINT_LOCK:
        print(text)
        _write_log(text)


def info(msg):
    _say(msg)


def good(msg):
    _say(Fore.GREEN + msg)


def warn(msg):
    _say(Fore.YELLOW + msg)


def bad(msg):
    _say(Fore.RED + msg)


def q_pressed():
    """True if q was pressed (Windows), or q and Enter were typed (elsewhere)."""
    if msvcrt is None:
        if not KEY_HINT:                        # the window version has a Stop button
            # select() asks "is anything waiting to be read?" without stopping to wait for it.
            return False
        try:
            if not sys.stdin.isatty() or not select.select([sys.stdin], [], [], 0)[0]:
                return False
            return sys.stdin.readline().strip().lower() == "q"
        except (OSError, ValueError):
            return False
    # On Windows, look at every key pressed since last time and see if one was q.
    pressed = False
    while msvcrt.kbhit():
        if msvcrt.getwch().lower() == "q":
            pressed = True
    return pressed


# Stop every curl and ffmpeg that is still running.
def terminate_active():
    with ACTIVE_LOCK:
        procs = list(ACTIVE)
    for p in procs:
        try:
            p.terminate()
        except OSError:
            pass


def run_tracked(cmd, cancel=None, quiet=False):
    """Run a command. It is registered so a cancel can stop it. Returns the return code."""
    sink = subprocess.DEVNULL if quiet else None
    # DEVNULL throws the program's output away. None lets it show in the window.
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=sink, stderr=sink)
    with ACTIVE_LOCK:
        ACTIVE.add(p)
    try:
        # Wait in short steps so that a cancel is noticed within about a third of a second.
        while True:
            try:
                return p.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    p.terminate()
                    p.wait()
                    return -1
    except KeyboardInterrupt:
        p.terminate()
        raise
    finally:
        with ACTIVE_LOCK:
            ACTIVE.discard(p)


class ApiGate:
    """Spaces API lookups at least `delay` seconds apart, across all threads."""

    def __init__(self, delay):
        self.delay = delay
        self.lock = threading.Lock()
        self.last = 0.0

    def wait(self, cancel):
        # Holding the lock while sleeping makes other threads queue up behind this one.
        with self.lock:
            while cancel is None or not cancel.is_set():
                remaining = self.last + self.delay - time.time()
                if remaining <= 0:
                    break
                time.sleep(min(remaining, 0.1))
            self.last = time.time()


API_GATE = ApiGate(API_DELAY_SECONDS)     # every API request, from every thread, goes through this


# ——— Saved settings (folder and thread count only; never tokens) ——————————
def load_settings(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_settings(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
    except OSError:
        pass


# Windows tools save text in different ways. The first two bytes tell UTF-16 apart.
def read_text_file(path):
    """Read a text file saved by any Windows tool (PowerShell and Notepad may write UTF-16 or add a BOM)."""
    data = Path(path).read_bytes()
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return data.decode(encoding, "replace")


# Accepts V0 to V9, a bitrate such as 128k, or the word original.
def valid_quality(value):
    return bool(re.fullmatch(r"[Vv][0-9]|\d{2,3}k?|original", value))


def quality_arg(value):
    if not valid_quality(value):
        raise argparse.ArgumentTypeError("use V0 (best) to V9, a bitrate such as 128k, or original")
    return value


def resolve_download_dir(raw):
    """Turn what was typed into a folder path. Returns (path, note or None)."""
    # Accept %USERPROFILE%, ~ and surrounding quotes, as people type or paste them.
    text = os.path.expanduser(os.path.expandvars(raw.strip().strip('"').strip("'")))
    cwd = os.getcwd()
    if not text or text == ".":
        return cwd, None
    if os.path.isabs(text):
        return os.path.abspath(text), None
    # normcase makes the comparison ignore upper/lower case on Windows.
    norm = lambda p: os.path.normcase(os.path.normpath(p))
    if norm(cwd) == norm(text) or norm(cwd).endswith(os.sep + norm(text)):
        return cwd, "Using current folder"
    return os.path.abspath(text), "Using relative path inside current directory"


# ——— Input helpers ——————————————————————————————————————————————————————
if os.name != "nt":
    try:
        import readline  # noqa: F401  (without it the terminal cuts a long pasted cURL line short)
    except ImportError:
        pass


def downloads_dir():
    """The Downloads folder; Linux desktops in other languages name it differently."""
    if sys.platform.startswith("linux") and shutil.which("xdg-user-dir"):
        try:
            found = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True,
                                   timeout=5).stdout.strip()
            if os.path.isdir(found) and Path(found) != Path.home():
                return found
        except (OSError, subprocess.SubprocessError):
            pass
    return str(Path.home() / "Downloads")


def dropped_path(text):
    """A file dragged into a Mac or Linux terminal arrives with backslashes before spaces."""
    path = expand_path(text)
    if os.name != "nt" and not os.path.exists(path):
        try:
            parts = shlex.split(text)
        except ValueError:
            # shlex understands the terminal's backslashes. Use it only if the result is one path.
            return path
        if len(parts) == 1:
            return expand_path(parts[0])
    return path


def expand_path(path):
    path = path.strip().strip('"').strip("'")
    return os.path.abspath(os.path.expanduser(os.path.expandvars(path)))


def ask(prompt, valid=None):
    """Read a line. 'q' quits. If `valid` is given, only those answers (lowercase) are accepted."""
    while True:
        resp = input(prompt).strip()
        if resp.lower() in ("q", "quit", "exit"):
            print("Exiting.")
            sys.exit(0)
        if valid is None:
            return resp
        if resp.lower() in valid:
            return resp.lower()
        print(f"Please enter one of {sorted(valid)} or q to quit.")


# ——— cURL parsing ————————————————————————————————————————————————————————
# A browser can copy any request as a "curl" command. It holds the address and the
# "headers", which include the proof of sign-in. These functions take that text apart.
# Windows browsers add ^ characters and others use quotes, so both styles are handled.
def _unescape_cmd(raw):
    """Undo the ^ escaping of 'Copy as cURL (Windows)'."""
    raw = raw.replace('\\^"', "\x02")                 # \^" is a literal quote inside a quoted string
    raw = re.sub(r"\^\r?\n", " ", raw)                # ^ at the end of a line continues the command
    raw = re.sub(r"\^(.)", r"\1", raw, flags=re.S)    # ^x -> x, ^^ -> ^
    return raw


def _shell_split(text):
    """Split like a shell: 'single', "double" (with \" and \\), $'ansi-c' and backslash escapes."""
    # Go through the text one character at a time, building up words. "cur" is the word so
    # far and "have" says whether one has been started.
    toks, cur, have, i, n = [], [], False, 0, len(text)
    ansi = {"n": "\n", "r": "\r", "t": "\t", "'": "'", "\\": "\\", '"': '"'}
    while i < n:
        c = text[i]
        if c.isspace():
            if have:
                toks.append("".join(cur))
                cur, have = [], False
        # $'...' is a bash style where \n, \x41 and similar stand for special characters.
        elif c == "$" and text[i + 1:i + 2] == "'":
            i += 2
            have = True
            while i < n and text[i] != "'":
                if text[i] == "\\" and i + 1 < n:
                    nxt = text[i + 1]
                    m = re.match(r"x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})", text[i + 1:])
                    if m:
                        cur.append(chr(int(m.group(1) or m.group(2), 16)))
                        i += 1 + len(m.group(0))
                        continue
                    cur.append(ansi.get(nxt, nxt))
                    i += 2
                    continue
                cur.append(text[i])
                i += 1
        elif c == "'":
            i += 1
            have = True
            while i < n and text[i] != "'":
                cur.append(text[i])
                i += 1
        elif c == '"':
            i += 1
            have = True
            while i < n and text[i] != '"':
                if text[i] == "\\" and i + 1 < n and text[i + 1] in '"\\$`':
                    cur.append(text[i + 1])
                    i += 2
                    continue
                cur.append('"' if text[i] == "\x02" else text[i])
                i += 1
        elif c == "\\" and i + 1 < n:
            cur.append(text[i + 1])
            have = True
            i += 1
        else:
            cur.append('"' if c == "\x02" else c)
            have = True
        i += 1
    if have:
        toks.append("".join(cur))
    return toks


# curl options that are followed by a value, so the value is not mistaken for the address.
CURL_OPTIONS_WITH_VALUE = {"-X", "--request", "-e", "--referer", "-o", "--output", "-d", "--data", "--data-raw",
                           "--data-binary", "--data-urlencode", "-A", "--user-agent", "-u", "--user", "-x",
                           "--proxy", "-F", "--form", "-m", "--max-time", "--connect-timeout", "-w", "-T"}


def parse_curl(lines):
    """Read a cURL copied from the browser (Windows cmd or bash style). Returns url, headers, cookie."""
    raw = "\n".join(lines)
    if '^"' in raw or re.search(r"\^\s*$", raw, re.M):
        raw = _unescape_cmd(raw)
    else:
        raw = re.sub(r"\\\r?\n", " ", raw)
    toks = _shell_split(raw)
    url, headers, cookie, i = None, [], None, 0
    while i < len(toks):
        t = toks[i]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        # -H adds a header. Range headers are skipped, because they ask for only part of a file.
        if t in ("-H", "--header") and nxt is not None:
            if not nxt.lower().startswith("range:"):
                headers.append(nxt)
            i += 2
        elif t in ("-b", "--cookie") and nxt is not None:
            cookie = nxt
            i += 2
        elif t == "--url" and nxt is not None:
            url = url or nxt
            i += 2
        elif t in CURL_OPTIONS_WITH_VALUE and nxt is not None:
            i += 2
        else:
            if url is None and re.match(r"https?://", t):
                url = t
            i += 1
    return {"url": url, "headers": headers, "cookie": cookie} if url else None


def read_curl():
    print(f"\nPaste your cURL ({CURL_COPY}) and press Enter twice. 'q' to quit.")
    lines = []
    while True:
        line = input()
        if not line.strip():
            break
        if line.strip().lower() == "q":
            print("Exiting.")
            sys.exit(0)
        lines.append(line)
    item = parse_curl(lines)
    if not item:
        bad("ERROR: No URL found in what you pasted.")
    return item


def url_expiry(url):
    # A signed link carries its own rules, including when it stops working, in a part called
    # Policy. It is base64 text with a few characters swapped, so swap them back and decode.
    """Return the signed link's expiry (epoch seconds) from its CloudFront Policy, or None."""
    policy = parse_qs(urlparse(url).query).get("Policy", [None])[0]
    if not policy:
        return None
    s = policy.replace("-", "+").replace("_", "=").replace("~", "/")
    s += "=" * (-len(s) % 4)
    try:
        data = json.loads(base64.b64decode(s))
        return int(data["Statement"][0]["Condition"]["DateLessThan"]["AWS:EpochTime"])
    except Exception:
        return None


# ——— Catalog ——————————————————————————————————————————————————————————
def clean_text(text):
    """Collapse runs of whitespace (a few catalog titles have double spaces)."""
    return re.sub(r"\s+", " ", text or "").strip()


def build_catalog_index(episodes):
    # Builds quick look-up tables so an episode can be found by audio path, id, file name or
    # number without reading the whole list each time. by_id15 is for the Club's shorter ids
    # (the same id without its last 3 characters).
    by_path, by_base, by_number, by_id, by_id15 = {}, {}, {}, {}, {}
    for e in episodes:
        by_path[e["audio_path"]] = e
        if e.get("id"):
            by_id[e["id"]] = e
            by_id15[e["id"][:15]] = e
        by_base.setdefault(e["audio_path"].rsplit("/", 1)[-1].lower(), []).append(e)
        if e.get("number") is not None:
            by_number.setdefault((e["number"], e["suffix"]), []).append(e)
        # Each title is prepared once for searching: simplified words, with endings trimmed.
        words = fold(e["title"]).split()
        stems = [stem(w) for w in words if w not in STOP_WORDS] or [stem(w) for w in words]
        e["_ix"] = {"phrase": " ".join(words), "stems": stems, "stemset": set(stems)}
    sorted_main = sorted((e for e in episodes if e.get("number") is not None and not is_bonus_rec(e)),
                         key=lambda r: r["number"])
    # A slot that is missing right after "Part 2 and 3 of 4" belongs to that combined episode (824 -> 823).
    aliases = {}
    for e in sorted_main:
        if re.search(r"(?i)\bparts?\s+\d+\s+(?:and|&)\s+\d+\s+of\s+\d+", e["title"]):
            if (e["number"] + 1, "") not in by_number:
                aliases[(e["number"] + 1, "")] = e
    # "limits" is the highest album number and season number, so the search knows that
    # "season 7 12" cannot mean season 12.
    collections = build_collections(episodes)
    limits = {}
    for c in collections:
        if c["number"] is not None:
            limits[c["kind"]] = max(limits.get(c["kind"], 0), c["number"])
    vocab = {s for e in episodes for s in e["_ix"]["stems"]}
    return {"by_path": by_path, "by_base": by_base, "by_number": by_number, "by_id": by_id, "by_id15": by_id15,
            "records": episodes,
            "sorted_main": sorted_main, "aliases": aliases, "collections": collections, "limits": limits,
            "vocab": vocab, "vocab_list": sorted(vocab),
            "max_number": max((e["number"] for e in sorted_main), default=0)}


def catalog_age_days(catalog):
    try:
        return (datetime.now() - datetime.strptime(str(catalog.get("generated")), "%Y-%m-%d")).days
    except ValueError:
        return None


CLUB_HALF_NAME = re.compile(r"Club\s+Season\s+(\d+)(?:\s*-?\s*Part\s+(\d+))?", re.I)


def split_club_seasons(episodes):
    """The Club also lists its seasons as "half albums" ("#68 \u00bd: Club Season 7", sometimes in two parts).
    File them as plain Club seasons, one per season, never as albums. Returns how many items changed."""
    seasons, changed = {}, 0
    # Gather every season's episodes. Each row is (part number, position, episode).
    for e in episodes:
        c = e.get("collection") or {}
        title = str(c.get("title") or "")
        m = None if "soundtrack" in title.lower() else CLUB_HALF_NAME.search(title)     # score music is not a season
        if c.get("kind") == "club_season":
            seasons.setdefault(c.get("number"), []).append((0, c.get("track") or 0, e))
        elif m:
            seasons.setdefault(int(m.group(1)), []).append((int(m.group(2) or 1), c.get("track") or 0, e))
            changed += 1
    for number, rows in seasons.items():
        if not any(part for part, _, _ in rows):
            continue                                      # this season was already filed correctly
        if all(e.get("number") is not None for _, _, e in rows):     # seasons run in episode-number order,
            # r is one of those rows, so r[2] is the episode itself.
            rows.sort(key=lambda r: (r[2]["number"], r[2].get("suffix") or ""))   # even if only one part was re-read
        else:
            rows.sort(key=lambda r: (r[0], r[1]))
        mains = [e for _, _, e in rows if not e.get("bonus")]
        # Number the season again from 1. Bonus items get a track but no "main track" number.
        for track, (_, _, e) in enumerate(rows, 1):
            e["collection"] = {"kind": "club_season", "number": number, "title": None, "track": track,
                               "track_total": len(rows),
                               "main_track": mains.index(e) + 1 if e in mains else None,
                               "main_track_total": len(mains)}
            e["cover"] = e.get("cover_medium") or e.get("cover")
    return changed


SKIP_LISTS = ("helpful club tips",)


def add_lists(episodes, lists):
    """Audio only in collections and series, and file every episode under the series it belongs to."""
    half = re.compile(r"^#\s*[\d.]+\s*½?\s*:\s*")       # "#50 ½: The Truth Chronicles" is The Truth Chronicles
    for group in lists:
        group["name"] = half.sub("", group["name"])
    keep = []
    # Remove repeated entries from each episode's lists, and leave out videos and the
    # "Helpful Club Tips" list.
    for e in episodes:
        cols, seen = [], set()
        for c in ([e["collection"]] if e.get("collection") else []) + list(e.get("also") or []):
            if c.get("kind") == "special":
                c["title"] = half.sub("", str(c.get("title")))
            key = (c.get("kind"), c.get("number"), str(c.get("title")).lower())
            if key not in seen:
                seen.add(key)
                cols.append(c)
        if cols:
            e["collection"], e["also"] = cols[0], cols[1:]
        entries = ([e["collection"]] if e.get("collection") else []) + list(e.get("also") or [])
        video = e.get("media") == "video"
        good_ones = [c for c in entries
                     if not (c.get("kind") == "special" and (video or str(c.get("title")).lower() in SKIP_LISTS))]
        if len(good_ones) != len(entries):
            if not good_ones:
                if video or str((entries[0] or {}).get("title")).lower() in SKIP_LISTS:
                    continue                            # it was only ever in a list that is left out
            e["collection"], e["also"] = good_ones[0], good_ones[1:]
        keep.append(e)
    # Now add each series and collection to the episodes it contains, if not already there.
    by_id = {e["id"]: e for e in keep if e.get("id")}
    for group in lists:
        kind = {"series": "series", "collection": "special"}.get(group.get("kind"))
        if not kind:
            continue
        members = [by_id[i] for i in group.get("items", []) if i in by_id and by_id[i].get("media") != "video"]
        if kind == "series":                             # a story runs in episode-number order
            members.sort(key=lambda r: (r.get("number") is None, r.get("number") or 0, r.get("suffix") or ""))
        for track, e in enumerate(members, 1):
            entries = ([e["collection"]] if e.get("collection") else []) + list(e.get("also") or [])
            if any(c.get("kind") == kind and str(c.get("title")).lower() == group["name"].lower() for c in entries):
                continue
            e["also"] = list(e.get("also") or []) + [{
                "kind": kind, "number": None, "title": group["name"], "track": track, "track_total": len(members),
                "main_track": track, "main_track_total": len(members)}]
    return keep


def list_for(catalog, col):
    """The Club's own entry (id and cover) for an album, collection or series. None until "update" has run."""
    lists = catalog.get("lists_by_title") or {}
    title = str(col.get("title") or "").lower()
    kinds = {"series": ("series",), "special": ("collection", "album"), "album": ("album",)}.get(col.get("kind"), ())
    # next(...) gives the first match, or None when there is none.
    return next((lists[(k, title)] for k in kinds if (k, title) in lists), None)


def use_album_covers(episodes, path):
    """Episodes listed in album_covers.txt get their album's cover instead of their own picture."""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            lines = [l for l in f if not l.lstrip().startswith(";")]
    except OSError:
        return
    # The file is a list of episode numbers separated by commas or new lines. Lines that
    # start with ; are notes.
    wanted = set()
    for part in ",".join(lines).split(","):
        m = re.match(r"\s*#?\s*0*(\d+)([a-z]?)\b", part, re.I)
        if m:
            wanted.add((int(m.group(1)), m.group(2).lower()))
    albums = {}
    for e in episodes:
        col = e.get("collection") or {}
        if col.get("kind") == "album":
            albums.setdefault(col.get("number"), []).append(e)
    # For each album, find its box art: a picture whose file name has the album number.
    for number, recs in albums.items():
        if number is None:
            continue
        box = re.compile(rf"/{number:02d}(-|front)", re.I)
        art = [r["cover_medium"] for r in recs if r.get("cover_medium") and box.search(r["cover_medium"])]
        if not art:                              # else the picture most of the album's episodes share
            shared = [r["cover_medium"] for r in recs if r.get("cover_medium") and not r.get("suffix")]
            top = max(shared, key=shared.count, default="")
            art = [top] if shared.count(top) >= 3 else []
        for r in recs:
            if art and (r.get("number"), str(r.get("suffix") or "").lower()) in wanted:
                r["cover"] = r["cover_medium"] = r["cover_small"] = art[0]


# Reads catalog.json and applies the tidying steps above. Returns None if it cannot be
# read, and the program then works from file names.
def load_catalog(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        warn(f"catalog.json not found at {path}. Falling back to title rules; covers will be asked for.")
        return None
    except (OSError, json.JSONDecodeError) as e:
        warn(f"Could not read the catalog ({e}). Falling back to title rules.")
        return None
    episodes = data.get("episodes", [])
    fixed = 0
    for e in episodes:
        title = clean_text(e.get("title"))
        fixed += title != e.get("title")
        e["title"], e["suffix"] = title, e.get("suffix") or ""
    use_album_covers(episodes, os.path.join(os.path.dirname(os.path.abspath(path)), "album_covers.txt"))
    split_club_seasons(episodes)
    lists = data.get("lists") or []
    episodes = add_lists(episodes, lists)
    catalog = build_catalog_index(episodes)
    catalog["lists_by_id"] = {g["id"][:15]: g for g in lists}
    catalog["lists_by_title"] = {(g["kind"], g["name"].lower()): g for g in lists}
    catalog.update({"generated": data.get("generated"), "version": data.get("version"), "fixed_titles": fixed})
    info(f"Catalog: {len(episodes)} items (generated {data.get('generated', '?')})")
    if (data.get("version") or 0) < EXPECTED_CATALOG_VERSION:      # newer catalogs are fine
        warn(f"This catalog is version {data.get('version')}; the script needs {EXPECTED_CATALOG_VERSION} or newer. "
             "Some fields may be missing.")
    age = catalog_age_days(catalog)
    if age is not None and age > CATALOG_STALE_DAYS:
        warn(f"The catalog is {age} days old. If newer episodes are missing, rebuild it with build_catalog.py "
             "(type 'refresh').")
    return catalog


def catalog_report(catalog):
    """Self-check of the catalog data. Returns a list of plain sentences."""
    recs, notes = catalog["records"], []
    no_number = [r for r in recs if r.get("number") is None]
    if no_number:
        names = sorted({(r.get("collection") or {}).get("title") or "?" for r in no_number})
        notes.append(f"{len(no_number)} items have no episode number ({', '.join(names)}); select them by name.")
    present = {n for (n, _s) in catalog["by_number"]}
    if present:
        gaps = [n for n in range(min(present), max(present) + 1) if n not in present]
        merged = [n for n in gaps if (n, "") in catalog["aliases"]]
        real = [n for n in gaps if n not in merged]
        if real:
            notes.append("Numbers missing from the catalog: " + ", ".join(f"#{n}" for n in real))
        if merged:
            notes.append("Numbers folded into a combined episode: "
                         + ", ".join(f"#{n} -> #{catalog['aliases'][(n, '')]['number']}" for n in merged))
    dup_numbers = [f"#{n}{s}" for (n, s), v in catalog["by_number"].items() if len(v) > 1]
    if dup_numbers:
        notes.append("Number used twice: " + ", ".join(dup_numbers))
    if len(catalog["by_path"]) != len(recs):
        notes.append(f"{len(recs) - len(catalog['by_path'])} items share an audio path with another item.")
    dup_base = [b for b, v in catalog["by_base"].items() if len(v) > 1]
    if dup_base:
        notes.append("Several items share one file name: " + ", ".join(dup_base))
    if catalog.get("fixed_titles"):
        notes.append(f"{catalog['fixed_titles']} titles had extra spaces (cleaned when loaded).")
    cut = [r["title"] for r in recs if r["title"].endswith(("...", "…"))]
    if cut:
        notes.append("Titles that look cut off: " + "; ".join(cut))
    if any(not r.get("id") for r in recs):
        notes.append(f"{sum(1 for r in recs if not r.get('id'))} items have no id (cannot be looked up automatically).")
    return notes


# Which episode is this link? Try the full path, then the file name alone.
def find_record(catalog, url):
    if not catalog:
        return None
    path = unquote(urlparse(url).path).lstrip("/")
    rec = catalog["by_path"].get(path)
    if rec:
        return rec
    base = path.rsplit("/", 1)[-1].lower()
    cands = catalog["by_base"].get(base, [])
    if len(cands) == 1:
        return cands[0]
    m = re.match(r"(\d{1,4})([a-z]?)(?=[-_ .])", base)
    if cands and m:                       # several items share this file name: tell them apart by number
        same = [r for r in cands if r["number"] == int(m.group(1)) and (r["suffix"] or "") == m.group(2)]
        if len(same) == 1:
            return same[0]
    return None


# ——— Names and tags ————————————————————————————————————————————————————
# Remove the characters that file names may not contain.
def safe_filename(name):
    name = name.replace(":", " -")
    name = re.sub(r'[<>"/\\|?*\x00-\x1f]', "", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    name = name[:150].rstrip(" .")
    if re.match(r"(?i)(con|prn|aux|nul|com\d|lpt\d)\s*(\.|$)", name):      # names Windows keeps for itself
        name = "_" + name
    return name


# The "album" name used for both the folder and the music tag.
def album_tag(collection):
    if not collection:
        return ""
    kind, number, title = collection.get("kind"), collection.get("number"), collection.get("title")
    if kind == "club_season":
        return f"Club Season {number}"
    if kind == "album":
        return f"Album {number}: {title}"
    return title or ""


# The file name, such as "#0891 Title.mp3".
def build_filename(rec):
    number, suffix, title = rec.get("number"), rec.get("suffix") or "", rec["title"]
    col = rec.get("collection") or {}
    track = col.get("track")
    numbered = f"#{number:04d}{suffix} {title}" if number is not None else title
    if col.get("kind") == "playlist" and track:              # a playlist keeps its own order
        name = f"{track:02d} {numbered}"
    elif number is not None:
        name = numbered
    elif track and CONFIG["folders"] == "each":              # the folder already says which collection
        name = f"{track:02d} {title}"
    else:
        label = col.get("title") or "Adventures in Odyssey"
        name = f"{label} {track:02d} {title}" if track else f"{label} {title}"
    return safe_filename(name) + out_ext()


def folder_mode(value, old_flat=False):
    """The saved folder choice; "flat" is how versions before this one stored "no subfolders"."""
    return value if value in FOLDER_CHOICES else "none" if old_flat else "each"


def collection_folder(rec):
    """Folder (inside the download folder) for this item: its album or Club season."""
    tag = album_tag(rec.get("collection"))
    if CONFIG["folders"] == "each":
        return safe_filename(tag) if tag else ""
    return ONE_FOLDER if CONFIG["folders"] == "one" else ""


# Two downloads with the same key would be the same file.
def rec_key(rec):
    """Identifies one download: the same episode listed in a collection is saved separately from its album."""
    listed = (rec.get("collection") or {}).get("title") or "" if rec.get("listed") else ""
    return rec["audio_path"] + ("|" + listed if listed else "")


def as_listed(rec, entry, cover=""):
    """A copy of the episode as part of a collection, series or playlist: that is its folder and album tag."""
    out = dict(rec)
    out.pop("also", None)
    out["collection"], out["listed"] = dict(entry), True
    if cover:
        out["cover"] = out["group_cover"] = cover
    return out


def is_bonus_rec(rec):
    return bool(rec.get("bonus")) or bool(rec.get("suffix")) or rec.get("media") == "video" \
        or (rec.get("title") or "").upper().startswith("BONUS")


# Called with the Club's answer about an episode, which is the only place these come from.
def note_details(rec, data):
    """Keep the air date and composer from the Club's answer, for the file's tags."""
    year = re.match(r"(19|20)\d\d", str(data.get("air_date") or ""))
    if year:
        rec["year"] = year.group()
    names = [clean_text(a["name"]) for a in data.get("authors") or []
             if isinstance(a, dict) and a.get("name") and "compos" in str(a.get("role") or "").lower()]
    if names:
        rec["composer"] = ", ".join(dict.fromkeys(names))


# The tags written into each file, as plain names that ffmpeg understands.
def tags_from_record(rec):
    col = rec.get("collection") or {}
    if "main_track" in col:          # track among the main episodes; bonus items get no track number
        track = str(col["main_track"] or "")
        if track and col.get("main_track_total"):            # unknown for a brand-new audiobook
            track += f"/{col['main_track_total']}"
    elif col.get("track"):
        track = f"{col['track']}/{col['track_total']}"
    else:
        track = ""
    album = album_tag(col)
    if col.get("kind") == "album" and col.get("number") is not None:     # in the tag an album reads "#40 Title"
        album = f"#{col['number']:02d} {col.get('title')}"
    return {"title": clean_text(rec["title"]), "album": album, "track": track, "artist": ARTIST,
            "album_artist": ARTIST, "genre": GENRE, "date": rec.get("year") or "",
            "composer": rec.get("composer") or "",
            "comment": f"{APP_ORIGIN}/content/{rec['id']}" if rec.get("id") else ""}


def add_id3_comment(path, text):
    """ffmpeg can't write a normal MP3 comment (it makes a custom field that Windows and most players
    don't show), so add the comment frame to the ID3v2.3 tag it wrote."""
    # An MP3 starts with an "ID3" tag block. A comment is one "frame" inside it: a 4 letter
    # name, the length, two flag bytes, then the text.
    data = Path(path).read_bytes()
    body = b"\x00eng\x00" + text.encode("latin-1", "replace")     # encoding, language, no short description
    frame = b"COMM" + len(body).to_bytes(4, "big") + b"\x00\x00" + body
    if data[:3] != b"ID3" or data[3] != 3 or data[5]:
        return
    # The tag's total length is stored 7 bits to a byte, so it is unpacked, increased by the
    # new frame's length, and packed again.
    size = 0
    for byte in data[6:10]:
        size = size << 7 | byte & 0x7F
    total = size + len(frame)
    packed = bytes(total >> shift & 0x7F for shift in (21, 14, 7, 0))
    Path(path).write_bytes(data[:6] + packed + frame + data[10:])


# ——— Fallback naming (ported from aio-rename) ——————————————————————————
# Small words stay lowercase in titles. The other lists fix up words found in file names.
MINOR_WORDS = {"a", "an", "the", "and", "but", "or", "nor", "for", "so", "yet",
               "as", "at", "by", "in", "of", "on", "per", "to", "via", "vs"}
ACRONYMS = {"AIO", "FBI", "NASA", "USA", "AM", "PM", "TV"}
STRIP_WORDS = {"mp3", "m4a", "flac", "aac", "mp4", "club", "wav"}
CONTRACTIONS = {
    "youre": "you're", "im": "I'm", "dont": "don't", "cant": "can't", "wont": "won't",
    "isnt": "isn't", "shouldnt": "shouldn't", "couldnt": "couldn't", "wouldnt": "wouldn't",
    "theyre": "they're", "weve": "we've", "ive": "I've", "lets": "let's", "whos": "who's",
}


def _preserve_acronyms(word):
    if word.isupper() and len(word) > 1:
        return word
    if word.upper() in ACRONYMS:
        return word.upper()
    return None


def _capitalize_word(word):
    kept = _preserve_acronyms(word)
    if kept is not None:
        return kept
    if not word:
        return word
    if "'" in word:
        first, rest = word.split("'", 1)
        return first[:1].upper() + first[1:].lower() + "'" + rest.lower()
    return word[:1].upper() + word[1:].lower()


# Gives a title proper capitals, keeping words like TV and handling hy-phen-ated words.
def title_case(raw):
    words = raw.replace("_", " ").strip().split()

    def one(w, is_first, is_last):
        if "-" not in w:
            kept = _preserve_acronyms(w)
            if kept is not None:
                return kept
            if not is_first and not is_last and w.lower() in MINOR_WORDS:
                return w.lower()
            return _capitalize_word(w)
        parts = []
        for i, p in enumerate(w.split("-")):
            kept = _preserve_acronyms(p)
            if kept is not None:
                parts.append(kept)
            elif i > 0 and p.lower() in MINOR_WORDS:
                parts.append(p.lower())
            else:
                parts.append(_capitalize_word(p))
        return "-".join(parts)

    out = [one(w, i == 0, i == len(words) - 1) for i, w in enumerate(words)]
    if out:
        out[0] = _capitalize_word(out[0])
        out[-1] = _capitalize_word(out[-1])
    return " ".join(out)


# Turns a file name such as "the_big_deal-part_1_of_2" into a readable title.
# BTVPLACEHOLDER protects "B-TV" while dashes and underscores are turned into spaces.
def clean_slug_title(raw):
    placeholder = "BTVPLACEHOLDER"
    s = re.sub(r"(?i)(?:(?<=^)|(?<=_)|(?<=\.)|(?<=-))b_tv(?=(?:$|_|\.|-))", placeholder, raw)
    s = re.sub(r"[\(\[\{].+?[\)\]\}]", " ", s)
    s = re.sub(r"[._\-]+", " ", s)
    s = re.sub(r"\b(" + "|".join(map(re.escape, STRIP_WORDS)) + r")\b", "", s, flags=re.I)
    s = " ".join(w for w in s.split() if "kbps" not in w.lower())
    m = re.search(r"\bpart\s+\d+\s+of\s+\d+\b", s, flags=re.I)
    if m and s[:m.start()].strip() and not s[:m.start()].rstrip().endswith(","):
        s = s[:m.start()].rstrip() + ", " + s[m.start():]
    s = s.replace(placeholder, "B-TV")
    s = " ".join(CONTRACTIONS.get(w.lower(), w) for w in s.split())
    return re.sub(r"\s{2,}", " ", s).strip()


def fallback_record(url):
    """Best-effort record from the URL's file name when the catalog has no entry."""
    base = unquote(urlparse(url).path).rsplit("/", 1)[-1]
    stem = os.path.splitext(base)[0]
    m = re.match(r"^(\d{1,4})([a-z]?)[-_ .]+(.+)$", stem)
    number, suffix, slug = (int(m.group(1)), m.group(2), m.group(3)) if m else (None, "", stem)
    title = title_case(clean_slug_title(slug)) or stem
    return {"number": number, "suffix": suffix, "title": title, "media": "audio",
            "audio_path": "", "cover_small": "", "cover_medium": "", "collection": None}


# ——— Downloading ————————————————————————————————————————————————————————
# The audio is fetched by running curl. The options: follow redirects (only to https),
# fail on an error page, give up on a stalled transfer, and retry twice.
def curl_get(url, dest, headers=None, cookie=None, show_progress=False, attempts=1, cancel=None):
    cmd = ["curl", "-#" if show_progress else "-s", "-L", "-f", "--proto-redir", "=https",
           "--connect-timeout", "20", "--speed-time", "30", "--speed-limit", "1000",   # a stalled transfer ends
           "--retry", "2", "--retry-delay", "2", url]
    for h in headers or []:
        cmd += ["-H", h]
    if cookie:
        cmd += ["-b", cookie]
    cmd += ["-o", str(dest)]
    for i in range(attempts):
        if run_tracked(cmd, cancel=cancel, quiet=not show_progress) == 0:
            return True
        if cancel is not None and cancel.is_set():
            return False
        if i < attempts - 1:
            time.sleep(1.5 ** i)
    # (The loop above tries again after a short, growing pause.)
    return False


# ffprobe reads a media file. These two get its length in seconds and its audio type.
def probe_duration(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        return float(res.stdout.decode().strip())
    except ValueError:
        return 0.0


def probe_audio_codec(path):
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", str(path)],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return res.stdout.decode().strip()


def download_audio(item, dest, quiet=False, cancel=None):
    """API links: the web player's headers first. Pasted links: the URL alone first."""
    url = item["url"]
    show = not quiet
    if show:
        info("Downloading episode...")
    if item.get("browser_headers"):
        if curl_get(url, dest, headers=item["headers"], show_progress=show, attempts=2, cancel=cancel):
            return True
        if cancel is not None and cancel.is_set():
            return False
        if show:
            warn("The request with browser headers failed; trying the plain link...")
        return curl_get(url, dest, show_progress=show, cancel=cancel)
    if curl_get(url, dest, show_progress=show, cancel=cancel):
        return True
    if cancel is not None and cancel.is_set():
        return False
    if not host_allowed(url)[0]:                      # never send pasted cookies or headers to another host
        if show:
            warn("This link is not on the Club's media host, so your cookies and headers were not sent to it.")
        return False
    if show:
        warn("Plain request failed; retrying with the headers from your cURL...")
    return curl_get(url, dest, headers=item["headers"] + ["Range: bytes=0-"],
                    cookie=item["cookie"], show_progress=show, attempts=2, cancel=cancel)


# ——— Cover art ————————————————————————————————————————————————————————
# Builds the ffmpeg command that resizes a picture and saves it as a JPEG. In the scale
# filter, -2 means "work this side out to keep the shape", and iw and ih are the
# original width and height.
def ffmpeg_cover_cmd(infile, outfile, qscale):
    if UPSCALE_SMALL_COVERS:
        w = f"if(gte(iw,ih),{TARGET_LONG_SIDE},-2)"
        h = f"if(gte(iw,ih),-2,{TARGET_LONG_SIDE})"
    else:
        w = f"if(gte(iw,ih),min({TARGET_LONG_SIDE},iw),-2)"
        h = f"if(gte(iw,ih),-2,min({TARGET_LONG_SIDE},ih))"
    vf = f"scale='{w}':'{h}':flags=lanczos,format=yuvj420p"
    return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(infile),
            "-map", "0:v:0", "-frames:v", "1", "-vf", vf, "-c:v", "mjpeg", "-q:v", str(qscale),
            "-map_metadata", "-1", "-update", "1", str(outfile)]


def make_temp(suffix):
    """A closed temp file path (no leaked handle)."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    return path


def normalize_cover(src):
    """Any image -> baseline RGB JPEG, aspect ratio kept, <= 500 KB preferred, <= 1 MB hard."""
    out = make_temp(".jpg")
    fallback = None
    try:
        # Try the best quality first, stepping down until the file is small enough. "fallback"
        # holds the best one under the hard limit, in case none gets under the preferred size.
        for q in QSCALE_STEPS:
            res = subprocess.run(ffmpeg_cover_cmd(src, out, q), stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True)
            if res.returncode != 0:
                warn(f"Cover conversion failed: {res.stderr.strip()}")
                os.remove(out)
                return None
            size = os.path.getsize(out)
            if size <= PREFERRED_MAX_COVER_BYTES:
                return out
            if size <= HARD_MAX_COVER_BYTES and fallback is None:
                fallback = make_temp(".jpg")
                shutil.copyfile(out, fallback)
        if fallback:
            shutil.move(fallback, out)
            fallback = None
            return out
        warn("Cover could not be made smaller than 1 MB.")
        os.remove(out)
        return None
    finally:
        if fallback and os.path.exists(fallback):
            os.remove(fallback)


def encode_url(url):
    """Percent-encode spaces etc. in the path without touching existing %XX escapes."""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe="/%:@!$&'()*+,;=-._~"), p.query, p.fragment))


# Each cover is downloaded and resized once, then reused from the "cover_cache" folder.
_COVER_LOCKS, _COVER_LOCKS_GUARD = {}, threading.Lock()


def cover_lock(key):
    """One lock per cover, so threads wanting different covers never wait for each other."""
    with _COVER_LOCKS_GUARD:
        return _COVER_LOCKS.setdefault(key, threading.Lock())


def cover_cache_name(url):
    """The cache key includes the cover settings, so changing them never serves stale covers."""
    settings = f"{TARGET_LONG_SIDE}|{UPSCALE_SMALL_COVERS}|{PREFERRED_MAX_COVER_BYTES}|{HARD_MAX_COVER_BYTES}|{QSCALE_STEPS}"
    # sha1 turns the long address into a short fixed-length name.
    return hashlib.sha1(f"{url}|{settings}".encode("utf-8")).hexdigest() + ".jpg"


def get_cover(url, cache_dir):
    """Download (no credentials) and normalize a cover; results are cached by URL and settings.
    The same cover is fetched once even when threads ask together."""
    url = encode_url(url)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / cover_cache_name(url)
    with cover_lock(cached.name):
        if cached.exists() and cached.stat().st_size > 0:
            return cached
        raw = make_temp(".img")
        fixed = None
        try:
            info("Downloading cover...")
            if not curl_get(url, raw, attempts=2):
                warn("Cover download failed.")
                return None
            fixed = normalize_cover(raw)
            if not fixed:
                return None
            # Write under a temporary name, then rename, so a half-written cover is never used.
            staged = cached.with_suffix(".tmp")
            shutil.copyfile(fixed, staged)
            os.replace(staged, cached)
            return cached
        finally:
            for leftover in (raw, fixed):
                if leftover and os.path.exists(leftover):
                    os.remove(leftover)


# ——— Convert + tag + cover in one ffmpeg pass ———————————————————————————
def quality_args(quality):
    """'V0'/'V2' = variable bitrate, '320k' = fixed bitrate."""
    q = (quality or "").strip()
    m = re.fullmatch(r"[Vv]([0-9])", q)
    if m:
        return ["-q:a", m.group(1)]
    m = re.fullmatch(r"(\d{2,3})k?", q, re.I)
    if m:
        return ["-b:a", f"{m.group(1)}k"]
    return ["-q:a", "0"]


def out_ext():
    return "." + CONFIG["format"]


def effective_quality(fmt=None, quality=None):
    """The quality actually used: V levels are MP3 only, "original" means no re-encode (m4a/m4b)."""
    fmt, quality = fmt or CONFIG["format"], str(quality or CONFIG["quality"]).strip()
    default = FORMATS[fmt][0]
    m = re.fullmatch(r"(\d{2,3})k?", quality, re.I)
    if m:
        return f"{m.group(1)}k"
    if fmt == "mp3" and re.fullmatch(r"[Vv][0-9]", quality):
        return quality.upper()
    return default


def plan_audio(source_codec):
    """Returns (copy_audio, text for the progress line) for the chosen output format."""
    fmt, quality = CONFIG["format"], effective_quality()
    if fmt in ("m4a", "m4b") and quality == "original":
        if source_codec == "aac":
            return True, "Copying audio (no re-encode)..."
        return False, "Converting to AAC 256k, tagging..."
    if fmt == "mp3" and source_codec == "mp3":
        return True, "Copying audio..."
    return False, f"Converting to {fmt.upper()} ({quality}), tagging..."


# Reads a JPEG's width and height from its header. A JPEG is a chain of blocks, each
# starting with 0xFF, a type byte and a length. Types 0xC0 to 0xC3 hold the size.
def jpeg_size(data):
    i = 2
    while i + 9 < len(data) and data[i] == 0xFF:
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
        if 0xC0 <= marker <= 0xC3:
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    return 0, 0


def write_ogg_metadata(path, tags, cover):
    """Ogg and Opus keep the cover inside a text tag, too long for a Windows command line, so use a file."""
    values = {k: v for k, v in tags.items() if v}
    if cover:
        # The Ogg standard wants a small header before the picture: picture type (3 = front
        # cover), the type name, a blank description, width, height, color depth and length,
        # all then written as base64 text.
        data = Path(cover).read_bytes()
        width, height = jpeg_size(data)
        block = b"".join(n.to_bytes(4, "big") for n in (3, 10)) + b"image/jpeg" \
            + b"".join(n.to_bytes(4, "big") for n in (0, width, height, 24, 0, len(data))) + data
        values["METADATA_BLOCK_PICTURE"] = base64.b64encode(block).decode("ascii")
    # The metadata file needs = ; # \ and new lines marked with a backslash.
    escape = lambda v: re.sub(r"([=;#\\\n])", r"\\\1", str(v))
    Path(path).write_text(";FFMETADATA1\n" + "".join(f"{k}={escape(v)}\n" for k, v in values.items()),
                          encoding="utf-8", newline="\n")


def meta_path(out):
    return Path(str(out)[:-len(".part")] + ".meta.part" if str(out).endswith(".part") else str(out) + ".meta.part")


# Builds the one ffmpeg command that converts, tags and adds the cover. In it:
#   -map 0:a:0      take the audio from the first input (the download)
#   -map 1:v:0      take the picture from the second input (the cover)
#   -map_metadata -1   drop whatever tags the download already had
def build_audio_cmd(src, cover, out, tags, copy_audio):
    fmt, quality = CONFIG["format"], effective_quality()
    mp4, ogg = fmt in ("m4a", "m4b"), fmt == "opus"            # Opus files are Ogg files inside
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if ogg:
        write_ogg_metadata(meta_path(out), tags, cover)
        cmd += ["-f", "ffmetadata", "-i", str(meta_path(out))]
    elif cover:
        cmd += ["-i", str(cover)]
    cmd += ["-map", "0:a:0"]
    if cover and not ogg:
        cmd += ["-map", "1:v:0"]
    cmd += ["-map_metadata", "-1"]
    if ogg:
        cmd += ["-map_metadata:s:a:0", "1:g"]
    if copy_audio:
        cmd += ["-c:a", "copy"]
    elif mp4:
        cmd += ["-c:a", "aac", "-b:a", "256k" if quality == "original" else quality]
    elif ogg:
        cmd += ["-c:a", "libopus", "-b:a", quality]
    else:
        cmd += ["-c:a", "libmp3lame"] + quality_args(quality)
    if cover and not ogg:
        cmd += ["-c:v", "copy", "-disposition:v:0", "attached_pic"]
        if not mp4:
            cmd += ["-metadata:s:v:0", "title=Cover", "-metadata:s:v:0", "comment=Cover (front)"]
    if mp4:
        cmd += ["-movflags", "+faststart"]
    elif fmt == "mp3":
        cmd += ["-id3v2_version", "3", "-write_id3v1", "0"]
    cmd += ["-fflags", "+bitexact"]                          # no encoder tag
    if not ogg:
        for key, value in tags.items():
            if value and not (key == "comment" and fmt == "mp3"):     # added afterwards, see add_id3_comment
                cmd += ["-metadata", f"{key}={value}"]
    cmd += ["-f", "ipod" if mp4 else fmt, str(out)]
    return cmd


def run_ffmpeg_with_progress(cmd, total_secs, cancel=None):
    # -progress makes ffmpeg report how far it has got, which drives the progress bar.
    # The output file must stay last in the command, hence the slicing.
    full = cmd[:-1] + ["-progress", "pipe:1", "-nostats"] + cmd[-1:]
    err = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
    bar = None
    try:
        p = subprocess.Popen(full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                             text=True, bufsize=1)
        with ACTIVE_LOCK:
            ACTIVE.add(p)
        bar = tqdm(total=max(1.0, total_secs), ncols=80, leave=True, bar_format="{percentage:3.0f}%|{bar}|")
        try:
            for line in p.stdout:
                line = line.strip()
                # Despite the name, out_time_ms is in millionths of a second.
                if line.startswith("out_time_ms="):
                    try:
                        bar.update(max(0.0, min(total_secs, int(line.split("=", 1)[1]) / 1_000_000) - bar.n))
                    except ValueError:
                        pass
            p.wait()
        except KeyboardInterrupt:
            p.terminate()
            raise
        finally:
            with ACTIVE_LOCK:
                ACTIVE.discard(p)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if p.returncode != 0:
            err.seek(0)
            raise RuntimeError(err.read().strip() or f"ffmpeg exited with code {p.returncode}")
    finally:
        if bar is not None:
            bar.close()
        err.close()


def run_ffmpeg_quiet(cmd, cancel=None):
    """Same as above without a progress bar (used when several episodes run at once)."""
    err = tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace")
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        with ACTIVE_LOCK:
            ACTIVE.add(p)
        try:
            while True:
                try:
                    p.wait(timeout=0.3)
                    break
                except subprocess.TimeoutExpired:
                    if cancel is not None and cancel.is_set():
                        p.terminate()
                        p.wait()
                        raise Cancelled()
        finally:
            with ACTIVE_LOCK:
                ACTIVE.discard(p)
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        if p.returncode != 0:
            err.seek(0)
            raise RuntimeError(err.read().strip() or f"ffmpeg exited with code {p.returncode}")
    finally:
        err.close()


# ——— Automatic lookup: session, selection, signed link ————————————————————
def is_blank_or_redacted(value):
    return not value or "redacted" in value.lower()


# "got" is the headers from the person's cURL. Only the ones the Club needs are kept.
def build_session(got, token, pin):
    headers = {
        "Authorization": token,
        "X-Experience-Name": got.get("x-experience-name", "Adventures In Odyssey"),
        "Accept": "*/*",
        "Origin": APP_ORIGIN,
        "Referer": APP_ORIGIN + "/",
        "User-Agent": got.get("user-agent", "Mozilla/5.0"),
    }
    if got.get("x-viewer-id"):
        headers["X-VIEWER-ID"] = got["x-viewer-id"]
    if pin:
        headers["X-PIN"] = pin
    return headers


def prompt_session(reason):
    """Ask for a cURL (any request to the Club API). Returns a headers dict, or None if skipped."""
    print(reason)
    print("  1. In your browser, sign in at https://app.adventuresinodyssey.com/")
    print("  2. Press F12, open the Network tab, reload the page, and type fotf in the filter box.")
    print(f"  3. Right-click a request to fotf.my.site.com > Copy > {CURL_COPY}.")
    print("  4. Paste it here and press Enter twice. (Enter alone skips.)")
    print(f"A cURL lets this program use your sign-in; it is not saved. Prefer a Sign in button? Use the window version ({WINDOW_APP}).")
    lines = []
    while True:
        line = input()
        if not line.strip():
            break
        if line.strip().lower() == "q":
            print("Exiting.")
            sys.exit(0)
        lines.append(line)
    return session_from_lines(lines, interactive=True)


def session_from_lines(lines, interactive=True):
    """Build a session from a pasted cURL. interactive=False never asks questions."""
    if not lines:
        return None
    item = parse_curl(lines)
    if not item:
        bad("No request found in pasted content")
        return None
    got = {}
    for h in item["headers"]:
        if ":" in h:
            k, v = h.split(":", 1)
            got[k.strip().lower()] = v.strip()
    token, pin = got.get("authorization"), got.get("x-pin")
    if is_blank_or_redacted(token) and not interactive:
        bad("The Authorization header is missing or redacted in that cURL.")
        return None
    if is_blank_or_redacted(token):
        warn("The Authorization value is missing, or reads 'redacted'. Follow steps:")
        print("  DevTools > Network > click the request > Headers > Request Headers > Authorization.")
        print("  Select the value (it starts with 'Bearer ') and copy it.")
        token = input("Authorization value (Enter to cancel): ").strip()
        if not token:
            return None
        if not token.lower().startswith("bearer "):
            token = "Bearer " + token
    if is_blank_or_redacted(pin):
        pin = input("Profile PIN (Enter if your profile has none): ").strip() if interactive else ""
    if not got.get("x-viewer-id"):
        warn("No X-VIEWER-ID header found; the Club may refuse the requests.")
    good("Session ready.")
    return build_session(got, token, pin)


AUDIO_ACCEPT = "audio/webm,audio/ogg,audio/wav,audio/*;q=0.9,application/ogg;q=0.7,video/*;q=0.6,*/*;q=0.5"


# Some servers only answer requests that look like the Club's own web player.
def media_headers(user_agent, byte_range="bytes=0-"):
    """The headers the Club's own web player sends when it fetches an audio file."""
    return [f"User-Agent: {user_agent}", f"Accept: {AUDIO_ACCEPT}", "Accept-Language: en-US,en;q=0.9",
            f"Range: {byte_range}", f"Referer: {APP_ORIGIN}/", "Sec-Fetch-Dest: audio",
            "Sec-Fetch-Mode: no-cors", "Sec-Fetch-Site: same-site", "Accept-Encoding: identity",
            "Priority: u=4", "Pragma: no-cache", "Cache-Control: no-cache"]


# Headers that identify the person, left off for the "not signed in" test in diagnose().
LOGIN_HEADERS = {"authorization", "x-pin", "x-viewer-id"}


# Asks the Club about one episode. Returns (answer, status), where status is a web code
# such as 200 (fine) or 401 (not signed in), or a short description of what went wrong.
def api_get_content(session, content_id, full=False, signed_in=True, cancel=None):
    params = ("tag=true&series=true&recommendations=true&player=true&parent=true" if full
              else "player=true")
    headers = session if signed_in else {k: v for k, v in session.items() if k.lower() not in LOGIN_HEADERS}
    result = None, "no answer"
    for attempt in range(2):                         # one retry for a network hiccup or a server error
        API_GATE.wait(cancel)                        # every request is spaced, not only the first per episode
        if cancel is not None and cancel.is_set():
            return None, "cancelled"
        req = urllib.request.Request(f"{API_BASE}/content/{content_id}?{params}", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8")), 200
        except urllib.error.HTTPError as e:
            result = None, e.code
            if e.code < 500:
                return result
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as e:
            result = None, str(e)
    return result


def is_signed(url):
    return "Signature" in parse_qs(urlparse(url).query)


# Returns (is it https on the Club's media host, the host name).
def host_allowed(url):
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == d or host.endswith("." + d) for d in ALLOWED_MEDIA_DOMAINS), host


def get_signed_url(session, rec, cancel=None):
    """Ask the Club for this episode's signed download link. Returns (url, problem)."""
    problem = "nourl"
    for full in (False, True):          # short request first, then the parameters the app itself sends
        data, status = api_get_content(session, rec["id"], full=full, cancel=cancel)
        if status == "cancelled":
            return None, "cancelled"
        if status in (401, 403):
            return None, "auth"
        if status == 429:
            return None, "rate"
        if status == 404:
            return None, "missing"
        if status != 200 or not data:
            return None, f"error: {status}"
        note_details(rec, data)
        url = data.get("download_url")
        if not url:
            problem = "nourl"
            continue
        ok, host = host_allowed(url)
        if not ok:
            return None, f"unexpected host {host}"
        if is_signed(url):
            if not full and not (rec.get("year") and rec.get("composer")):   # the short answer may leave these out
                more, code = api_get_content(session, rec["id"], full=True, cancel=cancel)
                if code == 200 and more:
                    note_details(rec, more)
            return url, None
        problem = "unsigned"            # the Club answered without treating us as a signed-in member
    return None, problem


def describe_lookup(data, status):
    """One safe line about an API answer (never prints tokens or signatures)."""
    if status != 200 or not data:
        return f"HTTP {status}", "-", "-", ""
    url = data.get("download_url")
    if not url:
        return "HTTP 200", "no", "-", ""
    exp = url_expiry(url)
    when = datetime.fromtimestamp(exp).strftime("%Y-%m-%d %H:%M") if exp else ""
    return "HTTP 200", "yes", "yes" if is_signed(url) else "no", when


def diagnose(session, rec):
    """Compare the API's answers for one episode. Prints nothing secret; safe to share."""
    print(f"\nDiagnostic for #{rec['number']}{rec.get('suffix', '')} \"{rec['title']}\" (id {rec['id']})")
    print(f"  {'request':34s} {'result':9s} {'link':5s} {'signed':7s} expires")
    last = None
    for label, full, signed_in in (("signed in, short request", False, True),
                                   ("signed in, app's full request", True, True),
                                   ("no login headers, full request", True, False)):
        data, status = api_get_content(session, rec["id"], full=full, signed_in=signed_in)
        result, has, signed, when = describe_lookup(data, status)
        print(f"  {label:34s} {result:9s} {has:5s} {signed:7s} {when}")
        if data and signed_in:
            last = data
    if last:
        print("  media_format:", last.get("media_format"), "| media_variant:", last.get("media_variant"))
        print("  allowedActions:", (last.get("metadata") or {}).get("allowedActions"))
        url = last.get("download_url") or ""
        print("  download path:", "..." + urlparse(url).path[-60:] if url else "(none)")
        if url and is_signed(url) and host_allowed(url)[0]:
            print("  media host, one byte requested three ways:")
            for label, result in probe_variants(url, session.get("User-Agent", "Mozilla/5.0")):
                print(f"    {label:24s} {result}")


def probe_media(url, headers):
    """Request one byte with the given headers. Returns a safe one-line summary."""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return f"HTTP {resp.status}"
    except urllib.error.HTTPError as e:
        hdrs = {k.lower(): v for k, v in e.headers.items()}
        keep = {k: hdrs[k] for k in ("server", "x-cache", "www-authenticate") if k in hdrs}
        try:
            body = e.read(200).decode("utf-8", errors="replace").strip().replace("\n", " ")
        except Exception:
            body = ""
        return f"HTTP {e.code} {keep} {('body: ' + repr(body)) if body else ''}".strip()
    except (urllib.error.URLError, TimeoutError) as e:
        return f"network error: {e}"


def probe_variants(url, user_agent):
    """Try the media link three ways to see which headers the media host cares about."""
    full = {}
    for h in media_headers(user_agent, byte_range="bytes=0-0"):
        k, v = h.split(":", 1)
        full[k.strip()] = v.strip()
    variants = [
        ("no extra headers", {"User-Agent": "curl/8.4.0", "Range": "bytes=0-0"}),
        ("browser UA + Referer", {"User-Agent": user_agent, "Referer": APP_ORIGIN + "/", "Range": "bytes=0-0"}),
        ("full player headers", full),
    ]
    return [(label, probe_media(url, hdrs)) for label, hdrs in variants]


# ——— Search: turns what a person types into catalog records ——————————————————
STOP_WORDS = {"a", "an", "the", "of", "and", "in", "on", "at", "to", "for", "with", "is", "it", "my", "me", "collection"}
# What was typed goes through these steps:
#   fold()         simplify the text
#   parse_query()  find albums, seasons, numbers and flags; the rest are title words
#   _search_term() collect the matching episodes
#   decide()       pick one, or let the person choose
# Parts of the word lists below are "regular expressions", which are text patterns.
NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
TENS_WORDS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
              "ninety": 90}
RANGE_WORDS = {"to", "through", "thru", "until"}
# Words that add nothing and are removed: the show's name, and openers like "please get".
NOISE_PHRASES = re.compile(r"\b(?:adventures in odyssey|odyssey club|aio club|aioc|aio)\b")
LEAD_FILLER = re.compile(
    r"^(?:(?:please|can you|could you|i want|i would like|id like|download|get|grab|find|search for|search|"
    r"show me|show|give me|me)\s+)+")
NUMBERISH = re.compile(r"#?(\d{1,4})([a-z]?)")
GROUP_KEYWORDS = {"album", "albums", "alb", "club", "season", "seasons", "cs"}
GLUED_GROUP = re.compile(r"(album|alb|club|season|seasons|cs)(\d+)")
GROUP_LIST = re.compile(r"\b(albums|seasons|club seasons|clubs)\s+(\d+(?:\s*(?:,|and|&)\s*\d+)+)", re.I)
# Extra names people use for the special collections (matched by a word in the collection's title).
SPECIAL_ALIASES = [
    ("portraits", ["fp"]),
    ("truth", ["ttc", "tc", "truth chronicles"]),
    ("harley", ["harley", "officer harley", "ohc"]),
    ("dariens", ["darien", "dariens rise", "passages", "pdr"]),
]


def fold(text):
    # NFKD splits an accented letter into the letter plus the accent, so the accent can be
    # dropped.
    """Lowercase, no accents or punctuation, apostrophes removed: "Whit's End!" -> "whits end"."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[‘’'`]", "", text)
    text = re.sub(r"\bb[\s_-]+tv\b", "btv", text)          # "B-TV", "b tv" and "btv" are the same word
    # "886-897" and "886..897" both become "886 to 897".
    text = re.sub(r"(?<=\d)\s*[-–—]\s*(?=#?\d)", " to ", text)
    text = re.sub(r"(?<=\d)\.\.+(?=\d)", " to ", text)
    return " ".join(re.sub(r"[^a-z0-9#]+", " ", text).split())


def stem(w):
    # A very simple way to make "cars" match "car" and "stories" match "story".
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss") and not w.isdigit():
        return w[:-1]
    return w


def content_stems(words):
    return [stem(w) for w in words if w not in STOP_WORDS] or [stem(w) for w in words]


def has_content(words):
    return any(w not in STOP_WORDS for w in words)


def series_key(title):
    """'Unsinkable, Part 1 of 2' and 'Unsinkable, Part 2 of 2' share one key."""
    return fold(re.sub(r",?\s*\(?parts?\s+\d+(?:\s*(?:and|&|-)\s*\d+)?\s+of\s+\d+\)?.*$", "", title, flags=re.I))


def expand_group_lists(text):
    """'albums 5, 6' and 'club seasons 3, 4, 5' -> 'albums 5 and 6' (a comma after a plural means a list)."""
    return GROUP_LIST.sub(lambda m: m.group(1) + " " + re.sub(r"\s*[,&]\s*", " and ", m.group(2)), text)


def rec_number(rec):
    return f"#{rec['number']:04d}{rec.get('suffix') or ''}" if rec.get("number") is not None else "-"


def rec_line(rec, group=True):
    tag = f"  [{album_tag(rec.get('collection')) or '?'}]" if group else ""
    return f"{rec_number(rec):<7} {rec['title']}{tag}"


def memberships(rec):
    """Every list an item belongs to. The first is its home (album or season, which names its folder and tags);
    "also" holds the Club's extra collections that repeat it."""
    return ([rec["collection"]] if rec.get("collection") else []) + list(rec.get("also") or [])


def collection_key(c):
    return (c.get("kind"), c.get("number"), c.get("title"))


def position_in(rec, key):
    """The item's entry for one list (with its track numbers there), or None."""
    return next((c for c in memberships(rec) if collection_key(c) == key), None)


def build_collections(episodes):
    """One entry per album, Club season and special collection, with the names people may call it."""
    seen = {}
    for e in episodes:
        for c in memberships(e):
            key = collection_key(c)
            seen.setdefault(key, {"key": key, "kind": c.get("kind"), "number": c.get("number"),
                                  "title": c.get("title"), "label": album_tag(c), "names": []})
    for col in seen.values():
        if not col["title"] or col["kind"] == "club_season":
            continue
        toks = [t for t in fold(col["title"]).split() if t != "collection"]
        # The words that have to appear for a collection to count as named, plus short forms
        # such as initials ("ttc").
        names = [tuple(stem(t) for t in toks if t not in STOP_WORDS) or tuple(stem(t) for t in toks)]
        if col["kind"] in ("special", "series"):
            for trigger, extras in SPECIAL_ALIASES:
                if trigger in toks:
                    names += [tuple(stem(t) for t in fold(a).split()) for a in extras]
            if len(toks) >= 2:
                names.append((("".join(t[0] for t in toks)),))
        if toks[-1:] == ["soundtrack"]:                  # "season 7 soundtrack" as well as the full name
            names += [tuple(stem(t) for t in toks if t != "club"), tuple(stem(t) for t in toks if t not in ("club", "season"))]
        if toks[:1] == ["odyssey"] and len(toks) > 2:    # "studio insiders"
            names.append(tuple(stem(t) for t in toks[1:]))
        col["names"] = [n for n in names if n]
    return list(seen.values())


def match_named_collections(toks, catalog):
    """Collections whose whole name appears in the words ('heroes', 'family portraits', 'ttc').
    Returns (collections, the words that are left over)."""
    have = set(content_stems(toks))
    hits = []
    for col in catalog["collections"]:
        # A name matches when all of its words were typed (in any order). The longest wins.
        best = None
        for name in col["names"]:
            if set(name) <= have and (best is None or len(name) > len(best)):
                best = name
        if best:
            hits.append((col, best))
    # Drop a match whose words are all part of a longer match.
    keep = [(c, b) for c, b in hits if not any(set(b) < set(b2) for _, b2 in hits)]
    consumed = set().union(*[set(b) for _, b in keep]) if keep else set()
    left = [t for t in toks if stem(t) not in consumed]
    return [c for c, _ in keep], left


class Term:
    """What one typed term turned into."""

    def __init__(self):
        self.records, self.notes, self.unknown = [], [], []
        self.ask = False            # several possible matches: let the person choose
        self.closest = False        # nothing matched exactly; these are the nearest titles
        self.definite = False       # the structure was clear (an album, season or number) but nothing is there
        self.skipped_bonus = 0


def parse_query(text, catalog, strip=True, use_named=True):
    """Split a typed term into structure (albums, seasons, numbers, flags) and leftover title words."""
    folded = fold(text)
    if strip:
        folded = LEAD_FILLER.sub("", NOISE_PHRASES.sub(" ", folded)).strip()
    toks = []
    parts = folded.split()
    for idx, t in enumerate(parts):
        # Fix a misspelled "album" or "season" when a number follows it.
        if idx + 1 < len(parts) and parts[idx + 1].isdigit() and t not in GROUP_KEYWORDS and t.isalpha() and len(t) >= 4:
            near = difflib.get_close_matches(t, ["album", "albums", "season", "seasons", "club"], n=1, cutoff=0.8)
            t = near[0] if near else t              # "albm 57", "seaon 7"
        m = GLUED_GROUP.fullmatch(t)
        toks.extend(m.groups() if m else [t])
    named = []
    if use_named and toks:
        named, toks = match_named_collections(toks, catalog)
    limits = catalog["limits"]
    n = len(toks)
    P = {"groups": [], "named": named, "hints": set(), "numbers": [], "epnums": [], "tracks": [],
         "words": [], "bonus_only": False, "include_bonus": False}

    # Reads a number at position k, written as digits or words ("twenty one").
    # Returns (number, position after it), or None.
    def num_at(k):
        if k >= n:
            return None
        t = toks[k]
        if t.isdigit():
            return int(t), k + 1
        if t in NUMBER_WORDS:
            return NUMBER_WORDS[t], k + 1
        if t in TENS_WORDS:
            if k + 1 < n and toks[k + 1] in NUMBER_WORDS and 1 <= NUMBER_WORDS[toks[k + 1]] <= 9:
                return TENS_WORDS[t] + NUMBER_WORDS[toks[k + 1]], k + 2
            return TENS_WORDS[t], k + 1
        return None

    # Reads a list or range: "3", "3 to 5", "3 and 4". "cap" stops a title's own numbers
    # being taken as more seasons than exist.
    def num_list(k, allow_and, cap=None):
        vals = []
        while True:
            a = num_at(k)
            if not a or (vals and cap is not None and a[0] > cap):
                break
            lo, k = a
            if k < n and toks[k] in RANGE_WORDS and num_at(k + 1):
                hi, k = num_at(k + 1)
                a_, b_ = min(lo, hi), max(lo, hi)
                vals.extend(range(a_, min(b_, a_ + 2000) + 1))
            else:
                vals.append(lo)
            if allow_and and k + 1 < n and toks[k] == "and" and num_at(k + 1):
                k += 1
                continue
            break
        return vals, k

    # Walk through the words. Each branch claims the words it understands; whatever is left
    # over is treated as part of a title.
    i = 0
    while i < n:
        t = toks[i]
        kind, j = None, i + 1
        if t in ("album", "albums", "alb"):
            kind = "album"
        elif t == "club":
            kind = "club_season"
            if j < n and toks[j] in ("season", "seasons"):
                j += 1
        elif t in ("season", "seasons", "cs"):
            kind = "club_season"
        if kind:
            k = j + 1 if j < n and toks[j] in ("number", "no", "num", "#") else j
            vals, k2 = num_list(k, True, cap=limits.get(kind))
            if vals:
                P["groups"] += [(kind, v) for v in vals]
                i = k2
                continue
            if t in ("season", "seasons"):          # plain word (e.g. a title), not a Club season
                P["words"].append(t)
            else:
                P["hints"].add(kind)                # "club cars trains": only look inside Club seasons
            i = j
            continue
        if t in ("bonus", "bonuses", "extras", "extra"):
            if i > 0 and toks[i - 1] in ("with", "plus", "including", "incl", "and", "all"):
                P["include_bonus"] = True
            else:
                P["bonus_only"] = True
            i += 1
            continue
        if t in ("everything", "complete"):
            P["include_bonus"] = True
            i += 1
            continue
        if t in ("episode", "episodes", "ep", "eps", "track", "number", "no", "num", "#"):
            k = i + 1
            if k < n and toks[k] in ("number", "no", "num", "#"):
                k += 1
            vals, k2 = num_list(k, False)
            if vals:
                P["tracks" if t == "track" else "epnums"].append(vals)
                i = k2
                continue
            if t in ("episode", "episodes", "ep", "eps", "track", "#"):
                i += 1
                continue                              # the word alone means nothing
        if t in ("part", "parts"):                    # "part 2 of 3": the digits belong to the title
            P["words"].append(t)
            i += 1
            while i < n and (toks[i].isdigit() or (toks[i] in ("and", "of") and i + 1 < n and toks[i + 1].isdigit())):
                P["words"].append(toks[i])
                i += 1
            continue
        # A bare number, perhaps with a letter: an episode number or the start of a range.
        m = NUMBERISH.fullmatch(t)
        if m and not t.endswith(("th", "st", "nd", "rd")):
            num, suf = int(m.group(1)), m.group(2)
            end = NUMBERISH.fullmatch(toks[i + 2]) if i + 2 < n and toks[i + 1] in RANGE_WORDS else None
            if end:
                (lo, lo_suf), (hi, hi_suf) = sorted([(num, suf), (int(end.group(1)), end.group(2))])
                P["numbers"].append(("range", lo, hi, lo_suf, hi_suf))
                i += 3
                continue
            P["numbers"].append(("one", num, suf))
            i += 1
            continue
        P["words"].append(t)
        i += 1
    if P["groups"] or named:                       # "all of club season 7"
        P["words"] = [w for w in P["words"] if w != "all"]
    return P


def _score_pool(pool, need, phrase):
    """Records whose title contains every needed word (whole words score higher than word starts)."""
    hits = []
    # A whole-word match is worth 3 and a word beginning 1. A title matching the whole
    # phrase gets a big bonus. Every word must be found, or the episode is dropped.
    for rec in pool:
        ix = rec["_ix"]
        score = 0
        for w in need:
            if w in ix["stemset"]:
                score += 3
            elif len(w) >= 3 and w.isalpha() and any(t.startswith(w) for t in ix["stems"]):
                score += 1
            else:
                score = None
                break
        if score is None:
            continue
        if phrase and ix["phrase"] == phrase:
            score += 100
        elif phrase and f" {phrase} " in f" {ix['phrase']} ":
            score += 40
        elif phrase and phrase in ix["phrase"]:
            score += 20
        if phrase and ix["phrase"].startswith(phrase):
            score += 10
        if not is_bonus_rec(rec):
            score += 2
        hits.append((score, rec))
    # Highest score first, then by episode number.
    hits.sort(key=lambda h: (-h[0], h[1]["number"] if h[1]["number"] is not None else 99999,
                             h[1].get("suffix") or "", natural(h[1]["title"])))
    return hits


def natural(text):
    """Sort key that reads numbers as numbers."""
    return [int(t) if i % 2 else t.lower() for i, t in enumerate(re.split(r"(\d+)", text))]


def title_search(pool, words, catalog, term):
    """Title words -> scored hits. Repairs obvious typos if nothing matches as typed."""
    pairs = [(w, stem(w)) for w in words if w not in STOP_WORDS] or [(w, stem(w)) for w in words]
    phrase = " ".join(words)
    hits = _score_pool(pool, [s for _, s in pairs], phrase)
    if hits:
        return hits
    vocab = catalog["vocab"]
    fixed, changed = [], []
    # For each word not found anywhere in the catalog, look for the closest real word.
    for orig, s in pairs:
        if s in vocab or (len(s) >= 3 and s.isalpha() and any(v.startswith(s) for v in vocab)):
            fixed.append(s)
            continue
        near = difflib.get_close_matches(s, catalog["vocab_list"], n=1, cutoff=0.78) if len(s) >= 4 else []
        fixed.append(near[0] if near else s)
        if near:
            changed.append((orig, near[0]))
    if changed:
        hits = _score_pool(pool, fixed, phrase)
        if hits:
            term.notes.append("Interpreted " + ", ".join(f"'{a}' as '{b}'" for a, b in changed))
            return hits
    return []


def closest_titles(pool, words, limit=8):
    phrase = " ".join(words)
    need = set(content_stems(words))
    # Used when nothing matches: rank titles by how alike the spelling is (ratio) and how
    # many words they share (overlap).
    ranked = []
    for rec in pool:
        ix = rec["_ix"]
        ratio = difflib.SequenceMatcher(None, phrase, ix["phrase"]).ratio()
        overlap = len(need & ix["stemset"]) / max(1, len(need))
        ranked.append((max(ratio, 0.5 * ratio + 0.5 * overlap), rec))
    ranked.sort(key=lambda r: -r[0])
    return [r for s, r in ranked[:limit] if s >= 0.5]


def decide(hits, term):
    """Pick automatically when the match is clear; otherwise let the person choose."""
    recs = [r for _, r in hits]
    if len(recs) == 1:
        term.records = recs
        return
    # All parts of one story in one place can be taken together.
    same_place = len({(r.get("collection") or {}).get("title") or (r.get("collection") or {}).get("number")
                      for r in recs}) == 1
    if same_place and len({series_key(r["title"]) for r in recs}) == 1:
        term.records = sorted(recs, key=lambda r: ((r.get("collection") or {}).get("track") or 0,
                                                   r["number"] if r["number"] is not None else 99999))
        term.notes.append(f"Found all {len(recs)} parts of \"{recs[0]['title'].split(', Part')[0]}\".")
        return
    # An exact title beats partial matches.
    if hits[0][0] >= 100 and hits[1][0] < 100:
        term.records = [recs[0]]
        return
    term.records, term.ask = recs, True


EXTRA_WORDS = re.compile(r"soundtrack|score|podcast|free|woo?ton'?s? whirled", re.I)


def is_extra(rec):
    title = str((rec.get("collection") or {}).get("title") or "")
    return bool(re.search(r"Soundtrack|Free Podcast|Whirled History", title))


def _search_term(text, catalog, strip, use_named):
    P = parse_query(text, catalog, strip, use_named)
    T = Term()
    records = catalog["records"]
    words = P["words"]
    named = P["named"]
    if len(named) > 1:                                  # a series outranks a collection of the same name
        series = [c for c in named if c["kind"] == "series"]
        named = series or named
    content = has_content(words)
    has_groups = bool(P["groups"] or named)

    # Which requested album or season an episode is in.
    def placed(rec):
        """(which of the asked-for groups, the item's entry there) or (None, {})."""
        for c in memberships(rec):
            for gi, (kind, num) in enumerate(P["groups"]):
                if c.get("kind") == kind and c.get("number") == num:
                    return gi, c
        for gi, col in enumerate(named):
            c = position_in(rec, col["key"])
            if c:
                return len(P["groups"]) + gi, c
        return None, {}

    def group_index(rec):
        return placed(rec)[0]

    def hint_ok(rec):
        return not P["hints"] or any(c.get("kind") in P["hints"] for c in memberships(rec))

    # T is the result being built. P is what parse_query understood.
    # "season 7 episode 3" = the third episode of the season; otherwise "episode 891" is a catalog number
    refs = list(P["numbers"])
    tracks = [v for vals in P["tracks"] for v in vals]
    for vals in P["epnums"]:
        in_group = [r for r in records if placed(r)[1].get("main_track") in vals] if has_groups else []
        if in_group:
            tracks += vals
        else:
            refs += [("one", v, "") for v in vals]
    if tracks and not has_groups:
        T.unknown.append("track " + ", ".join(map(str, tracks)) + " (say which album or season)")
        return T

    # Numbers were typed: collect those episodes.
    if refs:
        found = []
        for ref in refs:
            if ref[0] == "range":
                lo, hi, lo_suf, hi_suf = ref[1:]

                def within(r):               # a lettered end (167a) starts or stops partway through that number
                    num, suf = r["number"], r.get("suffix") or ""
                    return lo <= num <= hi and not (lo_suf and num == lo and suf < lo_suf) \
                        and not (hi_suf and num == hi and suf > hi_suf)

                span = [r for r in catalog["sorted_main"] if within(r)]
                for (num, suf), recs in sorted(catalog["by_number"].items()):     # the lettered items at the ends
                    if suf and ((lo_suf and num == lo) or (hi_suf and num == hi)):
                        span += [r for r in recs if within(r) and r not in span]
                for num, suf in ((lo, lo_suf), (hi, hi_suf)):
                    if suf and (num, suf) not in catalog["by_number"]:
                        T.unknown.append(f"#{num}{suf} (not in the catalog)")
                span.sort(key=lambda r: (r["number"], r.get("suffix") or ""))
                have = {r["number"] for r in span}
                missing = [x for x in range(lo, hi + 1) if x not in have]
                moved = [x for x in missing if (x, "") in catalog["aliases"]]
                missing = [x for x in missing if x not in moved]
                if moved:
                    for x in moved:
                        span.append(catalog["aliases"][(x, "")])
                    span.sort(key=lambda r: r["number"])
                    T.notes.append("; ".join(f"#{x} is part of #{catalog['aliases'][(x, '')]['number']}" for x in moved))
                if missing:
                    T.notes.append("Not in the catalog: " + ", ".join(f"#{x}" for x in missing[:20])
                                   + (" ..." if len(missing) > 20 else ""))
                if not span:
                    T.unknown.append(f"#{lo}-{hi} (nothing in that range)")
                found += span
            else:
                num, suf = ref[1], ref[2]
                recs = catalog["by_number"].get((num, suf))
                if recs:
                    found += recs
                elif not suf and (num, "") in catalog["aliases"]:
                    rec = catalog["aliases"][(num, "")]
                    found.append(rec)
                    T.notes.append(f"#{num} is part of #{rec['number']} (\"{rec['title']}\").")
                elif num > catalog["max_number"]:
                    T.unknown.append(f"#{num}{suf} (newer than this catalog, which ends at #{catalog['max_number']})")
                else:
                    T.unknown.append(f"#{num}{suf} (not in the catalog)")
        if has_groups:
            scoped = [r for r in found if group_index(r) is not None]
            plain = [ref[1] for ref in refs if ref[0] == "one" and not ref[2]]
            if not scoped and plain:                 # "ttc 3", "album 57 5": the 3rd / 5th one of that collection
                alt = [r for r in records if placed(r)[1].get("main_track") in plain]
                if alt:
                    scoped = sorted(alt, key=lambda r: (group_index(r), placed(r)[1].get("track") or 0))
                    T.unknown = [u for u in T.unknown if not u.startswith("#")]
                    what = "the book number" if all(placed(r)[1].get("kind") == "audiobook" for r in scoped) \
                        else "the episode's position in that album or season"
                    T.notes.append("Read " + ", ".join(map(str, plain)) + f" as {what}.")
            if found and not scoped:
                T.unknown.append(" ".join(f"#{r['number']}{r.get('suffix') or ''}" for r in found[:5]) + " (not in that album or season)")
            found = scoped
            T.definite = True
        found = [r for r in found if hint_ok(r)]
        if found and content:
            kept = [r for _, r in title_search(found, words, catalog, T)]
            if kept:
                found = kept
            else:
                T.notes.append("The title words did not match that number; using the number.")
        T.records = found
        T.definite = not found
        return T

    # Only albums, seasons or collections were typed: take what is in them.
    if has_groups:
        pool = [r for r in records if group_index(r) is not None and hint_ok(r)]
        if tracks:
            pool = [r for r in pool if (placed(r)[1].get("main_track") or 0) in tracks]
        pool.sort(key=lambda r: (group_index(r), placed(r)[1].get("track") or 0))
        if not pool:
            T.unknown.append(text.strip() + " (nothing there)")
            T.definite = True
            return T
        if content:
            hits = title_search(pool, words, catalog, T)
            if P["bonus_only"]:
                hits = [h for h in hits if is_bonus_rec(h[1])]
            if hits:
                decide(hits, T)
            elif named and not P["groups"]:
                return T                                    # let the caller retry without the collection name
            else:
                T.unknown.append(text.strip() + " (no matching title there)")
                T.definite = True
            return T
        if P["bonus_only"]:
            T.records = [r for r in pool if is_bonus_rec(r)]
        elif P["include_bonus"] or INCLUDE_BONUS or all(is_bonus_rec(r) for r in pool):   # e.g. Odyssey Songs
            T.records = pool
        else:
            T.records = [r for r in pool if not is_bonus_rec(r)]
            T.skipped_bonus = len(pool) - len(T.records)
        if not T.records:
            T.unknown.append(text.strip() + (" (no bonus items there)" if P["bonus_only"] else " (nothing there)"))
            T.definite = True
        return T

    # Only words were typed: search all titles.
    pool = [r for r in records if hint_ok(r) and (not P["bonus_only"] or is_bonus_rec(r))]
    if not words:
        if P["hints"] or P["bonus_only"]:
            T.unknown.append(text.strip() + " (which album or season? e.g. 'club season 7', 'album 57')")
        return T
    # soundtracks, podcast copies and reruns stay out of title searches unless asked for (or nothing else matches)
    if not EXTRA_WORDS.search(text):
        usual = [r for r in pool if not is_extra(r)]
        hits = title_search(usual, words, catalog, T)
        if not hits:
            hits = title_search(pool, words, catalog, T)
    else:
        hits = title_search(pool, words, catalog, T)
    if hits:
        decide(hits, T)
        return T
    near = closest_titles([r for r in pool if not is_extra(r)], words)
    if near:
        T.records, T.ask, T.closest = near, True, True
    return T


def search_term(text, catalog):
    """One typed term -> Term. Asking for a collection or series by name saves it as that collection."""
    term = _find_term(text, catalog)
    named = parse_query(text, catalog)["named"]
    series = [c for c in named if c["kind"] == "series"]
    named = series or [c for c in named if c["kind"] == "special"]
    # If exactly one collection or series was asked for by name, file the results under it.
    if len(named) == 1 and term.records:
        key = named[0]["key"]
        group = list_for(catalog, named[0])
        if all(position_in(r, key) for r in term.records):
            term.records = [as_listed(r, position_in(r, key), (group or {}).get("cover")) for r in term.records]
    return term


def _find_term(text, catalog):
    """Retries more loosely when the first reading finds nothing."""
    first = None
    # The four tries: (remove filler words?, recognize collection names?).
    for strip, use_named in ((True, True), (True, False), (False, True), (False, False)):
        t = _search_term(text, catalog, strip, use_named)
        if first is None:
            first = t
        if (t.records and not t.closest) or (t.definite and not t.records):
            return t
    for strip, use_named in ((True, True), (True, False), (False, True), (False, False)):
        t = _search_term(text, catalog, strip, use_named)
        if t.records:
            return t
    if not first.unknown:
        first.unknown.append(text.strip())
    return first


class Selection:
    """The result of parsing what the person typed: parts in order, plus what could not be found."""

    def __init__(self):
        self.parts = []          # ("recs", [records])  or  ("ask", term, [records], closest)
        self.unknown, self.notes = [], []
        self.skipped_bonus = 0
        self.confirm = set()     # single matches made from words alone (audio paths)


# ——— Pasted links: https://app.adventuresinodyssey.com/content/<id> ————————————————
# These patterns pick ids out of addresses. In the Club's ids, episodes start with a35
# and content groups (albums, series, playlists) start with a31.
LINK_RE = re.compile(r"https?://[^\s,;]+", re.I)
CONTENT_ID_IN_URL = re.compile(r"/content/([A-Za-z0-9]{15,18})(?![A-Za-z0-9])")
BARE_ID = re.compile(r"(?<![A-Za-z0-9])(a35[A-Za-z0-9]{12}(?:[A-Za-z0-9]{3})?)(?![A-Za-z0-9])")


GROUP_IN_URL = re.compile(r"/(?:contentGroup|playlists)/([A-Za-z0-9]{15,18})(?![A-Za-z0-9])", re.I)
BARE_GROUP = re.compile(r"(?<![A-Za-z0-9])(a31[A-Za-z0-9]{12}(?:[A-Za-z0-9]{3})?)(?![A-Za-z0-9])")


JOINERS = re.compile(r"^\s*(?:(?:and|plus|then|also|&|\+)(?:\s+|$))+|(?:\s+(?:and|plus|then|also|&|\+))+\s*$", re.I)


def split_links(text):
    """Pull pasted links and bare content ids out of what was typed.
    Returns (the rest of the text, [("id", content_id), ("group", group_id) or ("url", url)])."""
    found = []

    # Each helper records what it found and returns a space, which removes it from the text.
    def take_url(m):
        url = m.group(0).rstrip(".)>\"'")
        group = GROUP_IN_URL.search(url)
        if group:
            found.append(("group", group.group(1)))
            return " "
        cid = CONTENT_ID_IN_URL.search(url)
        found.append(("id", cid.group(1)) if cid else ("url", url))
        return " "

    def take_id(m):
        found.append(("id", m.group(1)))
        return " "

    def take_group(m):
        found.append(("group", m.group(1)))
        return " "

    return BARE_GROUP.sub(take_group, BARE_ID.sub(take_id, LINK_RE.sub(take_url, text))), found


def strip_joiners(text):
    """Drop words such as "and" that are left over once the pasted links are taken out of a line."""
    terms = (JOINERS.sub("", t).strip() for t in re.split(r"[,;\n]+", text))
    return ", ".join(t for t in terms if t)


def record_from_live(data, content_id):
    """A catalog-style record built from the Club's own answer, for an episode the catalog does not have."""
    # short_name looks like "#891: Title". album_name says which album or season it is in.
    short = clean_text(data.get("short_name"))
    m = re.match(r"^#\s*(\d{1,4})([a-z]?)\s*:\s*(.*)$", short)
    number, suffix = (int(m.group(1)), m.group(2)) if m else (None, "")
    title = clean_text(data.get("name")) or (m.group(3) if m else short) or content_id
    album, col = clean_text(data.get("album_name")), None
    if album:
        season, numbered = re.fullmatch(r"(?i)season\s+(\d+)", album), re.fullmatch(r"#\s*(\d+)\s*:\s*(.+)", album)
        season = season or CLUB_HALF_NAME.search(album)          # "#68 ½: Club Season 7" is a season, not an album
        if season:
            kind, num, ctitle = "club_season", int(season.group(1)), None
        elif numbered:
            kind, num, ctitle = "album", int(numbered.group(1)), numbered.group(2)
        else:
            kind, num, ctitle = "other", None, album
        col = {"kind": kind, "number": num, "title": ctitle, "track": None, "track_total": None,
               "main_track": None, "main_track_total": None}
    if data.get("subtype") == "Audiobook" or album.lower() == "audiobook":      # "#8:" is book 8, not episode 8
        col = {"kind": "audiobook", "number": None, "title": "Audiobooks", "track": number, "track_total": None,
               "main_track": None, "main_track_total": None}
        col = dict(col, main_track=number) if number else dict(col, track=None)
        number, suffix = None, ""
    # Used to fill in the parts the catalog would normally provide.
    medium = data.get("thumbnail_medium") or data.get("thumbnail_large") or data.get("thumbnail_small") or ""
    path = unquote(urlparse(data.get("download_url") or "").path).lstrip("/")
    return {"number": number, "suffix": suffix, "title": title,
            "media": "video" if (data.get("type") or "").lower() == "video" else "audio",
            "audio_path": path or f"live:{content_id}", "id": data.get("id") or content_id,
            "cover_small": encode_url(data.get("thumbnail_small") or medium), "cover_medium": encode_url(medium),
            "cover": encode_url(medium), "bonus": bool(suffix) or title.upper().startswith("BONUS"),
            "collection": col}


def live_lookup(content_id, session, sel):
    """Ask the Club about an episode the catalog does not have. Returns a record or None."""
    if not session or "_dry_run" in session:
        sel.unknown.append(f"{content_id} (not in the catalog; paste a session so it can be looked up live)")
        return None
    data, status = api_get_content(session, content_id, full=False)
    if status in (401, 403):
        sel.unknown.append(f"{content_id} (the Club did not accept the session; type s to paste a new one)")
        return None
    if status != 200 or not data:
        sel.unknown.append(f"{content_id} (the Club has no episode with that id: {status})")
        return None
    rec = record_from_live(data, content_id)
    where = collection_folder(rec) or "the download folder itself"
    sel.notes.append(f"Not in the catalog, so looked up live: {describe(rec)} \"{rec['title']}\". "
                     f"It will be saved in {where}; type refresh to add newer episodes to the catalog.")
    return rec


def group_records(group, kind, catalog, session, sel):
    """The episodes of an album, collection, series or playlist, ready to save. `group` needs name and ids."""
    found, videos, missing, position, failed_in_a_row = [], 0, 0, 0, 0
    # "live" is what a playlist answer says about its own items, used when the catalog has
    # never heard of one.
    live = {str(i.get("id")): i for i in group.get("contentList") or []}
    for cid in group.get("items") or list(live):
        rec = catalog["by_id"].get(cid) or catalog["by_id15"].get(cid[:15])
        from_club = not rec
        if not rec:
            item = live.get(cid)
            if item and item.get("download_url"):
                if str(item.get("type")).lower() == "video":
                    videos += 1
                    continue
                rec = record_from_live(item, cid)
            elif failed_in_a_row < 3:                       # don't keep asking a Club that isn't answering
                rec = live_lookup(cid, session, Selection())
                failed_in_a_row = 0 if rec else failed_in_a_row + 1
        if rec and rec.get("media") == "video":
            videos += 1
            continue
        position += 1                                       # a missing episode leaves a gap in the numbering
        if not rec:
            missing += 1
        else:
            found.append((position, rec, from_club))
    recs = [r for _, r, _ in found]
    # Set each record's folder and tags according to what kind of list this is.
    if kind == "album":                                     # the episodes keep their album folder and tags
        number = str(group.get("album_number") or "")
        season = CLUB_HALF_NAME.search(group["name"])
        col_kind = "club_season" if season else "album" if number.isdigit() else "special"
        num = int(season.group(1)) if season else int(number) if number.isdigit() else None
        recs = [dict(r, collection={"kind": col_kind, "number": num, "title": None if season else group["name"],
                                    "track": i, "track_total": position, "main_track": i, "main_track_total": position})
                if from_club and not r.get("collection") else r for i, r, from_club in found]
        main = [r for r in recs if not is_bonus_rec(r)]
        if main and not INCLUDE_BONUS:
            sel.skipped_bonus += len(recs) - len(main)
            recs = main
    else:
        col_kind = {"collection": "special", "series": "series", "playlist": "playlist"}.get(kind, "special")
        recs = [as_listed(r, {"kind": col_kind, "number": None, "title": group["name"], "track": i,
                              "track_total": position, "main_track": i, "main_track_total": position},
                          group.get("cover") if col_kind != "playlist" else "")
                for i, r, _ in found]
    sel.notes.append(f"\"{group['name']}\": {len(recs)} episode(s).")
    if videos:
        sel.notes.append(f"{videos} video(s) left out.")
    if missing:
        sel.unknown.append(f"{missing} episode(s) of {group['name']} could not be looked up")
    return recs


def group_from_answer(data):
    """(group, kind) from the Club's answer about one content group."""
    g = data["contentGroupings"][0]
    kind = str(g.get("type") or "").lower()
    kind = "series" if re.search(r"series|saga|arc", kind) else kind
    name = clean_text(re.sub(r"^#\s*[\d.]+\s*½?\s*:\s*", "", g.get("name") or "")) or "Playlist"
    in_name = re.match(r"^#\s*(\d+)\s*:", g.get("name") or "")
    number = str(g.get("album_number") or (in_name.group(1) if in_name else "")).strip()
    return {"name": name, "album_number": number, "cover": encode_url(g.get("imageURL") or ""),
            "contentList": g.get("contentList") or []}, kind


def resolve_group(group_id, catalog, session, sel):
    group = (catalog.get("lists_by_id") or {}).get(group_id[:15])
    if group:
        return group_records(group, group["kind"], catalog, session, sel)
    if not session or "_dry_run" in session:
        sel.unknown.append(f"{group_id} (sign in so this album, series or playlist can be looked up)")
        return []
    # A list the catalog does not have: ask the Club for it.
    data, status = api_request(session, f"contentgrouping/{group_id}")
    try:
        group, kind = group_from_answer(data)
    except (KeyError, IndexError, TypeError):
        sel.unknown.append(f"{group_id} (the Club did not send that list: {status})")
        return []
    return group_records(group, kind, catalog, session, sel)


def playlist_file(path, catalog, session, sel):
    """A .aiopl file (CATEIN's playlist format)."""
    try:
        data = json.loads(read_text_file(path))
        g = data["contentGroupings"][0]
        ids = [str(i["id"]) for i in g["contentList"]]
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        sel.unknown.append(f"{Path(path).name} (not a readable .aiopl playlist)")
        return []
    name = clean_text(g.get("name")) or Path(path).stem
    return group_records({"name": name, "items": ids}, "playlist", catalog, session, sel)


def api_request(session, path, body=None, cancel=None):
    """GET (or POST a JSON body to) the Club's API. Returns (data or None, status)."""
    API_GATE.wait(cancel)
    headers = dict(session)
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{API_BASE}/{path}", headers=headers, method="GET" if body is None else "POST",
                                 data=None if body is None else json.dumps(body).encode("utf-8"))
    try:
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read().decode("utf-8")), 200
    except urllib.error.HTTPError as e:
        return None, e.code
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, plain_error(e)


def plain_error(e):
    # The technical message goes to the log; the person sees a plain sentence.
    _write_log(f"Network error: {e}\n")
    if isinstance(e, ValueError):
        return "the Club sent an unexpected answer"
    return "could not reach the Club; check your internet connection"


def fetch_groupings(session):
    """Every album, series and collection (with their episodes) from the Club. Returns (groups, problem)."""
    groups = []
    # The Club hands out its lists 100 at a time, one "page" after another. Some come
    # without their episodes, which then takes one more request each.
    for kind in ("Album", "Series", "Collection", "Episode Home"):
        page, pages = 1, 1
        while page <= pages:
            info(f"Reading the Club's lists: {kind}, page {page}...")
            data, status = api_request(session, "contentgrouping/search",
                                       {"type": kind, "community": "Adventures in Odyssey",
                                        "pageNumber": page, "pageSize": 100})
            if not data:
                return [], f"the Club answered {status}" if isinstance(status, int) else status
            try:
                pages = int((data.get("metadata") or {}).get("totalPageCount") or 1)
                found = data.get("contentGroupings") or []
            except (AttributeError, TypeError, ValueError):
                return [], "unexpected answer"
            for g in found:
                g.setdefault("type", kind)
                if not g.get("contentList") and g.get("id"):
                    full, answer = api_request(session, f"contentgrouping/{g['id']}")
                    if answer in (401, 403, 429):           # every later list would fail the same way
                        return [], f"the Club answered {answer} partway through"
                    try:
                        g["contentList"] = full["contentGroupings"][0]["contentList"]
                    except (KeyError, IndexError, TypeError):
                        g["contentList"] = []
                groups.append(g)
            page += 1
    return groups, None


def fetch_audiobooks(session):
    """The audiobooks (the Club lists them through its search). An empty list if it would not say."""
    info("Reading the Club's lists: Audiobooks...")
    data, status = api_request(session, "content/search?content_type=Audio&content_subtype=Audiobook"
                               "&community=Adventures+In+Odyssey&orderby=Order__c+ASC&pagenum=1&pagecount=100"
                               "&player=true")
    found = [b for b in (data or {}).get("results") or []
             if isinstance(b, dict) and b.get("subtype") == "Audiobook" and b.get("id") and b.get("name")]
    if not found:
        warn(f"The audiobooks were not checked this time ({status}). The ones already listed are kept.")
    return found


def update_from_club(session, path):
    """Refresh catalog.json straight from the Club. Returns True if it was updated."""
    # Imported here, not at the top, because build_catalog also imports from this file.
    try:
        import build_catalog
    except ImportError:
        bad("build_catalog.py is missing from the app folder.")
        return False
    groups, problem = fetch_groupings(session)
    if problem or not groups:
        bad(f"The catalog was not updated: {problem or 'the Club sent no lists'}.")
        return False
    try:
        return build_catalog.update_from_groupings(path, groups, fetch_audiobooks(session)) == 0
    except (OSError, ValueError, KeyError, TypeError) as e:
        log_exception()
        bad(f"The catalog was not updated: {e}")
        return False


def saved_session():
    """The window version's saved sign-in, if there is one."""
    if not (data_dir() / "aio_gui_session.json").exists():
        return None
    try:
        import aio_gui
        return aio_gui.saved_session(app_dir())
    except Exception:                       # never let this stop the console; a cURL still works
        log_exception()
        return None


def resolve_links(found, catalog, session, sel):
    """Turn pasted links and ids into records (the catalog first, then a live lookup)."""
    recs = []
    for kind, value in found:
        rec = None
        if kind == "group":
            # "a31" ids are lists; "a35" ids are single episodes.
            recs += resolve_group(value, catalog, session, sel)
            continue
        if kind == "id":
            if not value.startswith("a35"):
                sel.unknown.append(f"{value} (that is not a link this program knows)")
                continue
            rec = catalog["by_id"].get(value) or catalog["by_id15"].get(value[:15])
            if rec:
                sel.notes.append(f"Link matched {describe(rec)} \"{rec['title']}\".")
            else:
                rec = live_lookup(value, session, sel)
        else:
            rec = find_record(catalog, value)
            if rec:
                sel.notes.append(f"Link matched {describe(rec)} \"{rec['title']}\".")
            else:
                sel.unknown.append(f"{value.split('?')[0][:70]} (link not recognised; use an episode link from the app)")
        if rec and not any(r["audio_path"] == rec["audio_path"] for r in recs):
            recs.append(rec)
    return recs


def parse_selection(text, catalog, force_menu=False, session=None):
    """'891, 886-897, club season 7, album 57 heroes, cars trains, 731a, <episode link>' -> Selection.
    `session` is only needed for links to episodes the catalog does not have."""
    sel = Selection()
    # Order of checks: a playlist file, then pasted links, then everything else split at
    # commas, each piece searched on its own.
    dropped = text.strip().strip('"\'')
    if dropped.lower().endswith(".aiopl"):
        recs = playlist_file(dropped_path(dropped), catalog, session, sel)
        if recs:
            sel.parts.append(("recs", recs))
        return sel
    text, found = split_links(text)
    if found:
        text = strip_joiners(text)
        linked = resolve_links(found, catalog, session, sel)
        if linked:
            sel.parts.append(("recs", linked))
        if not text.strip(" ,;\n\t"):
            return sel
    text = expand_group_lists(text)
    whole = fold(text)
    if re.search(r"[,;\n]", text) and len(whole.split()) >= 3 and \
            any(whole in r["_ix"]["phrase"] for r in catalog["records"]):
        terms = [text]                                    # one title that contains a comma
    else:
        terms = [t.strip() for t in re.split(r"[,;\n]+", text) if t.strip()]
    prev_group = None
    for term in terms:
        t = search_term(term, catalog)
        # A bare number after "season 3, 4" is ambiguous, so say how it was read.
        bare = re.fullmatch(r"#?(\d{1,3})", term.strip())
        if prev_group and bare and not term.strip().startswith("#") and int(bare.group(1)) <= catalog["limits"].get(prev_group, 0):
            sel.notes.append(f"Read '{term.strip()}' as episode #{term.strip()}. For a season or album, type it with its name, "
                             f"e.g. 'club season {term.strip()}', or 'albums 5, 6'.")
        prev_group = None
        for kind in ("album", "club_season"):
            if re.search(r"\b(album|alb)\b" if kind == "album" else r"\b(club|season|cs)\b", term, re.I):
                prev_group = kind
        # Nothing found: perhaps "A and B" meant two separate searches.
        if not t.records and not t.ask:
            pieces = [p for p in re.split(r"\s+(?:and|&|plus)\s+", term, flags=re.I) if p.strip()]
            if len(pieces) > 1:
                results = [search_term(p, catalog) for p in pieces]
                if all(r.records for r in results):
                    for r in results:
                        add_term(sel, term, r, force_menu)
                    continue
        add_term(sel, term, t, force_menu)
    return sel


def add_term(sel, term, t, force_menu):
    sel.unknown += t.unknown
    sel.notes += t.notes
    sel.skipped_bonus += t.skipped_bonus
    if t.records:
        if t.ask or force_menu:
            sel.parts.append(("ask", term, t.records, t.closest))
        else:
            sel.parts.append(("recs", t.records))
            # A single match found from words alone is confirmed before downloading.
            if len(t.records) == 1 and not re.search(r"\d|\b(album|season|club|episode)\b", term, re.I) \
                    and fold(term) != fold(t.records[0]["title"]):
                sel.confirm.add(t.records[0]["audio_path"])


def resolve_parts(sel, chooser):
    """Turn a Selection into a list of records, asking `chooser` about the unclear parts."""
    chosen, seen = [], set()
    for part in sel.parts:
        recs = part[1] if part[0] == "recs" else chooser(part[1], part[2], part[3])
        for r in recs:
            if rec_key(r) not in seen:
                seen.add(rec_key(r))
                chosen.append(r)
    return chosen


MENU_LIMIT = 30


def parse_picks(text, total):
    picks = []
    # "1, 3-5" becomes [1, 3, 4, 5]. Returns None if anything typed is not valid.
    for part in re.split(r"[,\s]+", re.sub(r"\s*-\s*", "-", text.strip())):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        if m:
            lo, hi = sorted((int(m.group(1)), int(m.group(2))))
            picks += range(lo, hi + 1)
        elif part.isdigit():
            picks.append(int(part))
        else:
            return None
    return picks if picks and all(1 <= p <= total for p in picks) else None


def show_matches(term, matches, closest):
    if closest:
        warn(f"\nNo exact match for \"{term}\". Closest titles:")
    else:
        info(f"\n\"{term}\" matches {len(matches)}:")
    heading = None
    for i, r in enumerate(matches[:MENU_LIMIT], 1):
        if album_tag(r.get("collection")) != heading:
            heading = album_tag(r.get("collection"))
            info(f"  {heading or 'Other'}")
        info(f"    {i:>2}. {rec_line(r, group=False)}")
    if len(matches) > MENU_LIMIT:
        info(f"  ... and {len(matches) - MENU_LIMIT} more. Add a word or an album name to narrow it down.")


def menu_choose(term, matches, closest=False):
    """Let the person pick from several matches."""
    show_matches(term, matches, closest)
    shown = min(len(matches), MENU_LIMIT)
    while True:
        ans = input("Download which? (e.g. 1,3 or 2-5, 'all', Enter to skip): ").strip()
        if not ans or ans.lower() in ("n", "no", "q", "skip"):
            return []
        if ans.lower() in ("all", "a", "*"):
            return list(matches)
        picks = parse_picks(ans, shown)
        if picks:
            return [matches[p - 1] for p in dict.fromkeys(picks)]
        print(f"Please type numbers from 1 to {shown}, 'all', or press Enter to skip.")


def list_only(term, matches, closest=False):
    """Non-interactive chooser: show the matches and take none of them."""
    show_matches(term, matches, closest)
    warn("  (several matches; not downloading any. Make the search more specific.)")
    return []


def api_item(session, rec, cancel=None):
    """Ask the Club for a signed link. Returns (item, problem)."""
    url, problem = get_signed_url(session, rec, cancel)
    if problem:
        return None, problem
    ua = session.get("User-Agent", "Mozilla/5.0")
    return {"url": url, "headers": media_headers(ua), "cookie": None, "browser_headers": True}, None


def show_media_probe(url, session):
    info("Media host, one byte requested three ways:")
    for label, result in probe_variants(url, session.get("User-Agent", "Mozilla/5.0")):
        info(f"  {label:24s} {result}")


def describe(rec):
    return f"#{rec['number']}{rec.get('suffix', '')}" if rec.get("number") is not None else rec["title"]


def target_path(rec, base_dir):
    return Path(base_dir) / collection_folder(rec) / build_filename(rec)


def run_single(rec, session, base_dir, want_cover, cache_dir, catalog):
    """One episode on the main thread: full progress bars and prompts. Ctrl+C cancels."""
    info(f"\n{os.path.join(collection_folder(rec), build_filename(rec))}")
    try:
        # Check for the file first, to avoid asking the Club for a link that is not needed.
        if target_path(rec, base_dir).exists() and not OPTIONS["overwrite"]:      # before any API call
            if not OPTIONS["interactive"] or ask("That file already exists. Overwrite? (y/n): ",
                                                 valid={"y", "n"}) == "n":
                info("Skipped (already there).")
                return "skipped"
        item, problem = api_item(session, rec)
        if problem == "cancelled":
            return "cancelled"
        if problem in ("auth", "unsigned"):
            return "auth"
        if problem == "rate":
            bad("The Club requested a rate limit (HTTP 429). Wait a while before trying again.")
            return "rate"
        if problem:
            bad(f"Could not get a link for this episode ({problem}).")
            return "failed"
        status = process_item(item, base_dir, want_cover, cache_dir, catalog, rec=rec, exists_checked=True,
                              interactive=OPTIONS["interactive"])
        if status == "failed":
            show_media_probe(item["url"], session)
            if rec.get("number") is not None:
                info(f"For the API side as well, type:  d {rec['number']}{rec.get('suffix', '')}")
        return status
    except KeyboardInterrupt:
        terminate_active()
        warn("\nCancelled.")
        return "cancelled"
    except Exception as e:                      # one bad episode must not stop the run
        log_exception()
        bad(f"Unexpected error: {e}")
        return "failed"


ON_RESULT = None            # the window app sets this to hear how each episode ended
ON_START = None             # ...and which ones are being downloaded right now
INCLUDE_BONUS = False       # the window app's "include bonus items" link
KEY_HINT = True             # "Press q to cancel" (the window app has a Stop button instead)


def run_parallel(recs, session, base_dir, want_cover, cache_dir, catalog, workers):
    """Several episodes at once. No prompts: existing files are skipped and a missing cover is left out."""
    total = len(recs)
    # "cancel" stops everything. "stop_new" lets running downloads finish but starts no
    # more (used when the sign-in expires or the Club says to slow down).
    cancel, stop_new = threading.Event(), threading.Event()
    probed = [False]
    results = [None] * total

    # work() is what each thread does for one episode. It returns (position, outcome).
    def work(i, rec):
        label = f"[{i + 1}/{total}] {describe(rec)}"
        try:
            if cancel.is_set():
                return i, "cancelled"
            if stop_new.is_set():
                return i, "stopped"
            if target_path(rec, base_dir).exists() and not OPTIONS["overwrite"]:    # before any API call
                info(f"{label} already there, skipped")
                return i, "skipped"
            if ON_START:
                ON_START(rec)
            item, problem = api_item(session, rec, cancel)          # the API gate spaces every request
            if problem == "cancelled" or cancel.is_set():
                return i, "cancelled"
            if problem in ("auth", "unsigned"):
                stop_new.set()
                return i, "auth"
            if problem == "rate":
                stop_new.set()
                bad(f"{label} The Club asked us to slow down (HTTP 429).")
                return i, "rate"
            if problem:
                bad(f"{label} could not get a link ({problem})")
                return i, "failed"
            status = process_item(item, base_dir, want_cover, cache_dir, catalog, rec=rec, quiet=True,
                                  interactive=False, cancel=cancel, label=label, exists_checked=True)
            if status == "failed" and not probed[0]:
                probed[0] = True
                show_media_probe(item["url"], session)
            return i, status
        except Exception as e:                  # one bad episode must not stop the batch
            log_exception()
            bad(f"{label} unexpected error: {e}")
            return i, "failed"

    def cancel_all(reason):
        if not cancel.is_set():
            warn(f"\n{reason} Cancelling; stopping running transfers...")
        cancel.set()
        stop_new.set()
        terminate_active()

    info(f"Downloading {total} episode{'s' if total != 1 else ''} ({workers} at a time)." + ((" Press q to cancel." if WINDOWS else " Type q and press Enter to cancel.") if KEY_HINT else ""))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        # A "future" is a download that has been queued and will have a result later.
        futures = [ex.submit(work, i, rec) for i, rec in enumerate(recs)]
        pending = set(futures)
        try:
            # Check back every 0.4 seconds, so a press of q or a Stop button is noticed.
            while pending:
                done, pending = wait(pending, timeout=0.4, return_when=FIRST_COMPLETED)
                for f in done:
                    if not f.cancelled():
                        i, st = f.result()
                        results[i] = st
                        if ON_RESULT:
                            ON_RESULT(recs[i], st)
                if q_pressed() or EXTERNAL_CANCEL.is_set():
                    cancel_all("Cancelled." if EXTERNAL_CANCEL.is_set() else "q pressed.")
                    for f in list(pending):
                        f.cancel()
        except KeyboardInterrupt:
            cancel_all("Ctrl+C pressed.")
            for f in futures:
                f.cancel()
        for f in futures:                      # let running workers finish their cleanup
            try:
                if not f.cancelled():
                    i, st = f.result()
                    results[i] = st
            except KeyboardInterrupt:
                terminate_active()
    return [(rec, results[i] or "cancelled") for i, rec in enumerate(recs)]


def print_summary(results):
    counts = {}
    for _, st in results:
        counts[st] = counts.get(st, 0) + 1
    parts = [f"{counts.get('ok', 0)} downloaded"]
    if counts.get("skipped"):
        parts.append(f"{counts['skipped']} already there")
    if counts.get("failed"):
        parts.append(f"{counts['failed']} failed")
    not_run = counts.get("cancelled", 0) + counts.get("stopped", 0) + counts.get("auth", 0) + counts.get("rate", 0)
    if not_run:
        parts.append(f"{not_run} not finished")
    info("\nFinished: " + ", ".join(parts) + ".")
    failed = [describe(r) for r, st in results if st == "failed"]
    if failed:
        warn("Failed: " + ", ".join(failed))


def dry_run_report(selection, base_dir):
    """List what would be saved, without touching the network."""
    new, heading = 0, None
    for rec in selection:
        path = target_path(rec, base_dir)
        there = path.exists() and not OPTIONS["overwrite"]
        new += not there
        folder = collection_folder(rec)
        if folder != heading:
            heading = folder
            info(f"{folder or 'Download folder'}")
        info(f"  {path.name}" + ("   (already there, would skip)" if there else ""))
    info(f"\nDry run: {new} would be downloaded, {len(selection) - new} already there. Nothing was downloaded.")


def run_selection(selection, session_box, base_dir, want_cover, cache_dir, catalog, workers):
    """Download the selected episodes. Handles an expired session by asking for a new one.
    Returns a list of (record, status)."""
    if OPTIONS["dry_run"]:
        dry_run_report(selection, base_dir)
        return []
    if len(selection) > CONFIRM_ABOVE and OPTIONS["interactive"]:
        if ask(f"{len(selection)} episodes selected. Continue? (y/n): ", valid={"y", "n"}) == "n":
            return []
    final = {}                                   # audio_path -> (record, last status)
    pending = list(selection)
    # Keep going until nothing is left to retry. session_box is a one-item list so that a
    # new sign-in made here is also seen by the caller.
    while pending:
        if len(pending) == 1:
            results = [(pending[0], run_single(pending[0], session_box[0], base_dir, want_cover,
                                                cache_dir, catalog))]
        else:
            results = run_parallel(pending, session_box[0], base_dir, want_cover, cache_dir, catalog,
                                   max(1, min(workers, len(pending))))
        for rec, st in results:
            final[rec_key(rec)] = (rec, st)
        if any(st == "rate" for _, st in results):
            if len(selection) > 1:
                print_summary(list(final.values()))
            bad("The Club asked us to slow down. Stopping; wait a while before trying again.")
            break
        if not any(st == "auth" for _, st in results):
            break
        redo = [r for r, st in results if st in ("auth", "stopped")]
        if not OPTIONS["interactive"]:
            bad("The Club did not accept the session (expired, or the token or PIN is wrong).")
            break
        new = saved_session() or prompt_session("The Club did not accept the session (expired, or the token or PIN is wrong).")
        if new == session_box[0]:
            new = prompt_session("The saved sign-in was not accepted either.")
        if not new:
            bad("Stopping: no valid session.")
            break
        session_box[0] = new
        pending = redo
    out = [final[rec_key(r)] for r in selection if rec_key(r) in final]
    if len(selection) > 1:
        print_summary(out)
    return out


# ——— One episode, start to finish ——————————————————————————————————————
# This is the whole job for one episode: check the link, download to a temporary file,
# fetch the cover, convert and tag, check the length, then rename into place.
def process_item(item, base_dir, want_cover, cache_dir, catalog, rec=None,
                 quiet=False, interactive=True, cancel=None, label="", exists_checked=False):
    """Returns "ok", "skipped", "failed" or "cancelled".
    quiet=True (used when several episodes run at once): one status line per stage, no bars,
    and no prompts (interactive=False): an existing file is skipped, a missing cover is left out.
    exists_checked=True: the caller already looked for an existing file."""
    kinds = {"info": info, "good": good, "warn": warn, "bad": bad}

    def say(kind, msg):
        kinds[kind](f"{label} {msg}" if (quiet and label) else msg)

    def cancelled():
        return cancel is not None and cancel.is_set()

    url = item["url"]
    expiry = url_expiry(url)
    if expiry and expiry < time.time():
        say("bad", "ERROR: This link expired on "
            + datetime.fromtimestamp(expiry).strftime("%Y-%m-%d %H:%M")
            + ". Get a fresh link.")
        return "failed"

    rec = rec or find_record(catalog, url)
    if rec:
        if not quiet:
            good(f"Found: {rec['title']}")
            if rec.get("media") == "video":
                warn("This item is a video; only its audio track will be kept.")
    else:
        rec = fallback_record(url)
        say("warn", f"Not in the catalog. Using the file name: {rec['title']}")
    dest_dir = Path(base_dir) / collection_folder(rec)
    final_path = dest_dir / build_filename(rec)
    shown = os.path.relpath(final_path, base_dir)

    if final_path.exists() and not exists_checked and not OPTIONS["overwrite"]:
        if interactive:
            if ask("That file already exists. Overwrite? (y/n): ", valid={"y", "n"}) == "n":
                info("Skipped.")
                return "skipped"
        else:
            say("info", "already there, skipped")
            return "skipped"

    # Temporary names include the process and thread, so two downloads never share one.
    dest_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{os.getpid()}_{threading.get_ident()}"
    part = dest_dir / f".aio_dl_{tag}.part"
    tmp_out = dest_dir / f".aio_out_{tag}{out_ext()}.part"
    try:
        if cancelled():
            return "cancelled"
        if quiet:
            say("info", "downloading")
        if not download_audio(item, part, quiet=quiet, cancel=cancel):
            if cancelled():
                return "cancelled"
            say("bad", "ERROR: download failed (the link may have expired).")
            return "failed"
        size = part.stat().st_size if part.exists() else 0
        duration = probe_duration(part)
        if size < MIN_AUDIO_BYTES or duration <= 0:
            say("bad", "ERROR: the download is not a valid audio file (probably an error page).")
            return "failed"
        if cancelled():
            return "cancelled"

        cover_file = None
        if want_cover:
            cover_url = (rec.get("group_cover") or rec.get("cover_medium")     # a collection's art, else the episode's
                         or rec.get("cover") or rec.get("cover_small"))
            if not cover_url and interactive:
                cover_url = ask("Cover URL (blank to skip): ")
            if cover_url:
                cover_file = get_cover(cover_url, cache_dir)
                if not cover_file:
                    say("warn", "continuing without a cover.")

        copy_audio, what = plan_audio(probe_audio_codec(part))
        say("info", what.rstrip(".")) if quiet else info(what)
        tags = tags_from_record(rec)

        def encode(cover):
            cmd = build_audio_cmd(part, cover, tmp_out, tags, copy_audio)
            if quiet:
                run_ffmpeg_quiet(cmd, cancel)
            else:
                run_ffmpeg_with_progress(cmd, duration, cancel)

        try:
            encode(cover_file)
        except Cancelled:
            return "cancelled"
        except RuntimeError as e:
            say("bad", f"ERROR: ffmpeg failed: {e}")
            if not cover_file:
                return "failed"
            say("warn", "retrying without the cover...")
            try:
                encode(None)
                cover_file = None
            except Cancelled:
                return "cancelled"
            except RuntimeError as e2:
                say("bad", f"ERROR: ffmpeg failed again: {e2}")
                return "failed"

        written = probe_duration(tmp_out)                    # catches a file that is cut short
        if written < duration - max(DURATION_TOLERANCE_SECONDS, duration * 0.01):
            say("bad", f"ERROR: the finished file is shorter than the download ({written:.0f}s of "
                       f"{duration:.0f}s). Not saved.")
            return "failed"

        if CONFIG["format"] == "mp3" and tags.get("comment"):
            add_id3_comment(tmp_out, tags["comment"])
        os.replace(tmp_out, final_path)
        # (os.replace above puts the finished file in place in one step.)
        say("good", f"Done: {shown}" + ("" if cover_file else "  (no cover)"))
        return "ok"
    finally:
        for leftover in (part, tmp_out, meta_path(tmp_out)):
            try:
                if leftover.exists():
                    leftover.unlink()
            except OSError:
                pass


def sweep_stale_parts(base_dir, min_age=STALE_PART_SECONDS):
    """Remove temp files a hard kill left behind (only ones untouched for a while)."""
    removed = 0
    base = Path(base_dir)
    try:
        for root, dirs, files in os.walk(base):
            # Only look in the download folder and the folders directly inside it.
            if Path(root).relative_to(base).parts[1:]:      # only the download folder and one level down
                dirs[:] = []
                continue
            for name in files:
                if name.startswith((".aio_dl_", ".aio_out_")) and name.endswith(".part"):
                    p = Path(root) / name
                    try:
                        if time.time() - p.stat().st_mtime > min_age:
                            p.unlink()
                            removed += 1
                    except OSError:
                        pass
    except OSError:
        pass
    if removed:
        info(f"Removed {removed} leftover temporary file(s) from an earlier run.")


# ——— Main loop ————————————————————————————————————————————————————————
# The "p" command: paste a cURL for one episode's audio and download just that.
def manual_paste_flow(base_dir, want_cover, cache_dir, catalog):
    queue = []
    while True:
        item = read_curl()
        if item:
            queue.append(item)
        n = len(queue)
        if n == 0:
            return
        choice = input(
            f"{n} in the queue. Press Enter to download, or 'a' + Enter to add another: "
        ).strip().lower()
        if choice == "q":
            print("Exiting.")
            sys.exit(0)
        if choice != "a":
            break
    if OPTIONS["dry_run"]:
        dry_run_report([find_record(catalog, item["url"]) or fallback_record(item["url"]) for item in queue], base_dir)
        return
    results = []
    try:
        for i, item in enumerate(queue, start=1):
            if len(queue) > 1:
                print(f"\n=== Episode {i} of {len(queue)} ===")
            try:
                status = process_item(item, base_dir, want_cover, cache_dir, catalog)
            except Exception as e:
                log_exception()
                bad(f"Unexpected error: {e}")
                status = "failed"
            results.append((find_record(catalog, item["url"]) or fallback_record(item["url"]), status))
    except KeyboardInterrupt:
        terminate_active()
        warn("\nCancelled.")
        return
    if len(queue) > 1:
        print_summary(results)


# Options that can be added to the end of one line, such as --dry-run.
QUERY_FLAGS = {"dry-run": False, "overwrite": False, "no-cover": False,
               "cover": True, "format": True, "quality": True, "threads": True}   # name -> takes a value


def extract_flags(text):
    """Pull per-query options such as --dry-run or --format m4a out of what was typed.
    Returns (text without them, {flag: value}, [problems])."""
    flags, problems, kept = {}, [], []
    toks = text.split()
    i = 0
    while i < len(toks):
        tok = toks[i]
        if not tok.startswith("--") or len(tok) < 3:
            kept.append(tok)
            i += 1
            continue
        name, _, value = tok[2:].partition("=")
        # partition splits "name=value" at the = sign.
        name = name.lower().replace("dryrun", "dry-run")
        i += 1
        if name not in QUERY_FLAGS:
            problems.append(f"Unknown option --{name}. Options: " + ", ".join("--" + n for n in QUERY_FLAGS))
            continue
        if QUERY_FLAGS[name] and not value and i < len(toks):
            value, i = toks[i], i + 1
        if QUERY_FLAGS[name]:
            # Each option has its own test for a sensible value.
            ok = {"format": value.lower() in FORMATS,
                  "quality": valid_quality(value),
                  "cover": value.lower() in ("y", "n", "yes", "no"),
                  "threads": value.isdigit() and int(value) >= 1}[name]
            if not ok:
                problems.append(f"--{name} needs a valid value (got '{value}').")
                continue
        flags[name] = value
    return " ".join(kept), flags, problems


# Field names whose values are hidden by the "x" command, so its output is safe to share.
SENSITIVE_KEY = re.compile(r"token|auth|pin|cookie|secret|password|signature|policy|key.?pair|email|session|viewer", re.I)


def structure_of(value, key=None, depth=0):
    """A shareable picture of a JSON answer: every field with a short sample, secrets removed."""
    if depth > 8:
        return "..."
    if isinstance(value, dict):
        return {k: structure_of(v, k, depth + 1) for k, v in value.items()}
    if isinstance(value, list):
        if not value:
            return []
        merged = {}
        # For a long list, combine the first 50 items to show every field any of them has.
        for item in value[:50]:
            if isinstance(item, dict):
                for k, v in item.items():
                    if merged.get(k) in (None, "", [], {}):
                        merged[k] = v
        sample = structure_of(merged, key, depth + 1) if merged else [structure_of(v, key, depth + 1) for v in value[:3]]
        return {f"list of {len(value)}": sample}
    if key and SENSITIVE_KEY.search(key):
        return "<hidden>"
    if isinstance(value, str):
        if value.startswith("http"):
            parts = urlsplit(value)
            value = f"{parts.scheme}://{parts.netloc}{parts.path}" + ("?<query hidden>" if parts.query else "")
        return value if len(value) <= 100 else value[:97] + "..."
    return value


def explore(session, rec):
    """x 891: print every field the Club returns for one episode (the app's full request)."""
    data, status = api_get_content(session, rec["id"], full=True)
    if not data:
        warn(f"No answer for {describe(rec)} (HTTP {status}).")
        return
    info(f"\nEverything the Club returns for {describe(rec)} \"{rec['title']}\" (secrets hidden):")
    info(json.dumps(structure_of(data), indent=2, ensure_ascii=False))


# The text shown by h and by h more.
HELP_TEXT = """
Type what you want. Separate several with commas.
  891                  one episode
  886-897              a range
  album 57             a whole album
  club season 7        a whole Club season
  cars trains          part of a title
  a series or collection by name
  a link from the Club website (episode, album, series, collection or playlist)
  a .aiopl playlist file (drag it into this window)
  update               get new episodes and the series list from the Club

Change what gets saved (remembered next time):
  folder               pick another download folder
  format m4a           mp3, m4a, m4b or opus                      quality V2    (type: quality  to list them)
  cover n              no cover art                               folders each, one or none   (subfolders)

q quits.   h more shows the rest.
"""

HELP_MORE = """
More to type:
  167a                 a bonus item              album 57 with bonus / album 57 bonus
  season 7 episode 3   the 3rd one of a season   albums 5, 6  /  club seasons 3 to 5
  heroes, ttc, darien  albums and special collections by name
  club season 7 unsinkable                       a title inside one album or season
Options at the end of a line apply to that line only:
  --dry-run (list, download nothing)  --overwrite  --format m4a  --quality 128k  --cover n  --threads 4
Commands:
  f <words> search and pick     s new cURL        p one episode from its cURL     t 4 downloads at once
  check the catalog             refresh rebuild it from a .har file (backup way)
  d 500 diagnose an episode     x 500 show every field the Club returns
"""


def club_search(session, text, catalog, limit=25):
    """Ask the Club's own search. Returns (catalog records, problem or None)."""
    body = {"searchTerm": text, "searchObjects": [{"objectName": "Content__c", "pageNumber": 1, "pageSize": limit,
                                                   "fields": ["Name", "Subtype__c"]}]}
    API_GATE.wait(None)
    req = urllib.request.Request(f"{API_BASE}/search", data=json.dumps(body).encode("utf-8"),
                                 headers={**session, "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return [], f"HTTP {e.code}"
    except (urllib.error.URLError, OSError, ValueError) as e:
        return [], plain_error(e)
    recs, seen = [], set()
    try:
        for group in data.get("resultObjects") or []:
            for row in group.get("results") or []:
                cid = str(row.get("id") or "")
                rec = catalog["by_id"].get(cid) or catalog["by_id15"].get(cid[:15])
                if rec and rec["audio_path"] not in seen:        # albums, videos and other things are left out
                    seen.add(rec["audio_path"])
                    recs.append(rec)
    except AttributeError:
        return [], "unexpected answer"
    return recs, None


def add_club_results(sel, text, catalog, session):
    """Last resort, only when nothing at all was found locally: add the Club's matches as a pick list."""
    words = LINK_RE.sub(" ", BARE_ID.sub(" ", text)).strip()
    if LINK_RE.search(text) or BARE_ID.search(text):
        words = strip_joiners(words)
    if any(part[1 if part[0] == "recs" else 2] for part in sel.parts) or not re.search(r"[A-Za-z]{3}", words):
        return
    if not session or "_dry_run" in session or not catalog:
        return
    recs, problem = club_search(session, words, catalog)
    if problem:
        sel.notes.append(f"The Club's search could not be used ({problem}).")
    elif recs:
        sel.parts.append(("ask", words, recs, False))
        sel.unknown = []
        sel.notes.append(f"No titles matched \"{words}\". These come from the Club's own search.")
    else:
        sel.notes.append("The Club's search found no episodes either.")


def report_selection(sel):
    if sel.unknown:
        warn("Not found: " + ", ".join(sel.unknown))
    for note in sel.notes:
        info(note)
    if sel.skipped_bonus:
        info(f"Skipping {sel.skipped_bonus} bonus item(s). Add 'with bonus' or type a lettered number such as 731a to get them.")


def refresh_catalog(path):
    """Update catalog.json from the newest .har export (see build_catalog.py) and reload it."""
    script = app_dir() / "build_catalog.py"
    if not script.exists():
        warn("build_catalog.py was not found next to this script, so the catalog cannot be updated here.")
        return None
    folders = {app_dir(), app_dir().parent, data_dir(), Path.cwd()}
    hars = sorted((p for d in folders for p in d.glob("*.har")), key=lambda p: p.stat().st_mtime)
    if not hars:
        warn("No .har file found next to the script. In Firefox: F12 > Network > Persist Logs (and Disable Cache), "
             "open the albums or episode lists you want, then right-click > Save All As HAR into this folder.")
        return None
    har = hars[-1]
    info(f"Updating the catalog from {har.name} ...")
    try:
        code = subprocess.call([sys.executable, str(script), str(har), "--catalog", str(path)], cwd=str(app_dir()))
    except OSError as e:
        bad(f"Could not run build_catalog.py: {e}")
        return None
    if code != 0:
        bad(f"build_catalog.py ended with code {code}; keeping the old catalog.")
        return None
    info("Tip: delete the .har file now; it contains your login.")
    return load_catalog(path)


def change_setting(name, value, settings):
    """The console commands "cover n", "format m4a", "quality V2", "folders one". True if understood."""
    if name == "cover" and value in ("y", "n", "yes", "no", "on", "off"):
        settings["cover"] = value in ("y", "yes", "on")
    elif name == "folders" and value in ("each", "one", "none", "on", "off"):
        settings["folders"] = {"on": "each", "off": "none"}.get(value, value)
    elif name == "format" and value in FORMATS:
        settings["format"] = value
    elif name == "quality" and value and valid_quality(value):
        settings["quality"] = value
    elif name in ("format", "quality") and not value:
        info("Formats and qualities: " + "; ".join(f"{f} ({', '.join(q)})" for f, q in FORMATS.items()))
    else:
        return False
    return True


def main(argv=None):
    # The command line options. argparse also makes --help from these.
    ap = argparse.ArgumentParser(description="AIO Downloader")
    ap.add_argument("--catalog", default=str(app_dir() / "catalog.json"), help="episode list to use")
    ap.add_argument("--settings", default=str(data_dir() / "aio_settings.json"), help="where your choices are remembered")
    ap.add_argument("--version", action="version", version=f"AIO Downloader {VERSION}")
    ap.add_argument("--flat", action="store_true", help="put every file straight in the download folder, no subfolders")
    ap.add_argument("--dir", help="download folder for this run only (skips the prompt, not remembered)")
    ap.add_argument("--cover", choices=["y", "n"], help="embed cover art (skips the prompt)")
    ap.add_argument("--threads", type=int, help=f"episodes downloaded at once (1-{MAX_WORKERS}) for this run")
    ap.add_argument("--select", help='download this selection and exit, e.g. "886-897, club season 8"')
    ap.add_argument("--dry-run", action="store_true", help="list what would be saved; download nothing")
    ap.add_argument("--log", help="also write everything printed to this file")
    ap.add_argument("--format", choices=list(FORMATS), help="file type (default mp3; m4a keeps the original audio)")
    ap.add_argument("--quality", type=quality_arg, help="V0 (best MP3) to V9, a bitrate such as 128k, or original (m4a/m4b)")
    ap.add_argument("--overwrite", action="store_true", help="replace files that already exist")
    ap.add_argument("--curl-file", help="text file holding a cURL copied from the Club (for unattended runs)")
    args = ap.parse_args(argv)

    if args.log:
        open_log(args.log)
    OPTIONS.update(overwrite=args.overwrite, dry_run=args.dry_run, interactive=not args.select)

    settings = load_settings(args.settings)
    catalog = load_catalog(args.catalog)

    # Command line first, then the saved choice, then the default.
    def apply_saved():                       # command line first, then what was chosen last time
        fmt = args.format or str(settings.get("format", OUTPUT_FORMAT))
        fmt = fmt if fmt in FORMATS else OUTPUT_FORMAT
        quality = args.quality or str(settings.get("quality", MP3_QUALITY))
        folders = "none" if args.flat else folder_mode(settings.get("folders"), settings.get("flat"))
        CONFIG.update(format=fmt, quality=quality, folders=folders)

    apply_saved()
    if not args.select:
        info(f"AIO Downloader {VERSION}")
    # Work out the download folder: --dir, else the remembered one, else ask.
    remembered = settings.get("download_dir")
    if args.dir:
        raw_dir = args.dir
    elif remembered:
        raw_dir = remembered
    else:
        default = downloads_dir()
        raw_dir = default if args.select else ask(f"Download folder (Enter for {default}): ") or default
    base_dir, note = resolve_download_dir(raw_dir)
    os.makedirs(base_dir, exist_ok=True)
    info(f"Saving to: {base_dir}" + ("" if args.select else "   (type: folder  to change it)"))
    if note:
        warn(note)
    sweep_stale_parts(base_dir)

    try:
        workers = int(args.threads or settings.get("workers") or DEFAULT_WORKERS)
    except (TypeError, ValueError):
        workers = DEFAULT_WORKERS
    workers = max(1, min(MAX_WORKERS, workers))
    if not args.dir:                                  # a one-off --dir is not remembered
        settings["download_dir"] = base_dir
    if not args.threads:                              # a one-off --threads is not remembered
        settings["workers"] = workers
    save_settings(args.settings, settings)

    # Cover art: the option, else the saved answer, else ask once.
    if args.cover:
        want_cover = args.cover == "y"
    elif args.select or args.dry_run:
        want_cover = not args.dry_run
        if args.select:
            info("Embedding cover art (use --cover n to skip).")
    elif "cover" in settings:
        want_cover = bool(settings["cover"])
    else:
        want_cover = ask("Add cover art to the files? (y/n): ", valid={"y", "n"}) == "y"
        settings["cover"] = want_cover
        save_settings(args.settings, settings)
    cache_dir = data_dir() / "cover_cache"
    if not args.select:
        print(f"Saving {CONFIG['format'].upper()} ({effective_quality()}), cover art {'on' if want_cover else 'off'}. "
              "Ctrl+C cancels a download.")
        print(Fore.CYAN + "\n  >>> Type  h  and press Enter to see everything you can do. <<<")

    # Sign in: not needed for a dry run; otherwise a cURL file, the window version's saved
    # sign-in, or a pasted cURL.
    session_box = [None]
    can_auto = bool(catalog and any(r.get("id") for r in catalog["records"]))
    if args.dry_run:
        session_box[0] = {"_dry_run": "1"}            # no session needed to list files
    elif can_auto and args.curl_file:
        try:
            session_box[0] = session_from_lines(read_text_file(args.curl_file).splitlines(), interactive=False)
        except OSError as e:
            bad(f"Could not read {args.curl_file}: {e}")
    elif can_auto:
        session_box[0] = saved_session()
        if session_box[0]:
            good("Signed in with the sign-in saved by the window version.")
        elif not args.select:
            session_box[0] = prompt_session("\nFirst, connect to your Club account.")
    elif catalog:
        warn("This catalog has no episode IDs; rebuild it with the latest build_catalog.py for automatic lookup.")

    # --select: download the selection and exit. The exit code is 0 for all good, 1 if
    # something was not found or failed, 2 if nothing could be started.
    if args.select:
        if not catalog:
            bad("--select needs the catalog.")
            return 2
        if not session_box[0]:
            bad("No session. Use --curl-file with a cURL copied from the Club, or --dry-run.")
            return 2
        sel = parse_selection(args.select, catalog, session=session_box[0])
        report_selection(sel)
        chosen = resolve_parts(sel, list_only)
        if not chosen:
            bad("Nothing to download.")
            return 2
        results = run_selection(chosen, session_box, base_dir, want_cover, cache_dir, catalog, workers)
        unpicked = any(part[0] == "ask" for part in sel.parts)      # a term matched several and none was taken
        return 1 if sel.unknown or unpicked or any(st not in ("ok", "skipped") for _, st in results) else 0

    # The main loop: read a line, work out which command it is, do it, repeat.
    while True:
        if session_box[0]:
            text = input("\nDownload what?   [ h = HELP ]   [ q = quit ]: ").strip()
        elif can_auto:
            text = input("\nNot connected. s = paste a cURL, p = one episode from its cURL, q = quit: ").strip()
        else:
            text = "p"
        apply_saved()                                                       # options reset for every line
        OPTIONS.update(overwrite=args.overwrite, dry_run=args.dry_run)
        it_cover, it_workers = want_cover, workers
        if text and "--" in text:
            text, flags, problems = extract_flags(text)
            if problems:
                warn("\n".join(problems))
                continue
            if "dry-run" in flags:
                OPTIONS["dry_run"] = True
            if "overwrite" in flags:
                OPTIONS["overwrite"] = True
            if "format" in flags:
                CONFIG["format"] = flags["format"].lower()
            if "quality" in flags:
                CONFIG["quality"] = flags["quality"]
            if "cover" in flags:
                it_cover = flags["cover"].lower() in ("y", "yes")
            if "no-cover" in flags:
                it_cover = False
            if "threads" in flags:
                it_workers = max(1, min(MAX_WORKERS, int(flags["threads"])))
            if flags:
                info("(this line only: " + ", ".join(f"{k} {v}".strip() if v else k for k, v in flags.items()) + ")")
        low = text.lower()
        setting = re.match(r"^(folder|cover|format|quality|folders)(?:\s+(.+))?$", text, re.I)
        if low in ("q", "quit", "exit"):
            print(Fore.GREEN + f"\nOriginal code by NotKevin. {VERSION} by davk-418.")
            break
        if low == "h more":
            print(HELP_MORE)
        elif low in ("h", "?") or re.match(r"^help\b", low):
            print(HELP_TEXT)
        elif setting and setting.group(1).lower() == "folder":
            typed = setting.group(2) or input("New download folder (Enter to keep the current one): ")
            typed = typed.strip().strip('"\'').strip()
            if typed:
                try:
                    new_dir, note = resolve_download_dir(typed)
                    os.makedirs(new_dir, exist_ok=True)
                    base_dir = settings["download_dir"] = new_dir
                    save_settings(args.settings, settings)
                    if note:
                        warn(note)
                except OSError as e:
                    bad(f"Cannot use that folder: {e}")
            info(f"Saving to: {base_dir}")
        elif setting and (change_setting(setting.group(1).lower(), (setting.group(2) or "").strip().lower(), settings)):
            save_settings(args.settings, settings)
            want_cover = bool(settings.get("cover", want_cover))
            args.cover = args.format = args.quality = None            # the new choice replaces the start-up option
            args.flat = False
            apply_saved()
            info(f"Now saving {CONFIG['format'].upper()} ({effective_quality()}), cover art "
                 f"{'on' if want_cover else 'off'}, {FOLDER_CHOICES[CONFIG['folders']]}.")
        elif low == "check" and catalog:
            notes = catalog_report(catalog)
            print("\n".join("  - " + n for n in notes) if notes else "The catalog looks clean.")
        elif low == "update":
            if not session_box[0] or "_dry_run" in session_box[0]:
                warn("Updating needs a sign-in (type s).")
            elif update_from_club(session_box[0], args.catalog):
                catalog = load_catalog(args.catalog) or catalog
        elif low == "refresh":
            catalog = refresh_catalog(args.catalog) or catalog
        elif low == "p":
            manual_paste_flow(base_dir, it_cover, cache_dir, catalog)
        elif low == "s" and can_auto:
            session_box[0] = prompt_session("Paste a fresh cURL from a Club request.") or session_box[0]
        elif not session_box[0] and not OPTIONS["dry_run"]:     # a dry run needs no session
            if text:
                warn("Paste a session first (type s), or 'p' to paste a cURL for one episode.")
        elif re.match(r"^t\s*\d+$", low):
            workers = max(1, min(MAX_WORKERS, int(re.sub(r"\D", "", low))))
            settings["workers"] = workers
            save_settings(args.settings, settings)
            info(f"Threads set to {workers}.")
        elif re.match(r"^d\s+\S", low):
            sel = parse_selection(text[1:].strip(), catalog, session=session_box[0])
            report_selection(sel)
            picked = resolve_parts(sel, menu_choose)
            if picked and not session_box[0]:
                warn("Diagnosing needs a session (type s).")
            elif picked:
                diagnose(session_box[0], picked[0])
        elif re.match(r"^x\s+\S", low):
            sel = parse_selection(text[1:].strip(), catalog, session=session_box[0])
            report_selection(sel)
            picked = resolve_parts(sel, menu_choose)
            if picked and not session_box[0]:
                warn("This needs a session (type s).")
            elif picked:
                explore(session_box[0], picked[0])
        elif re.match(r"^(f|find|search)\s+\S", low):
            query = text.split(None, 1)[1]
            sel = parse_selection(query, catalog, force_menu=True, session=session_box[0])
            add_club_results(sel, query, catalog, session_box[0])
            report_selection(sel)
            selection = resolve_parts(sel, menu_choose)
            if selection:
                run_selection(selection, session_box, base_dir, it_cover, cache_dir, catalog, it_workers)
        elif text:
            sel = parse_selection(text, catalog, session=session_box[0])
            add_club_results(sel, text, catalog, session_box[0])
            report_selection(sel)
            selection = resolve_parts(sel, menu_choose)
            if not OPTIONS["dry_run"]:          # a single match made from title words is checked first
                selection = [r for r in selection if r["audio_path"] not in sel.confirm
                             or ask(f"Download {rec_line(r)}? (y/n): ", valid={"y", "n"}) == "y"]
            if selection:
                run_selection(selection, session_box, base_dir, it_cover, cache_dir, catalog, it_workers)
        if not session_box[0] and not can_auto:
            if input("Press Enter for another or 'q'+Enter to quit: ").strip().lower() == "q":
                print(Fore.GREEN + "\nMade by NotKevin.")
                break
    return 0


# Runs only when this file is started directly, not when another file imports it.
if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)
    sys.exit(code or 0)
