#!/usr/bin/env python3
r"""
AIO Downloader (window version)  -  sign in, paste episode links, download.   Windows 10/11

Start it by double-clicking "AIO Downloader.pyw" in the folder above this one.

Needs:  pip install pywebview colorama tqdm      (ffmpeg and curl.exe as for the normal downloader)
        pip install adventuresinodyssey --no-deps     (for the Sign in button)

How it works
  1. "Sign in" opens the Club's own login page in a small window. You type your email and password THERE;
     this program never sees them. When the Club sends you back, the program receives a one-time code and
     swaps it for a session. The same sign-in the Club's website uses.
  2. Pick your profile (and its PIN, if it has one).
  3. Pick an album, season, series or collection, or paste links (or type numbers / titles) and press Search.
  4. Tick what you want and press Download.

"Stay signed in" saves a refresh key in aio_gui_session.json next to this file so you do not have to sign in
every time, along with the PIN of each profile you have used. The key and PINs are not stored as plain text: on Windows they are encrypted for your Windows
account, and elsewhere with a key held in the system keyring. Anyone using your computer account can still use the sign-in, so leave it off on a shared computer.
Sign out deletes the file.

Sign-in not working? Open "Use a cURL instead" in the window and paste one, exactly as with the console version.
Downloading uses the Club the same way its website does. Check the Club's terms if you are unsure.
"""

# HOW THIS FILE IS LAID OUT, top to bottom:
#   1. sign-in settings, and capturing what the downloader prints
#   2. protecting the saved sign-in on disk
#   3. turning the Club's episode details into what the preview shows
#   4. the Backend class: everything the window can ask for (sign in, search, browse, preview, download)
#   5. PAGE: the window itself (styles, layout and script) as one long piece of text
#   6. main(): opens the window
#
# The downloading itself lives in aio_downloader.py, imported here as "aio". This file is the
# window on top of it: the page calls a Backend method, and the method uses aio.
import json
import os
import re
import secrets
import sys
import threading
import traceback
import time
import base64
import datetime
import hashlib
import importlib.util
import urllib.error
import urllib.parse
import urllib.request
import tempfile
import html
import subprocess
import webbrowser
from pathlib import Path

# Make aio_downloader.py importable however this file was started.
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import aio_downloader as aio
except ImportError:
    print("Put this file in the same folder as aio_downloader.py.")
    raise SystemExit(1)

try:
    import webview
except ImportError:
    webview = None

# ---------- signing in ----------
# The Club's sign-in service, and the address it sends the browser back to when done.
OAUTH_BASE = "https://fotf.my.site.com/aio/services/oauth2"
REDIRECT_URI = "https://app.adventuresinodyssey.com/callback"
# The Club's sign-in key is not written here. It is read from the "adventuresinodyssey" package (by CATEIN,
# installed with pip), which includes it. A file called aio_client.json next to this one is used instead if present.
def load_client(path=None):
    app = Path(__file__).resolve().parent
    for p in [path] if path else [app.parent / "data" / "aio_client.json", app.parent / "aio_client.json",
                                  app / "aio_client.json"]:
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
            return str(data["client_id"]), str(data["client_secret"])
        except (OSError, ValueError, KeyError, TypeError):
            pass
    try:                                    # read the package's file without running the package
        spec = importlib.util.find_spec("adventuresinodyssey")
        source = Path(spec.origin).with_name("clubclient.py").read_text(encoding="utf-8")
        return tuple(re.search(rf"""['"]{name}['"]\s*:\s*['"]([^'"]+)['"]""", source).group(1)
                     for name in ("client_id", "client_secret"))
    except (AttributeError, ImportError, OSError, ValueError):
        return "", ""


CLIENT_ID, CLIENT_SECRET = load_client()
NO_CLIENT = ("Sign-in needs one more package. " +
             ("In Command Prompt run:  pip install adventuresinodyssey --no-deps  then reopen this program."
              if os.name == "nt" else f"Run the setup again:  {aio.SETUP_COMMAND}"))
# EXPERIENCE and USER_AGENT are sent with requests, as the Club's website would.
# ANSI matches the color codes in console output; COLORS turns them into the window's
# styles. MAX_LOG caps how many log lines are kept.
EXPERIENCE = "Adventures In Odyssey"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Safari/537.36")
LOGIN_TIMEOUT = 300                       # seconds to finish typing the password
ANSI = re.compile(r"\x1b\[(\d+(?:;\d+)*)m")
COLORS = {"31": "bad", "32": "good", "33": "warn"}
MAX_LOG = 4000


# ——— Capture what the downloader prints, so it can be shown in the window ————————————
# Stands in for the console (see main): everything printed lands in a list the page reads.
class LogSink:
    def __init__(self):
        self.lines, self.lock, self.buf, self.dropped = [], threading.Lock(), "", 0

    # Text arrives in arbitrary pieces, so hold it until a full line is complete.
    def write(self, text):
        with self.lock:
            self.buf += text.replace("\r\n", "\n").replace("\r", "\n")
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
                # The line's color code tells whether it was an error, success or warning.
                kind = "info"
                for m in ANSI.finditer(line):
                    kind = next((COLORS[c] for c in m.group(1).split(";") if c in COLORS), kind)
                line = ANSI.sub("", line).rstrip()
                if line.strip():
                    self.lines.append((kind, line))
            if len(self.lines) > MAX_LOG:
                self.dropped += len(self.lines) - MAX_LOG
                del self.lines[:len(self.lines) - MAX_LOG]
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False

    # The page says how many lines it has seen and gets only the newer ones.
    def since(self, n):
        with self.lock:
            return self.dropped + len(self.lines), [list(x) for x in self.lines[max(0, n - self.dropped):]]


def http_json(url, method="GET", headers=None, timeout=20, form=None):
    """Small JSON request (`form` is sent as a POSTed form). Returns (status, data or None). Never raises for HTTP errors."""
    headers, body = dict(headers or {}), None
    if form is not None:
        method, body = "POST", urllib.parse.urlencode(form).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, method=method, headers=headers, data=body)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as e:
        status, body = e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, {"error": str(e)}
    try:
        return status, json.loads(body)
    except ValueError:
        return status, None


# The custom name set on a profile. The Club's field for it has not been seen yet, so likely names are tried.
CUSTOM_NAME_KEYS = ("nickname", "profile_name", "profilename", "display_name", "displayname", "name", "first_name", "firstname")


# Works out what to call a profile in the list.
def profile_label(p):
    """"Custom name (username)", or just the username if the Club sent no custom name."""
    fields = {str(k).lower(): v for k, v in p.items()}
    user = str(fields.get("username") or "").strip()
    custom = next((fields[k].strip() for k in CUSTOM_NAME_KEYS
                   if isinstance(fields.get(k), str) and fields[k].strip()), "")
    if custom and user and custom != user:
        return f"{custom} ({user})"
    return custom or user or "Profile"


