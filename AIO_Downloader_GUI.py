#!/usr/bin/env python3
r"""
AIO Downloader (window version)  -  sign in, paste episode links, download.   Windows 10/11

Put this file next to AIO_Downloader_V7.py and catalog.json, then run:   python AIO_Downloader_GUI.py

Needs:  pip install pywebview colorama tqdm      (ffmpeg and curl.exe as for the normal downloader)
        pip install adventuresinodyssey --no-deps     (for the Sign in button)

How it works
  1. "Sign in" opens the Club's own login page in a small window. You type your email and password THERE;
     this program never sees them. When the Club sends you back, the program receives a one-time code and
     swaps it for a session. The same sign-in the Club's website uses.
  2. Pick your profile (and its PIN, if it has one).
  3. Paste episode links (or numbers / titles, same as the console version) and press Find.
  4. Tick what you want and press Download.

"Stay signed in" saves a refresh key in aio_gui_session.json next to this file so you do not have to sign in
every time, along with the PIN of each profile you have used. The key and PINs are not stored as plain text: on Windows they are encrypted for your Windows
account. Anyone using your Windows account can still use the sign-in, so leave it off on a shared computer.
Sign out deletes the file.

Sign-in not working? Open "Use a cURL instead" in the window and paste one, exactly as with the console version.
Downloading uses the Club the same way its website does. Check the Club's terms if you are unsure.
"""

import json
import os
import re
import secrets
import sys
import threading
import time
import base64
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import AIO_Downloader_V7 as aio
except ImportError:
    print("Put this file in the same folder as AIO_Downloader_V7.py.")
    raise SystemExit(1)

try:
    import webview
except ImportError:
    webview = None

OAUTH_BASE = "https://fotf.my.site.com/aio/services/oauth2"
REDIRECT_URI = "https://app.adventuresinodyssey.com/callback"
# The Club's sign-in key is not written here. It is read from the "adventuresinodyssey" package (by CATEIN,
# installed with pip), which includes it. A file called aio_client.json next to this one is used instead if present.
def load_client(path=Path(__file__).resolve().parent / "aio_client.json"):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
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
NO_CLIENT = ("Sign-in needs one more package. In Command Prompt run:  "
             "pip install adventuresinodyssey --no-deps  then reopen this program.")
EXPERIENCE = "Adventures In Odyssey"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/130.0.0.0 Safari/537.36")
LOGIN_TIMEOUT = 300                       # seconds to finish typing the password
ANSI = re.compile(r"\x1b\[(\d+(?:;\d+)*)m")
COLORS = {"31": "bad", "32": "good", "33": "warn"}
MAX_LOG = 4000


# ——— Capture what the downloader prints, so it can be shown in the window ————————————
class LogSink:
    def __init__(self):
        self.lines, self.lock, self.buf, self.dropped = [], threading.Lock(), "", 0

    def write(self, text):
        with self.lock:
            self.buf += text.replace("\r\n", "\n").replace("\r", "\n")
            while "\n" in self.buf:
                line, self.buf = self.buf.split("\n", 1)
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


def protect(text):
    data = (text or "").encode("utf-8")
    if os.name == "nt" and data:                 # if Windows cannot protect it, this raises and nothing is saved
        return "w:" + base64.b64encode(_windows_crypt(data, True)).decode()
    salt = secrets.token_bytes(16)
    return "x:" + base64.b64encode(salt + _scramble(data, salt)).decode()


def unprotect(blob):
    """Undo protect(). Raises ValueError if it cannot (for example, the file came from another PC)."""
    try:
        kind, raw = blob[:2], base64.b64decode(blob[2:], validate=True)
        if kind == "w:":
            return _windows_crypt(raw, False).decode("utf-8")
        if kind == "x:":
            return _scramble(raw[16:], raw[:16]).decode("utf-8")
    except Exception as e:
        raise ValueError(f"cannot read the saved sign-in: {e}")
    raise ValueError("unknown saved sign-in format")


def _window_words(text):
    """The console's advice ("type s") put in terms of this window."""
    for console, window in (("type s to paste a new one", "sign in again"),
                            ("paste a session so it can be looked up live", "sign in so it can be looked up"),
                            ("type refresh to add newer episodes to the catalog",
                             "update the catalog in Settings to add newer episodes")):
        text = text.replace(console, window)
    return text


# What the preview can show: key, label, shown by default
PREVIEW_FIELDS = [
    ("clip", "Preview clip", True), ("description", "Description", True), ("length", "Length", True),
    ("aired", "Air date", True), ("writer", "Writer", True), ("verse", "Bible verse", False),
    ("characters", "Characters", True), ("topics", "Topics", False), ("credits", "Other credits", False),
    ("voices", "Voice actors", False), ("rating", "Club rating", True), ("neighbours", "Previous and next", True),
    ("devotional", "Devotional", False),
]
MAX_CLIP_BYTES = 15_000_000


