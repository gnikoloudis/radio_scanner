"""Build daily Spotify playlists from the Sfera and Rythmos late-night song views.

The module is intentionally side-effect free at import time: it does not read
configuration, open databases, start OAuth flows or touch the network until a
function is explicitly called.

Playlist naming:
    ``{Weekday|Weekend}_{Station}_{YYYY-MM-DD}`` e.g.
    ``Weekday_Rythmos_2026-12-17`` or ``Weekend_Sfera_2026-12-12``.

``is_weekend = 1`` rows from the views map to ``Weekend_`` playlists and
``is_weekend = 0`` rows map to ``Weekday_`` playlists, matching
``queries/Query views.sql``.

Note: the Spotify Web API has no folder concept. Playlists are therefore
created directly in the user's library with exact names and a description that
references ``PLAYLIST_FOLDER_LABEL``; the user can drag them into a desktop
folder manually.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

try:  # Imported for patching/injection; importing spotipy has no side effects.
    from spotipy import Spotify
    from spotipy.exceptions import SpotifyException
    from spotipy.oauth2 import SpotifyOAuth
except Exception:  # pragma: no cover - spotipy is listed in requirements.txt
    Spotify = None  # type: ignore[assignment]
    SpotifyException = Exception  # type: ignore[assignment,misc]
    SpotifyOAuth = None  # type: ignore[assignment]

from src.utils.config_loader import get_config_val

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]

STATION_VIEWS: tuple[tuple[str, str], ...] = (
    ("Sfera", "sfera_late_night_songs"),
    ("Rythmos", "rythmos_late_night_songs"),
)

PLAYLIST_FOLDER_LABEL = "Sfera and Rythmos Playlist (weekdays & weekends)"

DEFAULT_STATE_FILENAME = "spotify_playlists_state.json"
TOKEN_CACHE_FILENAME = ".spotify_token_cache"
DEFAULT_STATE_PATH = REPO_ROOT / DEFAULT_STATE_FILENAME
DEFAULT_TOKEN_CACHE_PATH = REPO_ROOT / TOKEN_CACHE_FILENAME

SPOTIFY_SCOPES = "playlist-modify-private playlist-modify-public playlist-read-private"
SPOTIFY_BATCH_SIZE = 100
DEFAULT_REDIRECT_URI = "http://127.0.0.1:8888/callback"
STATE_VERSION = 1

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

_MISSING_SPOTIFY_IDS = {"", "n/a", "none", "null"}


def normalize_spotify_id(value: Any) -> str | None:
    """Return a clean Spotify id or ``None`` for missing/placeholder values."""
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _MISSING_SPOTIFY_IDS:
        return None
    return text


_ISRC_LENGTH = 12


def normalize_isrc(value: Any) -> str | None:
    """Return a canonical 12-character ISRC or ``None`` when invalid.

    Hyphens and spaces are removed and the result is uppercased, e.g.
    ``"US-S1Z-23-45678"`` and ``" us-s1z-23-45678 "`` both become
    ``"USS1Z2345678"``. Placeholder values (``N/A``, ``none``, ``null``,
    empty) and strings that are not exactly 12 alphanumeric characters
    after cleaning return ``None``.
    """
    if value is None:
        return None
    text = str(value).strip()
    if text.lower() in _MISSING_SPOTIFY_IDS:
        return None
    cleaned = text.replace("-", "").replace(" ", "").upper()
    if len(cleaned) == _ISRC_LENGTH and cleaned.isalnum():
        return cleaned
    return None


def playlist_type_from_weekend(value: Any) -> str:
    """Map the view's ``is_weekend`` value to ``"Weekend"`` or ``"Weekday"``.

    Accepts ``1``, ``True``, ``"1"`` for weekends and ``0``, ``False``, ``"0"``
    for weekdays. Anything else raises ``ValueError``.
    """
    if isinstance(value, bool):
        return "Weekend" if value else "Weekday"
    if isinstance(value, int):
        if value == 1:
            return "Weekend"
        if value == 0:
            return "Weekday"
    if isinstance(value, str):
        text = value.strip()
        if text == "1":
            return "Weekend"
        if text == "0":
            return "Weekday"
    raise ValueError(f"Invalid is_weekend value: {value!r}")


def build_playlist_name(playlist_type: str, station: str, play_date: str) -> str:
    """Build the exact playlist name: ``{Type}_{Station}_{YYYY-MM-DD}``."""
    return f"{playlist_type}_{station}_{play_date}"


def build_playlist_description(playlist_type: str, station: str, play_date: str) -> str:
    """Playlist description referencing the desired desktop folder label."""
    return f"{PLAYLIST_FOLDER_LABEL} | {playlist_type} {station} {play_date}"


def dedupe_preserve_order(ids: Iterable[str]) -> list[str]:
    """Deduplicate track ids while preserving first-play order."""
    seen: set[str] = set()
    result: list[str] = []
    for track_id in ids:
        if track_id in seen:
            continue
        seen.add(track_id)
        result.append(track_id)
    return result


_TRUTHY_STRINGS = {"1", "true", "yes", "y", "on"}
_FALSY_STRINGS = {"0", "false", "no", "n", "off"}


def _coerce_bool(value: Any, default: bool = True) -> bool:
    """Coerce a config/env value to ``bool``, falling back to ``default``.

    ``None`` yields ``default``; real booleans pass through; numbers use their
    truthiness; strings are stripped/lowercased and mapped through
    ``{"1", "true", "yes", "y", "on"}`` -> ``True`` and
    ``{"0", "false", "no", "n", "off"}`` -> ``False``. Anything else yields
    ``default`` (so a typo never silently disables the browser).
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUTHY_STRINGS:
            return True
        if text in _FALSY_STRINGS:
            return False
    return default


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    """Read a column from a sqlite3.Row or mapping without raising on misses."""
    if isinstance(row, Mapping):
        return row.get(key, default)
    keys = getattr(row, "keys", None)
    if callable(keys):
        try:
            if key in keys():
                return row[key]
        except Exception:
            return default
    return default


