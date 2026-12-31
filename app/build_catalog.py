#!/usr/bin/env python3
r"""
build_catalog.py - builds or updates catalog.json from a HAR export of the Club web app.

  1. In Firefox: open the Club app, F12 > Network, gear icon > Persist Logs, tick Disable Cache.
  2. Clear the log, reload once, then open every list you want (Episodes in Order pages, the album pages,
     Club seasons, special collections). Scroll each to the end. Do NOT reload after this.
  3. Right-click the request list > "Save All As HAR".
  4. python build_catalog.py export.har

By default it UPDATES the catalog.json that sits next to this script: new episodes are added, album and
season positions of known episodes are refreshed, nothing else is touched, and a backup is written first.
Use --dry-run to see what would change without writing anything.

What it reads from the HAR (JSON responses only; keep aio_downloader.py in the same folder):
  * Album pages            -> album number, title, cover, order of the episodes (so track numbers)
  * Special collections    -> Family Portraits, Truth Chronicles, ... (albums with a non-numeric album number)
  * Club season lists      -> Club season number; each episode keeps its own cover
  * The Audiobooks page     -> the audiobooks, numbered by book, each with its own cover
  * "Episodes 751 to 800"  -> episode numbers and files, for episodes whose album page was not captured
Tokens, PINs and e-mail addresses in the HAR are never read into the catalog. Delete the HAR afterwards:
it contains your login.
"""
# HOW THIS FILE IS LAID OUT
#   reading the HAR file -> sorting each list into a kind -> making one record per
#   episode -> audiobooks -> deciding each episode's main place -> merging with the
#   existing catalog -> writing it.
# A "HAR" is a browser's recording of its web traffic. A "grouping" is the Club's word
# for an album, season, series or collection.
import argparse
import base64
import json
import re
import shutil
import sys
from collections import OrderedDict
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

# DEFAULT_VERSION is the catalog format. The patterns read the number at the start of
# names: "#12a: Title" for episodes, "#3: " or "#68 1/2: " for groupings.
DEFAULT_VERSION = 2
SHORT_NAME = re.compile(r"^#\s*(\d{1,4})([a-z]?)\s*:\s*")
GROUP_PREFIX = re.compile(r"^#\s*[\d.]+\s*½?\s*:\s*")
CLUB_NAME = re.compile(r"season\s*(\d+)", re.I)


def app_dir():
    return Path(__file__).resolve().parent


# clean() squeezes extra spaces out of a name.
def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def encode_url(url):
    """Percent-encode spaces etc. in the path (the catalog stores 'content%20grouping')."""
    if not url:
        return ""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe="/%:@!$&'()*+,;=-._~"), p.query, p.fragment))


# ——— Reading the HAR ——————————————————————————————————————————————————————
# Gives back every JSON answer in the recording, as (address, data). "yield" hands them
# over one at a time.
def json_bodies(har_path):
    har = json.loads(Path(har_path).read_text(encoding="utf-8"))
    for entry in har.get("log", {}).get("entries", []):
        content = entry.get("response", {}).get("content", {})
        text = content.get("text")
        if not text:
            continue
        # Some answers are stored as base64 text and need decoding first.
        if content.get("encoding") == "base64":
            try:
                text = base64.b64decode(text).decode("utf-8", errors="replace")
            except Exception:
                continue
        try:
            yield entry.get("request", {}).get("url", ""), json.loads(text)
        except ValueError:
            continue


# Looks all the way down through nested data (the function calls itself).
def find_groupings(data):
    """Every object that looks like a content grouping (has an id, a name and a contentList)."""
    if isinstance(data, dict):
        if isinstance(data.get("contentList"), list) and data.get("id") and data.get("name"):
            yield data
            return
        for v in data.values():
            yield from find_groupings(v)
    elif isinstance(data, list):
        for v in data:
            yield from find_groupings(v)


def split_club_seasons(episodes):
    """Join two-part seasons and number the tracks (same rule as the downloader)."""
    from aio_downloader import split_club_seasons as split
    return split(episodes)


