#!/usr/bin/env python3
"""Merge guest-credit Peeping Tom scrobbles into the album's canonical tracks."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 977
ALBUM_ID = 1146

# Imported guest-credit track id: (album track id, album track title)
FEATURED_ROUTES = {
    25859: (5584, "Five Seconds"),
    25860: (5585, "Mojo"),
    25861: (5586, "Don't Even Trip"),
    25862: (5587, "Getaway"),
    25863: (5588, "Your Neighborhood Spaceman"),
    25864: (5589, "Kill the DJ"),
    25865: (14932, "Caipirinha"),
    25866: (14933, "Celebrity Death Match"),
    25867: (14934, "How U Feelin?"),
    25868: (9603, "Sucker"),
    25869: (14935, "We're Not Alone (Remix)"),
}


def _count(conn: sqlite3.Connection, table: str, column: str, value: int) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM {table} WHERE {column}=?", (value,)
    ).fetchone()[0]


def fix(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        album = conn.execute(
            "SELECT title, artist_id FROM album WHERE album_id=?", (ALBUM_ID,)
        ).fetchone()
        if album is None or (album["title"], album["artist_id"]) != (
            "Peeping Tom", ARTIST_ID
        ):
            raise RuntimeError("Peeping Tom album entity does not match")

        before_count = _count(conn, "scrobble", "album_id", ALBUM_ID)
        featured_count = 0
        for old_id, (canonical_id, title) in FEATURED_ROUTES.items():
            old = conn.execute(
                "SELECT title, artist_id FROM track WHERE track_id=?", (old_id,)
            ).fetchone()
            canonical = conn.execute(
                "SELECT artist_id FROM track WHERE track_id=?", (canonical_id,)
            ).fetchone()
            album_track = conn.execute(
                "SELECT track FROM album_tracks WHERE album_id=? AND track_id=?",
                (ALBUM_ID, canonical_id),
            ).fetchone()
            if old is None or old["artist_id"] != ARTIST_ID:
                raise RuntimeError(f"Unexpected guest-credit track entity: {old_id}")
            if canonical is None or canonical["artist_id"] != ARTIST_ID:
                raise RuntimeError(f"Missing canonical track: {canonical_id}")
            expected_title = "We're Not Alone" if canonical_id == 14935 else title
            if album_track is None or album_track["track"] != expected_title:
                raise RuntimeError(f"Unexpected album track: {canonical_id}")

            cursor = conn.execute(
                """UPDATE scrobble SET track=?, track_id=?
                   WHERE album_id=? AND artist_id=? AND track_id=? AND track=?""",
                (title, canonical_id, ALBUM_ID, ARTIST_ID, old_id, old["title"]),
            )
            featured_count += cursor.rowcount
            if _count(conn, "scrobble", "track_id", old_id):
                raise RuntimeError(f"Guest-credit track {old_id} still has scrobbles")

            conn.execute(
                "UPDATE track_alias SET track_id=? WHERE artist_id=? AND track_id=?",
                (canonical_id, ARTIST_ID, old_id),
            )
            if _count(conn, "album_tracks", "track_id", old_id) or _count(
                conn, "track_alias", "track_id", old_id
            ):
                raise RuntimeError(f"Guest-credit track {old_id} still has references")
            conn.execute("DELETE FROM track WHERE track_id=?", (old_id,))

        # The album's closing track is the remix, including its three short-title
        # scrobbles. Keep the old short title as an alias for future imports.
        closing = conn.execute(
            "SELECT title FROM track WHERE track_id=14935 AND artist_id=?",
            (ARTIST_ID,),
        ).fetchone()
        if closing is None or closing["title"] != "We're Not Alone":
            raise RuntimeError("Unexpected closing track entity")
        cursor = conn.execute(
            """UPDATE scrobble SET track=?
               WHERE album_id=? AND artist_id=? AND track_id=14935
                 AND track=?""",
            ("We're Not Alone (Remix)", ALBUM_ID, ARTIST_ID, "We're Not Alone"),
        )
        short_title_count = cursor.rowcount
        conn.execute(
            "UPDATE album_tracks SET track=? WHERE album_id=? AND track_id=14935",
            ("We're Not Alone (Remix)", ALBUM_ID),
        )
        conn.execute(
            "UPDATE track SET title=? WHERE track_id=14935",
            ("We're Not Alone (Remix)",),
        )
        for norm_title in ("we're not alone (remix)", "were not alone remix"):
            conn.execute(
                "INSERT OR REPLACE INTO track_alias (artist_id,norm_title,track_id) VALUES (?,?,?)",
                (ARTIST_ID, norm_title, 14935),
            )

        after_count = _count(conn, "scrobble", "album_id", ALBUM_ID)
        mismatches = conn.execute(
            """SELECT COUNT(*) FROM scrobble s
                 WHERE s.album_id=? AND NOT EXISTS (
                   SELECT 1 FROM album_tracks a
                    WHERE a.album_id=s.album_id AND a.track_id=s.track_id
                      AND a.track=s.track)""",
            (ALBUM_ID,),
        ).fetchone()[0]
        if before_count != after_count or mismatches:
            raise RuntimeError("Album count changed or scrobbles still disagree with tracklist")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {
            "featured_titles_merged": featured_count,
            "closing_short_titles_corrected": short_title_count,
            "album_scrobbles": after_count,
            "tracklist_mismatches": mismatches,
        }
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(fix(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