def _first_column(row: Any) -> Any:
    """Return the first column of a sqlite3.Row/tuple/dict row."""
    if isinstance(row, Mapping):
        values = list(row.values())
        return values[0] if values else None
    try:
        return row[0]
    except Exception:
        return None


def _normalize_play_date(value: Any) -> str | None:
    """Validate a play_date value and return it as ``YYYY-MM-DD``."""
    if value is None:
        return None
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def _play_time_key(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


@dataclass
class PlaylistSpec:
    """A single daily playlist to create/update."""

    name: str
    station: str
    playlist_type: str
    play_date: str
    rows: list[Any] = field(default_factory=list)
    resolved_ids: list[str] = field(default_factory=list)
    unresolved: list[tuple[str, str]] = field(default_factory=list)

    @property
    def description(self) -> str:
        return build_playlist_description(self.playlist_type, self.station, self.play_date)


def group_view_rows(
    rows: Sequence[Any],
    station: str,
    logger: logging.Logger | None = None,
) -> list[PlaylistSpec]:
    """Group view rows by ``(play_date, is_weekend)`` into playlist specs.

    Within each group rows are ordered chronologically by ``play_time`` with
    original input order as a stable tie-breaker. Rows with a missing/invalid
    ``play_date`` or ``is_weekend`` are skipped and logged. The returned specs
    are sorted by ``(play_date, playlist_type)``.
    """
    log = logger or globals()["logger"]
    grouped: dict[tuple[str, str], list[Any]] = {}
    skipped_invalid = 0

    for row in rows:
        play_date = _normalize_play_date(_row_get(row, "play_date"))
        if play_date is None:
            skipped_invalid += 1
            continue
        try:
            playlist_type = playlist_type_from_weekend(_row_get(row, "is_weekend"))
        except ValueError:
            skipped_invalid += 1
            continue
        grouped.setdefault((play_date, playlist_type), []).append(row)

    if skipped_invalid:
        log.warning(
            "Skipped %d row(s) for station %s with missing/invalid play_date or is_weekend",
            skipped_invalid,
            station,
        )

    specs: list[PlaylistSpec] = []
    for (play_date, playlist_type), group_rows in grouped.items():
        ordered = sorted(
            group_rows,
            key=lambda row: _play_time_key(_row_get(row, "play_time")),
        )
        specs.append(
            PlaylistSpec(
                name=build_playlist_name(playlist_type, station, play_date),
                station=station,
                playlist_type=playlist_type,
                play_date=play_date,
                rows=list(ordered),
            )
        )

    specs.sort(key=lambda spec: (spec.play_date, spec.playlist_type))
    return specs


# ---------------------------------------------------------------------------
# Track resolution
# ---------------------------------------------------------------------------


class TrackResolver:
    """Resolve a view row to a usable Spotify track id.

    Resolution order:
      1. The view row's own ``spotify_id`` (if valid).
      2. ``tracks`` lookup by case-insensitive ``(artist, title)`` for a
         stored ``spotify_id`` (also exposes the stored ISRCs).
      3. ISRC resolution: the row's own ``sp_isrc`` / ``sh_isrc`` / ``isrc``
         column (or the ``tracks`` row's ISRCs when the view lacks them):
         a. database cross-map of ISRC -> ``spotify_id`` in ``tracks``
            (works in dry-run too);
         b. optional ``isrc_search_fn(isrc)`` Spotify ``isrc:<ISRC>`` search.
      4. Optional ``search_fn(artist, title)`` fallback (Spotify search).

    Lookup results (including misses) are cached per normalised
    ``(artist, title)`` key and per normalised ISRC to avoid duplicate work
    across repeated plays.
    """

    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        search_fn: Callable[[str, str], str | None] | None = None,
        isrc_search_fn: Callable[[str], str | None] | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.conn = conn
        self.search_fn = search_fn
        self.isrc_search_fn = isrc_search_fn
        self.logger = logger or globals()["logger"]
        self._tracks_cache: dict[tuple[str, str], dict[str, Any] | None] = {}
        self._track_id_cache: dict[str, str | None] = {}
        self._search_cache: dict[tuple[str, str], str | None] = {}
        self._isrc_search_cache: dict[str, str | None] = {}
        self._tracks_lookup_failed = False

    def _lookup_track_id(self, raw_track_id: Any) -> str | None:
        if self.conn is None or raw_track_id is None:
            return None
        cache_key = str(raw_track_id)
        if cache_key in self._track_id_cache:
            return self._track_id_cache[cache_key]
        found: str | None = None
        try:
            cursor = self.conn.execute(
                "SELECT spotify_id FROM tracks WHERE id = ?", (raw_track_id,)
            )
            for row in cursor.fetchall():
                found = normalize_spotify_id(_first_column(row))
                if found:
                    break
        except sqlite3.Error as exc:
            self.logger.warning("tracks lookup by track_id failed: %s", exc)
            found = None
        self._track_id_cache[cache_key] = found
        return found

    def _load_tracks_row(self, artist: str, title: str) -> dict[str, Any] | None:
        """Load the ``tracks`` row for ``(artist, title)`` (cached, misses too).

        Returns a dict with the normalised ``spotify_id`` and the raw
        ``sh_isrc`` / ``sp_isrc`` values, or ``None`` when there is no match or
        the ``tracks`` table is unavailable.
        """
        if self.conn is None or self._tracks_lookup_failed:
            return None
        cache_key = (artist.casefold(), title.casefold())
        if cache_key in self._tracks_cache:
            return self._tracks_cache[cache_key]

        found: dict[str, Any] | None = None
        try:
            row = self.conn.execute(
                "SELECT spotify_id, sh_isrc, sp_isrc FROM tracks "
                "WHERE artist = ? COLLATE NOCASE AND title = ? COLLATE NOCASE",
                (artist, title),
            ).fetchone()
            if row is not None:
                found = {
                    "spotify_id": normalize_spotify_id(_row_get(row, "spotify_id")),
                    "sh_isrc": _row_get(row, "sh_isrc"),
                    "sp_isrc": _row_get(row, "sp_isrc"),
                }
        except sqlite3.Error as exc:
            self._tracks_lookup_failed = True
            self.logger.warning(
                "tracks lookup by artist/title failed (tracks table unavailable?): %s", exc
            )
            found = None

        self._tracks_cache[cache_key] = found
        return found

    def _lookup_tracks_by_isrc(self, isrc: str) -> str | None:
        """Cross-map a normalised ISRC to a stored ``spotify_id`` (DB only)."""
        if self.conn is None or self._tracks_lookup_failed:
            return None
        try:
            cursor = self.conn.execute(
                "SELECT spotify_id FROM tracks "
                "WHERE (UPPER(REPLACE(REPLACE(sp_isrc, '-', ''), ' ', '')) = ? "
                "OR UPPER(REPLACE(REPLACE(sh_isrc, '-', ''), ' ', '')) = ?)",
                (isrc, isrc),
            )
            for row in cursor.fetchall():
                value = _row_get(row, "spotify_id")
                if value is None:
                    value = _first_column(row)
                found = normalize_spotify_id(value)
                if found:
                    return found
        except sqlite3.Error as exc:
            self._tracks_lookup_failed = True
            self.logger.warning(
                "tracks lookup by ISRC failed (tracks table unavailable?): %s", exc
            )
        return None

    @staticmethod
    def _row_isrc(row: Any) -> str | None:
        """Return the first usable ISRC stored on the row itself."""
        for key in ("sp_isrc", "sh_isrc", "isrc"):
            isrc = normalize_isrc(_row_get(row, key))
            if isrc:
                return isrc
        return None

    def _lookup_isrc_search(self, isrc: str) -> str | None:
        """Resolve a normalised ISRC through the injected Spotify ISRC search."""
        if self.isrc_search_fn is None:
            return None
        try:
            raw = self.isrc_search_fn(isrc)
            return normalize_spotify_id(raw)
        except Exception as exc:  # noqa: BLE001 - search failures must not abort the run
            self.logger.warning("Spotify ISRC search failed for %s: %s", isrc, exc)
            return None

    def _lookup_search(self, artist: str, title: str) -> str | None:
        if self.search_fn is None:
            return None
        try:
            raw = self.search_fn(artist, title)
            return normalize_spotify_id(raw)
        except Exception as exc:  # noqa: BLE001 - search failures must not abort the run
            self.logger.warning("Spotify search failed for %s - %s: %s", artist, title, exc)
            return None

    def resolve(self, row: Any) -> str | None:
        """Resolve a single view row to a Spotify track id or ``None``."""
        # Layer 1: spotify_id present on the view row itself.
        direct = normalize_spotify_id(_row_get(row, "spotify_id"))
        if direct:
            return direct

        raw_artist = _row_get(row, "artist")
        raw_title = _row_get(row, "title")
        artist = str(raw_artist).strip() if raw_artist is not None else ""
        title = str(raw_title).strip() if raw_title is not None else ""
        if not artist or not title:
            return None

        key = (artist.casefold(), title.casefold())

        # Layer 2: tracks table lookup by artist/title (case-insensitive).
        tracks_row = self._load_tracks_row(artist, title) if self.conn is not None else None
        if tracks_row and tracks_row.get("spotify_id"):
            return str(tracks_row["spotify_id"])

        # Layer 3: ISRC resolution (view column first, then tracks row ISRCs).
        isrc = self._row_isrc(row)
        if not isrc and tracks_row:
            isrc = normalize_isrc(tracks_row.get("sp_isrc")) or normalize_isrc(
                tracks_row.get("sh_isrc")
            )
        if isrc:
            cross_mapped = self._lookup_tracks_by_isrc(isrc)
            if cross_mapped:
                return cross_mapped
            if self.isrc_search_fn is not None:
                if isrc not in self._isrc_search_cache:
                    self._isrc_search_cache[isrc] = self._lookup_isrc_search(isrc)
                isrc_match = self._isrc_search_cache[isrc]
                if isrc_match:
                    return isrc_match

        # Layer 4: injected artist/title search fallback.
        if self.search_fn is not None:
            if key not in self._search_cache:
                self._search_cache[key] = self._lookup_search(artist, title)
            return self._search_cache[key]

        return None


# ---------------------------------------------------------------------------
# Database loading
# ---------------------------------------------------------------------------

_VIEW_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def resolve_default_db_path() -> Path:
    """Resolve the configured SQLite path relative to the repo root if needed."""
    configured = get_config_val("DATABASE", "SQLITE_DB_PATH", "radio_analytics.db")
    path = Path(str(configured))
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path


def open_readonly_db(db_path: str | os.PathLike[str]) -> sqlite3.Connection:
    """Open a SQLite database in read-only mode with ``sqlite3.Row`` rows."""
    path = Path(db_path).resolve()
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _fetch_view_rows(
    conn: sqlite3.Connection,
    view_name: str,
    logger: logging.Logger | None = None,
) -> list[Any]:
    log = logger or globals()["logger"]
    if not _VIEW_NAME_RE.fullmatch(view_name):
        raise ValueError(f"Invalid SQL view name: {view_name!r}")
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('view', 'table') AND name = ?",
        (view_name,),
    ).fetchone()
    if exists is None:
        raise RuntimeError(
            f"Required SQL view '{view_name}' was not found in the database. "
            "Create the views from queries/Query views.sql first."
        )
    cursor = conn.execute(f"SELECT * FROM {view_name} ORDER BY play_date, play_time")
    return list(cursor.fetchall())