def classify(g):
    """-> (kind, number, title). kind: album, special, club_season, episodes or ignore."""
    # The order of these tests matters: the first one that fits wins.
    gtype = (g.get("type") or "").strip()
    name = clean(g.get("name"))
    number = str(g.get("album_number") or "").strip()
    if gtype == "Episode Home":
        return "episodes", None, name
    if "soundtrack" in name.lower():                             # the score music, not the season's episodes
        title = GROUP_PREFIX.sub("", name)
        return "special", None, title if "club" in title.lower() else f"Club {title}"
    m = CLUB_NAME.search(name)
    if m and re.search(r"club\s+season", name, re.I):          # also the "#68 \u00bd: Club Season 7" half albums
        return "club_season", int(m.group(1)), None
    if gtype == "Album":
        title = GROUP_PREFIX.sub("", name)
        if re.fullmatch(r"\d+", number):
            return "album", int(number), title
        return "special", None, title
    if gtype == "Collection":                                    # the Club's Collections page
        return "special", None, GROUP_PREFIX.sub("", name)
    m = CLUB_NAME.search(name)
    if m and not re.search(r"series|saga|arc", gtype, re.I):   # "... Season 2" story series are not Club seasons
        return "club_season", int(m.group(1)), None
    return "ignore", None, name


# ——— Turning API items into catalog records ———————————————————————————————
# Bonus items are marked, lettered (731a), videos, or titled "BONUS".
def is_bonus(rec):
    return bool(rec.get("bonus")) or bool(rec.get("suffix")) or rec.get("media") == "video" \
        or rec["title"].upper().startswith("BONUS")


def make_record(item):
    """One API content item -> catalog record without collection info. None if it has no audio file."""
    path = urlsplit(item.get("download_url") or "").path.lstrip("/")
    kind = (item.get("type") or "").lower()
    if not path or kind not in ("audio", "video") or not item.get("id"):
        return None
    short = clean(item.get("short_name"))
    m = SHORT_NAME.match(short)
    title = clean(item.get("name")) or SHORT_NAME.sub("", short)
    suffix = m.group(2) if m else ""
    rec = OrderedDict(number=int(m.group(1)) if m else None, suffix=suffix, title=title,
                      media="video" if kind == "video" else "audio", audio_path=path, id=item["id"],
                      cover_small=encode_url(item.get("thumbnail_small")),
                      cover_medium=encode_url(item.get("thumbnail_medium")))
    rec["bonus"] = bool(suffix) or title.upper().startswith("BONUS")
    return rec


def build_group_records(g, kind, number, title):
    """The records of one album / season / special collection, with positions in it."""
    # One pass to make the records, then letter the bonus items, then number the tracks.
    recs = []
    for it in g["contentList"]:
        r = make_record(it)
        if not r and it.get("id") and not it.get("download_url") and str(it.get("type")).lower() == "audio":
            r = make_record(dict(it, download_url="https://none/none"))  # holds its place so the others keep
            r["no_audio"] = True                                           # their track numbers
        if r:
            recs.append(r)
    last_main, letters = None, 0
    for r in recs:                                   # a bonus item is its predecessor's number plus a letter
        if not is_bonus(r):
            last_main, letters = r["number"], 0
        elif r["number"] is None and not r["suffix"] and last_main is not None:
            r["number"], r["suffix"] = last_main, chr(ord("a") + letters)
            letters += 1
        elif r["suffix"]:
            letters += 1
    mains = [r for r in recs if not is_bonus(r)]
    cover = encode_url(g.get("imageURL"))
    # Albums share the album's picture; Club season episodes keep their own.
    for i, r in enumerate(recs, 1):
        r["cover"] = r["cover_medium"] if kind == "club_season" else (cover or r["cover_medium"])
        r["collection"] = OrderedDict(
            kind=kind, number=number, title=title, track=i, track_total=len(recs),
            main_track=(mains.index(r) + 1) if r in mains else None, main_track_total=len(mains))
    return [r for r in recs if not r.pop("no_audio", False)]


# ——— Audiobooks ————————————————————————————————————————————————————————————
AUDIOBOOKS = "Audiobooks"


def find_audiobooks(data):
    """Every audiobook item in an answer (the app's audiobook page is a search, not a list)."""
    if isinstance(data, dict):
        if data.get("subtype") == "Audiobook" and data.get("id") and data.get("name"):
            yield data
            return
        data = list(data.values())
    if isinstance(data, list):
        for v in data:
            yield from find_audiobooks(v)


# The book number, from the Club's field or else from the "#8:" at the start.
def book_number(item):
    m = SHORT_NAME.match(clean(item.get("short_name")))
    number = str(item.get("episode_number") or (m.group(1) if m else ""))
    return int(number) if number.isdigit() else None


