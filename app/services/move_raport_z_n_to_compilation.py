#!/usr/bin/env python3
"""Move Lady Pank's Raport z N. scrobbles onto Polskie Single '85."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 735
TARGET_ID = 5366
DUPLICATE_ID = 5367
SINGLE_ID = 5329
TRACK_ID = 25802
SCROBBLE_IDS = {169178, 201753}


def move(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        target = conn.execute(
            """SELECT a.title,a.artist_id,ar.name artist_name FROM album a
                 JOIN artist ar ON ar.artist_id=a.artist_id WHERE a.album_id=?""",
            (TARGET_ID,),
        ).fetchone()
        duplicate = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (DUPLICATE_ID,)
        ).fetchone()
        single = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (SINGLE_ID,)
        ).fetchone()
        if (target is None or
            (target["title"], target["artist_name"]) !=
                ("Polskie Single '85", "Various Artists") or
            duplicate is None or
            (duplicate["title"], duplicate["artist_id"]) !=
                ("Polskie Single '85", ARTIST_ID) or
            single is None or
            (single["title"], single["artist_id"]) !=
                ("Raport z N.", ARTIST_ID)):
            raise RuntimeError("Album entities have changed; review before moving")

        rows = conn.execute(
            """SELECT id,artist,artist_id,album_id,track,track_id,uts
                 FROM scrobble WHERE artist_id=? AND track_id=? ORDER BY id""",
            (ARTIST_ID, TRACK_ID),
        ).fetchall()
        if {r["id"] for r in rows} != SCROBBLE_IDS or any(
            r["artist"] != "Lady Pank" or r["track"] != "Raport z N." or
            r["album_id"] not in (SINGLE_ID, DUPLICATE_ID) for r in rows
        ):
            raise RuntimeError("Raport z N. scrobbles have changed")

        conn.execute(
            """UPDATE scrobble
                 SET album=?,album_id=?,album_artist='Various Artists',
                     album_mbid=NULL WHERE id IN (?,?)""",
            ("Polskie Single '85", TARGET_ID, *sorted(SCROBBLE_IDS)),
        )
        album_alias = conn.execute(
            "SELECT album_id FROM album_alias WHERE artist_id=? AND norm_title=?",
            (ARTIST_ID, "polskie single 85"),
        ).fetchone()
        if album_alias is None or album_alias["album_id"] != DUPLICATE_ID:
            raise RuntimeError("Lady Pank album alias has changed")
        conn.execute(
            "UPDATE album_alias SET album_id=? WHERE album_id=?",
            (TARGET_ID, DUPLICATE_ID),
        )
        conn.execute(
            "UPDATE album_art SET album_id=? WHERE album_id=?",
            (TARGET_ID, DUPLICATE_ID),
        )
        for table in ("scrobble", "album_tracks", "track", "album_alias", "album_art"):
            if conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE album_id=?", (DUPLICATE_ID,)
            ).fetchone()[0]:
                raise RuntimeError(f"Duplicate album still has {table} references")
        conn.execute("DELETE FROM album WHERE album_id=?", (DUPLICATE_ID,))

        after = conn.execute(
            "SELECT id,artist,artist_id,track,track_id,uts FROM scrobble WHERE id IN (?,?) ORDER BY id",
            tuple(sorted(SCROBBLE_IDS)),
        ).fetchall()
        if [tuple(r[k] for k in ("id", "artist", "artist_id", "track", "track_id", "uts"))
                for r in rows] != [tuple(r) for r in after]:
            raise RuntimeError("Scrobble identity changed")
        if conn.execute(
            """SELECT COUNT(*) FROM scrobble WHERE id IN (?,?) AND
                 (album_id!=? OR album_artist!='Various Artists')""",
            (*sorted(SCROBBLE_IDS), TARGET_ID),
        ).fetchone()[0]:
            raise RuntimeError("Compilation association failed")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {"moved_scrobbles": len(rows), "compilation_album_id": TARGET_ID,
                  "duplicate_album_deleted": True}
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(move(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
