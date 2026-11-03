#!/usr/bin/env python3
"""Move Rysunkowa postać to its Lady Pank album and remove Raport z N."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 735
SOURCE_ID = 5329
TARGET_ID = 851
SCROBBLE_ID = 169179
TRACK_ID = 5290
TARGET_TITLE = "O dwóch takich, co ukradli księżyc"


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
            "Raport z N.", ARTIST_ID
        ) or target is None or (target["title"], target["artist_id"]) != (
            TARGET_TITLE, ARTIST_ID
        ):
            raise RuntimeError("Source or destination album entity has changed")

        rows = conn.execute(
            "SELECT id,artist,artist_id,track,track_id,uts FROM scrobble WHERE album_id=?",
            (SOURCE_ID,),
        ).fetchall()
        if len(rows) != 1 or (
            rows[0]["id"], rows[0]["artist"], rows[0]["artist_id"],
            rows[0]["track"], rows[0]["track_id"]
        ) != (SCROBBLE_ID, "Lady Pank", ARTIST_ID, "Rysunkowa postać", TRACK_ID):
            raise RuntimeError("Source scrobbles have changed")

        tracklist = conn.execute(
            """SELECT track_mbid FROM album_tracks
                 WHERE album_id=? AND track_id=? AND track=?""",
            (TARGET_ID, TRACK_ID, "Rysunkowa postać"),
        ).fetchone()
        mbids = conn.execute(
            """SELECT DISTINCT album_mbid FROM scrobble WHERE album_id=?
                 AND album_mbid IS NOT NULL AND album_mbid!=''""",
            (TARGET_ID,),
        ).fetchall()
        if tracklist is None or len(mbids) != 1:
            raise RuntimeError("Destination track or album MBID is unclear")

        conn.execute(
            """UPDATE scrobble SET album=?,album_id=?,album_mbid=?,track_mbid=?
                 WHERE id=?""",
            (TARGET_TITLE, TARGET_ID, mbids[0]["album_mbid"],
             tracklist["track_mbid"], SCROBBLE_ID),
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
            TARGET_TITLE, TARGET_ID, "Lady Pank", ARTIST_ID,
            "Rysunkowa postać", TRACK_ID, rows[0]["uts"]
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
