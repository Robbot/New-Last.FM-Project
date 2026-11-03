#!/usr/bin/env python3
"""Move two Bryan Adams scrobbles to their studio albums and remove the compilation."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 204
SOURCE_ID = 3571
ROUTES = {
    168725: ("Run to You", 4339, 947, "Reckless"),
    194958: ("Cuts Like a Knife", 26237, 3385, "Cuts Like a Knife"),
}


def move_and_delete(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        source = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()
        if source is None or (source["title"], source["artist_id"]) != (
            "So Far so Good", ARTIST_ID
        ):
            raise RuntimeError("Source album entity does not match")
        rows = conn.execute(
            "SELECT id,artist_id,track,track_id,uts FROM scrobble WHERE album_id=?",
            (SOURCE_ID,),
        ).fetchall()
        if {row["id"] for row in rows} != ROUTES.keys():
            raise RuntimeError("Source scrobbles have changed; review before moving")

        moved = {}
        for row in rows:
            title, track_id, album_id, album_title = ROUTES[row["id"]]
            if (row["artist_id"], row["track"], row["track_id"]) != (
                ARTIST_ID, title, track_id
            ):
                raise RuntimeError(f"Unexpected source scrobble {row['id']}")
            target = conn.execute(
                "SELECT title,artist_id FROM album WHERE album_id=?", (album_id,)
            ).fetchone()
            tracklist = conn.execute(
                """SELECT track_mbid FROM album_tracks
                     WHERE album_id=? AND track_id=? AND track=?""",
                (album_id, track_id, title),
            ).fetchone()
            mbids = conn.execute(
                """SELECT DISTINCT album_mbid FROM scrobble
                     WHERE album_id=? AND album_mbid IS NOT NULL AND album_mbid!=''""",
                (album_id,),
            ).fetchall()
            if (target is None or (target["title"], target["artist_id"]) !=
                    (album_title, ARTIST_ID) or tracklist is None or len(mbids) != 1):
                raise RuntimeError(f"Target album/track metadata unclear for {title}")
            conn.execute(
                """UPDATE scrobble SET album=?,album_id=?,album_mbid=?,track_mbid=?
                     WHERE id=?""",
                (album_title, album_id, mbids[0]["album_mbid"],
                 tracklist["track_mbid"], row["id"]),
            )
            moved[title] = album_title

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
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {"moved": moved, "source_album_deleted": True}
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(move_and_delete(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
