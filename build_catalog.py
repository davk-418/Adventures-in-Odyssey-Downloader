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

What it reads from the HAR (JSON responses only; keep AIO_Downloader_V7.py in the same folder):
  * Album pages            -> album number, title, cover, order of the episodes (so track numbers)
  * Special collections    -> Family Portraits, Truth Chronicles, ... (albums with a non-numeric album number)
  * Club season lists      -> Club season number; each episode keeps its own cover
  * "Episodes 751 to 800"  -> episode numbers and files, for episodes whose album page was not captured
Tokens, PINs and e-mail addresses in the HAR are never read into the catalog. Delete the HAR afterwards:
it contains your login.
"""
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

DEFAULT_VERSION = 2
SHORT_NAME = re.compile(r"^#\s*(\d{1,4})([a-z]?)\s*:\s*")
GROUP_PREFIX = re.compile(r"^#\s*[\d.]+\s*:\s*")
CLUB_NAME = re.compile(r"season\s*(\d+)", re.I)


def app_dir():
    return Path(__file__).resolve().parent


def clean(text):
    return re.sub(r"\s+", " ", text or "").strip()


def encode_url(url):
    """Percent-encode spaces etc. in the path (the catalog stores 'content%20grouping')."""
    if not url:
        return ""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, quote(p.path, safe="/%:@!$&'()*+,;=-._~"), p.query, p.fragment))


# ——— Reading the HAR ——————————————————————————————————————————————————————
def json_bodies(har_path):
    har = json.loads(Path(har_path).read_text(encoding="utf-8"))
    for entry in har.get("log", {}).get("entries", []):
        content = entry.get("response", {}).get("content", {})
        text = content.get("text")
        if not text:
            continue
        if content.get("encoding") == "base64":
            try:
                text = base64.b64decode(text).decode("utf-8", errors="replace")
            except Exception:
                continue
        try:
            yield entry.get("request", {}).get("url", ""), json.loads(text)
        except ValueError:
            continue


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
    from AIO_Downloader_V7 import split_club_seasons as split
    return split(episodes)


def classify(g):
    """-> (kind, number, title). kind: album, special, club_season, episodes or ignore."""
    gtype = (g.get("type") or "").strip()
    name = clean(g.get("name"))
    number = str(g.get("album_number") or "").strip()
    if gtype == "Episode Home":
        return "episodes", None, name
    m = CLUB_NAME.search(name)
    if m and re.search(r"club\s+season", name, re.I):          # also the "#68 \u00bd: Club Season 7" half albums
        return "club_season", int(m.group(1)), None
    if gtype == "Album":
        title = GROUP_PREFIX.sub("", name)
        if re.fullmatch(r"\d+", number):
            return "album", int(number), title
        return "special", None, title
    m = CLUB_NAME.search(name)
    if m and gtype != "Collection":
        return "club_season", int(m.group(1)), None
    return "ignore", None, name


# ——— Turning API items into catalog records ———————————————————————————————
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
    recs = [r for r in (make_record(it) for it in g["contentList"]) if r]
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
    for i, r in enumerate(recs, 1):
        r["cover"] = r["cover_medium"] if kind == "club_season" else (cover or r["cover_medium"])
        r["collection"] = OrderedDict(
            kind=kind, number=number, title=title, track=i, track_total=len(recs),
            main_track=(mains.index(r) + 1) if r in mains else None, main_track_total=len(mains))
    return recs


# ——— Merging ———————————————————————————————————————————————————————————————
def merge(existing, har_path, replace_existing=False):
    by_id = {e["id"]: e for e in existing}
    paths = {e["audio_path"]: e for e in existing}
    report = {"added": [], "updated": [], "no_collection": [], "ignored": [], "warnings": [], "groups": 0}
    groupings = OrderedDict()
    for _url, data in json_bodies(har_path):
        for g in find_groupings(data):
            old = groupings.get(g["id"])
            if old is None or len(g["contentList"]) > len(old["contentList"]):
                groupings[g["id"]] = g              # a grouping seen on several pages: keep the fullest copy

    before = {e["id"]: (e.get("collection"), e.get("cover")) for e in existing}
    new_records, seen_ids, touched = [], set(), {}
    episode_homes = []
    for g in groupings.values():
        kind, number, title = classify(g)
        if kind == "ignore":
            report["ignored"].append(f"{g.get('type') or '?'}: {clean(g.get('name'))} ({len(g['contentList'])} items)")
            continue
        if kind == "episodes":
            episode_homes.append(g)
            continue
        report["groups"] += 1
        records = build_group_records(g, kind, number, title)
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
                # a Club season episode stays in its season, whatever album or list also shows it
                keep = (old.get("collection") or {}).get("kind") == "club_season" and kind != "club_season"
                kept = {k: old.get(k) for k in ("collection", "cover")} if keep else {}
                if replace_existing:
                    old.clear()
                    old.update(rec)
                    old.update(kept)
                    touched[rec["id"]] = old
                elif not keep:
                    old.update(collection=rec["collection"], cover=rec["cover"])
                    touched[rec["id"]] = old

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

    merged = existing + new_records
    split_club_seasons(merged)
    report["updated"] = [e for i, e in touched.items()           # compared after seasons are joined up again
                         if i in before and (replace_existing or before[i] != (e.get("collection"), e.get("cover")))]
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
        print(f"    + {num:7s} {r['title']}  [{where}]")
    if len(report["added"]) > 40:
        print(f"    ... and {len(report['added']) - 40} more")
    if report["no_collection"]:
        print(f"\n  {len(report['no_collection'])} new episode(s) came only from the numbered episode lists, so they have no "
              "album or season yet.\n  Open their album page in the app, export again, and run this again to fill that in.")
    if report["ignored"]:
        print("\n  Skipped lists (not albums, seasons or episode lists):")
        for line in report["ignored"][:15]:
            print("    - " + line)
    for w in report["warnings"]:
        print("  WARNING: " + w)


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
    version = DEFAULT_VERSION
    existing = []
    if cat_path.exists():
        try:
            data = json.loads(cat_path.read_text(encoding="utf-8"))
            existing, version = data.get("episodes", []), data.get("version") or DEFAULT_VERSION
        except (OSError, ValueError) as e:
            print(f"Could not read {cat_path}: {e}")
            return 2
    else:
        print(f"No catalog at {cat_path}; building a new one from the HAR.")
    try:
        merged, report = merge(existing, args.har, args.replace_existing)
    except (OSError, ValueError) as e:
        print(f"Could not read the HAR: {e}")
        return 2
    print_report(report, len(existing), len(merged))
    if not report["groups"] and not report["added"]:
        print("\nNothing usable found in that HAR. Check that the lists were opened and scrolled with Persist Logs on.")
        return 1
    if args.dry_run:
        print("\nDry run: nothing written.")
        return 0
    out = Path(args.out) if args.out else cat_path
    if out.exists() and not args.out:
        backup = out.with_name(f"{out.stem}.{datetime.now():%Y%m%d-%H%M%S}.bak{out.suffix}")
        shutil.copyfile(out, backup)
        print(f"\nBackup: {backup.name}")
    payload = OrderedDict(version=version, generated=f"{date.today():%Y-%m-%d}", count=len(merged), episodes=merged)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out)
    print(f"Wrote {out} ({len(merged)} items).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