def load_playlist_specs(
    conn: sqlite3.Connection,
    stations: Sequence[tuple[str, str]] = STATION_VIEWS,
    resolver: TrackResolver | None = None,
    logger: logging.Logger | None = None,
) -> list[PlaylistSpec]:
    """Load, group and resolve playlist specs from the station views."""
    log = logger or globals()["logger"]
    active_resolver = resolver or TrackResolver(conn=conn, logger=log)
    all_specs: list[PlaylistSpec] = []

    for station, view_name in stations:
        rows = _fetch_view_rows(conn, view_name, logger=log)
        station_specs = group_view_rows(rows, station, logger=log)
        resolved_total = 0
        unresolved_total = 0
        for spec in station_specs:
            resolved_ids: list[str] = []
            unresolved: list[tuple[str, str]] = []
            for row in spec.rows:
                track_id = active_resolver.resolve(row)
                if track_id:
                    resolved_ids.append(track_id)
                else:
                    raw_artist = _row_get(row, "artist")
                    raw_title = _row_get(row, "title")
                    artist = str(raw_artist).strip() if raw_artist is not None else ""
                    title = str(raw_title).strip() if raw_title is not None else ""
                    unresolved.append((artist, title))
            spec.resolved_ids = dedupe_preserve_order(resolved_ids)
            spec.unresolved = unresolved
            resolved_total += len(spec.resolved_ids)
            unresolved_total += len(unresolved)
            all_specs.append(spec)

        log.info(
            "%s (%s): %d playlist(s), %d unique resolved track(s), %d unresolved row(s)",
            station,
            view_name,
            len(station_specs),
            resolved_total,
            unresolved_total,
        )

    all_specs.sort(key=lambda spec: (spec.play_date, spec.playlist_type, spec.station))
    return all_specs


