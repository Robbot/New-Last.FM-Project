"""
Database connection management and utility functions.
"""
import sqlite3
import logging
import re
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone, timedelta


BASE_DIR = Path(__file__).resolve().parent.parent.parent
DB_PATH = BASE_DIR / "files" / "lastfmstats.sqlite"

logger = logging.getLogger(__name__)


POLISH_DIACRITICS = frozenset("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
_POLISH_ASCII_TRANSLATION = str.maketrans(
    "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ",
    "acelnoszzACELNOSZZ",
)


def _fold_polish_diacritics(text: str) -> str:
    """Return *text* with Polish letters transliterated to ASCII."""
    return (text or "").translate(_POLISH_ASCII_TRANSLATION)


def get_db_connection() -> sqlite3.Connection:
    """Get a database connection with row factory enabled."""
    try:
        # Try to get database path from Flask app config (for testing)
        from flask import current_app
        db_path = current_app.config.get('DATABASE_PATH', DB_PATH)
    except (ImportError, RuntimeError):
        # Not in Flask app context, use default path
        db_path = DB_PATH

    try:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        # Enforce FK constraints at runtime. Safe with the existing schema:
        # no legacy table declares a FOREIGN KEY, and the entity *_id columns
        # are nullable (NULL never violates an FK). See migrate_entity_tables.py.
        conn.execute("PRAGMA foreign_keys = ON")
        # Wait (up to 15s) for a write lock instead of instantly failing with
        # "database is locked" when the web app and the sync cron write
        # concurrently. The DB is in WAL mode (readers never block), but SQLite
        # still allows only one writer at a time.
        conn.execute("PRAGMA busy_timeout = 15000")
        return conn
    except sqlite3.Error as e:
        logger.error(f"Database connection error: {e}")
        raise


@contextmanager
def db_connection():
    """
    Context manager for automatic database connection cleanup.

    Usage:
        with db_connection() as conn:
            conn.execute(...)
            # connection automatically closed after block
    """
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()


def _ymd_to_epoch_bounds(start: str, end: str) -> tuple[int | None, int | None]:
    """
    Convert inclusive [start, end] in YYYY-MM-DD to epoch bounds:
    uts >= start_epoch AND uts < end_epoch_exclusive
    """
    if not start or not end:
        return None, None

    s = datetime.strptime(start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    e = datetime.strptime(end, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=1)

    return int(s.timestamp()), int(e.timestamp())


def _normalize_for_matching(text: str) -> str:
    """
    Normalize text for fuzzy matching.
    - Normalizes Unicode quotes/apostrophes to straight apostrophe
    - Removes accents (é → e, ö → o, etc.)
    - Lowercases
    - Replaces special characters (hyphens) with spaces
    - Removes other punctuation
    - Fixes common typos
    """
    if not text:
        return ""

    # Normalize Unicode quotes/apostrophes to straight quotes BEFORE accent removal
    # This handles curly quotes: ' ' " " " " → ' " " "
    text = text.replace('\u2018', "'")  # Left single quotation mark
    text = text.replace('\u2019', "'")  # Right single quotation mark (curly apostrophe)
    text = text.replace('\u201c', '"')  # Left double quotation mark
    text = text.replace('\u201d', '"')  # Right double quotation mark
    text = text.replace('\u2032', "'")  # Prime
    text = text.replace('\u2035', "'")  # Backprime
    text = text.replace('\u2033', '"')  # Double prime
    text = text.replace('\u2036', "'")  # Reversed prime
    text = text.replace('\u2037', '"')  # Reversed double prime
    text = text.replace('\u275b', "'")  # Heavy single turned comma quotation mark ornament
    text = text.replace('\u275c', '"')  # Heavy double turned comma quotation mark ornament
    text = text.replace('\u201b', "'")  # Single high-reversed-9 quotation mark
    text = text.replace('\u201f', '"')  # Double high-reversed-9 quotation mark

    # Remove accents by converting to ASCII
    # e.g., "Café" → "Cafe", "ö" → "o"
    # NFKD does not decompose ł/Ł, so transliterate Polish letters first.
    text = _fold_polish_diacritics(text)
    text = unicodedata.normalize('NFKD', text)
    text = ''.join([c for c in text if not unicodedata.combining(c)])

    # Lowercase
    text = text.lower()

    # Replace hyphens and slashes with spaces (important for "Four-Calendar" → "Four Calendar", "Weird Fishes/Arpeggi" → "Weird Fishes Arpeggi")
    text = re.sub(r'[–—\-/]+', ' ', text)

    # Remove common punctuation and special chars
    text = re.sub(r'[\'".,:;!?(){}\[\]<>]+', '', text)

    # Normalize whitespace
    text = re.sub(r'\s+', ' ', text).strip()

    # Common typos/fixes
    typo_fixes = {
        'calender': 'calendar',
        'occured': 'occurred',
        'seperate': 'separate',
    }
    for typo, correct in typo_fixes.items():
        text = text.replace(typo, correct)

    return text


def _normalize_track_name_for_matching(text: str) -> str:
    """
    Normalize track name for matching between album_tracks and scrobbles.
    This handles smart quotes, common suffixes, and other variations.

    - Normalizes Unicode quotes/apostrophes to straight apostrophe
    - Normalizes Unicode dashes (en dash, em dash) to regular hyphen
    - Removes common suffixes like " - Remastered", " (Single Version)", etc.
    - Replaces slashes with spaces
    - Normalizes whitespace
    - Lowercases for case-insensitive matching
    """
    if not text:
        return ""

    # Unicode apostrophe/quote variants to straight apostrophe
    #   ' (U+2019 RIGHT SINGLE QUOTATION MARK) - most common "smart quote"
    #   ' (U+2018 LEFT SINGLE QUOTATION MARK)
    #   ' (U+00B4 ACUTE ACCENT)
    #   ` (U+0060 GRAVE ACCENT)
    quote_mapping = {
        '\u2019': "'",  # RIGHT SINGLE QUOTATION MARK
        '\u2018': "'",  # LEFT SINGLE QUOTATION MARK
        '\u00b4': "'",  # ACUTE ACCENT
        '\u0060': "'",  # GRAVE ACCENT
    }
    for unicode_char, straight_char in quote_mapping.items():
        text = text.replace(unicode_char, straight_char)

    # Remove accents (é → e, ó → o, ę → e, etc.) so an accented scrobble matches
    # an unaccented album_track and vice versa. Same NFKD approach as
    # _normalize_for_matching(); done before lowercase + suffix matching.
    # NFKD does not decompose ł/Ł, so transliterate Polish letters first.
    text = _fold_polish_diacritics(text)
    text = unicodedata.normalize('NFKD', text)
    text = ''.join([c for c in text if not unicodedata.combining(c)])

    # Normalize Unicode dashes to regular hyphen (U+002D)
    #   – (U+2013 EN DASH) - commonly used in track names from Last.fm
    #   — (U+2014 EM DASH)
    #   − (U+2212 MINUS SIGN)
    #   ‐ (U+2010 HYPHEN) - used by MusicBrainz
    dash_mapping = {
        '\u2013': '-',  # EN DASH
        '\u2014': '-',  # EM DASH
        '\u2212': '-',  # MINUS SIGN
        '\u2010': '-',  # HYPHEN
    }
    for unicode_char, hyphen in dash_mapping.items():
        text = text.replace(unicode_char, hyphen)

    # Replace slashes with spaces
    text = text.replace('/', ' ')

    # Lowercase for case-insensitive matching
    text = text.lower()

    # Regex-based suffix removal. Year patterns first (more specific), then
    # generic version/mix/edit/live/feat qualifiers that should match across
    # artists. Run before literal suffix matching. All anchored at end ($) and
    # gated on a " - " separator or a trailing parenthetical to stay narrow.
    regex_patterns = [
        (r' - \d{4} remastered', ''),  # " - 2024 remastered"
        (r' \(\d{4} remastered\)', ''),  # " (2024 remastered)"
        (r' - \d{4} rem', ''),  # " - 2024 rem"
        (r' \(\d{4} rem\)', ''),  # " (2024 rem)"
        (r' - \d{4} ', ''),  # " - 2024 " (catch-all for year suffixes)
        (r' \(\d{4}\)', ''),  # " (2024)" (year in parentheses)
        # Trailing " - <qualifier> Mix/Edit/Remix/Version", e.g. " - Troubadour Mix"
        (r' - .+ (mix|edit|remix|version)$', ''),
        # Bare " - version" / " - version one|two" / " - lp version"
        (r' - version( \w+)?$', ''),
        # Live recordings: " - Live in/at ...", bare " - Live", "(live ...)"
        (r' - live\b.*$', ''),
        (r' \(live[^)]*\)$', ''),
        # Featuring / soundtrack-origin parentheticals at end: "(feat. X)", "(From ...)"
        (r' \(feat\.? [^)]*\)$', ''),
        (r' \(from [^)]*\)$', ''),
        # Trailing parenthetical ending in a mix/edit/version word, e.g. "(Radio Edit)"
        (r' \(.* (mix|edit|remix|version)\)$', ''),
    ]
    for pattern, replacement in regex_patterns:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)

    # Common suffixes to strip (order matters - longer first)
    suffixes = [
        " - john robie remix; substance edit",
        " (john robie remix; substance edit)",
        " - extended dance mix",
        " (extended dance mix)",
        " - substance edit",
        " (substance edit)",
        " - single version",
        " (single version)",
        " - album version",
        " (album version)",
        " - original version",
        " (original version)",
        " - original mix",
        " (original mix)",
        " - radio edit",
        " (radio edit)",
        " - remastered",
        " (remastered)",
        " - remastered version",
        " (remastered version)",
        " - rem",
        " (rem)",
        " - remix",
        " (remix)",
        " - edit",
        " (edit)",
    ]

    for suffix in suffixes:
        if text.lower().endswith(suffix):
            text = text[:-len(suffix)]

    # Strip punctuation that only separates clauses (commas, periods, etc.)
    # so "Ja stoję, ja tańczę, ja walczę" matches "Ja Stoję Ja Tańczę Ja Walczę".
    # Run AFTER suffix removal so patterns like " - Single Version" / " (Edit)",
    # which depend on the hyphen and parens, still match. Same punctuation set as
    # _normalize_for_matching(); hyphens are intentionally left (handled above).
    text = re.sub(r'[\'".,:;!?(){}\[\]<>]+', '', text)

    # Normalize whitespace (handle 2+ spaces after replacing slashes)
    while "  " in text:
        text = text.replace("  ", " ")
    text = text.strip()

    return text
