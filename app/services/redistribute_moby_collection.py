#!/usr/bin/env python3
"""Move scrobbles from the spurious Moby collection to existing albums.

Run with ``--dry-run`` to preview, or without it to apply the transaction.
"""

import argparse
import sqlite3
from pathlib import Path


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ARTIST_ID = 859
SOURCE_ID = 3569
SOURCE_TITLE = "The Collection of Moby"
PLAY_ID = 581
GO_ID = 580

# Source title: (target album id, canonical title, canonical track id)
ROUTES = {
    "Bodyrock": (PLAY_ID, "Bodyrock", 2444),
    "Downslow": (PLAY_ID, "Down Slow", 2437),
    "Everloving": (PLAY_ID, "Everloving", 2438),
    "Final My Baby": (PLAY_ID, "Find My Baby", 5318),
    "Guitar Flute & String": (PLAY_ID, "Guitar Flute & String", 2440),
    "Honey": (PLAY_ID, "Honey", 2441),
    "If Thing Were Perfect": (PLAY_ID, "If Things Were Perfect", 5320),
    "Inside": (PLAY_ID, "Inside", 5321),
    "James Bond Theme": (GO_ID, "James Bond Theme", 23765),
    "Machelte": (PLAY_ID, "Machete", 2442),
    "My Weakness": (PLAY_ID, "My Weakness", 16741),
    "Natural Blues": (PLAY_ID, "Natural Blues", 16739),
    "Porcelain": (PLAY_ID, "Porcelain", 16736),
    "Why Does My Heart Feel so Bad?": (
        PLAY_ID, "Why Does My Heart Feel so Bad?", 2443
    ),
}
TYPO_TRACK_IDS = {28857: 2437, 28859: 2442, 28860: 5318, 28861: 5320}


def redistribute(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")

        source = conn.execute(
            "SELECT title, artist_id FROM album WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()
        if source is None or (source["title"], source["artist_id"]) != (
            SOURCE_TITLE,
            ARTIST_ID,
        ):
            raise RuntimeError("Source album no longer matches the expected entity")

        rows = conn.execute(
            "SELECT id, track FROM scrobble WHERE album_id=? AND artist_id=? ORDER BY id",
            (SOURCE_ID, ARTIST_ID),
        ).fetchall()
        all_source_count = conn.execute(
            "SELECT COUNT(*) FROM scrobble WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()[0]
        if len(rows) != all_source_count:
            raise RuntimeError("Source album contains scrobbles by another artist")
        unknown = sorted({row["track"] for row in rows} - ROUTES.keys())
        if unknown:
            raise RuntimeError(f"Unmapped source tracks: {unknown}")

        moved = {"Play": 0, "Go - the Very Best of Moby": 0}
        for row in rows:
            target_id, track_title, track_id = ROUTES[row["track"]]
            album = conn.execute(
                "SELECT title, mbid FROM album WHERE album_id=? AND artist_id=?",
                (target_id, ARTIST_ID),
            ).fetchone()
            track = conn.execute(
                """SELECT track_mbid FROM album_tracks
                   WHERE album_id=? AND track_id=? AND track=?""",
                (target_id, track_id, track_title),
            ).fetchone()
            if album is None or track is None:
                raise RuntimeError(f"Missing target album/track: {target_id} / {track_title}")
            conn.execute(
                """UPDATE scrobble
                   SET album=?, album_id=?, album_mbid=?,
                       track=?, track_id=?, track_mbid=?
                   WHERE id=?""",
                (album["title"], target_id, album["mbid"],
                 track_title, track_id, track["track_mbid"], row["id"]),
            )
            moved[album["title"]] += 1

        for typo_id, canonical_id in TYPO_TRACK_IDS.items():
            conn.execute(
                "UPDATE track_alias SET track_id=? WHERE track_id=?",
                (canonical_id, typo_id),
            )
            refs = sum(
                conn.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE track_id=?", (typo_id,)
                ).fetchone()[0]
                for table in ("scrobble", "album_tracks", "track_alias")
            )
            if refs:
                raise RuntimeError(f"Misspelled track {typo_id} still has {refs} references")
            conn.execute("DELETE FROM track WHERE track_id=?", (typo_id,))

        remaining = conn.execute(
            "SELECT COUNT(*) FROM scrobble WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()[0]
        if remaining:
            raise RuntimeError(f"Source album still has {remaining} scrobbles")
        for table in ("album_tracks", "album_art", "album_alias"):
            conn.execute(f"DELETE FROM {table} WHERE album_id=?", (SOURCE_ID,))
        track_refs = conn.execute(
            "SELECT COUNT(*) FROM track WHERE album_id=?", (SOURCE_ID,)
        ).fetchone()[0]
        if track_refs:
            raise RuntimeError(f"Source album still has {track_refs} track references")
        conn.execute("DELETE FROM album WHERE album_id=?", (SOURCE_ID,))

        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")
        result = {"moved": moved, "total": len(rows), "remaining": remaining}
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(redistribute(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
