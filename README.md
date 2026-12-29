# Adventures in Odyssey Downloader

Download episodes from the Adventures in Odyssey Club as tagged audio files (MP3 by default) with cover art, sorted into folders such as albums, seasons and audiobooks. Windows 10 and 11, Linux and Mac.

**Want to listen to your downloads?** Try [AIO Player](https://github.com/davk-418/Adventures-in-Odyssey-Player), a companion player for the files this program saves.

You need your own Club membership. This is an unofficial personal project, not made or endorsed by Focus on the Family. Check the Club's terms before using it.

There are two ways to use it:

- **Window version** (double-click `AIO Downloader.pyw`): sign in, pick, download. Start here.
- **Console** (double-click `AIO Downloader (console).bat`): type what you want.

## Screenshots

![Browsing albums](screenshots/home.jpg)

![Picking episodes from an album](screenshots/album.jpg)

![Audiobooks](screenshots/audiobooks.jpg)

<img src="screenshots/preview.jpg" width="49%" alt="Episode preview" valign="top"> <img src="screenshots/settings.jpg" width="49%" alt="Settings" valign="top">

## What's in the folder

```
AIO Downloader.pyw             the window version
AIO Downloader (console).bat   the console version
README.md, CHANGELOG.md
app\                           the program and the episode list (nothing to open here)
linux\, mac\                   setup and start scripts for Linux and Mac
screenshots\                   the pictures in this README
data\                          made on first run: your settings, saved sign-in and cover cache
```

## Setup on Windows

1. Install [Python](https://www.python.org/downloads/) 3.13 or newer. Tick **Add python.exe to PATH** during install.
2. Install FFmpeg. In Command Prompt, run `winget install Gyan.FFmpeg`, then close and reopen the window.
3. Install the Python packages:

   ```
   pip install colorama tqdm pywebview
   pip install adventuresinodyssey --no-deps
   ```

   `pywebview` and `adventuresinodyssey` (by [CATEIN](https://github.com/CATEIN/adventuresinodyssey-py)) are only needed for the window version.
4. Download the Windows zip (`AIO-Downloader-V….zip`) from the [latest release](https://github.com/davk-418/adventures-in-odyssey-downloader/releases/latest) and unzip it.

**Updating from V7:** unzip into your old folder. Your settings and saved sign-in move into `data` by themselves. Then delete the old `AIO_Downloader_GUI.py`, `AIO_Downloader_V7.py`, `build_catalog.py`, `catalog.json` and `__pycache__`.

## Setup on Linux

Needs a 64-bit PC and a fairly recent distribution (for example Ubuntu 24.04). It has been tested on Ubuntu 24.04 with a stand-in for the Club, not yet on a real desktop.

1. Download the Linux zip (`AIO-Downloader-V…-linux.zip`) from the [latest release](https://github.com/davk-418/adventures-in-odyssey-downloader/releases/latest) and unzip it somewhere you'll keep it.
2. Open a terminal in the `AIO Downloader` folder (in most file managers: right-click > **Open in Terminal**).
3. Run `bash linux/setup.sh`. If system packages are missing, it shows the command and asks before running it. The Python packages go into a `.venv` folder here.
4. Open **AIO Downloader** from your apps menu, or run `bash linux/start.sh`.

For the console version, run `bash linux/console.sh`.

Everything below works the same, with these differences:

- Where it says to double-click `AIO Downloader.pyw`, open **AIO Downloader** from the apps menu.
- In commands, replace `python app\aio_downloader.py` with `bash linux/console.sh`.
- Paste into a terminal with **Ctrl+Shift+V**.
- In the console, type `q` and press Enter to cancel.
- When copying a cURL, choose **Copy as cURL** (not the cmd one).
- Your saved sign-in is protected with a key in your system keyring (GNOME Keyring or KWallet). Without a keyring, you sign in each time.
- If you move the folder, run `bash linux/setup.sh` again.

## Setup on a Mac

**Not yet tested on a real Mac.** Needs macOS with Python 3.10 or newer and FFmpeg. The setup installs both with [Homebrew](https://brew.sh), so install that first if you don't have it (it needs an administrator account). Use an Apple Silicon Mac on macOS 15 or newer if you can: on an Intel or older Mac, Homebrew may spend an hour or more building FFmpeg.

1. Download the Mac zip (`AIO-Downloader-V…-mac.zip`) from the [latest release](https://github.com/davk-418/adventures-in-odyssey-downloader/releases/latest), open it, and move the `AIO Downloader` folder somewhere you'll keep it, such as your home folder.
2. Open **Terminal**. Type `bash ` (with a space), drag `mac/setup.sh` from the folder into the Terminal window, and press Return. It asks before installing anything with Homebrew.
3. Open **AIO Downloader** from the Applications folder in your home folder, or search for it with Spotlight.

For the console version, type `bash ` and drag in `mac/console.sh`.

Everything below works the same, with these differences:

- Where it says to double-click `AIO Downloader.pyw`, open the **AIO Downloader** app.
- In commands, replace `python app\aio_downloader.py` with `bash mac/console.sh`.
- In the console, type `q` and press Return to cancel.
- When copying a cURL, choose **Copy as cURL** (not the cmd one).
- Your saved sign-in is protected with a key in your Keychain. If macOS asks whether Python may use it, choose **Always Allow**.
- If macOS asks to let it access a folder such as Downloads, choose **Allow**.
- If you move the folder, run the setup again.

## Window version

Double-click `AIO Downloader.pyw`.

1. Click **Sign in**. The Club's own login page opens, so the app never sees your password.
2. Pick your profile and type its PIN if it has one.
3. The first time, the app reads the Club's lists (series, collections, new episodes). This can take a few minutes.
4. Open something under **Albums**, **Club Seasons**, **Series & Story Arcs**, **Collections** or **Audiobooks**, or type what you want and click **Search**. **Audiobooks** shows one card per book; **Show all as a list** lets you pick several.
5. Tick the episodes and click **Download**.

While it downloads, you can tick more episodes and click **Add to queue**. Files go to your Downloads folder until you pick another.

**Preview** shows an episode's details, including views and bookmarks, and plays its promo clip if there is one. **Previous** and **Next** (or the arrow keys) move through the list you are looking at.

The gear button has the theme (system, light or dark) and **Update from the Club**. File type and quality are under **Advanced settings** (the default is MP3 V0).

**Keep me signed in** (ticked at first) saves your sign-in and profile PINs in `data\aio_gui_session.json`, encrypted for your Windows account. Untick it on a shared computer. **Sign out** deletes the file. Never share or upload it.

**Sign in not working?** Open **Trouble signing in?** and paste a cURL instead (see below).

## Console

Double-click `AIO Downloader (console).bat`. If you signed in with the window version and left **Keep me signed in** on, it uses that sign-in. Otherwise it asks for a cURL. Type `h` for help.

### Copying a cURL

1. Sign in at https://app.adventuresinodyssey.com/
2. Press **F12** and open the **Network** tab. Reload the page, then type `fotf` in the filter box.
3. Right-click any request to `fotf.my.site.com` and choose **Copy > Copy as cURL (Windows)** (in Edge or Chrome, **Copy as cURL (cmd)**).
4. Paste it into Command Prompt and press **Enter** twice.

A cURL contains your sign-in. Don't share it.

## What you can type

These work in both versions. Separate several with commas.

| Type | You get |
|---|---|
| `891` | one episode |
| `886-897` or `886 to 897` | a range |
| `167a` | a bonus item |
| `album 57` | a whole album |
| `club season 7` | a whole Club season |
| `season 7 episode 3` | the third episode of a season |
| `audiobooks` | all the audiobooks |
| `audiobook 3` | one audiobook, by its book number |
| `album 57 with bonus` | an album plus its bonus items |
| `cars trains` | a search by title (typos are fine) |
| `ttc`, `family portraits`, `btv the collection` | a collection |
| the name of a series or story arc | the whole series |
| `season 7 soundtrack` | the score music of a Club season |
| a link from the Club website | that episode, album, series, collection or playlist |
| a `.aiopl` file (drag it into the console, or **Playlist file** in the window) | the playlist |

Albums, seasons and ranges skip bonus items unless you ask for them.

## Playlist files (.aiopl)

An `.aiopl` file is a saved Club playlist: a small text file holding the playlist's name and its list of episodes. It contains no audio and no sign-in details, so you can share it. Open one with **Playlist file** in the window, or drag it into the console, and the episodes download into one folder in playlist order.

The format comes from [CATEIN](https://github.com/CATEIN). You can make or edit playlists with the [AiO Playlist Creator](https://github.com/CATEIN/aio-playlist-creator) ([open it in your browser](https://catein.github.io/aio-playlist-creator/)), and export your own Club playlists with the [playlist import/export extension](https://github.com/CATEIN/aio-playlist-import-exporter).

## Where files go

Albums and Club seasons get their own folder, and audiobooks are saved in `Audiobooks`, numbered by book. A collection, series or playlist is saved together in one folder with its own name, even though its episodes come from different albums. Series and sagas are numbered in episode order. Playlists keep their own order.

This is the default layout; see [Subfolders](#subfolders) to change it.

## Tags

Every file gets these (ID3 tags on MP3s):

| Tag | Value |
|---|---|
| Title | episode title |
| Artist, album artist | Adventures in Odyssey |
| Album | the album (such as `#40 Out of Control`), Club season, collection, series or playlist, or `Audiobooks` |
| Track | position in that list, such as 6/12, or the book number (bonus items in albums and seasons get none) |
| Genre | Audio Drama |
| Cover | album or collection art, the book's cover, or the episode's own art |
| Year | the year it first aired, when the Club gives it |
| Composer | when the Club gives it |
| Comment | the episode's link on the Club website |

To give an episode its album's cover instead of its own picture, add its number to `app\album_covers.txt`.

## Formats

| Format | Quality choices | Notes |
|---|---|---|
| `mp3` | V0 (default) to V6, or 320k down to 64k | plays everywhere |
| `m4a` | original (default), or 192k down to 64k | original keeps the Club's audio untouched |
| `m4b` | same as m4a | audiobook players remember your place |
| `opus` | 128k down to 32k | smallest files |

In the console, `format m4a` and `quality 128k` are remembered. `folder` changes the download folder, and `cover n` turns cover art off.

### Subfolders

Choose this under **Advanced settings** in the window, or with `folders` in the console:

| Choice | Console | Files are saved in |
|---|---|---|
| One per album, season or series (default) | `folders each` | `Downloads\Album 57 - A Call to Something More\` |
| All in one subfolder | `folders one` | `Downloads\Adventures in Odyssey\` |
| No subfolder | `folders none` | `Downloads\` |

A file that is already saved is skipped, even if you pick another quality (the console asks first when you pick a single episode). Use **Replace existing** (or `--overwrite`) to save it again.

Add options at the end to change one search: `--dry-run` (list only), `--overwrite`, `--format m4a`, `--quality V2`, `--cover n`, `--threads 4`.

In the console, type `h` for all commands and `q` to quit. Press `q` or Ctrl+C to stop a download.

### Running without prompts

```
python app\aio_downloader.py --select "886-897" --curl-file session.txt --dir D:\AIO --cover y
python app\aio_downloader.py --select "club season 8" --dry-run
```

## New episodes

**Update from the Club** (gear button), or `update` in the console, reads the Club's current lists with your sign-in and adds anything new, including audiobooks. The old list is backed up first. Installing a new version of this program replaces the list, so run the update again afterwards.

You can also paste the link of an episode that isn't in the list yet. The link contains the episode's ID, so the program asks the Club about that ID using your sign-in, then downloads it. No cURL is needed for the link itself.

<details>
<summary>Backup way: from a browser HAR file</summary>

1. In Firefox, open the Club website, press **F12** and open **Network**. Click the gear icon and tick **Persist Logs**, and tick **Disable Cache**.
2. Clear the log, reload once, then open the lists you want. Scroll each to the end. Don't reload again.
3. Right-click the request list and choose **Save All As HAR**.
4. Run `python app\build_catalog.py export.har`, or use **Choose file** under **Advanced settings**.
5. **Delete the `.har` file.** It contains your login.

</details>

## Problems

| Message or symptom | Try |
|---|---|
| `ffmpeg` not found | Windows: reopen Command Prompt after installing FFmpeg. Linux or Mac: run the setup again |
| The Club no longer accepts this sign-in | Sign in again, or paste a fresh cURL |
| Sign-in needs one more package | Windows: `pip install adventuresinodyssey --no-deps`. Linux or Mac: run the setup again |
| Asked to slow down | Wait a while before downloading more |
| Linux: the window doesn't open | Run `bash linux/start.sh` in a terminal, or look in `data/start.log` |
| Linux: a package is missing | Run `bash linux/setup.sh` again |
| Mac: the app doesn't open | Look in `data/start.log`, or run the setup again |

## Reporting a problem

The Mac and Linux versions are new and haven't been tried on a real Mac or Linux desktop, so reports are welcome. [Open an issue](https://github.com/davk-418/adventures-in-odyssey-downloader/issues) with your system and its version (for example "macOS 15, M1" or "Linux Mint 22"), what you did, and the error text or `data/start.log`.

**Issues are public. Never attach or paste a cURL, a `.har` file, `aio_client.json` or `aio_gui_session.json`**, because they can hold your sign-in. Check screenshots and logs for your name or email before posting.

## Older versions and credits

Earlier versions are in [`archive`](archive). Original code by [NotKevin](https://github.com/tacokev); later versions by davk-418. The `.aiopl` playlist format is from [CATEIN's playlist creator](https://github.com/CATEIN/aio-playlist-creator).