# ---------------------------------------------------------------------------
# State persistence
# ---------------------------------------------------------------------------


def default_state() -> dict[str, Any]:
    return {"version": STATE_VERSION, "processed": {}}


def load_state(path: str | os.PathLike[str]) -> dict[str, Any]:
    """Load the processed-playlists state file (missing file -> empty state)."""
    state_path = Path(path)
    if not state_path.exists():
        return default_state()
    try:
        raw = state_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(
            f"Corrupt playlist state file {state_path}: {exc}. "
            "Fix or remove the file before re-running."
        ) from exc
    if not isinstance(data, dict) or not isinstance(data.get("processed"), dict):
        raise ValueError(
            f"Corrupt playlist state file {state_path}: expected a JSON object "
            "with a 'processed' mapping."
        )
    version = data.get("version", STATE_VERSION)
    if version != STATE_VERSION:
        raise ValueError(
            f"Unsupported playlist state version {version!r} in {state_path}; "
            f"expected {STATE_VERSION}."
        )
    data["version"] = STATE_VERSION
    return data


def save_state_atomic(path: str | os.PathLike[str], state: Mapping[str, Any]) -> None:
    """Atomically write state JSON via temp file + fsync + ``os.replace``."""
    state_path = Path(path)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_name(state_path.name + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=2, ensure_ascii=False, sort_keys=True)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp_path, state_path)