# ——— Keeping the saved sign-in from sitting on disk as plain text ————————————————
def _windows_crypt(data, encrypt):
    """Windows' own data protection: only the same Windows user on the same PC can undo it."""
    import ctypes
    from ctypes import wintypes

    # A Windows structure describing a block of bytes, needed to call the functions below.
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    func = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    func.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                     wintypes.DWORD, ctypes.POINTER(Blob)]
    func.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    if not func(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows could not protect the data")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32.LocalFree(out.data)


def _scramble(data, salt):
    """A simple reversible mix, for systems without the Windows protection. Hides the text; not real security."""
    stream = b"".join(hashlib.sha256(salt + i.to_bytes(4, "big")).digest() for i in range(len(data) // 32 + 1))
    return bytes(a ^ b for a, b in zip(data, stream))


def _keyring_key(create):
    """Linux and Mac: a random key kept in the system's keyring, which unlocks with your login."""
    import keyring
    value = keyring.get_password("AIO Downloader", "sign-in key")
    if not value and create:
        value = secrets.token_hex(32)
        keyring.set_password("AIO Downloader", "sign-in key", value)
    if not value:
        raise OSError("the key is not in the keyring")
    return bytes.fromhex(value)


# Saved text starts with a two-character tag saying how it was protected:
# "w:" Windows, "k:" system keyring, "x:" scrambled only (used when there is nothing to hide).
def protect(text):
    data = (text or "").encode("utf-8")
    if os.name == "nt" and data:                 # if Windows cannot protect it, this raises and nothing is saved
        return "w:" + base64.b64encode(_windows_crypt(data, True)).decode()
    salt = secrets.token_bytes(16)
    if os.name != "nt" and data:                 # no keyring: this raises too, and nothing is saved
        return "k:" + base64.b64encode(salt + _scramble(data, _keyring_key(True) + salt)).decode()
    return "x:" + base64.b64encode(salt + _scramble(data, salt)).decode()


def unprotect(blob):
    """Undo protect(). Raises ValueError if it cannot (for example, the file came from another PC)."""
    try:
        kind, raw = blob[:2], base64.b64decode(blob[2:], validate=True)
        if kind == "w:":
            return _windows_crypt(raw, False).decode("utf-8")
        if kind == "k:":
            return _scramble(raw[16:], _keyring_key(False) + raw[:16]).decode("utf-8")
        if kind == "x:":
            return _scramble(raw[16:], raw[:16]).decode("utf-8")
    except Exception as e:
        raise ValueError(f"cannot read the saved sign-in: {e}")
    raise ValueError("unknown saved sign-in format")


# Messages from the shared code are worded for the console; reword them for the window.
def _window_words(text):
    """The console's advice ("type s") put in terms of this window."""
    for console, window in (("type s to paste a new one", "sign in again"),
                            ("paste a session so it can be looked up live", "sign in so it can be looked up"),
                            ("type refresh to add newer episodes to the catalog",
                             "update the catalog in Settings to add newer episodes")):
        text = text.replace(console, window)
    return text


# What the preview can show: key, label, shown by default
GUI_VERSION = "V9.9"                # raise this with every released change (Vx.x); see CHANGELOG.md

# The ticks under "Preview shows" in Settings, in the order they are listed.
PREVIEW_FIELDS = [
    ("clip", "Preview clip", True), ("description", "Description", True), ("length", "Length", True),
    ("aired", "Air date", True), ("writer", "Writer", True), ("verse", "Bible verse", False),
    ("characters", "Characters", True), ("topics", "Topics", False), ("credits", "Other credits", False),
    ("voices", "Voice actors", False), ("rating", "Club rating", True), ("views", "Views", True),
    ("bookmarks", "Bookmarks", True),
    ("devotional", "Devotional", False),
]
MAX_CLIP_BYTES = 15_000_000


# Removes web page markup from the Club's text.
def plain_html(value):
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return aio.clean_text(html.unescape(text))


def friendly_date(value):
    """"2000-01-01..." -> "January 1, 2000"."""
    text = str(value or "")[:10]
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        return text
    return f"{day:%B} {day.day}, {day.year}"


def as_mp3(audio):
    """The same clip as an MP3, or None."""
    with tempfile.TemporaryDirectory() as tmp:
        src, dest = os.path.join(tmp, "clip.m4a"), os.path.join(tmp, "clip.mp3")
        with open(src, "wb") as f:
            f.write(audio)
        if aio.run_tracked(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-vn", "-q:a", "4", dest], quiet=True):
            return None
        with open(dest, "rb") as f:
            return f.read()


# Every possible preview field is worked out here; preview() then keeps the ticked ones.
def episode_facts(data):
    """Turn the Club's answer into {field key: text}."""
    def names(items, field="name"):
        seen = [x[field] for x in items or [] if isinstance(x, dict) and x.get(field)]
        return ", ".join(dict.fromkeys(seen))
    authors = [a for a in data.get("authors") or [] if isinstance(a, dict)]
    ms, rating = data.get("media_length"), data.get("rating_average")
    return {
        "description": plain_html(data.get("description")),
        "length": f"{round(ms / 60000)} min" if isinstance(ms, (int, float)) else "",
        "aired": friendly_date(data.get("air_date")),
        "writer": names([a for a in authors if a.get("role") == "Writer"]),
        "credits": ", ".join(f"{a['name']} ({a['role']})" for a in authors
                             if a.get("name") and a.get("role") and a["role"] != "Writer"),
        "verse": str(data.get("bible_verse") or ""),
        "characters": names(data.get("characters")),
        "voices": names(data.get("characters"), "voiced_by"),
        "topics": names(data.get("tags")),
        "rating": f"{rating} out of 5" if rating else "",
        "views": f"{data['views']:,}" if isinstance(data.get("views"), int) else "",
        "bookmarks": f"{data['bookmarks']:,}" if isinstance(data.get("bookmarks"), int) else "",
        "devotional": plain_html(data.get("devotional")),
    }


NUMBER_BADGE = re.compile(r"/album-[\w.]+-med\.png$", re.I)      # the Club's album art with a big number on it


# Picks the picture for a whole album or list. The player uses the same rule.
def clean_cover(recs, fallback="", number=None):
    """Art without the number badge. The box art is usually on the bonus items, named like "01-title_med.jpg";
    failing that, the picture most episodes share, else the first episode's."""
    if number is not None:
        box = re.compile(rf"/{number:02d}(-|front)", re.I)
        for r in recs:
            if box.search(r.get("cover_medium") or ""):
                return r["cover_medium"]
    art = [r.get("cover_medium") for r in recs if r.get("cover_medium") and not aio.is_bonus_rec(r)]
    if not art:
        return fallback
    top = max(dict.fromkeys(art), key=art.count)
    return top if art.count(top) >= 3 else art[0]


# ——— The program behind the window ——————————————————————————————————————————
# One Backend is made per window. pywebview lets the page call its public methods by name,
# and what they return (dictionaries, lists, text) arrives in the page's script.
class Backend:
    """Everything the page can ask for. Names starting with _ are private (not reachable from the page)."""
    _opened = False
    _given_folder = ""                  # where AIO Player wants this run's downloads; not saved

    def __init__(self, base=None, sink=None, load=True):
        # Where the program and its data folder are.
        self._base = Path(base) if base else aio.app_dir()
        self._data = aio.data_dir(self._base)
        self._settings_path = str(self._data / "aio_settings.json")
        self._saved_path = self._data / "aio_gui_session.json"
        self._settings = aio.load_settings(self._settings_path)
        if load and "download_dir" not in self._settings:             # very first start
            self._save_setting(download_dir=aio.downloads_dir())
        self._sink = sink or LogSink()
        self._catalog = aio.load_catalog(str(self._base / "catalog.json")) if load else None
        self._win = None
        self._lock = threading.Lock()
        # Sign-in state: access is the short-lived token, refresh gets a new one, viewer is the
        # profile, and session is the set of headers every Club request needs.
        self._access = self._refresh = self._viewer = self._pin = self._name = None
        self._pending = None                      # access token waiting for a profile choice
        self._session = None
        # _recs: episodes the page has been shown, by key, so it can refer to them later.
        self._recs = {}
        self._needs_pin = set()
        self._flags = {}
        self._pins = self._load_pins()           # profile id -> PIN, so switching back does not ask again
        # Download state: what finished (_done), what was asked for (_batch), what was added
        # while running (_queue), and whether more can still be added (_accepting).
        self._running = False
        self._results = []
        self._done, self._batch, self._queue, self._accepting = {}, [], [], False
        self._active = set()
        self._notice = None
        aio.KEY_HINT = False                      # this window has a Stop button
        self._cache = self._data / "cover_cache"

    def _load_pins(self):
        pins = {}
        try:
            saved = json.loads(self._saved_path.read_text(encoding="utf-8"))
            for viewer, blob in saved.get("pins", {}).items():
                pins[viewer] = unprotect(blob)
        except (OSError, ValueError, AttributeError):
            pass
        return pins

    # ---- state shown on the page
    # Asked by the page when it opens and after signing in or out: everything it needs to
    # set up the screen.
    def state(self):
        s = self._settings
        # a playlist file the program was started with (AIO Player sends missing episodes this way)
        opened = os.environ.pop("AIO_OPEN_PLAYLIST", "")
        # Only the first call after starting may open a playlist.
        if not opened and len(sys.argv) > 1 and sys.argv[1].lower().endswith(".aiopl") and not self._opened:
            opened = sys.argv[1]
            if len(sys.argv) > 2 and os.path.isdir(sys.argv[2]):
                self._given_folder = sys.argv[2]
        self._opened = True
        fmt = s.get("gui_format", "mp3")
        return {"open": opened if opened and Path(opened).is_file() else "",
                "newest": bool(s.get("gui_newest")),
                "need_lists": bool(self._catalog) and not self._catalog.get("lists_by_id"),
                "signed_in": bool(self._session), "name": self._name, "can_switch": bool(self._access), "folder": self._folder(), "version": GUI_VERSION,
                "formats": aio.FORMATS, "folders": self._folders(), "log_height": s.get("gui_log_height"),
                "catalog": bool(self._catalog), "saved": self._saved_path.exists(),
                "format": fmt if fmt in aio.FORMATS else "mp3", "cover": s.get("gui_cover", True),
                "stay": s.get("gui_stay", True), "running": self._running,
                "pywebview": webview is not None, "theme": s.get("gui_theme", "system"),
                "advanced": bool(s.get("gui_advanced")), "quality": s.get("gui_quality", "V0"),
                "threads": s.get("workers", aio.DEFAULT_WORKERS),
                "enter": s.get("gui_enter", "newline"),
                "all_fields": [[k, label] for k, label, _ in PREVIEW_FIELDS],
                "fields": s["gui_fields"] if isinstance(s.get("gui_fields"), list)
                          else [k for k, _, on in PREVIEW_FIELDS if on]}

    # ---------- settings ----------
    def _save_setting(self, **kw):
        self._settings.update(kw)
        aio.save_settings(self._settings_path, self._settings)

    def _folders(self):
        return aio.folder_mode(self._settings.get("gui_folders"), self._settings.get("gui_flat"))

    def _folder(self):
        """The chosen folder (Downloads until the person picks; an emptied box stays empty)."""
        if self._given_folder:
            return self._given_folder
        if "download_dir" in self._settings:
            return self._settings.get("download_dir") or ""
        return aio.downloads_dir()

    # The page asks for this repeatedly while something is running.
    def log(self, since=0):
        n, lines = self._sink.since(int(since))
        return {"n": n, "lines": lines, "running": self._running,
                "results": [[a, b, c] for a, b, c in self._results],
                "done": dict(self._done), "batch": [aio.rec_key(r) for r in self._batch],
                "notice": self._notice, "active": list(self._active)}

    # ---- sign in
    def sign_in(self):
        """Open the Club's login page; returns {"ok": True, "profiles": [...]} or {"ok": False, "error": ...}."""
        if webview is None:
            return {"ok": False, "error": "pywebview is not installed (pip install pywebview)."}
        if not CLIENT_ID:
            return {"ok": False, "error": NO_CLIENT}
        # This is "PKCE": we make a random secret and send only its fingerprint (challenge) to the
        # login page. Later, sending the secret itself proves the same program is finishing the sign-in.
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI,
                  "code_challenge": challenge, "code_challenge_method": "S256", "scope": "api web refresh_token"}
        url = f"{OAUTH_BASE}/authorize?{urllib.parse.urlencode(params)}"
        callback = self._wait_for_callback(url)
        if not callback:
            return {"ok": False, "error": "Sign-in was closed or timed out."}
        # The login page comes back with a one-time code in the address...
        code = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query).get("code", [None])[0]
        if not code:
            return {"ok": False, "error": "The Club did not send a sign-in code back."}
        # ...which is swapped for the tokens.
        status, data = self._token({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI,
                                    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "code_verifier": verifier})
        if status != 200 or not data or not data.get("access_token"):
            return {"ok": False, "error": f"The Club would not accept the sign-in code (HTTP {status})."}
        self._pending, self._refresh = data["access_token"], data.get("refresh_token")
        return self._profile_list()

    def switch_profile(self):
        """List the profiles again, using the sign-in already held."""
        if self._running:
            return {"ok": False, "error": "Wait for the download to finish first."}
        if not self._access:
            return {"ok": False, "error": "A pasted cURL holds one profile. Sign in to switch profiles."}
        self._pending = self._access
        res = self._profile_list()
        if not res["ok"] and self._refresh_access():          # the access token may simply have expired
            self._pending = self._access
            res = self._profile_list()
        return res

    def cancel_switch(self):
        self._pending = None
        return {"ok": True}

    def _profile_list(self):
        # Ask the Club which profiles this account has.
        status, data = http_json(f"{aio.API_BASE}/viewer", headers=self._plain_headers(self._pending))
        profiles = (data or {}).get("profiles") if status == 200 else None
        if not profiles:
            return {"ok": False, "error": f"Could not read the profile list (HTTP {status})."}
        self._needs_pin = {p.get("viewer_id") for p in profiles if p.get("hasPIN")}
        if not any(str(k).lower() in CUSTOM_NAME_KEYS for p in profiles for k in p):
            aio.warn("No custom profile name found. Profile fields sent by the Club: "
                     + ", ".join(sorted({str(k) for p in profiles for k in p})))     # field names only
        return {"ok": True, "current": self._viewer, "profiles": [{"viewer_id": p.get("viewer_id"), "name": profile_label(p),
                                          "remembered": p.get("viewer_id") in self._pins,
                                          "has_pin": bool(p.get("hasPIN"))} for p in profiles]}

    def _wait_for_callback(self, url):
        """Show the login page and wait until the Club sends the window back to our address."""
        closed = threading.Event()
        win = webview.create_window("Sign in to the Adventures in Odyssey Club", url, width=480, height=720)
        win.events.closed += lambda *a: closed.set()
        # There is no notification for the redirect, so check the window's address a few times a second.
        end = time.monotonic() + LOGIN_TIMEOUT
        while time.monotonic() < end and not closed.is_set():
            try:
                cur = win.get_current_url() or ""
            except Exception:
                cur = ""
            if cur.startswith(REDIRECT_URI):
                try:
                    win.destroy()
                except Exception:
                    pass
                return cur
            time.sleep(0.3)
        try:
            win.destroy()
        except Exception:
            pass
        return None

    def choose_profile(self, viewer_id, name, pin):
        # A profile can only be chosen right after signing in or pressing Switch profile.
        if not self._pending:
            return {"ok": False, "error": "Sign in first."}
        pin = (pin or "").strip()
        remembered = not pin and viewer_id in self._pins
        if remembered:
            pin = self._pins[viewer_id]
        if viewer_id in self._needs_pin and not pin:
            return {"ok": False, "error": "That profile has a PIN. Type it and press Continue."}
        # Try the profile and PIN on a harmless request before accepting them.
        session = self._make_session(self._pending, viewer_id, pin)
        status, _ = http_json(f"{aio.API_BASE}/viewer/home", headers=session)
        if status in (401, 403):
            if remembered:
                del self._pins[viewer_id]
                return {"ok": False, "forgot": True, "error": "The saved PIN no longer works. Type it again."}
            return {"ok": False, "error": "The Club did not accept that profile or PIN."}
        if not 200 <= status < 300:
            return {"ok": False, "error": f"The Club could not check that profile (HTTP {status}). Try again."}
        if pin:
            self._pins[viewer_id] = pin
        self._access, self._viewer, self._pin, self._name = self._pending, viewer_id, pin or "", name
        self._pending, self._session = None, session
        warning = ""
        if self._settings.get("gui_stay", True) and self._refresh and not self._save_saved():
            warning = "Signed in, but it could not be saved, so you will sign in again next time."
        return {"ok": True, "name": name, "warning": warning}

    def resume(self):
        """Use the saved sign-in from last time."""
        if not CLIENT_ID:
            return {"ok": False, "error": NO_CLIENT}
        try:
            saved = json.loads(self._saved_path.read_text(encoding="utf-8"))
            old = "refresh" in saved                        # an earlier version saved these as plain text
            self._refresh = saved["refresh"] if old else unprotect(saved["key"])
            self._pin = saved.get("pin", "") if old else unprotect(saved["code"])
            self._viewer, self._name = saved["viewer_id"], saved.get("name") or "your profile"
        except (OSError, ValueError, KeyError):
            return {"ok": False, "error": "No saved sign-in."}
        if not self._refresh_access():
            return {"ok": False, "error": "The saved sign-in has expired. Please sign in again."}
        if old:
            self._save_saved()                                  # rewrite it without the plain text
        return {"ok": True, "name": self._name}

    def sign_out(self):
        self._access = self._refresh = self._viewer = self._pin = self._name = self._session = self._pending = None
        self._pins = {}
        try:
            self._saved_path.unlink()
        except OSError:
            pass
        return {"ok": True}

    # The other way in: a request copied from the browser's developer tools.
    def use_curl(self, text):
        sess = aio.session_from_lines((text or "").splitlines(), interactive=False)
        if not sess:
            return {"ok": False, "error": "That cURL did not work. Copy a request to fotf.my.site.com with 'Copy as cURL' and paste all of it."}
        self._session, self._refresh, self._access, self._name = sess, None, None, "pasted session"
        return {"ok": True, "name": self._name}

    def _plain_headers(self, token):
        return {"Authorization": "Bearer " + token, "X-Experience-Name": EXPERIENCE, "Accept": "*/*",
                "Origin": aio.APP_ORIGIN, "Referer": aio.APP_ORIGIN + "/", "User-Agent": USER_AGENT}

    def _make_session(self, token, viewer_id, pin):
        return aio.build_session({"x-experience-name": EXPERIENCE, "x-viewer-id": viewer_id, "user-agent": USER_AGENT},
                                 "Bearer " + token, pin or "")

    def _token(self, params):
        return http_json(f"{OAUTH_BASE}/token", form=params,       # in the body, so secrets are not in the address
                         headers={"X-Experience-Name": EXPERIENCE, "User-Agent": USER_AGENT})

    def _refresh_access(self):
        """Get a new access token from the refresh key. True if it worked."""
        if not self._refresh:
            return False
        status, data = self._token({"grant_type": "refresh_token", "refresh_token": self._refresh,
                                    "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
        if status != 200 or not data or not data.get("access_token"):
            return False
        self._access = data["access_token"]
        if data.get("refresh_token"):
            self._refresh = data["refresh_token"]
            if self._settings.get("gui_stay", True):
                self._save_saved()
        self._session = self._make_session(self._access, self._viewer, self._pin)
        return True

    def _save_saved(self):
        try:
            self._saved_path.write_text(json.dumps({"key": protect(self._refresh), "code": protect(self._pin),
                                                    "viewer_id": self._viewer, "name": self._name,
                                                    "pins": {v: protect(n) for v, n in self._pins.items()}}),
                                        encoding="utf-8")
            try:
                os.chmod(self._saved_path, 0o600)
            except OSError:
                pass
            return True
        except Exception:
            aio.log_exception()
            aio.warn("The sign-in could not be saved safely, so it was not saved.")
            return False

    # ---- find episodes
    # Turns what was typed into a list of episodes. "text" may hold links, numbers, titles,
    # album names or a playlist file, plus console-style options such as --format.
    def find(self, text, bonus=False):
        if not self._catalog:
            return {"ok": False, "error": "catalog.json was not found next to this file."}
        if not (text or "").strip():
            return {"ok": False, "error": "Paste a link, a number, or part of a title first."}
        text = ", ".join(line.strip().rstrip(",") for line in text.splitlines() if line.strip())
        # Options typed after "--" apply to the download of these results only.
        flags = {}
        if "--" in text:
            text, flags, problems = aio.extract_flags(text)
            if problems:
                return {"ok": False, "error": " ".join(problems)}
        self._flags = flags                                    # apply to the next download of these results
        aio.INCLUDE_BONUS = bool(bonus)
        sel = self._select(text)
        # If the Club rejected the sign-in, renew it and search once more.
        expired = any("did not accept the session" in u for u in sel.unknown) or \
            any(re.search(r"could not be used \(HTTP 40[13]\)", n) for n in sel.notes)
        if expired and self._refresh_access():
            sel = self._select(text)
        if flags:
            sel.notes.append("Options for this search: " + ", ".join(f"{k} {v}".strip() for k, v in flags.items()))
        aio.report_selection(sel)
        aio.INCLUDE_BONUS = False
        items, seen, hidden = [], set(), 0
        # A part is either episodes that were clearly meant ("recs"), or several possible matches
        # that you have to choose from (these arrive unticked).
        for part in sel.parts:
            recs, ask = (part[1], False) if part[0] == "recs" else (part[2][:aio.MENU_LIMIT], True)
            if ask:
                hidden += max(0, len(part[2]) - aio.MENU_LIMIT)
            for r in recs:
                if aio.rec_key(r) not in seen:
                    seen.add(aio.rec_key(r))
                    items.append(self._item(r, ask, flags.get("format")))
        notes = list(sel.notes)
        if hidden:
            notes.append(f"{hidden} more matches not shown; add a word or an album name to narrow it down.")
        return {"ok": True, "items": items, "unknown": [_window_words(u) for u in sel.unknown],
                "notes": [_window_words(n) for n in notes], "bonus": sel.skipped_bonus,
                "ambiguous": any(i["ask"] for i in items)}

    # The short description of an episode that the page shows as one row.
    def _item(self, r, ask=False, fmt=None):
        key = aio.rec_key(r)
        self._recs[key] = r
        return {"key": key, "label": aio.rec_line(r), "num": aio.rec_number(r), "title": r["title"],
                "group": aio.album_tag(r.get("collection")) or "Other", "ask": ask, "exists": self._exists(r, fmt)}

    # ---------- the home screen ----------
    # ---- browse by album or season
    def _collections(self):
        order = {"album": 0, "club_season": 1, "series": 2}
        return sorted((self._catalog or {}).get("collections", []),
                      key=lambda c: (order.get(c["kind"], 2), c["number"] or 0,      # "Season 2" before "Season 10"
                                     [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", c["title"] or "")]))

    def browse(self):
        # Builds the tabs: for each album, season and list, its position, name and cover.
        out = {"albums": [], "seasons": [], "series": [], "collections": [], "audiobooks": []}
        if not self._catalog:
            return out
        members = {}
        for r in self._catalog["records"]:
            for c in aio.memberships(r):
                members.setdefault(aio.collection_key(c), []).append((c.get("track") or 0, r.get("number") or 0, r))
        for i, c in enumerate(self._collections()):
            if c["kind"] == "audiobook":                   # one card per book, each with its own cover
                for track, _, r in sorted(members.get(c["key"], []), key=lambda m: m[:2]):
                    number = "" if "[BONUS]" in r["title"] or not track else f"{track}. "
                    out["audiobooks"].append([r["id"], number + r["title"], r.get("cover") or "", i])
                continue
            group = {"album": "albums", "club_season": "seasons", "series": "series"}.get(c["kind"], "collections")
            recs = [r for _, _, r in sorted(members.get(c["key"], []), key=lambda m: m[:2])]
            cover = "" if group == "seasons" else self._cover_for(c, recs)
            out[group].append([i, c["label"], cover])
        return out

    def _cover_for(self, col, recs):
        own = (aio.list_for(self._catalog, col) or {}).get("cover") or (recs[0].get("cover") if recs else "")
        if col["kind"] == "album":
            return clean_cover(recs, own, col["number"])
        return clean_cover(recs, own) if NUMBER_BADGE.search(own or "") else own

    # The episodes of one album or list, in order.
    def open_collection(self, index, bonus=False):
        found = self._collections()
        if not 0 <= int(index) < len(found):
            return {"ok": False, "error": "That list is no longer there."}
        col = found[int(index)]
        recs = [r for r in self._catalog["records"] if aio.position_in(r, col["key"])]
        recs.sort(key=lambda r: (aio.position_in(r, col["key"]).get("track") or 0, r.get("number") or 0,
                                 r.get("suffix") or ""))
        shown = [r for r in recs if bonus or not aio.is_bonus_rec(r)] or recs
        total = len(recs)
        self._flags = {}
        group = aio.list_for(self._catalog, col) or {}
        cover = "" if col["kind"] == "club_season" else self._cover_for(col, recs)
        if col["kind"] in ("special", "series"):
            # Episodes opened from a series are saved under the series, not their own album.
            shown = [aio.as_listed(r, aio.position_in(r, col["key"]), group.get("cover")) for r in shown]
            recs = [None] * total
        link = f"{aio.APP_ORIGIN}/contentGroup/{group['id']}" if group.get("id") else ""
        return {"page": {"title": col["label"], "cover": cover, "link": link},
                "ok": True, "items": [self._item(r) for r in shown], "unknown": [], "notes": [],
                "bonus": len(recs) - len(shown), "ambiguous": False}

    # Uses the console's own understanding of links, numbers and titles. Without a sign-in
    # ("_dry_run") searching still works; only downloading needs one.
    def _select(self, text):
        session = self._session or {"_dry_run": "1"}
        sel = aio.parse_selection(text, self._catalog, session=session)
        if ".aiopl" not in text.lower():
            aio.add_club_results(sel, text, self._catalog, session)
        return sel

    # Used to mark episodes "Saved": is the file already where a download would put it?
    def _exists(self, rec, fmt=None):
        d = self._folder()
        if not d:
            return False
        fmt = (fmt or self._settings.get("gui_format", "mp3")).lower()
        if not self._running:
            aio.CONFIG["folders"] = self._folders()
        return aio.target_path(rec, d).with_suffix("." + fmt).exists()

    # ---- folder and options
    def pick_folder(self):
        if webview is None or not self._win:
            return {"folder": self._folder()}
        dialog = getattr(webview, "FileDialog", None)          # newer pywebview, else the older name
        res = self._win.create_file_dialog(dialog.FOLDER if dialog else webview.FOLDER_DIALOG)
        if res:
            self._given_folder = ""
            self._save_setting(download_dir=str(res[0]))
        return {"folder": self._folder()}

    def set_folder(self, path):
        # Remember a typed folder. Typing or browsing replaces the one AIO Player passed in.
        typed = (path or "").strip().strip('"\'').strip()          # an empty box stays empty, not "this folder"
        base = aio.resolve_download_dir(typed)[0] if typed else ""
        self._given_folder = ""
        self._save_setting(download_dir=base)
        return {"folder": base}

    def set_option(self, key, value):
        # Only these settings may be changed by the page.
        if key in ("gui_format", "gui_cover", "gui_stay", "gui_theme", "gui_advanced", "gui_quality", "gui_fields", "gui_enter", "gui_folders",
                   "gui_log_height", "gui_newest", "workers"):
            self._save_setting(**{key: value})
            if key == "gui_stay" and not value:
                try:
                    self._saved_path.unlink()
                except OSError:
                    pass
            elif key == "gui_stay" and self._refresh and self._session:
                self._save_saved()
        return {"ok": True}

    # ---- preview
    def _details(self, content_id):
        data, status = aio.api_get_content(self._session, content_id, full=True)
        if status in (401, 403) and self._refresh_access():
            data, status = aio.api_get_content(self._session, content_id, full=True)
        return data, status

    def _fields(self):
        chosen = self._settings.get("gui_fields")
        if not self._settings.get("gui_advanced") or not isinstance(chosen, list):
            chosen = [key for key, _, on in PREVIEW_FIELDS if on]
        return chosen

    # Details for the Preview pop-up.
    def preview(self, key):
        rec = self._recs.get(key)
        if not rec:
            return {"ok": False, "error": "Search again first."}
        col = rec.get("collection") or {}
        out = {"ok": True, "title": aio.rec_line(rec).rsplit("  [", 1)[0], "cover": rec.get("cover_medium") or rec.get("cover") or "",
               "album": aio.album_tag(col) if col else "", "description": "", "devotional": "", "facts": [],
               "note": "", "link": bool(rec.get("id")), "clip": False}
        if not self._session:
            out["note"] = "Sign in to see details."
            out["clip"] = "clip" in self._fields()
            return out
        data, status = self._details(rec["id"])
        if not data:
            out["note"] = f"The Club did not send details ({status})."
            return out
        values, chosen = episode_facts(data), self._fields()
        out["clip"] = "clip" in chosen
        for name in ("description", "devotional"):
            out[name] = values[name] if name in chosen else ""
        out["facts"] = [[label, values[k]] for k, label, _ in PREVIEW_FIELDS
                        if k in chosen and k not in ("clip", "description", "devotional") and values.get(k)]
        return out

    def clip(self, key):
        """Fetch the episode's promo so the window can play it. The Club serves this publicly: asked for an
        episode without a login, it answers with a signed link to the short promo instead of the episode."""
        rec = self._recs.get(key)
        if not rec or not rec.get("id"):
            return {"ok": False, "error": "Search again first."}
        # API_GATE spaces out requests, so the Club is not asked too quickly.
        aio.API_GATE.wait(None)
        status, data = http_json(f"{aio.API_BASE}/content/{urllib.parse.quote(str(rec['id']))}"
                                 "?tag=true&series=true&recommendations=true&player=true&parent=true",
                                 headers={"X-Experience-Name": EXPERIENCE, "User-Agent": USER_AGENT})
        url = (data or {}).get("download_url") if isinstance(data, dict) else None
        if not url:
            return {"ok": False, "error": f"The Club has no public clip for this episode (HTTP {status})."}
        # Only fetch from the Club's own media servers, over https.
        if not url.startswith("https://") or not aio.host_allowed(url)[0]:
            return {"ok": False, "error": "The clip is not on the Club's media host."}
        audio, details = self._fetch_clip(url, data.get("signed_cookie"))
        if audio is None:
            aio.warn("Preview clip details: " + details.replace("\n", "  "))
            return {"ok": False, "error": "The preview clip couldn't be loaded. Details are in the activity log."}
        # Recognize the audio type from the first bytes of the file.
        if audio[4:8] == b"ftyp":
            kind = "audio/mp4"
        elif audio[:3] == b"ID3" or audio[:2] in (b"\xff\xfb", b"\xff\xf3"):
            kind = "audio/mpeg"
        else:
            kind = None
        if kind == "audio/mp4" and sys.platform.startswith("linux"):  # the Linux web view cannot play AAC
            audio = as_mp3(audio)
            kind = "audio/mpeg" if audio else None
        if not kind or len(audio) > MAX_CLIP_BYTES:
            return {"ok": False, "error": "The clip was not a playable audio file."}
        return {"ok": True, "src": f"data:{kind};base64," + base64.b64encode(audio).decode()}

    def _fetch_clip(self, url, cookie):
        """Fetch the clip exactly the way episodes are downloaded (curl.exe, player headers). None if refused."""
        agent = (self._session or {}).get("User-Agent") or USER_AGENT
        if isinstance(cookie, dict):
            cookie = "; ".join(f"{k}={v}" for k, v in cookie.items())
        cookie = cookie if isinstance(cookie, str) and "=" in cookie else None
        headers = aio.media_headers(agent)
        with tempfile.TemporaryDirectory() as tmp:
            dest = os.path.join(tmp, "clip.bin")
            item = {"url": url, "headers": headers, "cookie": None, "browser_headers": True}
            got = aio.download_audio(item, dest, quiet=True)
            if not got and cookie:
                got = aio.curl_get(url, dest, headers=headers, cookie=cookie)
            if got and os.path.exists(dest) and os.path.getsize(dest) <= MAX_CLIP_BYTES:
                with open(dest, "rb") as f:
                    return f.read(), ""
        # Say what happened, without showing the signature, so it can be passed on for help.
        lines = [f"Link: {urllib.parse.urlparse(url).path[-60:]}",
                 f"Signed link: {'yes' if aio.is_signed(url) else 'no'}   Cookie sent: {'yes' if cookie else 'no'}"]
        lines += [f"{label}: {result}" for label, result in aio.probe_variants(url, agent)]
        for line in lines:
            aio.warn("Preview clip refused. " + line)
        return None, "\n".join(lines)

    def open_club(self, key):
        rec = self._recs.get(key)
        if rec and rec.get("id"):
            webbrowser.open(f"{aio.APP_ORIGIN}/content/{urllib.parse.quote(str(rec['id']))}")
        return {"ok": True}

    # ---- advanced tools (the console version's commands)
    def _job(self, work):
        """Run one task in the background; its printed output shows in the log."""
        if self._running:
            return {"ok": False, "error": "Something is already running."}
        self._running, self._results, self._done, self._batch, self._accepting = True, [], {}, [], False
        self._notice = None
        aio.EXTERNAL_CANCEL.clear()

        # Work runs on its own thread so the window stays responsive.
        def run():
            try:
                work()
            except Exception as e:                              # never leave the window stuck on "running"
                aio.log_exception()
                aio.bad(f"Unexpected error: {e}")
                self._notice = ["bad", "Something went wrong. Show details for why."]
            finally:
                self._running = False

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def pick_playlist(self):
        if webview is None or not self._win:
            return {"path": ""}
        dialog = getattr(webview, "FileDialog", None)
        picked = self._win.create_file_dialog(dialog.OPEN if dialog else webview.OPEN_DIALOG,
                                              file_types=("Playlists (*.aiopl)", "All files (*.*)"))
        return {"path": str(picked[0]) if picked else ""}

    def open_link(self, url):
        # Only links to the Club's own site may be opened from the page.
        if str(url).startswith(aio.APP_ORIGIN + "/"):
            webbrowser.open(url)
        return {"ok": True}

    def open_book(self, content_id):
        r = next((r for r in (self._catalog or {}).get("records", []) if r.get("id") == content_id), None)
        if not r:
            return {"ok": False, "error": "That book is no longer there."}
        self._flags = {}
        return {"page": {"title": r["title"], "cover": r.get("cover") or "",
                         "link": f"{aio.APP_ORIGIN}/content/{r['id']}"},
                "ok": True, "items": [self._item(r)], "unknown": [], "notes": [], "bonus": 0, "ambiguous": False}

    # Fetch new episodes and lists from the Club and save them into catalog.json.
    def update_from_club(self):
        if not self._session:
            return {"ok": False, "error": "Sign in first."}

        def work():
            path = str(self._base / "catalog.json")
            self._refresh_access()                          # harmless if there is nothing to renew
            if aio.update_from_club(self._session, path):
                self._catalog = aio.load_catalog(path) or self._catalog
                aio.good("Up to date.")
                self._notice = ["good", "The list is up to date."]
            else:
                self._notice = ["bad", "The list was not updated. Show details for why."]
        return self._job(work)

    # The backup way to update: build_catalog.py reads a .har file saved from the browser.
    def update_catalog(self):
        script = self._base / "build_catalog.py"
        if not script.exists():
            return {"ok": False, "error": "Put build_catalog.py next to this file first."}
        if webview is None or not self._win:
            return {"ok": False, "error": "pywebview is not available."}
        dialog = getattr(webview, "FileDialog", None)
        picked = self._win.create_file_dialog(dialog.OPEN if dialog else webview.OPEN_DIALOG,
                                              file_types=("HAR files (*.har)", "All files (*.*)"))
        if not picked:
            return {"ok": False, "error": "No file chosen."}

        def work():
            path = str(self._base / "catalog.json")
            done = subprocess.run([sys.executable, str(script), str(picked[0]), "--catalog", path],
                                  cwd=str(self._base), capture_output=True, text=True, errors="replace")
            aio.info(done.stdout + done.stderr)
            if done.returncode:
                aio.bad("The catalog was not updated.")
                self._notice = ["bad", "The catalog was not updated. Show details for why."]
                return
            self._catalog = aio.load_catalog(path) or self._catalog
            aio.good("Catalog reloaded. Delete the .har file now; it contains your login.")
            self._notice = ["good", "Catalog updated. Delete the .har file now; it contains your login."]
        return self._job(work)

    def save_log(self):
        path = self._base / "aio_gui_log.txt"
        try:
            path.write_text("\n".join(t for _, t in self._sink.since(0)[1]), encoding="utf-8")
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(path)}

    # Copy the window's settings into the shared downloader before a download starts.
    def _apply_options(self, overwrite):
        fmt = self._settings.get("gui_format", "mp3")
        aio.CONFIG["format"] = fmt if fmt in aio.FORMATS else "mp3"
        aio.CONFIG["quality"] = self._settings.get("gui_quality", aio.MP3_QUALITY)
        aio.CONFIG["folders"] = self._folders()
        aio.OPTIONS.update(overwrite=overwrite, dry_run=False, interactive=False)

    # ---- download
    def start(self, keys, overwrite=False):
        """Download the ticked episodes, or add them to the download that is already running."""
        recs = [self._recs[k] for k in keys if k in self._recs]
        if not recs:
            return {"ok": False, "error": "Nothing is ticked."}
        if not self._session:
            return {"ok": False, "error": "Sign in first."}
        # The lock makes sure a download cannot finish at the very moment more is being added.
        with self._lock:
            if self._running:
                if not self._accepting or aio.EXTERNAL_CANCEL.is_set():
                    return {"ok": False, "error": "Something is still finishing. Try again in a moment."}
                have = {aio.rec_key(r) for r in self._batch
                        if self._done.get(aio.rec_key(r)) not in ("failed", "cancelled")}
                new = [r for r in recs if aio.rec_key(r) not in have]
                for r in new:
                    self._done.pop(aio.rec_key(r), None)
                    if all(aio.rec_key(b) != aio.rec_key(r) for b in self._batch):
                        self._batch.append(r)
                self._queue += new
                return {"ok": True, "queued": len(new)}
        # Nothing running: start a new batch on its own thread.
        folder = self._folder()
        if not folder:
            return {"ok": False, "error": "Choose a download folder first."}
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            return {"ok": False, "error": f"Cannot use that folder: {e}"}
        if "download_dir" not in self._settings:
            self._save_setting(download_dir=folder)
        self._running, self._results, self._done, self._notice = True, [], {}, None
        self._batch, self._queue, self._accepting = list(recs), [], "dry-run" not in self._flags
        aio.EXTERNAL_CANCEL.clear()
        threading.Thread(target=self._run, args=(recs, folder, bool(overwrite)), daemon=True).start()
        return {"ok": True}

    def _note_result(self, rec, status):
        if status not in ("auth", "stopped"):           # those are tried again after signing in
            self._done[aio.rec_key(rec)] = status

    def stop(self):
        aio.EXTERNAL_CANCEL.set()                       # run_parallel stops its own transfers and marks them cancelled
        return {"ok": True}

    # The download itself. It loops, because episodes may be added while it runs, and because
    # an expired sign-in is renewed once and the unfinished ones tried again.
    def _run(self, recs, folder, overwrite):
        try:
            flags = self._flags
            self._apply_options(overwrite or "overwrite" in flags)
            aio.CONFIG["format"] = flags.get("format", aio.CONFIG["format"]).lower()
            aio.CONFIG["quality"] = flags.get("quality", aio.CONFIG["quality"])
            want_cover = bool(self._settings.get("gui_cover", True))
            if "cover" in flags:
                want_cover = flags["cover"].lower() in ("y", "yes")
            if "no-cover" in flags:
                want_cover = False
            if "dry-run" in flags:
                aio.dry_run_report(recs, folder)
                return
            aio.sweep_stale_parts(folder)
            workers = max(1, min(aio.MAX_WORKERS, int(flags.get("threads") or self._settings.get("workers")
                                                      or aio.DEFAULT_WORKERS)))
            final, pending, refreshed = {}, list(recs), False
            aio.ON_RESULT = self._note_result
            self._active = set()
            aio.ON_START = lambda rec: self._active.add(aio.rec_key(rec))
            # run_parallel downloads several at once and reports how each ended:
            # ok, skipped, failed, cancelled, rate (told to slow down), auth or stopped.
            while pending and not aio.EXTERNAL_CANCEL.is_set():
                results = aio.run_parallel(list(pending), self._session, folder, want_cover, self._cache,
                                           self._catalog, max(1, min(workers, len(pending))))
                for rec, st in results:
                    final[aio.rec_key(rec)] = (rec, st)
                    self._done[aio.rec_key(rec)] = st
                if any(st == "rate" for _, st in results):
                    aio.bad("The Club asked us to slow down. Stopping; wait a while before trying again.")
                    break
                redo = [r for r, st in results if st in ("auth", "stopped")]
                if any(st == "auth" for _, st in results):
                    if refreshed or not self._refresh_access():
                        aio.bad("The Club no longer accepts this sign-in. Please sign in again.")
                        break
                    refreshed = True
                    aio.info("Sign-in renewed; continuing.")
                    for r in redo:
                        self._done.pop(aio.rec_key(r), None)
                    pending = redo
                    continue
                with self._lock:                        # anything added while these were downloading?
                    pending, self._queue = self._queue, []
                    if not pending:
                        self._accepting = False
                refreshed = False
            out = [final[aio.rec_key(r)] for r in self._batch if aio.rec_key(r) in final]
            aio.print_summary(out)
            self._results = [(aio.describe(r), r["title"], st) for r, st in out]
        except Exception as e:                                  # never leave the window stuck on "running"
            aio.log_exception()
            aio.bad(f"Unexpected error: {e}")
        finally:
            with self._lock:
                self._running, self._accepting, self._queue = False, False, []


# Lets the console version reuse a sign-in saved by the window.
def saved_session(base=None):
    """The sign-in saved by this window, for the console version. None if there is none or it has expired."""
    if not CLIENT_ID:
        return None
    backend = Backend(base=base, load=False)
    return backend._session if backend.resume().get("ok") else None


# ——— The page ———————————————————————————————————————————————————————————
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIO Downloader</title>
<style>
/* ---------- colors: light by default, dark when the system or the Theme setting says so ---------- */
:root{--bg:#fff;--panel:#f5f5f5;--ink:#1f1f1f;--mute:#6e6e6e;--line:#d6d6d6;--field:#fff;--hover:#f0f4f9;--acc:#1c64b7;--good:#267a3e;--warn:#8a6100;--bad:#b32a1d;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#1e1e1e;--panel:#252526;--ink:#e4e4e4;--mute:#9a9a9a;--line:#3a3a3a;--field:#2d2d2d;--hover:#2a2d2e;--acc:#3b82d6;--good:#73c991;--warn:#d7ba7d;--bad:#f48771;color-scheme:dark}}
:root[data-theme=dark]{--bg:#1e1e1e;--panel:#252526;--ink:#e4e4e4;--mute:#9a9a9a;--line:#3a3a3a;--field:#2d2d2d;--hover:#2a2d2e;--acc:#3b82d6;--good:#73c991;--warn:#d7ba7d;--bad:#f48771;color-scheme:dark}
/* ---------- basic layout, buttons and text boxes ---------- */
*{box-sizing:border-box}html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:13px/1.4 "Segoe UI",system-ui,sans-serif;display:flex;flex-direction:column}
.hide{display:none!important}
header,footer,.bar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:8px 12px}
header{background:var(--panel);border-bottom:1px solid var(--line)}footer{background:var(--panel);border-top:1px solid var(--line)}
.fill{flex:1 1 auto;min-width:0}.mute{color:var(--mute)}
button,select,input,textarea{font:inherit;color:var(--ink)}
button,select{background:var(--field);border:1px solid var(--line);border-radius:3px;padding:4px 12px;min-height:28px;cursor:pointer}
button:hover{background:var(--hover)}button:disabled{opacity:.45;cursor:default}
button.main{background:var(--acc);border-color:var(--acc);color:#fff}
button.link{background:none;border:0;color:var(--acc);padding:0 2px;min-height:0}
input[type=text],input[type=password],textarea{background:var(--field);border:1px solid var(--line);border-radius:3px;padding:5px 7px}
input[type=checkbox]{margin:0 5px 0 0;vertical-align:-2px;accent-color:var(--acc)}
:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round;vertical-align:-3px}
.icon{padding:4px 7px}
/* ---------- sign-in screen ---------- */
#signin-view{max-width:420px;margin:48px auto;padding:0 16px;width:100%}
#signin-view h1{font-size:18px;font-weight:600;margin:0 0 12px}#signin-view textarea{width:100%;min-height:70px;margin:6px 0}
#signin-view .row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0;align-items:center}
details summary{cursor:pointer;color:var(--mute);margin-top:12px}
/* ---------- search bar, episode list, home tabs and cover cards ---------- */
#search textarea{flex:1 1 260px;height:30px;min-height:30px;resize:vertical;overflow:auto}
#listhead{display:flex;gap:10px;align-items:center;padding:4px 12px;border-block:1px solid var(--line);background:var(--panel)}
#items{flex:1 1 120px;overflow:auto;min-height:90px}
.item{display:flex;align-items:center;gap:8px;padding:0 12px;border-bottom:1px solid var(--line)}.item:hover{background:var(--hover)}
.item label{flex:1;min-width:0;padding:6px 0 6px 20px;cursor:pointer;display:flex;gap:8px;align-items:baseline}.item input{flex:none;align-self:center}
.num{flex:none;min-width:3.3em;font-variant-numeric:tabular-nums}.name{flex:1;min-width:0}
.state{font-size:12px;color:var(--mute)}.state.ok{color:var(--good)}.state.failed{color:var(--bad)}
.group{display:flex;padding:8px var(--side) 4px;border-bottom:1px solid var(--line);font-weight:600}
#tabs{display:flex;gap:4px;flex-wrap:wrap;padding:8px var(--side) 0;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:1}
#tabs button{border:0;background:none;border-bottom:2px solid transparent;border-radius:0;color:var(--mute)}
#tabs #order{margin-left:auto;border:1px solid var(--line);border-radius:3px;margin-bottom:4px;color:var(--ink)}
#tabs button[aria-selected=true]{color:var(--ink);border-bottom-color:var(--acc);font-weight:600}
.cards{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:12px;padding:14px var(--side) 20px}
.cards button{display:flex;flex-direction:column;gap:6px;padding:0 0 8px;text-align:left;overflow:hidden;border-radius:6px}
.cards img{width:100%;height:auto;aspect-ratio:auto 1/1;background:var(--panel)}.cards .noart{width:100%;aspect-ratio:1;background:var(--panel)}
.cards.same img{aspect-ratio:500/430;object-fit:contain}.cards.same .noart{aspect-ratio:500/430}
.cards span{padding:0 8px}.cards.plain button{padding:14px 12px;text-align:center}
#listtop{display:flex;gap:14px;align-items:center;padding:10px var(--side);flex:none;flex-wrap:wrap}
#listtop img{width:110px;border-radius:4px}#listtop h2{font-size:17px;margin:0 0 6px}#lbonus button{margin:0 0 6px}#listtop button{margin-right:6px}
@media (max-height:720px){#listtop img{width:64px}#listtop{padding-block:6px}}
/* ---------- the draggable log area and messages ---------- */
#grip{height:7px;cursor:row-resize;background:var(--panel);border-block:1px solid var(--line);touch-action:none;flex:none}#grip:hover,#grip:focus-visible{background:var(--acc)}
.empty{color:var(--mute);padding:24px 12px;text-align:center}
.msg{padding:0 12px}.msg button{margin-left:8px}.msg:not(:empty){padding:5px 12px}.bad{color:var(--bad)}.good{color:var(--good)}.warn{color:var(--warn)}
#folder{flex:1 1 320px}
#activity{border-top:1px solid var(--line);display:flex;flex-direction:column;min-height:0;overflow:hidden}#activity .bar{padding:3px 12px;background:var(--panel)}
#log{height:110px;flex:0 1 auto;min-height:0;overflow:auto;padding:6px 12px;font:12px/1.5 Consolas,ui-monospace,monospace;white-space:pre-wrap}
/* ---------- pop-ups: Settings and Preview ---------- */
.veil{position:fixed;inset:0;z-index:10;background:#0007;display:flex;align-items:center;justify-content:center;padding:16px}
.dialog{background:var(--bg);border:1px solid var(--line);border-radius:6px;width:100%;max-width:460px;max-height:100%;display:flex;flex-direction:column;box-shadow:0 8px 30px #0005}
.dialog .top{display:flex;gap:8px;align-items:flex-start;padding:10px 14px;border-bottom:1px solid var(--line)}
.dialog .body{padding:4px 14px 14px;overflow:auto}
.set{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0;border-bottom:1px solid var(--line)}
.seg{display:inline-flex}.seg button{border-radius:0;margin-left:-1px;display:flex;align-items:center;gap:5px}
.seg button:first-child{border-radius:3px 0 0 3px;margin:0}.seg button:last-child{border-radius:0 3px 3px 0}
.seg button[aria-pressed=true]{background:var(--acc);border-color:var(--acc);color:#fff}
#fields{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:6px;padding:8px 0}
h3{font-size:13px;font-weight:600;margin:14px 0 0}
/* Keep everything in a centred column on wide windows; the bars' backgrounds still span the window. */
:root{--side:max(12px,calc((100% - 1400px) / 2))}
header,footer,.bar,#activity .bar,#listhead,.item,.msg:not(:empty),#log{padding-inline:var(--side)}
#items{min-height:60px}#activity{flex:0 1 auto}#activity .bar{flex:none}footer,header,.bar,#listhead{flex:none}#log{max-height:max(40px,calc(100vh - 420px))}
#signin-view .msg{padding-inline:0}.empty{padding-inline:var(--side)}
/* Larger text and click targets on big screens */
@media (min-width:1400px) and (min-height:800px){body{font-size:15px}button,select{min-height:34px}input[type=text],input[type=password],textarea{padding:7px 9px}
 #search textarea{height:36px;min-height:36px}input[type=checkbox]{width:15px;height:15px}svg{width:18px;height:18px}.dialog{max-width:560px}#pimg{width:200px!important}#log{height:170px}.item label{padding-block:9px}}
/* Short or narrow windows */
@media (max-height:620px){header{padding-block:4px}#log{height:80px}#search{padding-block:5px}footer{padding-block:5px}}
@media (max-width:620px){#account #who{display:none}footer #folder{flex-basis:100%}}
#pimg{width:150px;max-width:100%;display:block;margin:10px 0;border-radius:3px}
#pfacts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 14px}#pfacts span{color:var(--mute)}#pfacts b{font-weight:400}
#player{width:100%;margin-top:8px}#clipmsg{white-space:pre-line;overflow-wrap:anywhere}#pdev{margin-top:10px}
</style></head><body>
<!-- Title bar with the version, account buttons and the Settings gear. -->
<header><span class="fill"><b>AIO Downloader</b> <span class="mute" id="ver"></span></span>
 <span id="account" class="hide"><span id="who"></span> <button class="link" id="switch">Switch profile</button> <button class="link" id="signout">Sign out</button></span>
 <button class="icon" id="gear" title="Settings" aria-label="Settings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg></button></header>

<!-- Sign-in screen: first the Sign in button (#out), then the profile picker (#prof). -->
<div id="signin-view">
 <div id="out"><h1>Sign in to the Club</h1><div class="row"><button class="main" id="signin">Sign in</button><button id="resume" class="hide">Use saved sign-in</button></div>
  <label><input type="checkbox" id="stay">Keep me signed in on this computer</label>
  <p class="mute">The Club's own login page opens. This program never sees your password.</p>
  <details><summary>Trouble signing in?</summary><textarea id="curl" placeholder="Paste a 'Copy as cURL' from the Club website"></textarea><button id="usecurl">Use cURL</button></details></div>
 <div id="prof" class="hide"><h1>Choose a profile</h1><div class="row"><select id="plist" class="fill"></select><input type="password" id="pin" placeholder="PIN" style="width:90px" class="hide"><button class="main" id="pgo">Continue</button><button id="pcancel" class="hide">Cancel</button></div><div class="mute" id="pnote"></div></div>
 <div class="msg" id="m1" style="padding-inline:0"></div></div>

<!-- Main screen: search, list of episodes or cover cards, activity log, download bar. -->
<div id="app-view" class="hide" style="display:flex;flex-direction:column;flex:1;min-height:0">
 <div class="bar" id="search"><textarea id="q" rows="1" aria-label="Episodes to find" placeholder="Number, title, album, season, or episode link"></textarea><button class="main" id="find">Search</button><button id="clear">Home</button><button id="openpl" title="Open a .aiopl playlist file">Playlist file</button></div>
 <div class="msg" id="m2" role="status"></div>
 <div id="listtop" class="hide"><img id="lcover" alt=""><div><h2 id="ltitle"></h2><div id="lbonus"></div><button id="back">Back</button><button id="lcopy">Copy link</button><button id="lopen">Open on the Club website</button></div></div>
 <div id="listhead"><label><input type="checkbox" id="allbox">Select all</label><span class="fill"></span><span class="mute" id="count"></span></div>
 <div id="items"></div>
 <div id="activity" class="hide"><div id="grip" class="hide" role="separator" aria-orientation="horizontal" aria-label="Drag to resize the log" tabindex="0"></div>
  <div class="bar"><span class="fill" id="progress">Activity</span><button class="link" id="details" aria-expanded="false">Show details</button><button class="link hide" id="savelog">Save</button><button class="link" id="clearlog">Clear</button></div><div id="log" class="hide"></div></div>
 <div class="msg" id="m3"></div>
 <footer><input type="text" id="folder" placeholder="Download folder" aria-label="Download folder"><button id="browse">Browse</button>
  <label><input type="checkbox" id="cover">Cover art</label><label><input type="checkbox" id="over">Replace existing</label>
  <button id="stop" class="hide">Stop</button><button class="main" id="go" disabled>Download</button></footer>
</div>

<!-- Settings pop-up. The "Advanced settings" tick reveals the rest. -->
<div class="veil hide" id="settings"><div class="dialog" role="dialog" aria-label="Settings"><div class="top"><b class="fill">Settings</b><button id="sclose">Done</button></div><div class="body">
 <div class="set"><span>Theme</span><span class="seg" id="themes"><button data-t="system"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="1"/><path d="M8 20h8M12 16v4"/></svg>System</button><button data-t="light"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19"/></svg>Light</button><button data-t="dark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.500 8.500 0 1 0 10.5 10.5z"/></svg>Dark</button></span></div>
 <div id="userset">
 <div class="set"><span>Episode and series list</span><button id="club">Update from the Club</button></div>
 <div class="set"><label for="advanced">Advanced settings</label><input type="checkbox" id="advanced"></div>
 <div class="mute" id="advnote"></div>
 <div id="adv" class="hide">
  <h3>Search box</h3>
  <div class="set"><span>Enter key</span><select id="enter"><option value="newline">Starts a new line (Ctrl+Enter searches)</option><option value="search">Searches (Shift+Enter for a new line)</option></select></div>
  <h3>Downloads</h3>
  <div class="set"><label for="fmt">File type</label><select id="fmt"></select></div>
  <div class="set"><label for="quality">Quality</label><select id="quality"></select></div>
  <div class="set"><span>Subfolders</span><select id="folders"><option value="each">One per album, season or series</option><option value="one">All in one subfolder</option><option value="none">No subfolder</option></select></div>
  <div class="set"><span>Downloads at once</span><select id="threads"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>6</option></select></div>
  <h3>Preview shows</h3><div id="fields"></div>
  <h3>Catalog</h3><div class="set"><span class="mute">Backup way: add episodes from a browser HAR file</span><button id="upd">Choose file</button></div>
 </div></div></div></div></div>

<!-- Preview pop-up for one episode. -->
<div class="veil hide" id="modal"><div class="dialog" role="dialog" aria-label="Episode preview"><div class="top"><div class="fill"><b id="ptitle"></b><div class="mute" id="palbum"></div></div><button id="pclose">Close</button></div>
 <div class="top"><button id="pprev">‹ Previous</button><span class="fill"></span><button id="pnext">Next ›</button></div>
 <div class="body"><img id="pimg" class="hide" alt=""><div id="pclip"><button id="playclip">Play preview clip</button><audio id="player" controls class="hide"></audio><div class="mute" id="clipmsg"></div></div>
  <p id="pdesc"></p><div id="pfacts"></div><p id="pdev"></p><div class="mute" id="pnote2"></div><p><button id="popen">Open on the Club website</button></p></div></div></div>
<script>
// How this script works: "api" is the Python Backend; every api.something() call runs that
// method and waits for the answer. The script only draws what comes back.
// $ finds an element by id; show() hides or reveals one.
const $=id=>document.getElementById(id),show=(id,on)=>$(id).classList.toggle("hide",!on);
// State: api, how far the log has been read (since), the timer while downloading (poll),
// and what is on screen (tab, page, lists).
let api,since=0,poll=null,profiles=[],pkey=null,theme="system",formats={},lists=null,lastSearch=null,inBatch=new Set(),active=new Set(),lastFocus=null,tab="albums",newest=false,page=null,needLists=false,updating=false;
const TABS=[["albums","Albums"],["seasons","Club Seasons"],["series","Series & Story Arcs"],["collections","Collections"],["audiobooks","Audiobooks"]];
// Status lines under the search box and above the bottom bar.
function msg(id,t,k){const e=$(id);e.textContent=t||"";e.className="msg "+(k||"")}
function say(t,k){msg($("app-view").classList.contains("hide")?"m1":"m3",t,k)}
// While a pop-up is open the page behind it is made inactive, and focus returns afterwards.
function dialogs(){const open=!$("modal").classList.contains("hide")||!$("settings").classList.contains("hide");
 for(const e of [document.querySelector("header"),$("signin-view"),$("app-view")])e.inert=open;
 if(!open&&lastFocus){if(lastFocus.isConnected)lastFocus.focus();lastFocus=null}}
function dialog(id,on){const was=!$(id).classList.contains("hide");if(on&&!was)lastFocus=document.activeElement;show(id,on);if(on===was)return;dialogs();if(on)$(id==="modal"?"pclose":"sclose").focus()}
// Switch between the sign-in screen and the main screen.
function paintAuth(s){const inn=!!s.signed_in;show("signin-view",!inn);show("app-view",inn);show("account",inn);show("out",true);show("prof",false);
 $("who").textContent=inn?s.name||"":"";show("userset",inn);show("switch",s.can_switch);show("resume",s.saved)}
function paintTheme(){const r=document.documentElement;theme==="system"?r.removeAttribute("data-theme"):r.setAttribute("data-theme",theme);
 for(const b of $("themes").children)b.setAttribute("aria-pressed",b.dataset.t===theme)}
// el(tag, class, text) builds an element; text is never treated as markup.
const el=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e};
function pageHead(p){page=p||null;$("lbonus").replaceChildren();show("listtop",!!p);if(!p)return;$("ltitle").textContent=p.title;show("lcover",!!p.cover);if(p.cover)$("lcover").src=p.cover;show("lcopy",!!p.link);show("lopen",!!p.link)}
// The home screen: tabs, then a grid of cards for the chosen tab.
function empty(){pageHead();const bar=el("div");bar.id="tabs";bar.setAttribute("role","tablist");
 for(const [name,title] of TABS){const b=el("button","",title);b.setAttribute("role","tab");b.setAttribute("aria-selected",name===tab);b.onclick=()=>{tab=name;empty();$("items").querySelector('[aria-selected=true]').focus()};bar.append(b)}
 if(tab==="albums"){const b=el("button","",newest?"Newest first ↓":"Oldest first ↑");b.id="order";b.title="Change the order";b.onclick=()=>{newest=!newest;api.set_option("gui_newest",newest);empty();$("order").focus()};bar.append(b)}
 let rows=lists?lists[tab]:[];if(tab==="albums"&&newest)rows=[...rows].reverse();const grid=el("div",tab==="seasons"?"cards plain":tab==="collections"||tab==="audiobooks"?"cards same":"cards");
 for(const [i,label,cover,all] of rows){const b=el("button");if(tab!=="seasons"){let art=el("div","noart");if(cover){art=el("img");art.src=cover;art.loading="lazy";art.alt=""}b.append(art)}
  b.append(el("span","",label.replace(/^Album /,"")));b.onclick=()=>tab==="audiobooks"?openBook(i):openList(i);grid.append(b)}
 if(tab==="audiobooks"&&rows.length){const b=el("button","","Show all as a list");b.id="order";b.onclick=()=>openList(rows[0][3]);bar.append(b)}
 $("items").replaceChildren(bar,rows.length?grid:el("div","empty",tab==="series"||tab==="audiobooks"?"This list comes from the Club. Sign in, then use Settings > Update from the Club.":"Nothing here yet."));
 $("items").scrollTop=0;counts()}
function boxes(){return [...document.querySelectorAll("#items .item input")]}
function ticked(){return boxes().filter(c=>c.checked).map(c=>c.dataset.k)}
// Ticked boxes drive the "Download N" button.
function counts(){const all=boxes(),n=ticked().length;show("listhead",all.length>0);$("count").textContent=all.length?`${n} of ${all.length} selected`:"";
 $("allbox").checked=!!n&&n===all.length;$("allbox").indeterminate=n>0&&n<all.length;
 for(const g of document.querySelectorAll(".group input")){const mine=all.filter(c=>c.dataset.g===g.dataset.g),m=mine.filter(c=>c.checked).length;g.checked=m===mine.length;g.indeterminate=m>0&&m<mine.length}
 const busy=poll!==null,add=busy?ticked().filter(k=>!active.has(k)).length:n;$("go").disabled=!add;$("go").textContent=busy?(add>1?`Add ${add} to queue`:"Add to queue"):(n>1?`Download ${n}`:"Download");
 for(const i of ["fmt","quality","cover","over","folder","browse","folders"])$(i).disabled=busy}
// The quality choices depend on the file type.
function paintQuality(want){const f=$("fmt").value,q=formats[f];
 const label=v=>v==="original"?"Original quality":v==="lossless"?"Lossless (large)":/^V/.test(v)?({V0:"V0 (best)",V2:"V2 (smaller)",V6:"V6 (smallest)"}[v]||v):v.replace("k"," kbps");
 $("quality").replaceChildren(...q.map(v=>new Option(label(v),v)));$("quality").value=q.includes(want)?want:q[0]}
// Draws a list of episodes, with a heading per album when they come from several.
function render(r){const rows=[];let last=null;pageHead(r.page);
 const order=[...new Set(r.items.map(i=>i.group))],items=r.page?r.items:[...r.items].sort((a,b)=>order.indexOf(a.group)-order.indexOf(b.group));
 for(const i of items){if(!r.page&&i.group!==last){last=i.group;const h=el("label","group"),c=el("input");c.type="checkbox";c.dataset.g=i.group;
    c.onchange=()=>{boxes().filter(b=>b.dataset.g===c.dataset.g).forEach(b=>b.checked=c.checked)};h.append(c,i.group);rows.push(h)}
  const line=el("div","item"),l=el("label"),c=el("input"),b=el("button","","Preview"),s=el("span","state",i.exists?"Saved":"");
  c.type="checkbox";c.checked=!i.ask;c.dataset.k=i.key;c.dataset.g=i.group;s.dataset.s=i.key;l.append(c,el("span","num",i.num),el("span","name",i.title),s);
  b.onclick=()=>preview(i.key);line.append(l,b);rows.push(line)}
 if(rows.length)$("items").replaceChildren(...rows);else empty();$("items").scrollTop=0;counts()}
// Messages after a search: what was not found, and the offer to include bonus items.
function report(r,again){const bits=[];if(r.unknown.length){const t="Not found: "+r.unknown.join("; ");bits.push(/[.!?]$/.test(t)?t:t+".")}if(r.ambiguous)bits.push("Several titles matched. Tick the ones you want.");
 bits.push(...r.notes);msg("m2",bits.join("  ")||(r.items.length?"":"Nothing found."),r.unknown.length?"warn":"");
 if(r.bonus){const b=el("button","link",`Include ${r.bonus} bonus item${r.bonus>1?"s":""}`);b.onclick=again;$(page?"lbonus":"m2").append(b)}}
async function openList(i,bonus){const r=await api.open_collection(i,!!bonus);if(!r.ok){msg("m2",r.error,"bad");return}render(r);report(r,()=>openList(i,true));$("back").focus()}
async function openBook(id){const r=await api.open_book(id);if(!r.ok){msg("m2",r.error,"bad");return}render(r);report(r);$("back").focus()}
// Runs once when the window is ready: fill in saved settings, then draw the home screen.
async function init(){api=pywebview.api;const s=await api.state();paintAuth(s);$("folder").value=s.folder;formats=s.formats;$("ver").textContent=s.version;
 $("fmt").replaceChildren(...Object.keys(formats).map(f=>new Option(f.toUpperCase(),f)));$("fmt").value=formats[s.format]?s.format:"mp3";paintQuality(s.quality);
 $("folders").value=s.folders;if(s.log_height)$("log").style.height=s.log_height+"px";
 $("cover").checked=s.cover;$("stay").checked=s.stay;theme=s.theme;paintTheme();$("advanced").checked=s.advanced;show("adv",s.advanced);
 $("enter").value=s.enter||"newline";$("threads").value=s.threads;
 for(const [k,label] of s.all_fields){const l=document.createElement("label"),c=document.createElement("input");c.type="checkbox";c.value=k;c.checked=s.fields.includes(k);l.append(c,label);$("fields").appendChild(l)}
 newest=s.newest;lists=await api.browse();empty();needLists=s.need_lists;show("activity",true);details(false);if(s.signed_in)autoUpdate();if(!s.pywebview)msg("m1","pywebview is missing; only the cURL option works.","warn");
 if(!s.catalog)msg("m2","catalog.json was not found next to this file.","bad");if(s.running)watch();if(s.open){$("q").value=s.open;find()}}
window.addEventListener("pywebviewready",init);
// ---------- signing in ----------
$("signin").onclick=async()=>{$("signin").disabled=true;msg("m1","Finish signing in in the other window.");
 const r=await api.sign_in();$("signin").disabled=false;if(!r.ok){msg("m1",r.error,"bad");return}showProfiles(r,false)};
async function showProfiles(r,switching){profiles=r.profiles;$("plist").replaceChildren(...profiles.map((p,i)=>new Option(p.name,i)));
 const cur=profiles.findIndex(p=>p.viewer_id===r.current);if(cur>=0)$("plist").value=cur;$("pin").value="";
 show("signin-view",true);show("app-view",false);show("account",false);show("out",false);show("prof",true);show("userset",false);show("pcancel",switching);msg("m1","");pinShow();
 const n=await api.log(0);const w=n.lines.filter(l=>l[1].startsWith("No custom profile name")).pop();$("pnote").textContent=w?w[1]:""}
function pinShow(){const p=profiles[$("plist").value],ask=p.has_pin&&!p.remembered;show("pin",ask);if(!ask)$("pin").value=""}
// After signing in, fetch the Club's lists by itself if the catalog has none yet.
const signedIn=async()=>{msg("m1","");const s=await api.state();paintAuth(s);needLists=s.need_lists;if(s.signed_in)autoUpdate()};
async function update(){since=(await api.log(0)).n;const r=await api.update_from_club();if(!r.ok){say(r.error,"bad");return}updating=true;watch("Updating from the Club…")}
function autoUpdate(){if(!needLists||poll!==null)return;needLists=false;update()}
$("club").onclick=()=>{dialog("settings",false);update()};
$("back").onclick=()=>{msg("m2","");empty()};
$("lopen").onclick=()=>api.open_link(page.link);
$("lcopy").onclick=async()=>{const t=el("textarea");t.value=page.link;document.body.append(t);t.select();document.execCommand("copy");t.remove();msg("m3","Link copied.","good")};
$("openpl").onclick=async()=>{const r=await api.pick_playlist();if(!r.path)return;$("q").value=r.path;find()};
$("plist").onchange=pinShow;
$("switch").onclick=async()=>{const r=await api.switch_profile();if(!r.ok){msg("m2",r.error,"bad");return}showProfiles(r,true)};
$("pcancel").onclick=async()=>{await api.cancel_switch();signedIn()};
if(navigator.platform.startsWith("Mac"))for(const o of $("enter").options)o.textContent=o.textContent.replace("Ctrl+","Cmd+").replace("Enter for","Return for");
$("pin").onkeydown=e=>{if(e.key==="Enter")$("pgo").click()};
$("pgo").onclick=async()=>{const p=profiles[$("plist").value],r=await api.choose_profile(p.viewer_id,p.name,$("pin").value);
 if(!r.ok){msg("m1",r.error,"bad");if(r.forgot){p.remembered=false;pinShow()}return}await signedIn();if(r.warning)say(r.warning,"warn")};
$("resume").onclick=async()=>{msg("m1","Signing in…");const r=await api.resume();if(!r.ok){msg("m1",r.error,"bad");return}signedIn()};
$("usecurl").onclick=async()=>{const r=await api.use_curl($("curl").value);if(!r.ok){msg("m1",r.error,"bad");return}$("curl").value="";signedIn()};
$("signout").onclick=async()=>{await api.sign_out();$("q").value="";msg("m2","");empty();signedIn()};
$("stay").onchange=()=>api.set_option("gui_stay",$("stay").checked);
$("fmt").onchange=async()=>{await api.set_option("gui_format",$("fmt").value);paintQuality();api.set_option("gui_quality",$("quality").value)};$("cover").onchange=()=>api.set_option("gui_cover",$("cover").checked);
$("browse").onclick=async()=>{$("folder").value=(await api.pick_folder()).folder};
$("folder").onchange=async()=>{$("folder").value=(await api.set_folder($("folder").value)).folder};
// ---------- searching ----------
let searching=false;
async function find(bonus){if(searching)return;searching=true;$("find").disabled=true;msg("m2","Searching…");let r;
 const text=bonus===true?lastSearch:$("q").value;
 try{r=await api.find(text,bonus===true)}finally{searching=false;$("find").disabled=false}if(!r.ok){msg("m2",r.error,"bad");return}
 lastSearch=text;render(r);report(r,()=>find(true))}
$("find").onclick=()=>find();
const enterSearches=()=>$("advanced").checked&&$("enter").value==="search";
// The search box grows with several lines. Enter's job depends on the setting.
function grow(){const q=$("q");if(!q.value.includes("\n")&&q.scrollHeight<=q.clientHeight+2)return;q.style.height="auto";q.style.height=Math.min(q.scrollHeight+2,160)+"px"}
$("q").oninput=grow;
$("q").onkeydown=e=>{if(e.key!=="Enter"||e.isComposing)return;
 if(e.ctrlKey||e.metaKey||(enterSearches()&&!e.shiftKey)){e.preventDefault();find()}};
$("enter").onchange=()=>api.set_option("gui_enter",$("enter").value);
$("clear").onclick=()=>{$("q").value="";$("q").style.height="";msg("m2","");msg("m3","");empty();$("q").focus()};
$("items").onchange=counts;
$("allbox").onchange=()=>{boxes().forEach(c=>c.checked=$("allbox").checked);counts()};
// ---------- activity log ----------
function details(open){show("log",open);show("grip",open);show("savelog",open);$("details").textContent=open?"Hide details":"Show details";$("details").setAttribute("aria-expanded",open)}
$("details").onclick=()=>details($("log").classList.contains("hide"));
$("clearlog").onclick=()=>{$("log").replaceChildren();msg("m3","");if(poll===null)$("progress").textContent="Activity"};
$("savelog").onclick=async()=>{const r=await api.save_log();msg("m3",r.ok?"Saved to "+r.path:r.error,r.ok?"good":"bad")};
function logHeight(h){h=Math.max(50,Math.min(h,innerHeight-320));$("log").style.height=h+"px";return Math.round(h)}
$("grip").onpointerdown=e=>{const from=e.clientY,h=$("log").offsetHeight,g=$("grip");g.setPointerCapture(e.pointerId);
 g.onpointermove=m=>logHeight(h+from-m.clientY);g.onpointerup=u=>{g.onpointermove=g.onpointerup=null;api.set_option("gui_log_height",logHeight(h+from-u.clientY))}};
$("grip").onkeydown=e=>{if(e.key!=="ArrowUp"&&e.key!=="ArrowDown")return;e.preventDefault();api.set_option("gui_log_height",logHeight($("log").offsetHeight+(e.key==="ArrowUp"?20:-20)))};
// ---------- downloading ----------
$("go").onclick=async()=>{const keys=ticked();
 if(poll===null){await api.set_folder($("folder").value);since=(await api.log(0)).n}
 const r=await api.start(keys,$("over").checked);if(!r.ok){msg("m3",r.error,"bad");return}
 if(poll===null){msg("m3","");watch()}else{msg("m3",r.queued?`Added ${r.queued} to the queue.`:"Those are already in the queue.");boxes().forEach(c=>c.checked=false);counts()}};
$("stop").onclick=()=>api.stop();
// ---------- settings ----------
$("gear").onclick=()=>{$("advnote").textContent="";dialog("settings",true)};$("sclose").onclick=()=>dialog("settings",false);
$("themes").onclick=e=>{const b=e.target.closest("button");if(!b)return;theme=b.dataset.t;paintTheme();api.set_option("gui_theme",theme)};
$("advanced").onchange=async()=>{const on=$("advanced").checked;show("adv",on);
 $("advnote").textContent=!on&&($("fmt").value!=="mp3"||$("quality").value!=="V0")?"File type and quality are back to MP3 V0.":"";await api.set_option("gui_advanced",on);
 if(!on){$("fmt").value="mp3";paintQuality("V0");await api.set_option("gui_format","mp3");await api.set_option("gui_quality","V0")}};
$("quality").onchange=()=>api.set_option("gui_quality",$("quality").value);$("folders").onchange=()=>api.set_option("gui_folders",$("folders").value);$("threads").onchange=()=>api.set_option("workers",Number($("threads").value));
$("fields").onchange=()=>api.set_option("gui_fields",[...$("fields").querySelectorAll("input:checked")].map(c=>c.value));
$("upd").onclick=async()=>{since=(await api.log(0)).n;const r=await api.update_catalog();if(!r.ok){say(r.error,"bad")}else{updating=true;details(true);watch("Updating the catalog…")}dialog("settings",false)};
// ---------- preview pop-up ----------
function step(by){const keys=boxes().map(c=>c.dataset.k),k=keys[keys.indexOf(pkey)+by];if(k)preview(k)}
$("pprev").onclick=()=>step(-1);$("pnext").onclick=()=>step(1);
function stopClip(){const a=$("player");a.pause();a.removeAttribute("src");a.load();show("player",false);show("playclip",true);$("playclip").disabled=false;$("clipmsg").textContent=""}
async function preview(k){pkey=k;const keys=boxes().map(c=>c.dataset.k),at=keys.indexOf(k);$("pprev").disabled=at<1;$("pnext").disabled=at<0||at>=keys.length-1;stopClip();dialog("modal",true);show("pimg",false);show("pclip",false);
 $("ptitle").textContent="Loading…";for(const i of ["palbum","pdesc","pdev","pfacts","pnote2"])$(i).textContent="";
 const r=await api.preview(k);if(pkey!==k)return;if(!r.ok){$("ptitle").textContent=r.error;return}
 $("ptitle").textContent=r.title;$("palbum").textContent=r.album;$("pdesc").textContent=r.description;$("pdev").textContent=r.devotional;$("pnote2").textContent=r.note;
 if(r.cover){$("pimg").src=r.cover;show("pimg",true)}show("pclip",r.clip);$("popen").disabled=!r.link;
 for(const [n,v] of r.facts){const s=document.createElement("span"),b=document.createElement("b");s.textContent=n;b.textContent=v.split("  |  ").join("\n");b.style.whiteSpace="pre-line";$("pfacts").append(s,b)}}
$("playclip").onclick=async()=>{const k=pkey;$("playclip").disabled=true;$("clipmsg").textContent="Getting the clip…";const r=await api.clip(k);if(pkey!==k)return;
 if(!r.ok){$("clipmsg").textContent=r.error;return}$("clipmsg").textContent="";$("player").src=r.src;show("player",true);show("playclip",false);$("player").play().catch(()=>{})};
function shut(){pkey=null;stopClip();dialog("modal",false)}
$("pclose").onclick=shut;$("modal").onclick=e=>{if(e.target===$("modal"))shut()};$("settings").onclick=e=>{if(e.target===$("settings"))dialog("settings",false)};
addEventListener("keydown",e=>{if(e.key==="Escape"){shut();dialog("settings",false)}
 if(pkey!==null&&(e.key==="ArrowLeft"||e.key==="ArrowRight")&&e.target.id!=="player")step(e.key==="ArrowLeft"?-1:1)});
$("popen").onclick=()=>api.open_club(pkey);
// ---------- progress ----------
// While something runs, ask Python for news every 0.7 seconds and update each row.
const STATE={ok:"Saved",skipped:"Already saved",failed:"Failed",cancelled:"Stopped",rate:"Not downloaded",auth:"Not downloaded",stopped:"Not downloaded"};
function watch(title){show("activity",true);show("stop",true);$("progress").textContent=title||"Starting…";inBatch=new Set();clearInterval(poll);poll=setInterval(tick,700);counts();tick()}
function paintRows(r,running){const batch=new Set(r.batch);active=new Set(running?r.batch.filter(k=>r.done[k]!=="failed"&&r.done[k]!=="cancelled"):[]);
 for(const s of document.querySelectorAll("#items .state")){const k=s.dataset.s,st=r.done[k];if(!batch.has(k))continue;
  s.textContent=st?STATE[st]:running?(r.active.includes(k)?"Downloading":"Waiting"):"";s.className="state "+(st||"");
  if(st==="ok"||st==="skipped"){const c=boxes().find(c=>c.dataset.k===k);if(c&&c.checked&&!inBatch.has(k))c.checked=false}
  if(st)inBatch.add(k);else inBatch.delete(k)}}
async function tick(){const r=await api.log(since);since=r.n;const L=$("log");
 for(const [k,t] of r.lines){const d=el("div",k,t);L.appendChild(d)}
 if(r.lines.length)L.scrollTop=L.scrollHeight;
 const total=r.batch.length,stopped=Object.values(r.done).filter(v=>v==="cancelled").length,done=Object.keys(r.done).length-stopped;
 if(total)$("progress").textContent=`${done} of ${total} done`+(stopped?`, ${stopped} stopped`:"");
 paintRows(r,r.running);counts();
 if(!r.running&&poll!==null){clearInterval(poll);poll=null;show("stop",false);if(!total)$("progress").textContent="Activity";counts();
  if(updating){updating=false;lists=await api.browse();if($("tabs")||page)empty()}
  if(r.notice)say(r.notice[1],r.notice[0]);
  const n=w=>r.results.filter(x=>x[2]==w).length,bad=r.results.filter(x=>x[2]==="failed").map(x=>x[0]);
  if(r.results.length)msg("m3",`${n("ok")} downloaded, ${n("skipped")} already saved, ${n("failed")} failed.`+(n("cancelled")?` ${n("cancelled")} stopped.`:"")
    +(bad.length?` Couldn't get ${bad.slice(0,6).join(", ")}. Try again.`:"")+(n("skipped")?" Tick Replace existing to save those again.":""),n("failed")||n("cancelled")?"warn":"good")}}
</script></body></html>"""


def main():
    if webview is None:
        print("This needs pywebview:   pip install pywebview")
        return 1
    # From here on, anything printed goes to the window's log.
    sys.stdout = sys.stderr = backend_sink = LogSink()
    try:
        backend = Backend(sink=backend_sink)
        win = webview.create_window("AIO Downloader", html=PAGE, js_api=backend, width=1000, height=800, min_size=(440, 500), zoomable=True)
        backend._win = win

        def closing():                  # on a Mac, Quit can end the program without returning here
            aio.EXTERNAL_CANCEL.set()
            aio.terminate_active()

        win.events.closing += closing
        webview.start()
    except Exception:
        if sys.__stderr__:              # the in-window log is no help if the window never opened
            traceback.print_exc(file=sys.__stderr__)
        return 1
    aio.EXTERNAL_CANCEL.set()
    aio.terminate_active()
    return 0


if __name__ == "__main__":
    sys.exit(main())