def merge_audiobooks(existing, items):
    """Add or refresh the audiobooks. Returns (new records, changed records).
    They have no episode number: their place is the book number, inside "Audiobooks"."""
    # "places" maps each book's id to its position.
    by_id = {e["id"]: e for e in existing}
    books = OrderedDict((i["id"], i) for i in items)
    known = [e for e in existing if (e.get("collection") or {}).get("kind") == "audiobook"]
    places = {e["id"]: e["collection"]["track"] for e in known}
    places.update({i: book_number(b) for i, b in books.items() if book_number(b)})
    spare = max(places.values(), default=0)
    for i in books:                                  # a bonus book has no number: it goes after the others
        if i not in places:
            spare += 1
            places[i] = spare
    # Make a record for each new book, and update the picture of known ones.
    added, changed = [], []
    for i, b in books.items():
        picture = encode_url(b.get("thumbnail_medium") or b.get("thumbnail_small"))
        old = by_id.get(i)
        if old is None:
            old = OrderedDict(number=None, suffix="", title=clean(b.get("name")), media="audio",
                              audio_path=f"audiobook:{i}", id=i, cover_small=picture, cover_medium=picture,
                              bonus=False, cover=picture)
            added.append(old)
        elif picture and old.get("cover") != picture:
            old.update(cover_small=picture, cover_medium=picture, cover=picture)
            changed.append(old)
    # Every book is given the same total, so all of them may need updating.
    everyone = known + [e for e in added]
    for e in everyone:
        track, total = places[e["id"]], len(everyone)
        col = OrderedDict(kind="audiobook", number=None, title=AUDIOBOOKS, track=track, track_total=total,
                          main_track=track, main_track_total=total)
        if e.get("collection") != col:
            if e in known:
                changed.append(e)
            e["collection"] = col
    return added, changed


# ——— One home, any number of extra lists ————————————————————————————————
RANK = {"club_season": 3, "album": 2, "special": 1}


def same_list(a, b):
    return (a.get("kind"), a.get("number"), a.get("title")) == (b.get("kind"), b.get("number"), b.get("title"))


# "rank" decides which list is the episode's home: the higher number wins.
def place(old, col, cover):
    """Record that `old` appears in the list `col`. A season beats an album, an album beats a collection;
    the list that loses is kept under "also". Returns True if the home changed."""
    if not col:
        return False
    title = str(col.get("title") or "")
    half = col["kind"] == "special" and "soundtrack" not in title.lower() and re.search(r"Club Season (\d+) - Part", title)
    home, also = old.get("collection"), [c for c in old.get("also") or [] if not same_list(c, col)]
    if half:                               # one part of a two-part season: split_club_seasons joins them up
        if home and home.get("kind") == "club_season" and home.get("number") == int(half.group(1)):
            return False
        col_rank = RANK["club_season"]
    else:
        col_rank = RANK.get(col["kind"], 0)
    moved = False
    if not home or same_list(home, col) or col_rank > RANK.get(home.get("kind"), 0):
        if home and not same_list(home, col):
            also.append(home)
        moved = home != col or old.get("cover") != cover
        old["collection"], old["cover"] = col, cover
    else:
        also.append(col)
    if also:
        old["also"] = also
    else:
        old.pop("also", None)
    return moved


# ——— Merging ———————————————————————————————————————————————————————————————
# Lists that are left out entirely.
SKIP_LISTS = ("helpful club tips",)


def har_groupings(har_path):
    for _url, data in json_bodies(har_path):
        yield from find_groupings(data)


def make_lists(groupings, old=()):
    """The Club's albums, series and collections as {id, kind, name, cover, items}, for links and browsing."""
    # Start from the old lists, so ones not seen this time are kept.
    lists = {g["id"]: g for g in old}
    for g in groupings.values():
        gtype = (g.get("type") or "").lower()
        kind = ("series" if re.search(r"series|saga|arc", gtype) else
                gtype if gtype in ("album", "collection") else None)
        name = GROUP_PREFIX.sub("", clean(g.get("name")))
        if not kind or name.lower() in SKIP_LISTS:
            continue
        if "soundtrack" in name.lower() and "club" not in name.lower():
            name = f"Club {name}"
        items = [i["id"] for i in g["contentList"] if i.get("id") and str(i.get("type")).lower() != "video"]
        if items:
            lists[g["id"]] = OrderedDict(id=g["id"], kind=kind, name=name,
                                         cover=encode_url(g.get("imageURL")), items=items)
    return list(lists.values())