def is_processed(state: Mapping[str, Any], name: str, force: bool = False) -> bool:
    """Return True if ``name`` is already recorded with status ``processed``."""
    if force:
        return False
    processed = state.get("processed", {})
    if not isinstance(processed, Mapping):
        return False
    entry = processed.get(name)
    return bool(isinstance(entry, Mapping) and entry.get("status") == "processed")


# ---------------------------------------------------------------------------
# Spotify client wrapper
# ---------------------------------------------------------------------------


class SpotipyPlaylistClient:
    """Thin wrapper around a spotipy ``Spotify`` instance.

    Accepts an already-created instance (``sp=...``) or a lazy factory
    (``sp_factory=...``). No OAuth flow or network call happens at construction
    time unless a wrapped method is invoked.
    """

    def __init__(
        self,
        sp: Any = None,
        sp_factory: Callable[[], Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        max_retries: int = 5,
        retry_base_delay: float = 1.0,
        throttle_seconds: float = 1.0,
    ) -> None:
        if sp is None and sp_factory is None:
            raise ValueError("SpotipyPlaylistClient requires 'sp' or 'sp_factory'")
        self._sp = sp
        self._sp_factory = sp_factory
        self._sleep = sleep_fn or time.sleep
        self.max_retries = max_retries
        self.retry_base_delay = retry_base_delay
        self.throttle_seconds = throttle_seconds
        self._user_id: str | None = None

    @property
    def sp(self) -> Any:
        if self._sp is None:
            if self._sp_factory is None:  # pragma: no cover - guarded in __init__
                raise RuntimeError("No spotipy client factory configured")
            self._sp = self._sp_factory()
        return self._sp

    # -- retry/throttle -----------------------------------------------------

    @staticmethod
    def _status_code(exc: BaseException) -> int | None:
        for attr in ("http_status", "status", "status_code"):
            value = getattr(exc, attr, None)
            if isinstance(value, int):
                return value
        return None

    @staticmethod
    def _retry_after(exc: BaseException) -> float | None:
        headers = getattr(exc, "headers", None)
        if not headers:
            return None
        try:
            items = headers.items()
        except AttributeError:
            return None
        for key, value in items:
            if str(key).lower() == "retry-after":
                try:
                    delay = float(value)
                except (TypeError, ValueError):
                    return None
                return max(0.0, delay)
        return None

    def _throttle(self) -> None:
        if self.throttle_seconds and self.throttle_seconds > 0:
            self._sleep(self.throttle_seconds)

    def _call(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        attempt = 0
        while True:
            try:
                result = func(*args, **kwargs)
                self._throttle()
                return result
            except Exception as exc:  # noqa: BLE001 - inspect status below
                status = self._status_code(exc)
                if status == 429 and attempt < self.max_retries:
                    delay = self._retry_after(exc)
                    if delay is None:
                        delay = min(60.0, self.retry_base_delay * (2 ** attempt))
                    self._sleep(delay)
                    attempt += 1
                    continue
                raise

    # -- Spotify operations -------------------------------------------------

    def current_user_id(self) -> str:
        if self._user_id is None:
            user = self._call(self.sp.current_user) or {}
            user_id = user.get("id") if isinstance(user, Mapping) else None
            if not user_id:
                raise RuntimeError("Spotify did not return the current user's id")
            self._user_id = str(user_id)
        return self._user_id

    def list_user_playlists(self) -> dict[str, str]:
        """Return ``{playlist_name: playlist_id}`` for the current user."""
        result: dict[str, str] = {}
        offset = 0
        page_size = 50
        while True:
            page = self._call(
                self.sp.current_user_playlists, limit=page_size, offset=offset
            ) or {}
            items = page.get("items") or []
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                name = item.get("name")
                playlist_id = item.get("id")
                if name and playlist_id:
                    result[str(name)] = str(playlist_id)
            if not page.get("next") or not items:
                break
            offset += len(items)
        return result

    def create_playlist(
        self, name: str, description: str = "", public: bool = False
    ) -> str:
        payload = {
            "name": name,
            "public": public,
            "description": description,
        }
        if hasattr(self.sp, "_post"):
            response = self._call(self.sp._post, "me/playlists", payload=payload) or {}
        else:
            # Fallback for test doubles that only stub user_playlist_create
            user_id = self.current_user_id()
            response = self._call(
                self.sp.user_playlist_create,
                user_id,
                name,
                public=public,
                description=description,
            ) or {}
        playlist_id = response.get("id") if isinstance(response, Mapping) else None
        if not playlist_id:
            raise RuntimeError(f"Spotify did not return an id for created playlist {name!r}")
        return str(playlist_id)

    def replace_playlist_items(self, playlist_id: str, track_ids: Sequence[str]) -> None:
        """Replace all playlist items, batching into chunks of 100 tracks."""
        ids = list(track_ids)
        first_batch = ids[:SPOTIFY_BATCH_SIZE]
        self._call(self.sp.playlist_replace_items, playlist_id, first_batch)
        for start in range(SPOTIFY_BATCH_SIZE, len(ids), SPOTIFY_BATCH_SIZE):
            batch = ids[start : start + SPOTIFY_BATCH_SIZE]
            self._call(self.sp.playlist_add_items, playlist_id, batch)

    def search_track(self, artist: str, title: str) -> str | None:
        """Search Spotify for an artist/title, returning a track id or ``None``."""
        queries = [
            f"track:{title} artist:{artist}",
            f"{artist} {title}",
        ]
        for query in queries:
            try:
                response = self._call(
                    self.sp.search, q=query, type="track", limit=1
                ) or {}
            except Exception as exc:  # noqa: BLE001 - search is best effort
                logger.warning("Spotify search failed for query %r: %s", query, exc)
                continue
            tracks = response.get("tracks") if isinstance(response, Mapping) else None
            items = tracks.get("items") if isinstance(tracks, Mapping) else None
            if items:
                first = items[0]
                if isinstance(first, Mapping):
                    track_id = normalize_spotify_id(first.get("id"))
                    if track_id:
                        return track_id
        return None

    def search_track_by_isrc(self, isrc: str) -> str | None:
        """Search Spotify for a track by ISRC, returning a track id or ``None``."""
        try:
            response = self._call(
                self.sp.search, q=f"isrc:{isrc}", type="track", limit=1
            ) or {}
        except Exception as exc:  # noqa: BLE001 - search is best effort
            logger.warning("Spotify ISRC search failed for %r: %s", isrc, exc)
            return None
        tracks = response.get("tracks") if isinstance(response, Mapping) else None
        items = tracks.get("items") if isinstance(tracks, Mapping) else None
        if items:
            first = items[0]
            if isinstance(first, Mapping):
                return normalize_spotify_id(first.get("id"))
        return None


def build_spotify_client(
    open_browser: bool | None = None,
    redirect_uri: str | None = None,
) -> SpotipyPlaylistClient:
    """Create a user-authenticated Spotify client with cached OAuth token.

    Requires SPOTIFY CLIENT_ID / CLIENT_SECRET in ``config_secrets.json`` (or
    env vars ``SPOTIFY_CLIENT_ID`` / ``SPOTIFY_CLIENT_SECRET``). The token is
    cached in ``<repo_root>/.spotify_token_cache``.

    Redirect URI
        Defaults to ``http://127.0.0.1:8888/callback``. Override it with the
        ``redirect_uri`` argument (CLI ``--redirect-uri``), the env var
        ``SPOTIFY_REDIRECT_URI`` or ``SPOTIFY.REDIRECT_URI`` in
        ``config_secrets.json``. The redirect URI must be registered in the
        *same* Spotify app that owns CLIENT_ID / CLIENT_SECRET, otherwise the
        authorize page rejects the request and the callback never arrives.

    Browser
        ``open_browser`` defaults to ``True`` (the first interactive run opens
        a browser and waits on a local callback server). Pass
        ``open_browser=False`` (CLI ``--no-browser``) for the manual flow:
        spotipy prints the authorization URL, does not start a local server or
        open a browser, and prompts you to paste the complete redirected URL
        (which contains ``?code=...``). The ``SPOTIFY.OPEN_BROWSER`` config key
        or env var ``SPOTIFY_OPEN_BROWSER`` (e.g. ``false``) can also disable
        it. Note: a JSON config value must be a truthy string such as
        ``"false"`` because ``get_config_val`` skips falsy JSON values, so the
        env var or the CLI flag is the most reliable switch.
    """
    if Spotify is None or SpotifyOAuth is None:  # pragma: no cover
        message = (
            "ERROR: spotipy is not installed. Install dependencies with "
            "'pip install -r requirements.txt'."
        )
        print(message, file=sys.stderr)
        raise RuntimeError(message)

    client_id = get_config_val("SPOTIFY", "CLIENT_ID")
    client_secret = get_config_val("SPOTIFY", "CLIENT_SECRET")
    if not client_id or not client_secret:
        message = (
            "ERROR: Spotify credentials missing. Set SPOTIFY.CLIENT_ID and "
            "SPOTIFY.CLIENT_SECRET in config_secrets.json (or env vars "
            "SPOTIFY_CLIENT_ID / SPOTIFY_CLIENT_SECRET)."
        )
        print(message, file=sys.stderr)
        raise RuntimeError(message)

    if redirect_uri is None:
        redirect_uri = get_config_val("SPOTIFY", "REDIRECT_URI", DEFAULT_REDIRECT_URI)
    if not redirect_uri:
        redirect_uri = DEFAULT_REDIRECT_URI

    if open_browser is None:
        # The "true" string default is deliberate: get_config_val() converts the
        # env value with int() when the default is an int, and bool is a
        # subclass of int, so a bool default would make SPOTIFY_OPEN_BROWSER=false
        # raise ValueError.
        open_browser = _coerce_bool(
            get_config_val("SPOTIFY", "OPEN_BROWSER", "true"), default=True
        )

    auth_manager = SpotifyOAuth(
        client_id=client_id,
        client_secret=client_secret,
        redirect_uri=redirect_uri,
        scope=SPOTIFY_SCOPES,
        cache_path=str(DEFAULT_TOKEN_CACHE_PATH),
        open_browser=open_browser,
    )
    sp = Spotify(auth_manager=auth_manager)
    return SpotipyPlaylistClient(sp=sp, throttle_seconds=0.05)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


@dataclass
class SyncSummary:
    """Outcome of a dry-run or real playlist sync."""

    planned: int = 0
    processed: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    unresolved: int = 0
    dry_run: bool = False
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.failed == 0

    @property
    def exit_code(self) -> int:
        return 0 if self.failed == 0 else 1


def filter_specs(
    specs: Sequence[PlaylistSpec],
    date_filter: str | None = None,
    station_filter: str | None = None,
) -> list[PlaylistSpec]:
    """Filter specs by play date (YYYY-MM-DD) and/or station name."""
    date_str: str | None = None
    if date_filter:
        date_str = _normalize_play_date(date_filter)
        if date_str is None:
            raise ValueError(
                f"Invalid date filter {date_filter!r}; expected YYYY-MM-DD"
            )
    station_norm = station_filter.casefold() if station_filter else None
    result: list[PlaylistSpec] = []
    for spec in specs:
        if date_str is not None and spec.play_date != date_str:
            continue
        if station_norm is not None and spec.station.casefold() != station_norm:
            continue
        result.append(spec)
    return result


def _lookup_playlist_id(existing: Mapping[str, str], name: str) -> str | None:
    playlist_id = existing.get(name)
    if playlist_id:
        return str(playlist_id)
    lowered = name.casefold()
    for key, value in existing.items():
        if isinstance(key, str) and key.casefold() == lowered and value:
            return str(value)
    return None


def _safe_print(text: str) -> None:
    """Print without crashing on narrow Windows console encodings (e.g. cp1252)."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = getattr(sys.stdout, "encoding", None) or "ascii"
        safe = text.encode(encoding, errors="replace").decode(encoding, errors="replace")
        print(safe)


def _describe_row(row: Any) -> str:
    raw_artist = _row_get(row, "artist")
    raw_title = _row_get(row, "title")
    artist = str(raw_artist).strip() if raw_artist is not None else ""
    title = str(raw_title).strip() if raw_title is not None else ""
    return f"{artist} - {title}".strip(" -")


def _print_dry_run_plan(specs: Sequence[PlaylistSpec], summary: SyncSummary) -> None:
    total_resolved = 0
    for spec in specs:
        resolved_count = len(spec.resolved_ids)
        unresolved_count = len(spec.unresolved)
        total_resolved += resolved_count
        _safe_print(
            f"[DRY-RUN] {spec.name}: {resolved_count} track(s), "
            f"{unresolved_count} unresolved"
        )
        if spec.rows:
            samples = "; ".join(_describe_row(row) for row in spec.rows[:3])
            if samples:
                _safe_print(f"    samples: {samples}")
        if unresolved_count:
            names = "; ".join(f"{artist} - {title}" for artist, title in spec.unresolved[:3])
            _safe_print(f"    unresolved samples: {names}")
    _safe_print(
        f"[DRY-RUN] Planned {len(specs)} playlist(s), {total_resolved} resolved "
        f"track(s), {summary.unresolved} unresolved row(s). "
        "No state written; Spotify not called."
    )


def run_playlist_sync(
    spotify_client: Any = None,
    state_path: str | os.PathLike[str] | None = None,
    specs: Sequence[PlaylistSpec] | None = None,
    db_path: str | os.PathLike[str] | None = None,
    conn: sqlite3.Connection | None = None,
    dry_run: bool = False,
    force: bool = False,
    date_filter: str | None = None,
    station_filter: str | None = None,
    logger: logging.Logger | None = None,
    resolver: TrackResolver | None = None,
) -> SyncSummary:
    """Run the playlist creation/synchronisation workflow.

    In dry-run mode the Spotify client and state file are never touched and
    the planned playlists are printed. In normal mode each successful playlist
    is recorded in state immediately (atomically) so reruns are idempotent and
    partial failures keep progress. Per-playlist exceptions are caught, logged
    and counted; failed playlists are not marked processed.
    """
    log = logger or globals()["logger"]
    resolved_state_path = Path(state_path) if state_path is not None else DEFAULT_STATE_PATH

    if dry_run:
        own_conn: sqlite3.Connection | None = None
        active_conn = conn
        if specs is None:
            if active_conn is None:
                active_conn = open_readonly_db(db_path or resolve_default_db_path())
                own_conn = active_conn
            try:
                active_resolver = resolver or TrackResolver(
                    conn=active_conn, search_fn=None, logger=log
                )
                specs = load_playlist_specs(
                    active_conn, resolver=active_resolver, logger=log
                )
            finally:
                if own_conn is not None:
                    own_conn.close()
        selected = filter_specs(list(specs or []), date_filter, station_filter)
        summary = SyncSummary(
            planned=len(selected),
            skipped=0,
            failed=0,
            unresolved=sum(len(spec.unresolved) for spec in selected),
            dry_run=True,
        )
        _print_dry_run_plan(selected, summary)
        return summary

    if spotify_client is None:
        raise ValueError("spotify_client is required unless dry_run=True")

    state = load_state(resolved_state_path)

    if specs is None:
        own_conn = None
        active_conn = conn
        if active_conn is None:
            active_conn = open_readonly_db(db_path or resolve_default_db_path())
            own_conn = active_conn
        try:
            active_resolver = resolver or TrackResolver(
                conn=active_conn,
                search_fn=getattr(spotify_client, "search_track", None),
                isrc_search_fn=getattr(spotify_client, "search_track_by_isrc", None),
                logger=log,
            )
            specs = load_playlist_specs(
                active_conn, resolver=active_resolver, logger=log
            )
        finally:
            if own_conn is not None:
                own_conn.close()

    selected = filter_specs(list(specs or []), date_filter, station_filter)
    summary = SyncSummary(
        planned=len(selected),
        unresolved=sum(len(spec.unresolved) for spec in selected),
    )

    spotify_client.current_user_id()
    existing = dict(spotify_client.list_user_playlists() or {})

    for spec in selected:
        if is_processed(state, spec.name, force=force):
            summary.skipped += 1
            log.info("Skipping already processed playlist: %s", spec.name)
            continue

        if not spec.resolved_ids:
            summary.skipped += 1
            log.warning(
                "Skipping playlist %s: no resolved Spotify tracks (%d unresolved row(s))",
                spec.name,
                len(spec.unresolved),
            )
            continue

        playlist_id_existing = _lookup_playlist_id(existing, spec.name)
        try:
            if playlist_id_existing:
                if force:
                    log.info(
                        "Force-updating existing playlist %s (%s)",
                        spec.name,
                        playlist_id_existing,
                    )
                else:
                    log.info(
                        "Reusing existing playlist %s (%s) not recorded in state; "
                        "replacing its tracks (crash recovery)",
                        spec.name,
                        playlist_id_existing,
                    )
                spotify_client.replace_playlist_items(
                    playlist_id_existing, list(spec.resolved_ids)
                )
                playlist_id = playlist_id_existing
                action = "updated"
            else:
                description = spec.description
                playlist_id = spotify_client.create_playlist(
                    spec.name, description, public=False
                )
                if not playlist_id:
                    raise RuntimeError(
                        f"Spotify did not return a playlist id for {spec.name}"
                    )
                existing[spec.name] = playlist_id
                spotify_client.replace_playlist_items(
                    playlist_id, list(spec.resolved_ids)
                )
                action = "created"

            state["processed"][spec.name] = {
                "playlist_id": playlist_id,
                "station": spec.station,
                "playlist_type": spec.playlist_type,
                "play_date": spec.play_date,
                "track_count": len(spec.resolved_ids),
                "status": "processed",
                "processed_at": datetime.now(timezone.utc)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
            }
            save_state_atomic(resolved_state_path, state)

            summary.processed += 1
            if action == "created":
                summary.created += 1
                log.info(
                    "Created playlist %s (%s) with %d track(s)",
                    spec.name,
                    playlist_id,
                    len(spec.resolved_ids),
                )
            else:
                summary.updated += 1
                log.info(
                    "Updated playlist %s (%s) with %d track(s)",
                    spec.name,
                    playlist_id,
                    len(spec.resolved_ids),
                )
        except Exception as exc:  # noqa: BLE001 - continue with other playlists
            summary.failed += 1
            summary.failures.append(f"{spec.name}: {exc}")
            log.error("Failed to process playlist %s: %s", spec.name, exc)

    _safe_print(
        "Summary: "
        f"processed={summary.processed} (created={summary.created}, updated={summary.updated}), "
        f"skipped={summary.skipped}, failed={summary.failed}, "
        f"unresolved={summary.unresolved}"
    )
    for failure in summary.failures:
        log.error("Failure: %s", failure)
    return summary
