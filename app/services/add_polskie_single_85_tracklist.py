#!/usr/bin/env python3
"""Populate the 14-track Various Artists compilation Polskie Single '85."""

import argparse
import sqlite3
from pathlib import Path

from app.db.entities import Resolver
from app.db.connections import _normalize_track_name_for_matching


DB_PATH = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"
ALBUM_ID = 5366
TITLE = "Polskie Single '85"
VA_ID = 1569
NORM_ALBUM = "polskie single 85"

# Disc number, displayed track title, supplied artist name, canonical artist,
# existing track id (None means create the title as a new track entity).
TRACKS = [
    (1, "Raport z N.", "Lady Pank", "Lady Pank", 25802),
    (2, "Runął już ostatni mur", "Tilt", "Tilt", 980),
    (3, "I znowu ktoś przestawił kamienie", "Variete", "Variété", 3796),
    (4, "Noc Szatana", "KAT", "Kat", None),
    (5, "Twoja ofensywa", "Instytucja", "Instytucja", None),
    (6, "Przed nami wielka przestrzeń", "Daab", "Daab", None),
    (7, "Pocztówka z wakacji", "Papa Dance", "Papa Dance", 24070),
    (8, "Misiowie puszyści", "Siekiera", "Siekiera", None),
    (9, "Przez auta szybę", "Randez-Vous", "Randez-Vous", None),
    (10, "Unikajzdjęć", "Aya RL", "Aya RL", 3236),
    (11, "Sybilla (Może własnie Sybilla)", "Madame", "Madame", 22745),
    (12, "Au, sza la la la", "Shakin' Dudi", "Shakin' Dudi", 23458),
    (13, "Chałupy Welcome to", "Zbigniew Wodecki", "Zbigniew Wodecki", 11464),
    (14, "Mój jest ten kawałek podłogi", "Mr. Zoob", "Mr. Zoob", 30060),
]


def add_tracklist(dry_run: bool = False) -> dict:
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        resolver = Resolver(conn)

        album = conn.execute(
            "SELECT title,artist_id,mbid FROM album WHERE album_id=?", (ALBUM_ID,)
        ).fetchone()
        if album is None or (album["title"], album["artist_id"]) != (TITLE, VA_ID):
            raise RuntimeError("Compilation album entity does not match")
        if conn.execute(
            "SELECT COUNT(*) FROM album_tracks WHERE album_id=?", (ALBUM_ID,)
        ).fetchone()[0]:
            raise RuntimeError("Album already has a tracklist; review before adding")

        created_artists = 0
        created_tracks = 0
        for number, title, supplied_artist, canonical_artist, known_track_id in TRACKS:
            existing_artist = conn.execute(
                "SELECT artist_id FROM artist WHERE name=?", (canonical_artist,)
            ).fetchone()
            artist_id = resolver.resolve_artist_id(canonical_artist)
            if existing_artist is None:
                created_artists += 1
            if resolver.resolve_artist_id(supplied_artist) != artist_id:
                raise RuntimeError(f"Artist spelling does not resolve: {supplied_artist}")

            if known_track_id is not None:
                track = conn.execute(
                    "SELECT title,artist_id FROM track WHERE track_id=?",
                    (known_track_id,),
                ).fetchone()
                if track is None or track["artist_id"] != artist_id:
                    raise RuntimeError(f"Known track is missing or owned by another artist: {title}")
                track_id = known_track_id
                norm_title = _normalize_track_name_for_matching(title)
                alias = conn.execute(
                    "SELECT track_id FROM track_alias WHERE artist_id=? AND norm_title=?",
                    (artist_id, norm_title),
                ).fetchone()
                if alias is not None and alias["track_id"] != track_id:
                    raise RuntimeError(f"Conflicting track alias: {supplied_artist} / {title}")
                conn.execute(
                    "INSERT OR IGNORE INTO track_alias (artist_id,norm_title,track_id) VALUES (?,?,?)",
                    (artist_id, norm_title, track_id),
                )
            else:
                existing = conn.execute(
                    "SELECT track_id FROM track_alias WHERE artist_id=? AND norm_title=?",
                    (artist_id, _normalize_track_name_for_matching(title)),
                ).fetchone()
                track_id = resolver.resolve_track_id(artist_id, title)
                if existing is None:
                    created_tracks += 1

            conn.execute(
                """INSERT INTO album_tracks
                     (artist,album,track,track_number,track_mbid,album_mbid,
                      artist_id,album_id,track_id)
                     VALUES (?,?,?,?,?,?,?,?,?)""",
                (canonical_artist, TITLE, title, number, None, album["mbid"],
                 artist_id, ALBUM_ID, track_id),
            )
            alias = conn.execute(
                "SELECT album_id FROM album_alias WHERE artist_id=? AND norm_title=?",
                (artist_id, NORM_ALBUM),
            ).fetchone()
            if alias is not None and alias["album_id"] != ALBUM_ID:
                raise RuntimeError(f"Artist album alias points elsewhere: {canonical_artist}")
            conn.execute(
                "INSERT OR IGNORE INTO album_alias (artist_id,norm_title,album_id) VALUES (?,?,?)",
                (artist_id, NORM_ALBUM, ALBUM_ID),
            )

        rows = conn.execute(
            """SELECT track_number,track,artist,artist_id,track_id FROM album_tracks
                 WHERE album_id=? ORDER BY track_number""",
            (ALBUM_ID,),
        ).fetchall()
        if len(rows) != len(TRACKS) or [r["track_number"] for r in rows] != list(
            range(1, len(TRACKS) + 1)
        ):
            raise RuntimeError("Tracklist is incomplete or out of order")
        if conn.execute(
            "SELECT COUNT(*) FROM scrobble WHERE album_id=? AND album_artist!='Various Artists'",
            (ALBUM_ID,),
        ).fetchone()[0]:
            raise RuntimeError("Compilation scrobbles have the wrong album artist")
        if conn.execute("PRAGMA foreign_key_check").fetchone():
            raise RuntimeError("Foreign key check failed")

        result = {"tracks_added": len(rows), "artists_created": created_artists,
                  "tracks_created": created_tracks, "album_artist": "Various Artists"}
        if dry_run:
            conn.rollback()
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    print(add_tracklist(dry_run=args.dry_run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