def plain_html(value):
    text = re.sub(r"<[^>]+>", " ", str(value or ""))
    return aio.clean_text(html.unescape(text))


def episode_facts(data):
    """Turn the Club's answer into {field key: text}."""
    def names(items, field="name"):
        seen = [x[field] for x in items or [] if isinstance(x, dict) and x.get(field)]
        return ", ".join(dict.fromkeys(seen))
    authors = [a for a in data.get("authors") or [] if isinstance(a, dict)]
    ms, rating = data.get("media_length"), data.get("rating_average")
    near = []
    for label, key in (("Before", "previous_episode"), ("After", "next_episode")):
        other = data.get(key)
        if isinstance(other, dict) and other.get("short_name"):
            near.append(f"{label}: {other['short_name']}")
    return {
        "description": plain_html(data.get("description")),
        "length": f"{round(ms / 60000)} min" if isinstance(ms, (int, float)) else "",
        "aired": str(data.get("air_date") or "")[:10],
        "writer": names([a for a in authors if a.get("role") == "Writer"]),
        "credits": ", ".join(f"{a['name']} ({a['role']})" for a in authors
                             if a.get("name") and a.get("role") and a["role"] != "Writer"),
        "verse": str(data.get("bible_verse") or ""),
        "characters": names(data.get("characters")),
        "voices": names(data.get("characters"), "voiced_by"),
        "topics": names(data.get("tags")),
        "rating": f"{rating} out of 5" if rating else "",
        "neighbours": "  |  ".join(near),
        "devotional": plain_html(data.get("devotional")),
    }


