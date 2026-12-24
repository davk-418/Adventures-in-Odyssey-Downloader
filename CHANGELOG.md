# Changelog

Downloader (`AIO_Downloader_V7.py`) and GUI (`AIO_Downloader_GUI.py`) each carry their own version number (Vx.x).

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