# The main step. "found" is used when the lists come straight from the Club instead of a
# HAR. "report" collects what happened, to print afterwards.
def merge(existing, har_path, replace_existing=False, found=None, books=()):
    by_id = {e["id"]: e for e in existing}
    paths = {e["audio_path"]: e for e in existing}
    report = {"added": [], "updated": [], "no_collection": [], "ignored": [], "warnings": [], "groups": 0}
    groupings = OrderedDict()
    for g in (har_groupings(har_path) if found is None else found):
        if not (g.get("id") and g.get("name") and isinstance(g.get("contentList"), list)):
            continue
        if GROUP_PREFIX.sub("", clean(g.get("name"))).lower() in SKIP_LISTS:
            continue
        old = groupings.get(g["id"])
        if old is None or len(g["contentList"]) > len(old["contentList"]):
            groupings[g["id"]] = g                  # a grouping seen on several pages: keep the fullest copy
    report["groupings"] = groupings

    # A copy of how things were, to tell afterwards what changed.
    before = {e["id"]: (e.get("collection"), e.get("cover"), e.get("also")) for e in existing}
    new_records, seen_ids, touched = [], set(), {}
    episode_homes = []
    # Go through every grouping and add or update its episodes.
    for g in groupings.values():
        kind, number, title = classify(g)
        if kind == "ignore":
            if re.search(r"series|saga|arc", (g.get("type") or "").lower()):
                continue                              # series are kept as lists (make_lists), not as homes
            report["ignored"].append(f"{g.get('type') or '?'}: {clean(g.get('name'))} ({len(g['contentList'])} items)")
            continue
        if kind == "episodes":
            episode_homes.append(g)
            continue
        report["groups"] += 1
        records = build_group_records(g, kind, number, title)
        if kind == "special":
            records = [r for r in records if r["media"] != "video"]
        part = re.search(r"Part\s+(\d+)", clean(g.get("name")), re.I)
        if kind == "club_season" and part:                        # renumbered into one season below
            for r in records:
                r["collection"].update(kind="special", title=f"Club Season {number} - Part {part.group(1)}", number=None)
        for rec in records:
            seen_ids.add(rec["id"])
            old = by_id.get(rec["id"])
            if old is None:
                if rec["audio_path"] in paths:
                    report["warnings"].append(f"{rec['title']}: audio file already used by '{paths[rec['audio_path']]['title']}'")
                new_records.append(rec)
                paths[rec["audio_path"]] = rec
                by_id[rec["id"]] = rec
                report["added"].append(rec)
            else:
                col, cover = rec["collection"], rec["cover"]
                if replace_existing:                  # take the fresh details, keep where it already lives
                    kept = {k: old[k] for k in ("collection", "cover", "also") if k in old}
                    old.clear()
                    old.update(rec)
                    old.update(kept)
                place(old, col, cover)
                touched[rec["id"]] = old

    # Lists such as "Episodes 751 to 800" come last, so they only add what nothing else had.
    for g in episode_homes:                          # episodes whose album page was not captured
        for item in g["contentList"]:
            rec = make_record(item)
            if not rec or rec["id"] in by_id or rec["id"] in seen_ids:
                continue
            rec["cover"], rec["collection"] = rec["cover_medium"], None
            new_records.append(rec)
            by_id[rec["id"]] = rec
            report["added"].append(rec)
            report["no_collection"].append(rec)

    if har_path is not None:
        books = [b for _url, data in json_bodies(har_path) for b in find_audiobooks(data)]
    new_books, changed_books = merge_audiobooks(existing, books)
    if books:
        report["groups"] += 1
    report["added"] += new_books

    # Put old and new together, then fix up reruns, seasons and the report.
    merged = existing + new_records + new_books
    used = {(e["number"], e.get("suffix") or "") for e in existing if e.get("number") is not None}
    for r in new_records:          # a rerun in a collection keeps no number, so "420" still means episode 420
        if (r.get("collection") or {}).get("kind") == "special" and (r["number"], r["suffix"]) in used:
            r["number"], r["suffix"] = None, ""
    split_club_seasons(merged)
    report["updated"] = [e for i, e in touched.items()           # compared after seasons are joined up again
                         if i in before and (replace_existing or before[i] != (e.get("collection"), e.get("cover"), e.get("also")))]
    report["updated"] += [e for e in changed_books if e not in report["updated"]]
    counts = {}
    for e in merged:
        if e.get("number") is not None:
            counts.setdefault((e["number"], e.get("suffix") or ""), []).append(e)
    for key, recs in counts.items():
        if len(recs) > 1 and any(r in report["added"] for r in recs):
            report["warnings"].append(f"#{key[0]}{key[1]} now appears {len(recs)} times: "
                                      + "; ".join(r["title"] for r in recs))
    return merged, report


