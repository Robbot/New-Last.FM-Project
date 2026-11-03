#!/usr/bin/env python3
"""Merge the artist-owned Polskie Single '85 records into one compilation."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
TITLE = "Polskie Single '85"
VA_ID = 1569
SOURCES = {3234: 792, 3260: 1139, 4101: 876}
NORM_TITLE = "polskie single 85"


def convert(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        va = conn.execute("SELECT name FROM artist WHERE artist_id=?", (VA_ID,)).fetchone()
        if va is None or va["name"] != "Various Artists":
            raise RuntimeError("Various Artists entity does not match")
        album_rows = conn.execute(
            "SELECT album_id,title,artist_id,mbid FROM album WHERE title=?",
            (TITLE,),
        ).fetchall()
        if {(r["album_id"], r["artist_id"]) for r in album_rows} != set(
            SOURCES.items()
        ) or any(r["mbid"] for r in album_rows):
            raise RuntimeError("Album entities have changed; review before converting")

        source_ids = tuple(SOURCES)
        placeholders = ",".join("?" for _ in source_ids)
        scrobbles = conn.execute(
            f"""SELECT id,uts,artist,artist_id,track,track_id FROM scrobble
                 WHERE album_id IN ({placeholders}) ORDER BY id""",
            source_ids,
        ).fetchall()
        if len(scrobbles) != 4 or {
            row["artist_id"] for row in scrobbles
        } != set(SOURCES.values()):
            raise RuntimeError("Source scrobbles have changed; review before converting")

        for old_id, artist_id in SOURCES.items():
            alias = conn.execute(
                "SELECT album_id FROM album_alias WHERE artist_id=? AND norm_title=?",
                (artist_id, NORM_TITLE),
            ).fetchone()
            if alias is None or alias["album_id"] != old_id:
                raise RuntimeError(f"Album alias for {old_id} has changed")
            for table in ("album_tracks", "track"):
                count = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE album_id=?", (old_id,)
                ).fetchone()[0]
                if count:
                    raise RuntimeError(f"Album {old_id} has {table} references")

        target_id = conn.execute(
            "INSERT INTO album (title,artist_id) VALUES (?,?)", (TITLE, VA_ID)
        ).lastrowid
        conn.execute(
            "INSERT INTO album_alias (artist_id,norm_title,album_id) VALUES (?,?,?)",
            (VA_ID, NORM_TITLE, target_id),
        )
        for old_id in SOURCES:
            conn.execute(
                "UPDATE scrobble SET album_id=?, album_artist='Various Artists' WHERE album_id=?",
                (target_id, old_id),
            )
            conn.execute(
                "UPDATE album_alias SET album_id=? WHERE album_id=?",
                (target_id, old_id),
            )
            conn.execute(
                "UPDATE album_art SET album_id=? WHERE album_id=?",
                (target_id, old_id),
            )
            conn.execute("DELETE FROM album WHERE album_id=?", (old_id,))

        after = conn.execute(
            "SELECT id,uts,artist,artist_id,track,track_id FROM scrobble WHERE album_id=? ORDER BY id",
            (target_id,),
        ).fetchall()
        if [tuple(row) for row in scrobbles] != [tuple(row) for row in after]:
            raise RuntimeError("Scrobble identity changed during conversion")
        if conn.execute(
            "SELECT COUNT(*) FROM scrobble WHERE album_id=? AND album_artist!='Various Artists'",
            (target_id,),
        ).fetchone()[0]:
            raise RuntimeError("A scrobble lacks the compilation album artist")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {"compilation_album_id": target_id, "scrobbles": len(after)}
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(convert(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
