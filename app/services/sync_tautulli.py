"""Import Plex music history directly from Tautulli."""

from __future__ import annotations

import argparse
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from app.db.connections import db_connection
from app.db.entities import Resolver
from app.services.ingest import RawScrobble, ingest_scrobble


@dataclass(frozen=True)
class PlexPlay:
    scrobble: RawScrobble
    stopped: int


def fetch_history(url: str, api_key: str, username: str, since: datetime):
    """Yield completed history records, paging newest first."""
    with requests.Session() as session:
        session.headers["X-Api-Key"] = api_key
        offset = 0
        while True:
            try:
                # Tautulli interprets this date in the server's timezone.
                # Include an extra day and enforce the exact cutoff locally.
                response = session.get(
                    f"{url.rstrip('/')}/api/v2",
                    params={
                        "cmd": "get_history",
                        "user": username,
                        "media_type": "track",
                        "grouping": 0,
                        "include_activity": 0,
                        "after": (since.date() - timedelta(days=1)).isoformat(),
                        "order_column": "date",
                        "order_dir": "desc",
                        "start": offset,
                        "length": 100,
                    },
                    timeout=15,
                    allow_redirects=False,
                )
                if response.status_code != 200:
                    raise ValueError(f"Tautulli returned HTTP {response.status_code}")
                envelope = response.json()["response"]
                if envelope["result"] != "success":
                    raise ValueError("Tautulli rejected the history request. Check its API key and configuration.")
                page = envelope["data"]
                rows = page["data"]
                total = int(page["recordsFiltered"])
            except requests.RequestException:
                raise ValueError("Could not read the Tautulli API response.") from None
            except (KeyError, TypeError):
                raise ValueError("Unexpected Tautulli history response.") from None

            yield from rows
            offset += len(rows)
            if offset >= total:
                return
            if not rows:
                raise ValueError("Tautulli history changed during pagination. Retry the import.")


def eligible_plays(rows, username: str, since: datetime, minimum_percent: int):
    cutoff = since.timestamp()
    plays = {}
    for row in rows:
        if row["media_type"] != "track" or row["user"].casefold() != username.casefold():
            continue
        if int(row["started"]) < cutoff or int(row["percent_complete"]) < minimum_percent:
            continue
        artist = (row.get("original_title") or row["grandparent_title"] or "").strip()
        album = (row["parent_title"] or "").strip()
        title = (row["title"] or "").strip()
        if not artist or not album or not title:
            raise ValueError(f"Missing music metadata in Tautulli history row {int(row['row_id'])}.")
        started, stopped = int(row["started"]), int(row["stopped"])
        if stopped < started:
            raise ValueError(f"Invalid playback window in Tautulli history row {int(row['row_id'])}.")
        plays[(int(row["user_id"]), int(row["row_id"]))] = PlexPlay(
            RawScrobble(
                artist_name=artist, album_name=album, track_name=title,
                uts=started, source="plex",
            ),
            stopped,
        )
    return plays


def import_plays(conn: sqlite3.Connection, url: str, plays: dict) -> tuple[int, int, int]:
    inserted = 0
    seen = 0
    matched = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tautulli_import (
                server_url TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                row_id INTEGER NOT NULL,
                PRIMARY KEY (server_url, user_id, row_id)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tautulli_lastfm_match (
                scrobble_id INTEGER PRIMARY KEY
            )
        """)
        for (user_id, row_id), play in sorted(plays.items(), key=lambda item: item[1].scrobble.uts):
            receipt = conn.execute(
                "INSERT OR IGNORE INTO tautulli_import VALUES (?, ?, ?)",
                (url.rstrip("/"), user_id, row_id),
            )
            if not receipt.rowcount:
                seen += 1
                continue
            # Resolve with the normal ingest rules, then undo the tentative
            # change if this event was already recorded by another source.
            conn.execute("SAVEPOINT plex_play")
            result = ingest_scrobble(
                conn, Resolver(conn), play.scrobble,
                run_album_autocorrect=False, run_track_validation=False,
            )
            overlaps = conn.execute("""
                SELECT s.id
                FROM scrobble s
                WHERE s.source='lastfm' AND s.artist_id=? AND s.track_id=?
                  AND s.uts BETWEEN ? AND ?
                  AND NOT EXISTS (
                      SELECT 1 FROM tautulli_lastfm_match m WHERE m.scrobble_id=s.id
                  )
                LIMIT 2
            """, (result.artist_id, result.track_id, play.scrobble.uts, play.stopped)).fetchall() if result.inserted else []
            if not result.inserted or overlaps:
                conn.execute("ROLLBACK TO plex_play")
                matched += 1
                if len(overlaps) > 1:
                    raise ValueError(f"Multiple Last.fm plays match Tautulli history row {row_id}.")
                if overlaps:
                    conn.execute("INSERT INTO tautulli_lastfm_match VALUES (?)", (overlaps[0][0],))
                else:
                    conn.execute("""
                        INSERT OR IGNORE INTO tautulli_lastfm_match
                        SELECT id FROM scrobble
                        WHERE source='lastfm' AND uts=? AND artist_id=? AND track_id=?
                    """, (play.scrobble.uts, result.artist_id, result.track_id))
            else:
                inserted += 1
            conn.execute("RELEASE plex_play")
    return inserted, seen, matched


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", help="Inclusive playback-start cutoff in ISO 8601 with timezone")
    parser.add_argument("--min-percent", default=90, type=int)
    parser.add_argument("--apply", action="store_true", help="Write to SQLite after the Last.fm cutover")
    args = parser.parse_args()

    url = os.getenv("TAUTULLI_URL")
    username = os.getenv("TAUTULLI_USERNAME")
    key_path = os.getenv("TAUTULLI_API_KEY_FILE")
    api_key = os.getenv("TAUTULLI_API_KEY")
    if not url or not username or not (key_path or api_key):
        parser.error("Set TAUTULLI_URL, TAUTULLI_USERNAME and TAUTULLI_API_KEY_FILE or TAUTULLI_API_KEY.")
    if args.apply and not args.since:
        parser.error("--apply requires --since set to the Last.fm cutover time.")
    if not 1 <= args.min_percent <= 100:
        parser.error("--min-percent must be between 1 and 100.")

    try:
        if key_path:
            api_key = Path(key_path).read_text().strip()
        if not api_key:
            raise ValueError("The Tautulli API key is empty.")
        since = datetime.fromisoformat(args.since) if args.since else datetime.now(timezone.utc) - timedelta(days=1)
        if since.utcoffset() is None:
            raise ValueError("--since must include a timezone.")
        rows = fetch_history(url, api_key, username, since)
        plays = eligible_plays(rows, username, since, args.min_percent)
        print(f"{len(plays)} qualifying Plex track plays for {username} since {since.isoformat()}.")
        if plays:
            with db_connection() as conn:
                if args.apply:
                    inserted, seen, matched = import_plays(conn, url, plays)
                else:
                    with closing(sqlite3.connect(":memory:")) as preview:
                        preview.row_factory = sqlite3.Row
                        conn.backup(preview)
                        inserted, seen, matched = import_plays(preview, url, plays)
            print(f"{'Inserted' if args.apply else 'Would insert'} {inserted}. "
                  f"Previously processed {seen}. Matched existing plays {matched}.")
        if not args.apply:
            print("Preview only. SQLite was not modified.")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        parser.exit(1, f"Tautulli sync failed: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