def print_report(report, before, after):
    print(f"\nCatalog: {before} -> {after} items. Groupings read: {report['groups']}.")
    print(f"  Added: {len(report['added'])}   Positions/covers updated: {len(report['updated'])}")
    for r in report["added"][:40]:
        num = f"#{r['number']}{r['suffix']}" if r["number"] is not None else "-"
        col = r["collection"]
        where = (f"Album {col['number']}" if col and col["kind"] == "album" else
                 f"Club Season {col['number']}" if col and col["kind"] == "club_season" else
                 col["title"] if col else "(no album page captured)")
        if col and col["kind"] == "audiobook":
            num = f"Book {col['track']}"
        print(f"    + {num:7s} {r['title']}  [{where}]")
    if len(report["added"]) > 40:
        print(f"    ... and {len(report['added']) - 40} more")
    if report["no_collection"]:
        print(f"\n  {len(report['no_collection'])} new episode(s) came only from the numbered episode lists, so they have no "
              "album or season yet.\n  A later update fills that in once the Club lists them on an album or season.")
    if report["ignored"]:
        print("\n  Skipped lists (not albums, seasons or episode lists):")
        for line in report["ignored"][:15]:
            print("    - " + line)
    for w in report["warnings"]:
        print("  WARNING: " + w)


# Written to a temporary file first and then renamed, so a problem partway cannot leave
# a half-written catalog.
def write_catalog(out, version, merged, lists):
    payload = OrderedDict(version=version, generated=f"{date.today():%Y-%m-%d}", count=len(merged),
                          lists=lists, episodes=merged)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    print(f"Wrote {out.name} ({len(merged)} items, {len(lists)} albums, series and collections).")


# Returns (episodes, lists, version); all empty if there is no catalog yet.
def read_catalog(path):
    if not path.exists():
        return [], [], DEFAULT_VERSION
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("episodes", []), data.get("lists") or [], data.get("version") or DEFAULT_VERSION


def backup_of(path):
    """Keep the three newest backups."""
    backup = path.with_name(f"{path.stem}.{datetime.now():%Y%m%d-%H%M%S}.bak{path.suffix}")
    shutil.copyfile(path, backup)
    for old in sorted(path.parent.glob(f"{path.stem}.*.bak{path.suffix}"))[:-3]:
        old.unlink()


def update_from_groupings(path, groups, books=()):
    """Used by the programs' "update" button: the lists came straight from the Club."""
    path = Path(path)
    existing, old_lists, version = read_catalog(path)
    count = len(existing)
    if not any(make_record(item) for g in groups for item in g.get("contentList") or []):
        print("The Club sent its lists without any episodes that can be read, so nothing was changed.")
        return 1
    # Compare before and after as text, so nothing is rewritten when nothing changed.
    before = json.dumps([existing, old_lists], sort_keys=True)
    merged, report = merge(existing, None, found=groups, books=books)
    print_report(report, count, len(merged))
    lists = make_lists(report["groupings"], old_lists)
    if json.dumps([merged, lists], sort_keys=True) == before:
        print("Nothing new.")
        return 0
    if path.exists():
        backup_of(path)
    write_catalog(path, version, merged, lists)
    return 0


# The command line version: read the catalog, merge the HAR, report, then write.
def main(argv=None):
    ap = argparse.ArgumentParser(description="Build or update catalog.json from a HAR export of the Club app.")
    ap.add_argument("har", help="the .har file saved from Firefox")
    ap.add_argument("--catalog", default=str(app_dir() / "catalog.json"), help="catalog to update (default: next to this script)")
    ap.add_argument("--out", help="write here instead of updating --catalog")
    ap.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    ap.add_argument("--replace-existing", action="store_true",
                    help="rebuild every episode seen in the HAR from scratch instead of only adding new ones")
    args = ap.parse_args(argv)

    cat_path = Path(args.catalog)
    try:
        existing, old_lists, version = read_catalog(cat_path)
    except (OSError, ValueError) as e:
        print(f"Could not read {cat_path}: {e}")
        return 2
    if not cat_path.exists():
        print(f"No catalog at {cat_path}; building a new one from the HAR.")
    count = len(existing)
    try:
        merged, report = merge(existing, args.har, args.replace_existing)
    except (OSError, ValueError) as e:
        print(f"Could not read the HAR: {e}")
        return 2
    print_report(report, count, len(merged))
    if not report["groups"] and not report["added"]:
        print("\nNothing usable found in that HAR. Check that the lists were opened and scrolled with Persist Logs on.")
        return 1
    if args.dry_run:
        print("\nDry run: nothing written.")
        return 0
    out = Path(args.out) if args.out else cat_path
    if out.exists() and not args.out:
        backup_of(out)
    write_catalog(out, version, merged, make_lists(report["groupings"], old_lists))
    return 0


if __name__ == "__main__":
    sys.exit(main())