# ——— The program behind the window ——————————————————————————————————————————
class Backend:
    """Everything the page can ask for. Names starting with _ are private (not reachable from the page)."""

    def __init__(self, base=None, sink=None):
        self._base = Path(base) if base else aio.app_dir()
        self._settings_path = str(self._base / "aio_settings.json")
        self._saved_path = self._base / "aio_gui_session.json"
        self._settings = aio.load_settings(self._settings_path)
        self._sink = sink or LogSink()
        self._catalog = aio.load_catalog(str(self._base / "catalog.json"))
        self._win = None
        self._lock = threading.Lock()
        self._access = self._refresh = self._viewer = self._pin = self._name = None
        self._pending = None                      # access token waiting for a profile choice
        self._session = None
        self._recs = {}
        self._needs_pin = set()
        self._flags = {}
        self._pins = self._load_pins()           # profile id -> PIN, so switching back does not ask again
        self._running = False
        self._results = []
        self._cache = self._base / "cover_cache"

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
    def state(self):
        s = self._settings
        return {"signed_in": bool(self._session), "name": self._name, "can_switch": bool(self._access), "folder": s.get("download_dir") or "",
                "catalog": bool(self._catalog), "saved": self._saved_path.exists(),
                "format": s.get("gui_format", "mp3"), "cover": s.get("gui_cover", True),
                "stay": s.get("gui_stay", True), "running": self._running,
                "pywebview": webview is not None, "theme": s.get("gui_theme", "system"),
                "advanced": bool(s.get("gui_advanced")), "quality": s.get("gui_quality", "V0"),
                "threads": s.get("workers", aio.DEFAULT_WORKERS),
                "enter": s.get("gui_enter", "newline"),
                "all_fields": [[k, label] for k, label, _ in PREVIEW_FIELDS],
                "fields": s["gui_fields"] if isinstance(s.get("gui_fields"), list)
                          else [k for k, _, on in PREVIEW_FIELDS if on]}

    def _save_setting(self, **kw):
        self._settings.update(kw)
        aio.save_settings(self._settings_path, self._settings)

    def log(self, since=0):
        n, lines = self._sink.since(int(since))
        return {"n": n, "lines": lines, "running": self._running,
                "results": [[a, b, c] for a, b, c in self._results]}

    # ---- sign in
    def sign_in(self):
        """Open the Club's login page; returns {"ok": True, "profiles": [...]} or {"ok": False, "error": ...}."""
        if webview is None:
            return {"ok": False, "error": "pywebview is not installed (pip install pywebview)."}
        if not CLIENT_ID:
            return {"ok": False, "error": NO_CLIENT}
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type": "code", "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI,
                  "code_challenge": challenge, "code_challenge_method": "S256", "scope": "api web refresh_token"}
        url = f"{OAUTH_BASE}/authorize?{urllib.parse.urlencode(params)}"
        callback = self._wait_for_callback(url)
        if not callback:
            return {"ok": False, "error": "Sign-in was closed or timed out."}
        code = urllib.parse.parse_qs(urllib.parse.urlparse(callback).query).get("code", [None])[0]
        if not code:
            return {"ok": False, "error": "The Club did not send a sign-in code back."}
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
        if not self._pending:
            return {"ok": False, "error": "Sign in first."}
        pin = (pin or "").strip()
        remembered = not pin and viewer_id in self._pins
        if remembered:
            pin = self._pins[viewer_id]
        if viewer_id in self._needs_pin and not pin:
            return {"ok": False, "error": "That profile has a PIN. Type it and press Continue."}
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
        if self._settings.get("gui_stay", True) and self._refresh:
            self._save_saved()
        return {"ok": True, "name": name}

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

    def use_curl(self, text):
        sess = aio.session_from_lines((text or "").splitlines(), interactive=False)
        if not sess:
            return {"ok": False, "error": "That cURL did not contain a usable session (see the log)."}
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
        except Exception:
            aio.log_exception()
            aio.warn("The sign-in could not be saved safely, so it was not saved.")

    # ---- find episodes
    def find(self, text):
        if not self._catalog:
            return {"ok": False, "error": "catalog.json was not found next to this file."}
        if not (text or "").strip():
            return {"ok": False, "error": "Paste a link, a number, or part of a title first."}
        text = ", ".join(line.strip().rstrip(",") for line in text.splitlines() if line.strip())
        flags = {}
        if "--" in text:
            text, flags, problems = aio.extract_flags(text)
            if problems:
                return {"ok": False, "error": " ".join(problems)}
        self._flags = flags                                    # apply to the next download of these results
        sel = self._select(text)
        expired = any("did not accept the session" in u for u in sel.unknown) or \
            any(re.search(r"could not be used \(HTTP 40[13]\)", n) for n in sel.notes)
        if expired and self._refresh_access():
            sel = self._select(text)
        if flags:
            sel.notes.append("Options for this search: " + ", ".join(f"{k} {v}".strip() for k, v in flags.items()))
        aio.report_selection(sel)
        items, seen, hidden = [], set(), 0
        for part in sel.parts:
            recs, ask = (part[1], False) if part[0] == "recs" else (part[2][:aio.MENU_LIMIT], True)
            if ask:
                hidden += max(0, len(part[2]) - aio.MENU_LIMIT)
            for r in recs:
                if r["audio_path"] in seen:
                    continue
                seen.add(r["audio_path"])
                self._recs[r["audio_path"]] = r
                items.append({"key": r["audio_path"], "label": aio.rec_line(r), "ask": ask,
                              "exists": self._exists(r, flags.get("format"))})
        notes = list(sel.notes)
        if sel.skipped_bonus:
            notes.append(f"Skipped {sel.skipped_bonus} bonus item(s); add \"with bonus\" to include them.")
        if hidden:
            notes.append(f"{hidden} more matches not shown; add a word or an album name to narrow it down.")
        return {"ok": True, "items": items, "unknown": [_window_words(u) for u in sel.unknown],
                "notes": [_window_words(n) for n in notes],
                "ambiguous": any(i["ask"] for i in items)}

    def _select(self, text):
        session = self._session or {"_dry_run": "1"}
        sel = aio.parse_selection(text, self._catalog, session=session)
        aio.add_club_results(sel, text, self._catalog, session)
        return sel

    def _exists(self, rec, fmt=None):
        d = self._settings.get("download_dir")
        if not d:
            return False
        fmt = (fmt or self._settings.get("gui_format", "mp3")).lower()
        return aio.target_path(rec, d).with_suffix(".m4a" if fmt == "m4a" else ".mp3").exists()

    # ---- folder and options
    def pick_folder(self):
        if webview is None or not self._win:
            return {"folder": self._settings.get("download_dir") or ""}
        dialog = getattr(webview, "FileDialog", None)          # newer pywebview, else the older name
        res = self._win.create_file_dialog(dialog.FOLDER if dialog else webview.FOLDER_DIALOG)
        if res:
            self._save_setting(download_dir=str(res[0]))
        return {"folder": self._settings.get("download_dir") or ""}

    def set_folder(self, path):
        typed = (path or "").strip().strip('"\'').strip()          # an empty box stays empty, not "this folder"
        base = aio.resolve_download_dir(typed)[0] if typed else ""
        self._save_setting(download_dir=base)
        return {"folder": base}

    def set_option(self, key, value):
        if key in ("gui_format", "gui_cover", "gui_stay", "gui_theme", "gui_advanced", "gui_quality", "gui_fields", "gui_enter", "workers"):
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
        aio.API_GATE.wait(None)
        status, data = http_json(f"{aio.API_BASE}/content/{urllib.parse.quote(str(rec['id']))}"
                                 "?tag=true&series=true&recommendations=true&player=true&parent=true",
                                 headers={"X-Experience-Name": EXPERIENCE, "User-Agent": USER_AGENT})
        url = (data or {}).get("download_url") if isinstance(data, dict) else None
        if not url:
            return {"ok": False, "error": f"The Club has no public clip for this episode (HTTP {status})."}
        if not url.startswith("https://") or not aio.host_allowed(url)[0]:
            return {"ok": False, "error": "The clip is not on the Club's media host."}
        audio, details = self._fetch_clip(url, data.get("signed_cookie"))
        if audio is None:
            return {"ok": False, "error": "The Club would not release the clip.\n" + details}
        if audio[4:8] == b"ftyp":
            kind = "audio/mp4"
        elif audio[:3] == b"ID3" or audio[:2] in (b"\xff\xfb", b"\xff\xf3"):
            kind = "audio/mpeg"
        else:
            kind = None
        if len(audio) > MAX_CLIP_BYTES or not kind:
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
        self._running, self._results = True, []
        aio.EXTERNAL_CANCEL.clear()

        def run():
            try:
                work()
            except Exception as e:                              # never leave the window stuck on "running"
                aio.log_exception()
                aio.bad(f"Unexpected error: {e}")
            finally:
                self._running = False

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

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
                return
            self._catalog = aio.load_catalog(path) or self._catalog
            aio.good("Catalog reloaded. Delete the .har file now; it contains your login.")
        return self._job(work)

    def save_log(self):
        path = self._base / "aio_gui_log.txt"
        try:
            path.write_text("\n".join(t for _, t in self._sink.since(0)[1]), encoding="utf-8")
        except OSError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "path": str(path)}

    def _apply_options(self, overwrite):
        adv = bool(self._settings.get("gui_advanced"))
        aio.CONFIG["format"] = self._settings.get("gui_format", "mp3")
        aio.CONFIG["quality"] = self._settings.get("gui_quality", "V0") if adv else aio.MP3_QUALITY
        aio.OPTIONS.update(overwrite=overwrite, dry_run=False, interactive=False)

    # ---- download
    def start(self, keys, overwrite=False):
        if self._running:
            return {"ok": False, "error": "A download is already running."}
        recs = [self._recs[k] for k in keys if k in self._recs]
        if not recs:
            return {"ok": False, "error": "Nothing is ticked."}
        if not self._session:
            return {"ok": False, "error": "Sign in first."}
        folder = self._settings.get("download_dir")
        if not folder:
            return {"ok": False, "error": "Choose a download folder first."}
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            return {"ok": False, "error": f"Cannot use that folder: {e}"}
        self._running, self._results = True, []
        aio.EXTERNAL_CANCEL.clear()
        threading.Thread(target=self._run, args=(recs, folder, bool(overwrite)), daemon=True).start()
        return {"ok": True}

    def stop(self):
        aio.EXTERNAL_CANCEL.set()                       # run_parallel stops its own transfers and marks them cancelled
        return {"ok": True}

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
            while pending and not aio.EXTERNAL_CANCEL.is_set():
                results = aio.run_parallel(pending, self._session, folder, want_cover, self._cache,
                                           self._catalog, max(1, min(workers, len(pending))))
                for rec, st in results:
                    final[rec["audio_path"]] = (rec, st)
                if any(st == "rate" for _, st in results):
                    aio.bad("The Club asked us to slow down. Stopping; wait a while before trying again.")
                    break
                redo = [r for r, st in results if st in ("auth", "stopped")]
                if not any(st == "auth" for _, st in results):
                    break
                if refreshed or not self._refresh_access():
                    aio.bad("The Club no longer accepts this sign-in. Please sign in again.")
                    break
                refreshed = True
                aio.info("Sign-in renewed; continuing.")
                pending = redo
            out = [final[r["audio_path"]] for r in recs if r["audio_path"] in final]
            aio.print_summary(out)
            self._results = [(aio.describe(r), r["title"], st) for r, st in out]
        except Exception as e:                                  # never leave the window stuck on "running"
            aio.log_exception()
            aio.bad(f"Unexpected error: {e}")
        finally:
            self._running = False


