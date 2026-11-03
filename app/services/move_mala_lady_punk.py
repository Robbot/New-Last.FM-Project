#!/usr/bin/env python3
"""Move Mała Lady Punk to The Best Of and remove the empty Minus 10 w Rio."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 735
SOURCE_ID = 5328
TARGET_ID = 1094
SCROBBLE_ID = 169167
TRACK_ID = 7206


def move(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        source = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()
        target = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (TARGET_ID,)
        ).fetchone()
        if source is None or (source["title"], source["artist_id"]) != (
            "Minus 10 w Rio", ARTIST_ID
        ) or target is None or (target["title"], target["artist_id"]) != (
            "The Best Of", ARTIST_ID
        ):
            raise RuntimeError("Source or destination album entity has changed")

        rows = conn.execute(
            "SELECT id,artist,artist_id,track,track_id,uts FROM scrobble WHERE album_id=?",
            (SOURCE_ID,),
        ).fetchall()
        if len(rows) != 1 or (
            rows[0]["id"], rows[0]["artist"], rows[0]["artist_id"],
            rows[0]["track"], rows[0]["track_id"]
        ) != (SCROBBLE_ID, "Lady Pank", ARTIST_ID, "Mała Lady Punk", TRACK_ID):
            raise RuntimeError("Source scrobbles have changed")
        target_plays = conn.execute(
            """SELECT DISTINCT album_mbid FROM scrobble WHERE album_id=? AND track_id=?
                 AND album_mbid IS NOT NULL AND album_mbid!=''""",
            (TARGET_ID, TRACK_ID),
        ).fetchall()
        if len(target_plays) != 1:
            raise RuntimeError("Destination recording or album MBID is unclear")

        conn.execute(
            """UPDATE scrobble SET album='The Best Of',album_id=?,album_mbid=?
                 WHERE id=?""",
            (TARGET_ID, target_plays[0]["album_mbid"], SCROBBLE_ID),
        )
        if conn.execute(
            "SELECT COUNT(*) FROM scrobble WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()[0]:
            raise RuntimeError("Source album still has scrobbles")

        for table in ("album_tracks", "album_art", "album_alias"):
            conn.execute(f"DELETE FROM {table} WHERE album_id=?", (SOURCE_ID,))
        if conn.execute(
            "SELECT COUNT(*) FROM track WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()[0]:
            raise RuntimeError("Source album still has track entities")
        conn.execute("DELETE FROM album WHERE album_id=?", (SOURCE_ID,))

        after = conn.execute(
            """SELECT album,album_id,artist,artist_id,track,track_id,uts
                 FROM scrobble WHERE id=?""",
            (SCROBBLE_ID,),
        ).fetchone()
        if after is None or tuple(after) != (
            "The Best Of", TARGET_ID, "Lady Pank", ARTIST_ID,
            "Mała Lady Punk", TRACK_ID, rows[0]["uts"]
        ):
            raise RuntimeError("Moved scrobble does not match expected identity")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {"moved_scrobbles": 1, "target_album_id": TARGET_ID,
                  "source_album_deleted": True}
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
