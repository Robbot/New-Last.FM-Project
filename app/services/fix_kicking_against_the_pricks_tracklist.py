#!/usr/bin/env python3
"""Remove the '2009 Digital' suffix from Kicking Against the Pricks tracks."""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ALBUM_ID = 3588
ARTIST_ID = 915

# Old track entity: (canonical title, existing canonical track entity)
ROUTES = {
    44060: ("Muddy Water", 48390),
    44061: ("I'm Gonna Kill That Woman", 10709),
    44062: ("Sleeping Annaleah", 48391),
    44063: ("Long Black Veil", 48392),
    44064: ("Hey Joe", 48393),
    44065: ("The Singer", 25755),
    44066: ("All Tomorrow's Parties", 48394),
    44067: ("By the Time I Get to Phoenix", 48395),
    44068: ("The Hammer Song", 22991),
    44069: ("Something's Gotten Hold of My Heart", 48396),
    44070: ("Jesus Met the Woman at the Well", 48397),
    44071: ("The Carnival Is Over", 48398),
}


def fix(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        album = conn.execute(
            "SELECT title,artist_id FROM album WHERE album_id=?", (ALBUM_ID,)
        ).fetchone()
        if album is None or (album["title"], album["artist_id"]) != (
            "Kicking Against the Pricks", ARTIST_ID
        ):
            raise RuntimeError("Album entity does not match")
        count = conn.execute(
            "SELECT COUNT(*) FROM album_tracks WHERE album_id=?", (ALBUM_ID,)
        ).fetchone()[0]
        if count != len(ROUTES):
            raise RuntimeError("Album tracklist has changed")

        for old_id, (title, canonical_id) in ROUTES.items():
            old = conn.execute(
                "SELECT title,artist_id FROM track WHERE track_id=?", (old_id,)
            ).fetchone()
            canonical = conn.execute(
                "SELECT title,artist_id FROM track WHERE track_id=?", (canonical_id,)
            ).fetchone()
            if (old is None or old["artist_id"] != ARTIST_ID or
                    not old["title"].endswith(" - 2009 Digital")):
                raise RuntimeError(f"Unexpected suffix track {old_id}")
            if canonical is None or (canonical["title"], canonical["artist_id"]) != (
                title, ARTIST_ID
            ):
                raise RuntimeError(f"Canonical track mismatch for {old_id}")
            cursor = conn.execute(
                """UPDATE album_tracks SET track=?,track_id=?
                     WHERE album_id=? AND track_id=? AND track=?""",
                (title, canonical_id, ALBUM_ID, old_id, old["title"]),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"Expected one album track for {old_id}")
            conn.execute(
                "UPDATE track_alias SET track_id=? WHERE artist_id=? AND track_id=?",
                (canonical_id, ARTIST_ID, old_id),
            )
            for table in ("scrobble", "album_tracks", "track_alias"):
                refs = conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE track_id=?", (old_id,)
                ).fetchone()[0]
                if refs:
                    raise RuntimeError(f"Old track {old_id} still has {table} references")
            conn.execute("DELETE FROM track WHERE track_id=?", (old_id,))

        mismatches = conn.execute(
            """SELECT COUNT(*) FROM scrobble s WHERE s.album_id=? AND NOT EXISTS (
                 SELECT 1 FROM album_tracks a WHERE a.album_id=s.album_id
                   AND a.track_id=s.track_id AND a.track=s.track)""",
            (ALBUM_ID,),
        ).fetchone()[0]
        if mismatches or conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Album mismatch or foreign key check failed")

        result = {"tracklist_titles_corrected": len(ROUTES), "scrobble_mismatches": mismatches}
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