# ——— The page ———————————————————————————————————————————————————————————
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AIO Downloader</title>
<style>
:root{--bg:#fff;--panel:#f5f5f5;--ink:#1f1f1f;--mute:#6e6e6e;--line:#d6d6d6;--field:#fff;--hover:#f0f4f9;--acc:#1c64b7;--good:#267a3e;--warn:#8a6100;--bad:#b32a1d;color-scheme:light}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#1e1e1e;--panel:#252526;--ink:#e4e4e4;--mute:#9a9a9a;--line:#3a3a3a;--field:#2d2d2d;--hover:#2a2d2e;--acc:#3b82d6;--good:#73c991;--warn:#d7ba7d;--bad:#f48771;color-scheme:dark}}
:root[data-theme=dark]{--bg:#1e1e1e;--panel:#252526;--ink:#e4e4e4;--mute:#9a9a9a;--line:#3a3a3a;--field:#2d2d2d;--hover:#2a2d2e;--acc:#3b82d6;--good:#73c991;--warn:#d7ba7d;--bad:#f48771;color-scheme:dark}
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
#signin-view{max-width:420px;margin:48px auto;padding:0 16px;width:100%}
#signin-view h1{font-size:18px;font-weight:600;margin:0 0 12px}#signin-view textarea{width:100%;min-height:70px;margin:6px 0}
#signin-view .row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0;align-items:center}
details summary{cursor:pointer;color:var(--mute);margin-top:12px}
#search textarea{flex:1 1 260px;height:30px;min-height:30px;resize:vertical}
#listhead{display:flex;gap:10px;align-items:center;padding:4px 12px;border-block:1px solid var(--line);background:var(--panel)}
#items{flex:1 1 120px;overflow:auto;min-height:90px}
.item{display:flex;align-items:center;gap:8px;padding:0 12px;border-bottom:1px solid var(--line)}.item:hover{background:var(--hover)}
.item label{flex:1;padding:6px 0;cursor:pointer}.item .saved{color:var(--mute);font-size:12px}
.empty{color:var(--mute);padding:24px 12px;text-align:center}
.msg{padding:0 12px}.msg:not(:empty){padding:5px 12px}.bad{color:var(--bad)}.good{color:var(--good)}.warn{color:var(--warn)}
#folder{flex:1 1 180px}
#activity{border-top:1px solid var(--line)}#activity .bar{padding:3px 12px;background:var(--panel)}
#log{height:130px;overflow:auto;padding:6px 12px;font:12px/1.5 Consolas,ui-monospace,monospace;white-space:pre-wrap}
.veil{position:fixed;inset:0;background:#0007;display:flex;align-items:center;justify-content:center;padding:16px}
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
:root{--side:max(12px,calc((100% - 1040px) / 2))}
header,footer,.bar,#activity .bar,#listhead,.item,.msg:not(:empty),#log{padding-inline:var(--side)}
#signin-view .msg{padding-inline:0}.empty{padding-inline:var(--side)}
/* Larger text and click targets on big screens */
@media (min-width:1400px) and (min-height:800px){body{font-size:15px}button,select{min-height:34px}input[type=text],input[type=password],textarea{padding:7px 9px}
 #search textarea{height:36px;min-height:36px}input[type=checkbox]{width:15px;height:15px}.item label{padding:9px 0}svg{width:18px;height:18px}.dialog{max-width:560px}#pimg{width:200px!important}#log{height:170px}}
/* Short or narrow windows */
@media (max-height:620px){header{padding-block:4px}#log{height:80px}#search{padding-block:5px}footer{padding-block:5px}}
@media (max-width:620px){#account #who{display:none}footer #folder{flex-basis:100%}}
#pimg{width:150px;max-width:100%;display:block;margin:10px 0;border-radius:3px}
#pfacts{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 14px}#pfacts span{color:var(--mute)}#pfacts b{font-weight:400}
#player{width:100%;margin-top:8px}#clipmsg{white-space:pre-line;overflow-wrap:anywhere}#pdev{margin-top:10px}
</style></head><body>
<header><b class="fill">AIO Downloader</b>
 <span id="account" class="hide"><span id="who"></span> <button class="link" id="switch">Switch profile</button> <button class="link" id="signout">Sign out</button></span>
 <button class="icon" id="gear" title="Settings" aria-label="Settings"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/></svg></button></header>

<div id="signin-view">
 <div id="out"><h1>Sign in to the Club</h1><div class="row"><button class="main" id="signin">Sign in</button><button id="resume" class="hide">Use saved sign-in</button></div>
  <label><input type="checkbox" id="stay">Keep me signed in on this computer</label>
  <p class="mute">The Club's own login page opens. This program never sees your password.</p>
  <details><summary>Trouble signing in?</summary><textarea id="curl" placeholder="Paste a 'Copy as cURL' from the Club website"></textarea><button id="usecurl">Use cURL</button></details></div>
 <div id="prof" class="hide"><h1>Choose a profile</h1><div class="row"><select id="plist" class="fill"></select><input type="password" id="pin" placeholder="PIN" style="width:90px" class="hide"><button class="main" id="pgo">Continue</button><button id="pcancel" class="hide">Cancel</button></div><div class="mute" id="pnote"></div></div>
 <div class="msg" id="m1" style="padding-inline:0"></div></div>

<div id="app-view" class="hide" style="display:flex;flex-direction:column;flex:1;min-height:0">
 <div class="bar" id="search"><textarea id="q" aria-label="Episodes to find" placeholder="Episode link, number, or title. One per line, or separated by commas."></textarea><button class="main" id="find">Search</button><button id="clear">Clear</button></div>
 <div id="listhead"><label><input type="checkbox" id="allbox">Select all</label><span class="fill"></span><span class="mute" id="count"></span></div>
 <div id="items"></div><div class="msg" id="m2"></div>
 <div id="activity" class="hide"><div class="bar"><span class="fill">Activity</span><button class="link" id="savelog">Save</button><button class="link" id="clearlog">Clear</button></div><div id="log"></div></div>
 <div class="msg" id="m3"></div>
 <footer><input type="text" id="folder" placeholder="Download folder" aria-label="Download folder"><button id="browse">Browse</button>
  <select id="fmt" aria-label="Format"><option value="mp3">MP3</option><option value="m4a">M4A (original)</option></select>
  <label><input type="checkbox" id="cover">Cover art</label><label><input type="checkbox" id="over">Replace existing</label>
  <button id="stop" class="hide">Stop</button><button class="main" id="go" disabled>Download</button></footer>
</div>

<div class="veil hide" id="settings"><div class="dialog" role="dialog" aria-label="Settings"><div class="top"><b class="fill">Settings</b><button id="sclose">Done</button></div><div class="body">
 <div class="set"><span>Theme</span><span class="seg" id="themes"><button data-t="system"><svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="12" rx="1"/><path d="M8 20h8M12 16v4"/></svg>System</button><button data-t="light"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5 19 19M19 5l-1.5 1.5M6.5 17.5 5 19"/></svg>Light</button><button data-t="dark"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.500 8.500 0 1 0 10.5 10.5z"/></svg>Dark</button></span></div>
 <div class="set"><label for="advanced">Advanced settings</label><input type="checkbox" id="advanced"></div>
 <div id="adv" class="hide">
  <h3>Search box</h3>
  <div class="set"><span>Enter key</span><select id="enter"><option value="newline">Starts a new line (Ctrl+Enter searches)</option><option value="search">Searches (Shift+Enter for a new line)</option></select></div>
  <h3>Downloads</h3>
  <div class="set"><span>MP3 quality</span><select id="quality"><option value="V0">Best (V0)</option><option value="V2">Smaller files (V2)</option><option value="320k">320 kbps</option></select></div>
  <div class="set"><span>Downloads at once</span><select id="threads"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option><option>6</option></select></div>
  <h3>Preview shows</h3><div id="fields"></div>
  <h3>Catalog</h3><div class="set"><span class="mute">Add new episodes from a browser HAR file</span><button id="upd">Choose file</button></div>
 </div></div></div></div>

<div class="veil hide" id="modal"><div class="dialog" role="dialog" aria-label="Episode preview"><div class="top"><div class="fill"><b id="ptitle"></b><div class="mute" id="palbum"></div></div><button id="pclose">Close</button></div>
 <div class="body"><img id="pimg" class="hide" alt=""><div id="pclip"><button id="playclip">Play preview clip</button><audio id="player" controls class="hide"></audio><div class="mute" id="clipmsg"></div></div>
  <p id="pdesc"></p><div id="pfacts"></div><p id="pdev"></p><div class="mute" id="pnote2"></div><p><button id="popen">Open on the Club website</button></p></div></div></div>
<script>
const $=id=>document.getElementById(id),show=(id,on)=>$(id).classList.toggle("hide",!on);
let api,since=0,poll=null,profiles=[],pkey=null,theme="system";
function msg(id,t,k){const e=$(id);e.textContent=t||"";e.className="msg "+(k||"")}
function paintAuth(s){const inn=!!s.signed_in;show("signin-view",!inn);show("app-view",inn);show("account",inn);show("out",true);show("prof",false);
 $("who").textContent=inn?s.name||"":"";show("switch",s.can_switch);show("resume",s.saved)}
function paintTheme(){const r=document.documentElement;theme==="system"?r.removeAttribute("data-theme"):r.setAttribute("data-theme",theme);
 for(const b of $("themes").children)b.setAttribute("aria-pressed",b.dataset.t===theme)}
function empty(){const d=document.createElement("div");d.className="empty";d.textContent="Search for episodes, or paste links from the Club.";$("items").replaceChildren(d);counts()}
function boxes(){return [...document.querySelectorAll("#items input")]}
function ticked(){return boxes().filter(c=>c.checked).map(c=>c.dataset.k)}
function counts(){const all=boxes(),n=ticked().length;$("count").textContent=all.length?`${n} of ${all.length} selected`:"";
 $("allbox").checked=!!n&&n===all.length;$("allbox").indeterminate=n>0&&n<all.length;$("allbox").disabled=!all.length;
 $("go").disabled=!n||poll!==null;$("go").textContent=n>1?`Download ${n}`:"Download"}
async function init(){api=pywebview.api;const s=await api.state();paintAuth(s);$("folder").value=s.folder;$("fmt").value=s.format;
 $("cover").checked=s.cover;$("stay").checked=s.stay;theme=s.theme;paintTheme();$("advanced").checked=s.advanced;show("adv",s.advanced);
 $("quality").value=s.quality;$("enter").value=s.enter||"newline";$("threads").value=s.threads;
 for(const [k,label] of s.all_fields){const l=document.createElement("label"),c=document.createElement("input");c.type="checkbox";c.value=k;c.checked=s.fields.includes(k);l.append(c,label);$("fields").appendChild(l)}
 empty();if(!s.pywebview)msg("m1","pywebview is missing; only the cURL option works.","warn");
 if(!s.catalog)msg("m2","catalog.json was not found next to this file.","bad");if(s.running)watch()}
window.addEventListener("pywebviewready",init);
$("signin").onclick=async()=>{$("signin").disabled=true;msg("m1","Finish signing in in the other window.");
 const r=await api.sign_in();$("signin").disabled=false;if(!r.ok){msg("m1",r.error,"bad");return}showProfiles(r,false)};
async function showProfiles(r,switching){profiles=r.profiles;$("plist").replaceChildren(...profiles.map((p,i)=>new Option(p.name,i)));
 const cur=profiles.findIndex(p=>p.viewer_id===r.current);if(cur>=0)$("plist").value=cur;$("pin").value="";
 show("signin-view",true);show("app-view",false);show("account",false);show("out",false);show("prof",true);show("pcancel",switching);msg("m1","");pinShow();
 const n=await api.log(0);const w=n.lines.filter(l=>l[1].startsWith("No custom profile name")).pop();$("pnote").textContent=w?w[1]:""}
function pinShow(){const p=profiles[$("plist").value],ask=p.has_pin&&!p.remembered;show("pin",ask);if(!ask)$("pin").value=""}
const signedIn=async()=>{msg("m1","");paintAuth(await api.state())};
$("plist").onchange=pinShow;
$("switch").onclick=async()=>{const r=await api.switch_profile();if(!r.ok){msg("m2",r.error,"bad");return}showProfiles(r,true)};
$("pcancel").onclick=async()=>{await api.cancel_switch();signedIn()};
$("pgo").onclick=async()=>{const p=profiles[$("plist").value],r=await api.choose_profile(p.viewer_id,p.name,$("pin").value);
 if(!r.ok){msg("m1",r.error,"bad");if(r.forgot){p.remembered=false;pinShow()}return}signedIn()};
$("resume").onclick=async()=>{msg("m1","Signing in…");const r=await api.resume();if(!r.ok){msg("m1",r.error,"bad");return}signedIn()};
$("usecurl").onclick=async()=>{const r=await api.use_curl($("curl").value);if(!r.ok){msg("m1",r.error,"bad");return}$("curl").value="";signedIn()};
$("signout").onclick=async()=>{await api.sign_out();$("q").value="";msg("m2","");empty();signedIn()};
$("stay").onchange=()=>api.set_option("gui_stay",$("stay").checked);
$("fmt").onchange=()=>api.set_option("gui_format",$("fmt").value);$("cover").onchange=()=>api.set_option("gui_cover",$("cover").checked);
$("browse").onclick=async()=>{$("folder").value=(await api.pick_folder()).folder};
$("folder").onchange=async()=>{$("folder").value=(await api.set_folder($("folder").value)).folder};
let searching=false;
async function find(){if(searching)return;searching=true;$("find").disabled=true;msg("m2","Searching…");let r;
 try{r=await api.find($("q").value)}finally{searching=false;$("find").disabled=false}if(!r.ok){msg("m2",r.error,"bad");return}
 const rows=r.items.map(i=>{const line=document.createElement("div"),l=document.createElement("label"),c=document.createElement("input"),b=document.createElement("button");
  line.className="item";c.type="checkbox";c.checked=!i.ask;c.dataset.k=i.key;l.append(c,i.label);
  if(i.exists){const t=document.createElement("span");t.className="saved";t.textContent="  Saved";l.append(t)}
  b.textContent="Preview";b.onclick=()=>preview(i.key);line.append(l,b);return line});
 if(rows.length)$("items").replaceChildren(...rows);else empty();counts();
 const bits=[];if(r.unknown.length)bits.push("Not found: "+r.unknown.join("; "));if(r.ambiguous)bits.push("Several titles matched. Select the ones you want.");
 bits.push(...r.notes);
 msg("m2",bits.join("  ")||(r.items.length?"":"Nothing found."),r.unknown.length?"warn":"")}
$("find").onclick=find;
const enterSearches=()=>$("advanced").checked&&$("enter").value==="search";
function grow(){const q=$("q");q.style.height="auto";q.style.height=Math.min(q.scrollHeight+2,160)+"px"}
$("q").oninput=grow;
$("q").onkeydown=e=>{if(e.key!=="Enter"||e.isComposing)return;
 if(e.ctrlKey||e.metaKey||(enterSearches()&&!e.shiftKey)){e.preventDefault();find()}};
$("enter").onchange=()=>api.set_option("gui_enter",$("enter").value);
$("clear").onclick=()=>{$("q").value="";$("q").style.height="";msg("m2","");msg("m3","");empty();$("q").focus()};
$("items").onchange=counts;
$("allbox").onchange=()=>{boxes().forEach(c=>c.checked=$("allbox").checked);counts()};
$("clearlog").onclick=()=>{$("log").replaceChildren();msg("m3","");if(poll===null)show("activity",false)};
$("savelog").onclick=async()=>{const r=await api.save_log();msg("m3",r.ok?"Saved to "+r.path:r.error,r.ok?"good":"bad")};
$("go").onclick=async()=>{const keys=ticked();await api.set_folder($("folder").value);since=(await api.log(0)).n;
 const r=await api.start(keys,$("over").checked);if(!r.ok){msg("m3",r.error,"bad");return}msg("m3","");watch()};
$("stop").onclick=()=>api.stop();
$("gear").onclick=()=>show("settings",true);$("sclose").onclick=()=>show("settings",false);
$("themes").onclick=e=>{const b=e.target.closest("button");if(!b)return;theme=b.dataset.t;paintTheme();api.set_option("gui_theme",theme)};
$("advanced").onchange=()=>{show("adv",$("advanced").checked);api.set_option("gui_advanced",$("advanced").checked)};
$("quality").onchange=()=>api.set_option("gui_quality",$("quality").value);$("threads").onchange=()=>api.set_option("workers",Number($("threads").value));
$("fields").onchange=()=>api.set_option("gui_fields",[...$("fields").querySelectorAll("input:checked")].map(c=>c.value));
$("upd").onclick=async()=>{since=(await api.log(0)).n;const r=await api.update_catalog();if(!r.ok){msg("m3",r.error,"bad")}else{watch()}show("settings",false)};
function stopClip(){const a=$("player");a.pause();a.removeAttribute("src");a.load();show("player",false);show("playclip",true);$("playclip").disabled=false;$("clipmsg").textContent=""}
async function preview(k){pkey=k;stopClip();show("modal",true);show("pimg",false);show("pclip",false);
 $("ptitle").textContent="Loading…";for(const i of ["palbum","pdesc","pdev","pfacts","pnote2"])$(i).textContent="";
 const r=await api.preview(k);if(pkey!==k)return;if(!r.ok){$("ptitle").textContent=r.error;return}
 $("ptitle").textContent=r.title;$("palbum").textContent=r.album;$("pdesc").textContent=r.description;$("pdev").textContent=r.devotional;$("pnote2").textContent=r.note;
 if(r.cover){$("pimg").src=r.cover;show("pimg",true)}show("pclip",r.clip);$("popen").disabled=!r.link;
 for(const [n,v] of r.facts){const s=document.createElement("span"),b=document.createElement("b");s.textContent=n;b.textContent=v.split("  |  ").join("\n");b.style.whiteSpace="pre-line";$("pfacts").append(s,b)}}
$("playclip").onclick=async()=>{const k=pkey;$("playclip").disabled=true;$("clipmsg").textContent="Getting the clip…";const r=await api.clip(k);if(pkey!==k)return;
 if(!r.ok){$("clipmsg").textContent=r.error;return}$("clipmsg").textContent="";$("player").src=r.src;show("player",true);show("playclip",false);$("player").play().catch(()=>{})};
function shut(){pkey=null;stopClip();show("modal",false)}
$("pclose").onclick=shut;$("modal").onclick=e=>{if(e.target===$("modal"))shut()};$("settings").onclick=e=>{if(e.target===$("settings"))show("settings",false)};
addEventListener("keydown",e=>{if(e.key==="Escape"){shut();show("settings",false)}});
$("popen").onclick=()=>api.open_club(pkey);
function watch(){show("activity",true);show("stop",true);clearInterval(poll);poll=setInterval(tick,700);counts();tick()}
async function tick(){const r=await api.log(since);since=r.n;const L=$("log");
 for(const [k,t] of r.lines){const d=document.createElement("div");d.className=k;d.textContent=t;L.appendChild(d)}
 if(r.lines.length)L.scrollTop=L.scrollHeight;
 if(!r.running&&poll!==null){clearInterval(poll);poll=null;show("stop",false);counts();
  const n=w=>r.results.filter(x=>x[2]==w).length;
  if(r.results.length)msg("m3",`${n("ok")} downloaded, ${n("skipped")} already saved, ${n("failed")} failed.`,n("failed")?"warn":"good")}}
</script></body></html>"""


def main():
    if webview is None:
        print("This needs pywebview:   pip install pywebview")
        return 1
    sys.stdout = sys.stderr = backend_sink = LogSink()
    backend = Backend(sink=backend_sink)
    win = webview.create_window("AIO Downloader", html=PAGE, js_api=backend, width=1000, height=800, min_size=(440, 500), zoomable=True)
    backend._win = win
    webview.start()
    aio.EXTERNAL_CANCEL.set()
    aio.terminate_active()
    return 0


if __name__ == "__main__":
    sys.exit(main())
