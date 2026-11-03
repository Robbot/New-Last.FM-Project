#!/usr/bin/env python3
"""Fold ASCII-only Polish entity variants into their diacritic canonicals.

The migration is deliberately narrow: a group must contain both a title/name
with a Polish letter and an ASCII-only spelling under the same owning artist.
It fixes artists, albums, tracks, aliases, track lists, caches, and scrobbles in
one transaction.  Re-running it is an idempotent no-op.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import unicodedata
from collections import defaultdict
from pathlib import Path

from app.db.connections import (
    POLISH_DIACRITICS,
    _fold_polish_diacritics,
    _normalize_for_matching,
    _normalize_track_name_for_matching,
)


DEFAULT_DB = Path(__file__).resolve().parents[2] / "files" / "lastfmstats.sqlite"


def _key(value: str) -> str:
    value = _fold_polish_diacritics(value).lower()
    value = unicodedata.normalize("NFKD", value)
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", value).strip()


def _has_polish(value: str) -> bool:
    return any(ch in POLISH_DIACRITICS for ch in value)


def _count(conn: sqlite3.Connection, sql: str, params=()) -> int:
    return conn.execute(sql, params).fetchone()[0]


def _mixed_groups(rows, owner_key: str, title_key: str):
    groups = defaultdict(list)
    for row in rows:
        groups[(row[owner_key], _key(row[title_key]))].append(row)
    return [
        group
        for (_owner, key), group in groups.items()
        if key
        and len(group) > 1
        and any(_has_polish(row[title_key]) for row in group)
        and any(not _has_polish(row[title_key]) for row in group)
    ]


def _pick_track(conn: sqlite3.Connection, group) -> sqlite3.Row:
    candidates = [row for row in group if _has_polish(row["title"])]
    return max(
        candidates,
        key=lambda row: (
            _count(conn, "SELECT COUNT(*) FROM scrobble WHERE track_id=?", (row["track_id"],)),
            _count(conn, "SELECT COUNT(*) FROM album_tracks WHERE track_id=?", (row["track_id"],)),
            bool(row["mbid"]),
            -row["track_id"],
        ),
    )


def _pick_album(conn: sqlite3.Connection, group) -> sqlite3.Row:
    candidates = [row for row in group if _has_polish(row["title"])]
    return max(
        candidates,
        key=lambda row: (
            _count(conn, "SELECT COUNT(*) FROM scrobble WHERE album_id=?", (row["album_id"],)),
            _count(conn, "SELECT COUNT(*) FROM album_tracks WHERE album_id=?", (row["album_id"],)),
            bool(row["mbid"]),
            -row["album_id"],
        ),
    )


def _merge_empty_artist_shells(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT artist_id,name,mbid FROM artist").fetchall()
    # Artist grouping is name-only; rebuild it without an owner dimension.
    by_name = defaultdict(list)
    for row in rows:
        by_name[_key(row["name"])].append(row)
    groups = [
        group for key, group in by_name.items()
        if key and len(group) > 1
        and any(_has_polish(row["name"]) for row in group)
        and any(not _has_polish(row["name"]) for row in group)
    ]

    merged = aliases = skipped = 0
    for group in groups:
        canonical = max(
            (row for row in group if _has_polish(row["name"])),
            key=lambda row: (
                _count(conn, "SELECT COUNT(*) FROM scrobble WHERE artist_id=?", (row["artist_id"],)),
                bool(row["mbid"]),
                -row["artist_id"],
            ),
        )
        for orphan in group:
            if orphan["artist_id"] == canonical["artist_id"]:
                continue
            refs = sum(
                _count(conn, f"SELECT COUNT(*) FROM {table} WHERE artist_id=?", (orphan["artist_id"],))
                for table in ("scrobble", "album", "track", "album_alias", "track_alias", "album_tracks")
            )
            if refs:
                skipped += 1
                continue
            aliases += conn.execute(
                "UPDATE artist_alias SET artist_id=? WHERE artist_id=?",
                (canonical["artist_id"], orphan["artist_id"]),
            ).rowcount
            merged += conn.execute(
                "DELETE FROM artist WHERE artist_id=?", (orphan["artist_id"],)
            ).rowcount
    return {"artist_shells_merged": merged, "artist_aliases_moved": aliases, "artist_shells_skipped": skipped}


def _merge_albums(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT album_id,title,artist_id,mbid FROM album").fetchall()
    groups = _mixed_groups(rows, "artist_id", "title")
    totals = defaultdict(int)

    for group in groups:
        canonical = _pick_album(conn, group)
        cid, ctitle = canonical["album_id"], canonical["title"]
        target_mbid = canonical["mbid"]
        if not target_mbid:
            row = conn.execute(
                """SELECT album_mbid FROM scrobble
                   WHERE album_id=? AND album_mbid IS NOT NULL LIMIT 1""",
                (cid,),
            ).fetchone()
            target_mbid = row[0] if row else None

        for orphan in group:
            oid = orphan["album_id"]
            if oid == cid:
                continue
            totals["album_scrobbles_moved"] += conn.execute(
                """UPDATE scrobble SET album=?, album_id=?,
                          album_mbid=COALESCE(?,album_mbid)
                   WHERE album_id=?""",
                (ctitle, cid, target_mbid, oid),
            ).rowcount

            for row in conn.execute(
                "SELECT rowid,* FROM album_tracks WHERE album_id=?", (oid,)
            ).fetchall():
                collision = conn.execute(
                    """SELECT 1 FROM album_tracks
                       WHERE artist=? AND album=? AND track=?""",
                    (row["artist"], ctitle, row["track"]),
                ).fetchone()
                if collision:
                    totals["album_tracklist_duplicates_removed"] += conn.execute(
                        "DELETE FROM album_tracks WHERE rowid=?", (row["rowid"],)
                    ).rowcount
                else:
                    totals["album_tracklist_rows_moved"] += conn.execute(
                        "UPDATE album_tracks SET album=?,album_id=? WHERE rowid=?",
                        (ctitle, cid, row["rowid"]),
                    ).rowcount

            if _count(conn, "SELECT COUNT(*) FROM album_art WHERE album_id=?", (cid,)):
                totals["album_art_duplicates_removed"] += conn.execute(
                    "DELETE FROM album_art WHERE album_id=?", (oid,)
                ).rowcount
            else:
                totals["album_art_rows_moved"] += conn.execute(
                    "UPDATE album_art SET album=?,album_id=? WHERE album_id=?",
                    (ctitle, cid, oid),
                ).rowcount

            totals["album_aliases_dropped"] += conn.execute(
                """DELETE FROM album_alias WHERE album_id=? AND norm_title IN
                   (SELECT norm_title FROM album_alias WHERE album_id=?)""",
                (oid, cid),
            ).rowcount
            totals["album_aliases_moved"] += conn.execute(
                "UPDATE album_alias SET album_id=? WHERE album_id=?", (cid, oid)
            ).rowcount
            totals["track_album_refs_moved"] += conn.execute(
                "UPDATE track SET album_id=? WHERE album_id=?", (cid, oid)
            ).rowcount
            totals["album_entities_deleted"] += conn.execute(
                "DELETE FROM album WHERE album_id=?", (oid,)
            ).rowcount

        conn.execute(
            "INSERT OR IGNORE INTO album_alias(artist_id,norm_title,album_id) VALUES(?,?,?)",
            (canonical["artist_id"], _normalize_for_matching(ctitle), cid),
        )
    totals["album_groups"] = len(groups)
    return dict(totals)


def _merge_tracks(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT track_id,title,artist_id,mbid FROM track").fetchall()
    groups = _mixed_groups(rows, "artist_id", "title")
    totals = defaultdict(int)

    for group in groups:
        canonical = _pick_track(conn, group)
        cid, ctitle = canonical["track_id"], canonical["title"]
        orphan_ids = [row["track_id"] for row in group if row["track_id"] != cid]
        placeholders = ",".join("?" * len(orphan_ids))

        totals["scrobble_duplicates_removed"] += conn.execute(
            f"""DELETE FROM scrobble WHERE track_id IN ({placeholders})
                 AND EXISTS (
                    SELECT 1 FROM scrobble target
                    WHERE target.id != scrobble.id
                      AND target.artist=scrobble.artist
                      AND target.uts=scrobble.uts
                      AND (target.track_id=? OR target.track=?)
                 )""",
            (*orphan_ids, cid, ctitle),
        ).rowcount
        totals["track_scrobbles_moved"] += conn.execute(
            f"UPDATE scrobble SET track=?,track_id=? WHERE track_id IN ({placeholders})",
            (ctitle, cid, *orphan_ids),
        ).rowcount

        for oid in orphan_ids:
            for row in conn.execute(
                "SELECT rowid,* FROM album_tracks WHERE track_id=?", (oid,)
            ).fetchall():
                collision = conn.execute(
                    """SELECT 1 FROM album_tracks
                       WHERE artist=? AND album=? AND track=?""",
                    (row["artist"], row["album"], ctitle),
                ).fetchone()
                if collision:
                    totals["tracklist_duplicates_removed"] += conn.execute(
                        "DELETE FROM album_tracks WHERE rowid=?", (row["rowid"],)
                    ).rowcount
                else:
                    totals["tracklist_rows_moved"] += conn.execute(
                        "UPDATE album_tracks SET track=?,track_id=? WHERE rowid=?",
                        (ctitle, cid, row["rowid"]),
                    ).rowcount

            for row in conn.execute(
                "SELECT id,artist,album FROM spotify_track_cache WHERE track_id=?", (oid,)
            ).fetchall():
                collision = conn.execute(
                    """SELECT 1 FROM spotify_track_cache
                       WHERE artist=? AND album IS ? AND track=?""",
                    (row["artist"], row["album"], ctitle),
                ).fetchone()
                if collision:
                    totals["spotify_cache_duplicates_removed"] += conn.execute(
                        "DELETE FROM spotify_track_cache WHERE id=?", (row["id"],)
                    ).rowcount
                else:
                    totals["spotify_cache_rows_moved"] += conn.execute(
                        "UPDATE spotify_track_cache SET track=?,track_id=? WHERE id=?",
                        (ctitle, cid, row["id"]),
                    ).rowcount

            totals["track_aliases_dropped"] += conn.execute(
                """DELETE FROM track_alias WHERE track_id=? AND norm_title IN
                   (SELECT norm_title FROM track_alias WHERE track_id=?)""",
                (oid, cid),
            ).rowcount
            totals["track_aliases_moved"] += conn.execute(
                "UPDATE track_alias SET track_id=? WHERE track_id=?", (cid, oid)
            ).rowcount
            conn.execute(
                """DELETE FROM track_alias_normalization_conflict
                   WHERE track_id=? OR existing_track_id=?""",
                (oid, oid),
            )
            totals["track_entities_deleted"] += conn.execute(
                "DELETE FROM track WHERE track_id=?", (oid,)
            ).rowcount

        conn.execute(
            "INSERT OR IGNORE INTO track_alias(artist_id,norm_title,track_id) VALUES(?,?,?)",
            (canonical["artist_id"], _normalize_track_name_for_matching(ctitle), cid),
        )
    totals["track_groups"] = len(groups)
    return dict(totals)


def _seed_current_aliases(conn: sqlite3.Connection) -> dict[str, int]:
    """Persist normalizer-v3 keys so future ASCII input hits canonical rows."""
    artist_aliases = 0
    for row in conn.execute(
        "SELECT alias_name FROM artist_alias"
    ).fetchall():
        if _has_polish(row["alias_name"]):
            normalized = _normalize_for_matching(row["alias_name"])
            artist_aliases += conn.execute(
                """UPDATE artist_alias SET norm_name=?
                   WHERE alias_name=? AND norm_name<>?""",
                (normalized, row["alias_name"], normalized),
            ).rowcount

    album_aliases = 0
    for row in conn.execute(
        "SELECT album_id,title,artist_id FROM album"
    ).fetchall():
        if _has_polish(row["title"]):
            album_aliases += conn.execute(
                "INSERT OR IGNORE INTO album_alias(artist_id,norm_title,album_id) VALUES(?,?,?)",
                (row["artist_id"], _normalize_for_matching(row["title"]), row["album_id"]),
            ).rowcount

    track_aliases = 0
    for row in conn.execute(
        "SELECT track_id,title,artist_id FROM track"
    ).fetchall():
        if _has_polish(row["title"]):
            track_aliases += conn.execute(
                "INSERT OR IGNORE INTO track_alias(artist_id,norm_title,track_id) VALUES(?,?,?)",
                (
                    row["artist_id"],
                    _normalize_track_name_for_matching(row["title"]),
                    row["track_id"],
                ),
            ).rowcount

    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)"
    )
    conn.execute(
        """INSERT INTO schema_metadata(key,value)
           VALUES('track_alias_normalizer_version','3')
           ON CONFLICT(key) DO UPDATE SET value=excluded.value"""
    )
    return {
        "artist_alias_norms_updated": artist_aliases,
        "album_aliases_seeded": album_aliases,
        "track_aliases_seeded": track_aliases,
    }


def run(conn: sqlite3.Connection, *, dry_run: bool = True) -> dict[str, int]:
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("SAVEPOINT polish_diacritic_fold")
    try:
        result = {}
        result.update(_merge_empty_artist_shells(conn))
        result.update(_merge_albums(conn))
        result.update(_merge_tracks(conn))
        result.update(_seed_current_aliases(conn))
        result["foreign_key_violations"] = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        if dry_run:
            conn.execute("ROLLBACK TO polish_diacritic_fold")
        conn.execute("RELEASE polish_diacritic_fold")
        return result
    except Exception:
        conn.execute("ROLLBACK TO polish_diacritic_fold")
        conn.execute("RELEASE polish_diacritic_fold")
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DEFAULT_DB)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    with sqlite3.connect(args.database) as conn:
        result = run(conn, dry_run=not args.apply)
        if args.apply:
            conn.commit()
    print(("APPLY" if args.apply else "DRY RUN"), result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
