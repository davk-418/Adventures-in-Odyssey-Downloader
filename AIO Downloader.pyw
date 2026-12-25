"""Double-click to open AIO Downloader (the window version). The program itself is in the "app" folder."""
import io
import os
import subprocess
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.dont_write_bytecode = True                  # no __pycache__ folders
sys.path.insert(0, str(ROOT / "app"))
startup = io.StringIO()
if sys.stdout is None:                          # started without a console: keep what would be printed
    sys.stdout = sys.stderr = startup

if os.name == "nt":                             # without this, ffmpeg and curl would flash black windows
    _start = subprocess.Popen.__init__

    def _quiet_start(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | 0x08000000
        _start(self, *args, **kwargs)

    subprocess.Popen.__init__ = _quiet_start


def show_problem(text):
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text[-1800:], "AIO Downloader could not start", 0x10)
    else:
        print(text, file=sys.__stderr__)


try:
    import aio_gui
    code = aio_gui.main()
    if code:
        show_problem(startup.getvalue() or "See the README for what to install.")
    sys.exit(code)
except SystemExit as e:
    if e.code and startup.getvalue():
        show_problem(startup.getvalue())
    raise
except Exception:
    show_problem(startup.getvalue() + traceback.format_exc())
    raise SystemExit(1)
