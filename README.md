# Adventures in Odyssey Downloader

Download episodes from the Adventures in Odyssey Club as tagged MP3 or M4A files with cover art, sorted into album and season folders. Windows 10 and 11.

You need your own Club membership. This is an unofficial personal project, not made or endorsed by Focus on the Family. Check the Club's terms before using it.

There are two ways to use it:

- **GUI** (`AIO_Downloader_GUI.py`): sign in, search, tick, download. Start here.
- **Console** (`AIO_Downloader_V7.py`): type what you want in Command Prompt.

## Setup

1. Install [Python](https://www.python.org/downloads/) 3.13 or newer. Tick **Add python.exe to PATH** during install.
2. Install FFmpeg. In Command Prompt, run `winget install Gyan.FFmpeg`, then close and reopen the window.
3. Install the Python packages:

   ```
   pip install colorama tqdm pywebview
   pip install adventuresinodyssey --no-deps
   ```

   `pywebview` and `adventuresinodyssey` (by [CATEIN](https://github.com/CATEIN/adventuresinodyssey-py)) are only needed for the GUI.
4. Download `AIO-Downloader-V7.zip` from the [latest release](https://github.com/davk-418/adventures-in-odyssey-downloader/releases/latest) and unzip it. Keep the files together in one folder.

## GUI

Double-click `AIO_Downloader_GUI.py`. A console window opens along with the app; leave it open.

If nothing appears or it closes right away, run it from Command Prompt to see the error:

```
cd path\to\your\folder
python AIO_Downloader_GUI.py
```

1. Click **Sign in**. The Club's own login page opens, so the app never sees your password.
2. Pick your profile and type its PIN if it has one.
3. Type what you want and click **Search**. Press Enter to put each item on its own line.
4. Tick the episodes, choose a folder, and click **Download**.

**Preview** shows an episode's details and plays its promo clip if there is one. The gear button has the theme and advanced settings.

**Keep me signed in** saves your sign-in and profile PINs in `aio_gui_session.json`, encrypted for your Windows account. Leave it off on a shared computer. **Sign out** deletes the file. Never share or upload it.

**Sign in not working?** Open **Trouble signing in?** and paste a cURL instead (see below).

## Console

```
python AIO_Downloader_V7.py
```

It asks for a download folder, whether to add cover art, and a cURL.

### Copying a cURL

1. Sign in at https://app.adventuresinodyssey.com/
2. Press **F12** and open the **Network** tab. Reload the page, then type `fotf` in the filter box.
3. Right-click any request to `fotf.my.site.com` and choose **Copy > Copy as cURL (Windows)** (in Edge or Chrome, **Copy as cURL (cmd)**).
4. Paste it into Command Prompt and press **Enter** twice.

A cURL contains your sign-in. Don't share it.

## What you can type

These work in both the GUI and the console. Separate several with commas.

| Type | You get |
|---|---|
| `891` | one episode |
| `886-897` or `886 to 897` | a range |
| `167a` | a bonus item |
| `album 57` | a whole album |
| `club season 7` | a whole Club season |
| `season 7 episode 3` | the third episode of a season |
| `album 57 with bonus` | an album plus its bonus items |
| `cars trains` | a search by title (typos are fine) |
| `ttc`, `family portraits`, `harley`, `darien` | a special collection |
| an episode link from the Club website | that episode |

Albums, seasons and ranges skip bonus items unless you ask for them.

Add options at the end to change one search: `--dry-run` (list only), `--overwrite`, `--format m4a`, `--quality V2`, `--cover n`, `--threads 4`.

In the console, type `h` for all commands and `q` to quit. Press `q` or Ctrl+C to stop a download.

### Running without prompts

```
python AIO_Downloader_V7.py --select "886-897" --curl-file session.txt --dir D:\AIO --cover y
python AIO_Downloader_V7.py --select "club season 8" --dry-run
```

## Adding new episodes

Episodes newer than the catalog still download if you paste their link. To add them to the catalog:

1. In Firefox, open the Club website, press **F12** and open **Network**. Click the gear icon and tick **Persist Logs**, and tick **Disable Cache**.
2. Clear the log, reload once, then open the albums, seasons and episode lists you want. Scroll each to the end. Don't reload again.
3. Right-click the request list and choose **Save All As HAR**.
4. Run `python build_catalog.py export.har` with your file's name. In the GUI you can instead turn on **Advanced settings** and use **Choose file** under Catalog.
5. **Delete the `.har` file.** It contains your login.

A backup of the old catalog is made automatically.

## Problems

| Message or symptom | Try |
|---|---|
| `ffmpeg` not found | Reopen Command Prompt after installing FFmpeg |
| The Club no longer accepts this sign-in | Sign in again, or paste a fresh cURL |
| Sign-in needs one more package | `pip install adventuresinodyssey --no-deps` |
| Asked to slow down | Wait a while before downloading more |

## Older versions and credits

Earlier versions are in [`archive`](archive). Original code by NotKevin; later versions by davk-418.
