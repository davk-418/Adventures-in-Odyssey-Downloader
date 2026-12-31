# Changelog

Downloader (`app/aio_downloader.py`) and GUI (`app/aio_gui.py`) each carry their own version number (Vx.x).

## V9.9

- Comments added throughout all the code. It works the same.

## V9.8

- When AIO Player opens the downloader for missing episodes, the download folder is filled in with the player's episode folder (your saved folder is not changed).

## V9.7

- The window version can be started with a `.aiopl` file, and lists it right away (AIO Player uses this for missing episodes).

## V9.6

- A pasted link to a brand-new audiobook no longer tags it as the last of its set (book 8 was `8/8`).
- Clearer message for `audiobook 3`.
- README brought up to date.

## V9.5

- Series and sagas are listed and tagged in episode-number order.

## V9.4

- Audiobooks: a new Audiobooks tab, one card per book. They are saved in an `Audiobooks` folder, numbered by book, with the book's cover.
- "Update from the Club" also picks up new audiobooks.
- The album tag of a numbered album now reads `#40 Out of Control` (folder names are unchanged).
- A pasted audiobook link is no longer saved as if it were an episode (book 8 used to become `#0008`).

## V9.3

- Downloads now carry the year, composer and, in the comment field, the episode's Club link.

## V9.2

- Episodes listed in `app/album_covers.txt` are saved with their album's cover instead of their own picture.

## Downloader V9.1, GUI V9.1

Fixes from separate Linux and Mac code reviews.

- Mac: sign-in works with Python from python.org (web certificates).
- Mac and Linux: long pasted cURL lines are no longer cut off, and dragged `.aiopl` files with spaces work.
- Mac and Linux: errors at startup are kept in `data/start.log`, and running setup again repairs a broken install.
- Linux: setup explains what to do without `sudo`; the localised Downloads folder is used.
- The window says so when your sign-in could not be saved.

## Downloader V9.0, GUI V9.0

- Version 9: Windows, Linux and Mac releases built from the same code.

## Downloader V8.6, GUI V8.9

- Mac version (not yet tested on a real Mac): `mac/setup.sh` makes an **AIO Downloader** app, plus window and console launchers.

## Downloader V8.5, GUI V8.8

- Linux version: `linux/setup.sh`, launchers for the window and console, and an apps menu entry.
- On Linux the saved sign-in is protected with the system keyring.

## Downloader V8.4, GUI V8.7

- Before signing in, Settings only shows the theme.

## Downloader V8.4, GUI V8.6

- The window uses more of a wide screen.
- "Include bonus items" sits under the list's title.
- Episodes show "Downloading" while they download.
- Air dates read like "January 1, 2000".

## Downloader V8.3, GUI V8.5

Fixes from a code review and a window review.

- **Update from the Club** no longer says it worked when the Club sent nothing usable or cut it off partway. The window now says whether it worked.
- Links to albums that are not in the list yet keep their album folder and tags.
- `--select` never stops to ask a question.
- Playlists and collections keep their numbering when an episode can't be looked up.
- Episodes without audio no longer shift the other track numbers in an album.
- Story series with "Season" in the name are not filed as Club seasons.
- Network errors are written in plain words, and "Day 1" sorts before "Day 10".
- Window: one heading per album in search results, a correct count after Stop, **Download** stays on screen in small windows, better keyboard use (dialogs, tabs, Enter in the PIN box), and the queue button counts only what isn't queued yet.

## Downloader V8.2, GUI V8.4

- Three subfolder choices: one per album/season/series, one "Adventures in Odyssey" folder for everything, or none.

## GUI V8.3

- Details start minimized every time the app opens. Click Show details to see them.

## GUI V8.2

- Albums use their real box art on the home screen (all but 81-83).
- Collection pictures are all the same size.

## Downloader V8.1, GUI V8.1

- Album pictures on the home screen have no number badge and are no longer cropped.
- Button to show the newest or oldest albums first.
- "#50 ½: The Truth Chronicles" no longer shows up as a second copy.

## Downloader V8.0, GUI V8.0

**Both**
- Series and story arcs, and an update button that reads the Club's lists directly (no HAR needed).
- Paste album, series, collection and playlist links. Open `.aiopl` playlist files.
- Collections, series and playlists save into one folder of their own.
- "btv the collection" finds B-TV: The Collection.
- Videos are no longer part of collections. FLAC, WAV and Ogg removed.
- New folder layout: `app` for the program, `data` for your files.

**GUI**
- New home screen with tabs and cover art; list pages with cover, Copy link and Back.
- Previous and Next in previews. Views and bookmarks.
- File type and quality moved to Advanced settings. Log shown by default. Clearer episode numbers.
- Starts with your Downloads folder.

**Console**
- Uses the window version's saved sign-in. Easier to find help. New `update` command.

## Downloader V7.2, GUI V7.2

- The Club's collections and Club season soundtracks are in the catalog (1,481 items).
- An episode can be in several collections and still saves to its own album or season folder.
- Soundtracks and podcast copies only show up in title searches if you ask for them.
- `build_catalog.py` keeps albums and seasons in place when it reads a collection.

## Downloader V7.1, GUI V7.1

**Both**
- New formats: M4B, Opus, Ogg, FLAC and WAV, alongside MP3 and M4A.
- More quality choices for each format.
- Option to save everything in one folder instead of album and season folders.

**GUI**
- Browse albums, Club seasons and collections.
- Add episodes to a download that is already running.
- Each episode shows Waiting, Saved or Failed. The log is tucked under Show details and can be resized.
- Results grouped by album or season, with a link to include bonus items.
- Format and quality sit next to the Download button. A default download folder is filled in.

**Downloader**
- Remembers folder, cover art, format and quality. Change them with `folder`, `cover`, `format`, `quality`, `folders`.
- `exit` and `help ...` no longer search for episodes. A single match from title words asks before downloading.
- Shorter prompt and help (`h more` for the rest), lists grouped by album or season.

## V7
- First V7 release.
