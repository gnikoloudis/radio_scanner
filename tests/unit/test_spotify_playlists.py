"""Offline unit tests for the Sfera/Rythmos Spotify playlist generator.

Everything here is fully mocked/offline and uses temporary files/databases via
pytest's ``tmp_path``. No real Spotify calls, no real DB and no real state file
are ever touched.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from src.spotify_playlists import generator as gen
from src.spotify_playlists.generator import (
    DEFAULT_TOKEN_CACHE_PATH,
    PLAYLIST_FOLDER_LABEL,
    SPOTIFY_BATCH_SIZE,
    SPOTIFY_SCOPES,
    PlaylistSpec,
    SpotipyPlaylistClient,
    TrackResolver,
    build_playlist_description,
    build_playlist_name,
    build_spotify_client,
    dedupe_preserve_order,
    filter_specs,
    group_view_rows,
    is_processed,
    load_playlist_specs,
    load_state,
    normalize_isrc,
    normalize_spotify_id,
    playlist_type_from_weekend,
    run_playlist_sync,
    save_state_atomic,
)
import run_spotify_playlists as cli


# ---------------------------------------------------------------------------
# Schema matching the real database views
# ---------------------------------------------------------------------------

SFERA_VIEW_SQL = """
CREATE VIEW sfera_late_night_songs AS
WITH sfera_logs AS (
    SELECT
        l.station_id,
        l.track_id,
        l.timestamp
    FROM broadcast_logs l
    JOIN stations s ON s.id = l.station_id
    WHERE s.name = 'Sfera'
      AND l.timestamp IS NOT NULL
),
flagged_logs AS (
    SELECT
        station_id,
        track_id,
        timestamp,
        LAG(timestamp) OVER (
            PARTITION BY station_id, track_id
            ORDER BY timestamp
        ) AS prev_timestamp
    FROM sfera_logs
),
valid_plays AS (
    SELECT
        track_id,
        timestamp,
        date(timestamp) AS play_date,
        strftime('%w', timestamp) AS dow,
        strftime('%H:%M:%S', timestamp) AS play_time
    FROM flagged_logs
    WHERE prev_timestamp IS NULL
       OR (strftime('%s', timestamp) - strftime('%s', prev_timestamp)) > 120
),
windowed_plays AS (
    SELECT
        vp.*,
        CASE
            WHEN dow BETWEEN '1' AND '5' THEN 'weekday'
            WHEN dow IN ('0', '6')       THEN 'weekend'
        END AS night_type
    FROM valid_plays vp
    WHERE
        (dow BETWEEN '1' AND '5' AND play_time >= '23:00:00')
        OR
        (dow IN ('0', '6') AND play_time >= '22:00:00')
)
SELECT
    wp.play_date,
    wp.play_time,
    CASE WHEN wp.night_type = 'weekend' THEN 1 ELSE 0 END AS is_weekend,
    t.artist,
    t.title,
    t.album,
    t.release_year,
    t.spotify_id
FROM windowed_plays wp
JOIN tracks t ON t.id = wp.track_id
"""

RYTHMOS_VIEW_SQL = """
CREATE VIEW rythmos_late_night_songs AS
WITH rythmos_logs AS (
    SELECT
        l.station_id,
        l.track_id,
        l.timestamp
    FROM broadcast_logs l
    JOIN stations s ON s.id = l.station_id
    WHERE s.name = 'Rythmos'
      AND l.timestamp IS NOT NULL
),
flagged_logs AS (
    SELECT
        station_id,
        track_id,
        timestamp,
        LAG(timestamp) OVER (
            PARTITION BY station_id, track_id
            ORDER BY timestamp
        ) AS prev_timestamp
    FROM rythmos_logs
),
valid_plays AS (
    SELECT
        track_id,
        timestamp,
        date(timestamp) AS play_date,
        strftime('%w', timestamp) AS dow,
        strftime('%H:%M:%S', timestamp) AS play_time
    FROM flagged_logs
    WHERE prev_timestamp IS NULL
       OR (strftime('%s', timestamp) - strftime('%s', prev_timestamp)) > 120
),
windowed_plays AS (
    SELECT
        vp.*,
        CASE
            WHEN dow BETWEEN '1' AND '5' THEN 'weekday'
            WHEN dow IN ('0', '6')       THEN 'weekend'
        END AS night_type
    FROM valid_plays vp
    WHERE
        (dow BETWEEN '1' AND '5' AND play_time >= '23:00:00')
        OR
        (dow IN ('0', '6') AND play_time >= '22:00:00')
)
SELECT
    wp.play_date,
    wp.play_time,
    CASE WHEN wp.night_type = 'weekend' THEN 1 ELSE 0 END AS is_weekend,
    t.artist,
    t.title,
    t.album,
    t.release_year,
    t.sh_isrc,
    t.sp_isrc,
    t.spotify_id
FROM windowed_plays wp
JOIN tracks t ON t.id = wp.track_id
"""

SCHEMA_SQL = """
CREATE TABLE stations (
    id INTEGER PRIMARY KEY,
    name TEXT UNIQUE,
    display_name TEXT
);
CREATE TABLE tracks (
    id INTEGER PRIMARY KEY,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    album TEXT,
    release_year TEXT,
    spotify_id TEXT,
    sh_isrc TEXT,
    sp_isrc TEXT,
    UNIQUE(artist, title)
);
CREATE TABLE broadcast_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id INTEGER,
    track_id INTEGER,
    timestamp TEXT
);
"""

# (id, artist, title, spotify_id, sh_isrc, sp_isrc)
TRACK_ROWS = [
    (1, "Alpha Artist", "Alpha Song", "spA", None, None),
    (2, "Beta Artist", "Beta Song", "N/A", None, None),
    (3, "Gamma Artist", "Gamma Song", "spG", None, None),
    (4, "Delta Artist", "Delta Song", "", None, None),
    (5, "Echo Artist", "Echo Song", "N/A", None, None),
    # Case-variant duplicate: row 7 (N/A) is used in the view; case-insensitive
    # lookup in tracks must find row 6's valid id.
    (6, "fox artist", "Fox Song", "spFcase", None, None),
    (7, "Fox Artist", "Fox Song", "N/A", None, None),
    (8, "Unresolved Artist", "Unresolved Song", "N/A", None, None),
    (9, "Weekend Artist", "Weekend Song", "spW", None, None),
]

LOG_ROWS = [
    # Sfera weekday 2026-12-16 (Alpha repeated later -> dedupe; Fox -> tracks fallback)
    (3, 1, "2026-12-16 23:05:00"),
    (3, 3, "2026-12-16 23:10:00"),
    (3, 1, "2026-12-16 23:20:00"),
    (3, 7, "2026-12-16 23:30:00"),
    # Sfera weekend 2026-12-12
    (3, 9, "2026-12-12 22:05:00"),
    (3, 2, "2026-12-12 22:15:00"),
    (3, 8, "2026-12-12 22:30:00"),
    # Sfera weekday 2026-12-17
    (3, 3, "2026-12-17 23:00:00"),
    # Rythmos weekday 2026-12-15
    (5, 1, "2026-12-15 23:10:00"),
    (5, 4, "2026-12-15 23:20:00"),
    # Rythmos weekend 2026-12-12 and 2026-12-13
    (5, 3, "2026-12-12 22:20:00"),
    (5, 5, "2026-12-13 22:05:00"),
]


@pytest.fixture
def sample_db(tmp_path):
    db_path = tmp_path / "sample_radio.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    conn.executescript(SFERA_VIEW_SQL + ";" + RYTHMOS_VIEW_SQL + ";")
    conn.executemany("INSERT INTO stations (id, name) VALUES (?, ?)", [(3, "Sfera"), (5, "Rythmos")])
    conn.executemany(
        "INSERT INTO tracks (id, artist, title, spotify_id, sh_isrc, sp_isrc) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        TRACK_ROWS,
    )
    conn.executemany(
        "INSERT INTO broadcast_logs (station_id, track_id, timestamp) VALUES (?, ?, ?)",
        LOG_ROWS,
    )
    conn.commit()
    try:
        yield conn, db_path
    finally:
        conn.close()


@pytest.fixture
def db_conn(sample_db):
    return sample_db[0]


# ---------------------------------------------------------------------------
# Fake Spotify implementations
# ---------------------------------------------------------------------------


class FakeSpotifyClient:
    """High-level fake used to test ``run_playlist_sync`` without network."""

    def __init__(
        self,
        user_id="user-1",
        existing_playlists=None,
        playlist_items=None,
        fail_create_names=None,
        fail_replace_once_names=None,
        isrc_results=None,
    ):
        self.user_id = user_id
        self.playlists = dict(existing_playlists or {})
        self.items = {pid: list(items) for pid, items in (playlist_items or {}).items()}
        self.fail_create_names = set(fail_create_names or [])
        self.fail_replace_once_names = set(fail_replace_once_names or [])
        self.isrc_by_isrc = dict(isrc_results or {})
        self.created = []
        self.replace_calls = []
        self.calls = []
        self.user_calls = 0
        self.list_calls = 0
        self._next_id = 1

    def search_track_by_isrc(self, isrc):
        self.calls.append(("search_track_by_isrc", isrc))
        return self.isrc_by_isrc.get(isrc)

    def current_user_id(self):
        self.user_calls += 1
        self.calls.append(("current_user_id",))
        return self.user_id

    def list_user_playlists(self):
        self.list_calls += 1
        self.calls.append(("list_user_playlists",))
        return dict(self.playlists)

    def _name_for_id(self, playlist_id):
        for name, pid in self.playlists.items():
            if pid == playlist_id:
                return name
        return None

    def create_playlist(self, name, description="", public=False):
        self.calls.append(("create_playlist", name, description, public))
        if name in self.fail_create_names:
            raise RuntimeError(f"boom create {name}")
        playlist_id = f"pl-{self._next_id}"
        self._next_id += 1
        self.playlists[name] = playlist_id
        self.items[playlist_id] = []
        self.created.append((name, description, playlist_id))
        return playlist_id

    def replace_playlist_items(self, playlist_id, track_ids):
        self.calls.append(("replace_playlist_items", playlist_id, list(track_ids)))
        self.replace_calls.append((playlist_id, list(track_ids)))
        name = self._name_for_id(playlist_id)
        if name in self.fail_replace_once_names:
            self.fail_replace_once_names.discard(name)
            raise RuntimeError(f"boom replace {name}")
        self.items[playlist_id] = list(track_ids)


class StubSpotifyAPI:
    """Low-level fake mirroring the spotipy ``Spotify`` methods we call."""

    def __init__(self, pages=None, search_responses=None):
        self.calls = []
        self.pages = pages or {0: {"items": [], "next": None}}
        self.search_responses = list(search_responses or [])
        self.search_queries = []
        self.create_calls = []
        self.replace_calls = []
        self.add_calls = []
        self.user_calls = 0

    def current_user(self):
        self.user_calls += 1
        self.calls.append(("current_user",))
        return {"id": "user-42"}

    def current_user_playlists(self, limit=50, offset=0):
        self.calls.append(("current_user_playlists", limit, offset))
        return self.pages.get(offset, {"items": [], "next": None})

    def user_playlist_create(self, user, name, public=True, collaborative=False, description=""):
        self.calls.append(("user_playlist_create", user, name, public, description))
        self.create_calls.append((user, name, public, description))
        return {"id": f"created-{len(self.create_calls)}"}

    def playlist_replace_items(self, playlist_id, items):
        self.calls.append(("playlist_replace_items", playlist_id, list(items)))
        self.replace_calls.append((playlist_id, list(items)))

    def playlist_add_items(self, playlist_id, items, position=None):
        self.calls.append(("playlist_add_items", playlist_id, list(items)))
        self.add_calls.append((playlist_id, list(items)))

    def search(self, q, limit=10, offset=0, type="track", market=None):
        self.calls.append(("search", q, type, limit))
        self.search_queries.append(q)
        if not self.search_responses:
            return {"tracks": {"items": []}}
        response = self.search_responses.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response


def make_spec(station, playlist_type, play_date, resolved_ids, unresolved=None, rows=None):
    return PlaylistSpec(
        name=build_playlist_name(playlist_type, station, play_date),
        station=station,
        playlist_type=playlist_type,
        play_date=play_date,
        rows=list(rows or []),
        resolved_ids=list(resolved_ids),
        unresolved=list(unresolved or []),
    )


# ---------------------------------------------------------------------------
# Pure helper tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [None, "", "   ", "N/A", " n/a ", "None", "null", "NULL"])
def test_normalize_spotify_id_rejects_missing(value):
    assert normalize_spotify_id(value) is None


@pytest.mark.parametrize("value,expected", [("  abc123  ", "abc123"), ("0PFoC7hLMPv5NJ2l8xpofj", "0PFoC7hLMPv5NJ2l8xpofj")])
def test_normalize_spotify_id_accepts_ids(value, expected):
    assert normalize_spotify_id(value) == expected


# NOTE: ISRCs are exactly 12 alphanumeric characters once "-" and " " are removed
# (2-letter country + 3-char registrant + 2-digit year + 5-digit designation).
@pytest.mark.parametrize(
    "value,expected",
    [
        ("US-S1Z-23-45678", "USS1Z2345678"),
        (" us-s1z-23-45678 ", "USS1Z2345678"),
        ("uss1z2345678", "USS1Z2345678"),
        ("USS1Z2345678", "USS1Z2345678"),
    ],
)
def test_normalize_isrc_accepts_variants(value, expected):
    assert normalize_isrc(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "N/A",
        "n/a",
        "none",
        "null",
        "NULL",
        "US-S1",
        "US-S1Z-23-456789",
        "!!-invalid!!",
    ],
)
def test_normalize_isrc_rejects_placeholders_and_invalid(value):
    assert normalize_isrc(value) is None


@pytest.mark.parametrize("value,expected", [(1, "Weekend"), (True, "Weekend"), ("1", "Weekend"), (" 1 ", "Weekend"), (0, "Weekday"), (False, "Weekday"), ("0", "Weekday"), (" 0 ", "Weekday")])
def test_playlist_type_from_weekend_variants(value, expected):
    assert playlist_type_from_weekend(value) == expected


@pytest.mark.parametrize("value", [2, -1, None, "", "yes", "true", "2", 1.5, []])
def test_playlist_type_from_weekend_invalid(value):
    with pytest.raises(ValueError):
        playlist_type_from_weekend(value)


def test_build_playlist_name_format():
    assert build_playlist_name("Weekday", "Rythmos", "2026-12-18") == "Weekday_Rythmos_2026-12-18"
    assert build_playlist_name("Weekend", "Sfera", "2026-12-14") == "Weekend_Sfera_2026-12-14"


def test_build_playlist_description_references_folder_label():
    description = build_playlist_description("Weekday", "Sfera", "2026-12-16")
    assert description.startswith(PLAYLIST_FOLDER_LABEL)
    assert "Weekday Sfera 2026-12-16" in description


def test_dedupe_preserve_order():
    assert dedupe_preserve_order(["a", "b", "a", "c", "b", "d"]) == ["a", "b", "c", "d"]
    assert dedupe_preserve_order([]) == []
    assert dedupe_preserve_order(["x", "x"]) == ["x"]


# ---------------------------------------------------------------------------
# Grouping tests
# ---------------------------------------------------------------------------


def test_group_view_rows_groups_weekend_weekday_and_orders_chronologically():
    rows = [
        {"play_date": "2026-12-16", "play_time": "23:10:00", "is_weekend": 0, "artist": "B", "title": "late"},
        {"play_date": "2026-12-12", "play_time": "22:05:00", "is_weekend": 1, "artist": "W", "title": "weekend"},
        {"play_date": "2026-12-16", "play_time": "23:05:00", "is_weekend": 0, "artist": "A", "title": "early"},
        # Same play_time: original order must be kept as stable tie-breaker.
        {"play_date": "2026-12-16", "play_time": "23:10:00", "is_weekend": 0, "artist": "C", "title": "tie-second"},
    ]
    specs = group_view_rows(rows, "Sfera")
    assert [spec.name for spec in specs] == [
        "Weekend_Sfera_2026-12-12",
        "Weekday_Sfera_2026-12-16",
    ]
    weekday = specs[1]
    assert weekday.station == "Sfera"
    assert weekday.playlist_type == "Weekday"
    assert weekday.play_date == "2026-12-16"
    assert [row["title"] for row in weekday.rows] == ["early", "late", "tie-second"]


def test_group_view_rows_skips_invalid_rows(caplog):
    rows = [
        {"play_date": "2026-12-16", "play_time": "23:05:00", "is_weekend": 0, "artist": "A", "title": "ok"},
        {"play_date": None, "play_time": "23:05:00", "is_weekend": 0, "artist": "B", "title": "no-date"},
        {"play_date": "not-a-date", "play_time": "23:05:00", "is_weekend": 0, "artist": "C", "title": "bad-date"},
        {"play_date": "2026-12-16", "play_time": "23:06:00", "is_weekend": 2, "artist": "D", "title": "bad-weekend"},
        {"play_date": "2026-12-16", "play_time": "23:07:00", "is_weekend": None, "artist": "E", "title": "null-weekend"},
    ]
    with caplog.at_level("WARNING"):
        specs = group_view_rows(rows, "Sfera")
    assert len(specs) == 1
    assert len(specs[0].rows) == 1
    assert specs[0].rows[0]["title"] == "ok"
    assert "Skipped 4 row(s)" in caplog.text


def test_group_view_rows_reads_sqlite_rows(db_conn):
    rows = db_conn.execute("SELECT * FROM sfera_late_night_songs ORDER BY play_date, play_time").fetchall()
    specs = group_view_rows(rows, "Sfera")
    by_name = {spec.name: spec for spec in specs}
    assert set(by_name) == {
        "Weekend_Sfera_2026-12-12",
        "Weekday_Sfera_2026-12-16",
        "Weekday_Sfera_2026-12-17",
    }
    assert [row["play_time"] for row in by_name["Weekday_Sfera_2026-12-16"].rows] == [
        "23:05:00",
        "23:10:00",
        "23:20:00",
        "23:30:00",
    ]
    assert [row["play_time"] for row in by_name["Weekend_Sfera_2026-12-12"].rows] == [
        "22:05:00",
        "22:15:00",
        "22:30:00",
    ]


# ---------------------------------------------------------------------------
# TrackResolver tests
# ---------------------------------------------------------------------------


def test_resolver_prefers_view_spotify_id_and_skips_other_layers(db_conn):
    def failing_search(artist, title):
        raise AssertionError("search should not be called when view id is valid")

    resolver = TrackResolver(conn=db_conn, search_fn=failing_search)
    row = {"spotify_id": "  rowId123  ", "artist": "Alpha Artist", "title": "Alpha Song"}
    assert resolver.resolve(row) == "rowId123"


def test_resolver_falls_back_to_tracks_case_insensitive(db_conn):
    resolver = TrackResolver(conn=db_conn, search_fn=lambda a, t: "should-not-be-used")
    row = {"spotify_id": "N/A", "artist": "fox artist", "title": "FOX SONG"}
    # Row 6 has spFcase; row 7 has N/A. Case-insensitive lookup finds the valid one.
    assert resolver.resolve(row) == "spFcase"


def test_resolver_tracks_miss_then_search_fallback_and_cache(db_conn):
    calls = []

    def search(artist, title):
        calls.append((artist, title))
        return " searchedDelta "

    resolver = TrackResolver(conn=db_conn, search_fn=search)
    row = {"spotify_id": "", "artist": "Delta Artist", "title": "Delta Song"}
    assert resolver.resolve(row) == "searchedDelta"
    assert resolver.resolve({**row, "artist": "delta artist", "title": "DELTA SONG"}) == "searchedDelta"
    assert len(calls) == 1  # normalised (artist, title) cache


def test_resolver_missing_ids_and_search_miss_recorded_unresolved(db_conn):
    calls = []

    def search(artist, title):
        calls.append((artist, title))
        return None

    resolver = TrackResolver(conn=db_conn, search_fn=search)
    row = {"spotify_id": "N/A", "artist": "Unresolved Artist", "title": "Unresolved Song"}
    assert resolver.resolve(row) is None
    assert resolver.resolve(row) is None
    assert len(calls) == 1  # misses are cached too


def test_resolver_without_search_returns_none_for_missing(db_conn):
    resolver = TrackResolver(conn=db_conn)
    row = {"spotify_id": "N/A", "artist": "Beta Artist", "title": "Beta Song"}
    assert resolver.resolve(row) is None


def test_resolver_cache_tracks_table_miss(db_conn):
    executed = []

    class CountingConn:
        def execute(self, sql, params=()):
            executed.append(sql)
            return db_conn.execute(sql, params)

    resolver = TrackResolver(conn=CountingConn(), search_fn=lambda a, t: None)
    row = {"spotify_id": "N/A", "artist": "Unresolved Artist", "title": "Unresolved Song"}
    assert resolver.resolve(row) is None
    assert resolver.resolve(row) is None
    assert len(executed) == 1


def test_resolver_search_exception_returns_none(db_conn):
    def broken_search(artist, title):
        raise RuntimeError("search down")

    resolver = TrackResolver(conn=db_conn, search_fn=broken_search)
    row = {"spotify_id": "N/A", "artist": "Echo Artist", "title": "Echo Song"}
    assert resolver.resolve(row) is None


def test_resolver_missing_artist_or_title_returns_none_without_search(db_conn):
    calls = []
    resolver = TrackResolver(conn=db_conn, search_fn=lambda a, t: calls.append((a, t)) or "id")
    assert resolver.resolve({"spotify_id": "N/A", "artist": "", "title": "Some Title"}) is None
    assert resolver.resolve({"spotify_id": "N/A", "artist": "Some Artist", "title": None}) is None
    assert calls == []


def test_resolver_tracks_table_missing_is_tolerated(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "notracks.db"))
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE other (x)")
    conn.commit()
    try:
        resolver = TrackResolver(conn=conn, search_fn=lambda a, t: "searchId")
        row = {"spotify_id": "N/A", "artist": "A", "title": "B"}
        assert resolver.resolve(row) == "searchId"
        assert resolver.resolve(row) == "searchId"
    finally:
        conn.close()


def test_resolver_row_sp_isrc_priority_over_sh_isrc(db_conn):
    calls = []

    def isrc_search(isrc):
        calls.append(isrc)
        return "fromSP"

    def failing_search(artist, title):
        raise AssertionError("text search must not run when ISRC search resolves")

    resolver = TrackResolver(conn=db_conn, search_fn=failing_search, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": None,
        "artist": "ISRC Priority Artist",
        "title": "ISRC Priority Song",
        "sp_isrc": "US-S1Z-23-45678",
        "sh_isrc": "GB-ABC-24-00002",
    }
    assert resolver.resolve(row) == "fromSP"
    assert calls == ["USS1Z2345678"]


def test_resolver_row_sh_isrc_when_sp_isrc_missing(db_conn):
    calls = []

    def isrc_search(isrc):
        calls.append(isrc)
        return "fromSH"

    resolver = TrackResolver(conn=db_conn, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": "N/A",
        "artist": "ISRC SH Artist",
        "title": "ISRC SH Song",
        "sp_isrc": None,
        "sh_isrc": "gb-abc-24-00002",
    }
    assert resolver.resolve(row) == "fromSH"
    assert calls == ["GBABC2400002"]


def test_resolver_generic_isrc_column_from_view(db_conn):
    calls = []

    def isrc_search(isrc):
        calls.append(isrc)
        return "fromViewIsrc"

    resolver = TrackResolver(conn=db_conn, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": None,
        "artist": "View Isrc Artist",
        "title": "View Isrc Song",
        "isrc": " de-xyz-25-00003 ",
    }
    assert resolver.resolve(row) == "fromViewIsrc"
    assert calls == ["DEXYZ2500003"]


def test_resolver_tracks_isrc_for_sfera_like_row_then_search(db_conn):
    db_conn.execute(
        "INSERT INTO tracks (id, artist, title, spotify_id, sh_isrc, sp_isrc) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (20, "Sfera Only Artist", "Sfera Only Song", None, None, "US-S1Z-23-00010"),
    )
    db_conn.commit()
    isrc_calls = []

    def isrc_search(isrc):
        isrc_calls.append(isrc)
        return "fromTracksIsrc"

    def text_search(artist, title):
        isrc_calls.append(("text-search", artist, title))
        return "shouldNotBeUsed"

    resolver = TrackResolver(conn=db_conn, search_fn=text_search, isrc_search_fn=isrc_search)
    # Sfera view row shape: no ISRC columns, no spotify_id.
    row = {
        "play_date": "2026-12-16",
        "play_time": "23:40:00",
        "is_weekend": 0,
        "artist": "Sfera Only Artist",
        "title": "Sfera Only Song",
        "album": "Album",
        "release_year": "2020",
        "spotify_id": None,
    }
    assert resolver.resolve(row) == "fromTracksIsrc"
    assert isrc_calls == ["USS1Z2300010"]


def test_resolver_db_isrc_cross_map_dry_run(db_conn):
    db_conn.executemany(
        "INSERT INTO tracks (id, artist, title, spotify_id, sh_isrc, sp_isrc) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        [
            (21, "Cross A Artist", "Cross A Song", None, None, "US-S1Z-23-00021"),
            (22, "Cross B Artist", "Cross B Song", "crossBId", None, "us-s1z-23-00021"),
        ],
    )
    db_conn.commit()
    resolver = TrackResolver(conn=db_conn)  # dry-run: no search fns
    row = {
        "spotify_id": None,
        "artist": "Cross A Artist",
        "title": "Cross A Song",
        "sp_isrc": "US-S1Z-23-00021",
    }
    assert resolver.resolve(row) == "crossBId"


def test_resolver_isrc_search_before_text_search(db_conn):
    isrc_calls = []
    text_calls = []

    def isrc_search(isrc):
        isrc_calls.append(isrc)
        return "isrcId"

    def text_search(artist, title):
        text_calls.append((artist, title))
        return "textId"

    resolver = TrackResolver(conn=db_conn, search_fn=text_search, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": "",
        "artist": "Order Artist",
        "title": "Order Song",
        "sh_isrc": "US-S1Z-23-00030",
    }
    assert resolver.resolve(row) == "isrcId"
    assert isrc_calls == ["USS1Z2300030"]
    assert text_calls == []


def test_resolver_isrc_search_miss_then_text_search(db_conn):
    isrc_calls = []
    text_calls = []

    def isrc_search(isrc):
        isrc_calls.append(isrc)
        return None

    def text_search(artist, title):
        text_calls.append((artist, title))
        return "textId"

    resolver = TrackResolver(conn=db_conn, search_fn=text_search, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": "N/A",
        "artist": "Miss Artist",
        "title": "Miss Song",
        "sp_isrc": "US-S1Z-23-00031",
    }
    assert resolver.resolve(row) == "textId"
    assert isrc_calls == ["USS1Z2300031"]
    assert text_calls == [("Miss Artist", "Miss Song")]


def test_resolver_isrc_miss_cached_no_repeat_call(db_conn):
    isrc_calls = []

    def isrc_search(isrc):
        isrc_calls.append(isrc)
        return None

    resolver = TrackResolver(conn=db_conn, search_fn=lambda a, t: None, isrc_search_fn=isrc_search)
    row = {
        "spotify_id": None,
        "artist": "Cache Isrc Artist",
        "title": "Cache Isrc Song",
        "sp_isrc": "US-S1Z-23-00032",
    }
    assert resolver.resolve(row) is None
    assert resolver.resolve(dict(row)) is None
    assert isrc_calls == ["USS1Z2300032"]


# ---------------------------------------------------------------------------
# load_playlist_specs tests
# ---------------------------------------------------------------------------


def test_load_playlist_specs_from_real_view_schema(db_conn):
    specs = load_playlist_specs(db_conn)
    by_name = {spec.name: spec for spec in specs}
    assert set(by_name) == {
        "Weekend_Sfera_2026-12-12",
        "Weekday_Sfera_2026-12-16",
        "Weekday_Sfera_2026-12-17",
        "Weekend_Rythmos_2026-12-12",
        "Weekend_Rythmos_2026-12-13",
        "Weekday_Rythmos_2026-12-15",
    }

    weekday_sfera = by_name["Weekday_Sfera_2026-12-16"]
    assert weekday_sfera.station == "Sfera"
    assert weekday_sfera.playlist_type == "Weekday"
    assert weekday_sfera.play_date == "2026-12-16"
    # First-play order with duplicate Alpha removed; Fox resolved via tracks fallback.
    assert weekday_sfera.resolved_ids == ["spA", "spG", "spFcase"]
    assert weekday_sfera.unresolved == []

    weekend_sfera = by_name["Weekend_Sfera_2026-12-12"]
    assert weekend_sfera.resolved_ids == ["spW"]
    assert weekend_sfera.unresolved == [
        ("Beta Artist", "Beta Song"),
        ("Unresolved Artist", "Unresolved Song"),
    ]

    assert by_name["Weekday_Rythmos_2026-12-15"].resolved_ids == ["spA"]
    assert by_name["Weekday_Rythmos_2026-12-15"].unresolved == [("Delta Artist", "Delta Song")]
    assert by_name["Weekend_Rythmos_2026-12-13"].resolved_ids == []
    assert by_name["Weekend_Rythmos_2026-12-13"].unresolved == [("Echo Artist", "Echo Song")]


def test_load_playlist_specs_with_search_resolves_more(db_conn):
    def search(artist, title):
        mapping = {
            ("delta artist", "delta song"): "searchDelta",
            ("echo artist", "echo song"): "searchEcho",
        }
        return mapping.get((artist.casefold(), title.casefold()))

    resolver = TrackResolver(conn=db_conn, search_fn=search)
    specs = load_playlist_specs(db_conn, resolver=resolver)
    by_name = {spec.name: spec for spec in specs}
    assert by_name["Weekday_Rythmos_2026-12-15"].resolved_ids == ["spA", "searchDelta"]
    assert by_name["Weekday_Rythmos_2026-12-15"].unresolved == []
    assert by_name["Weekend_Rythmos_2026-12-13"].resolved_ids == ["searchEcho"]
    assert by_name["Weekend_Rythmos_2026-12-13"].unresolved == []


def test_load_playlist_specs_station_subset(db_conn):
    specs = load_playlist_specs(db_conn, stations=(("Rythmos", "rythmos_late_night_songs"),))
    assert specs
    assert all(spec.station == "Rythmos" for spec in specs)


def test_load_playlist_specs_missing_view_raises(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "empty.db"))
    try:
        with pytest.raises(RuntimeError, match="sfera_late_night_songs"):
            load_playlist_specs(conn)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# State tests
# ---------------------------------------------------------------------------


def test_load_state_missing_returns_default_without_creating_file(tmp_path):
    path = tmp_path / "state.json"
    state = load_state(path)
    assert state == {"version": 1, "processed": {}}
    assert not path.exists()


def test_load_state_corrupt_json_raises(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError, match="Corrupt playlist state"):
        load_state(path)


@pytest.mark.parametrize(
    "content",
    [
        json.dumps({"version": 1, "processed": []}),
        json.dumps({"version": 1}),
        json.dumps(["not", "an", "object"]),
        json.dumps({"version": 99, "processed": {}}),
    ],
)
def test_load_state_corrupt_structure_raises(tmp_path, content):
    path = tmp_path / "state.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        load_state(path)


def test_save_state_atomic_writes_nested_and_leaves_no_tmp(tmp_path):
    path = tmp_path / "nested" / "dir" / "state.json"
    state = {"version": 1, "processed": {"Weekday_Sfera_2026-12-16": {"status": "processed"}}}
    save_state_atomic(path, state)
    assert path.exists()
    assert not path.with_name(path.name + ".tmp").exists()
    assert json.loads(path.read_text(encoding="utf-8")) == state
    # Overwriting an existing file works atomically.
    state["processed"]["Weekday_Sfera_2026-12-17"] = {"status": "processed"}
    save_state_atomic(path, state)
    assert json.loads(path.read_text(encoding="utf-8")) == state
    assert not path.with_name(path.name + ".tmp").exists()


def test_is_processed_respects_status_and_force():
    state = {
        "version": 1,
        "processed": {
            "A": {"status": "processed"},
            "B": {"status": "failed"},
        },
    }
    assert is_processed(state, "A") is True
    assert is_processed(state, "A", force=True) is False
    assert is_processed(state, "B") is False
    assert is_processed(state, "missing") is False
    assert is_processed({"version": 1, "processed": {}}, "A") is False


# ---------------------------------------------------------------------------
# SpotipyPlaylistClient tests (low-level stub, no network)
# ---------------------------------------------------------------------------


def test_spotipy_client_requires_sp_or_factory():
    with pytest.raises(ValueError):
        SpotipyPlaylistClient()


def test_spotipy_client_lazy_factory_called_only_on_use():
    stub = StubSpotifyAPI()
    factory_calls = []
    client = SpotipyPlaylistClient(sp_factory=lambda: factory_calls.append(1) or stub)
    assert factory_calls == []
    assert client.current_user_id() == "user-42"
    assert factory_calls == [1]
    assert client.current_user_id() == "user-42"
    assert len(factory_calls) == 1
    assert stub.user_calls == 1


def test_list_user_playlists_paginates_and_handles_missing_names():
    stub = StubSpotifyAPI(
        pages={
            0: {
                "items": [
                    {"name": "One", "id": "p1"},
                    {"name": "Two", "id": "p2"},
                    {"name": None, "id": "p3"},
                    {"id": "p4"},
                    {"name": "NoId"},
                ],
                "next": "https://api.spotify.com/v1/me/playlists?offset=5",
            },
            5: {"items": [{"name": "Three", "id": "p5"}], "next": None},
        }
    )
    client = SpotipyPlaylistClient(sp=stub)
    playlists = client.list_user_playlists()
    assert playlists == {"One": "p1", "Two": "p2", "Three": "p5"}
    page_calls = [c for c in stub.calls if c[0] == "current_user_playlists"]
    assert page_calls == [("current_user_playlists", 50, 0), ("current_user_playlists", 50, 5)]


def test_create_playlist_calls_spotify_api_and_caches_user():
    stub = StubSpotifyAPI()
    client = SpotipyPlaylistClient(sp=stub)
    pid1 = client.create_playlist("Weekday_Sfera_2026-12-16", "desc here", public=False)
    pid2 = client.create_playlist("Weekend_Sfera_2026-12-12", "desc two")
    assert pid1 == "created-1"
    assert pid2 == "created-2"
    assert stub.user_calls == 1
    assert stub.create_calls == [
        ("user-42", "Weekday_Sfera_2026-12-16", False, "desc here"),
        ("user-42", "Weekend_Sfera_2026-12-12", False, "desc two"),
    ]


def test_replace_playlist_items_batches_100():
    stub = StubSpotifyAPI()
    client = SpotipyPlaylistClient(sp=stub)
    track_ids = [f"id{i}" for i in range(250)]
    client.replace_playlist_items("pl-1", track_ids)
    assert stub.replace_calls == [("pl-1", track_ids[:SPOTIFY_BATCH_SIZE])]
    assert stub.add_calls == [
        ("pl-1", track_ids[100:200]),
        ("pl-1", track_ids[200:250]),
    ]


def test_replace_playlist_items_exact_100_and_small():
    stub = StubSpotifyAPI()
    client = SpotipyPlaylistClient(sp=stub)
    client.replace_playlist_items("pl-1", [f"a{i}" for i in range(100)])
    assert len(stub.replace_calls) == 1
    assert len(stub.replace_calls[0][1]) == 100
    assert stub.add_calls == []
    client.replace_playlist_items("pl-1", ["x", "y"])
    assert stub.replace_calls[-1] == ("pl-1", ["x", "y"])
    assert stub.add_calls == []


def test_search_track_first_query_success_normalizes_id():
    stub = StubSpotifyAPI(search_responses=[{"tracks": {"items": [{"id": " trackId "}]}}])
    client = SpotipyPlaylistClient(sp=stub)
    assert client.search_track("Artist", "Title") == "trackId"
    assert stub.search_queries == ["track:Title artist:Artist"]
    assert stub.calls[-1][2:] == ("track", 1)


def test_search_track_falls_back_to_plain_query():
    stub = StubSpotifyAPI(
        search_responses=[
            {"tracks": {"items": []}},
            {"tracks": {"items": [{"id": "fallbackId"}]}},
        ]
    )
    client = SpotipyPlaylistClient(sp=stub)
    assert client.search_track("Artist", "Title") == "fallbackId"
    assert stub.search_queries == ["track:Title artist:Artist", "Artist Title"]


def test_search_track_no_results_or_errors_return_none():
    stub = StubSpotifyAPI(
        search_responses=[
            {"tracks": {"items": []}},
            RuntimeError("search exploded"),
        ]
    )
    client = SpotipyPlaylistClient(sp=stub)
    assert client.search_track("Artist", "Title") is None
    assert len(stub.search_queries) == 2

    stub2 = StubSpotifyAPI(
        search_responses=[
            {"tracks": {"items": [{"id": "N/A"}]}},
            {"tracks": {"items": []}},
        ]
    )
    client2 = SpotipyPlaylistClient(sp=stub2)
    assert client2.search_track("Artist", "Title") is None


def test_search_track_by_isrc_uses_isrc_query_and_normalizes_id():
    stub = StubSpotifyAPI(search_responses=[{"tracks": {"items": [{"id": " isrcTrack "}]}}])
    client = SpotipyPlaylistClient(sp=stub)
    assert client.search_track_by_isrc("USS1Z2345678") == "isrcTrack"
    assert stub.search_queries == ["isrc:USS1Z2345678"]
    assert stub.calls[-1][2:] == ("track", 1)


def test_search_track_by_isrc_no_results_or_errors_return_none():
    stub = StubSpotifyAPI(
        search_responses=[
            {"tracks": {"items": []}},
            RuntimeError("isrc search exploded"),
            {"tracks": {"items": [{"id": "N/A"}]}},
        ]
    )
    client = SpotipyPlaylistClient(sp=stub)
    assert client.search_track_by_isrc("USS1Z2345678") is None
    assert client.search_track_by_isrc("USS1Z2345678") is None
    assert client.search_track_by_isrc("USS1Z2345678") is None


class RateLimitedError(Exception):
    def __init__(self, http_status=429, headers=None):
        super().__init__("rate limited")
        self.http_status = http_status
        self.headers = headers


def test_retry_wrapper_honors_retry_after_header():
    attempts = {"count": 0}

    def flaky(q=None, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RateLimitedError(429, {"Retry-After": "2"})
        return {"tracks": {"items": [{"id": "okId"}]}}

    stub = StubSpotifyAPI()
    stub.search = flaky
    sleeps = []
    client = SpotipyPlaylistClient(sp=stub, sleep_fn=sleeps.append)
    assert client.search_track("A", "B") == "okId"
    assert attempts["count"] == 2
    assert sleeps == [2.0]


def test_retry_wrapper_exponential_backoff_and_bounded_retries():
    attempts = {"count": 0}

    def always_429(q=None, **kwargs):
        attempts["count"] += 1
        raise RateLimitedError(429, None)

    stub = StubSpotifyAPI()
    stub.search = always_429
    sleeps = []
    client = SpotipyPlaylistClient(sp=stub, sleep_fn=sleeps.append, max_retries=2, retry_base_delay=0.5)
    with pytest.raises(RateLimitedError):
        client._call(stub.search, q="x")
    assert attempts["count"] == 3  # initial + 2 retries
    assert sleeps == [0.5, 1.0]


def test_retry_wrapper_reraises_non_429_immediately():
    attempts = {"count": 0}

    def server_error(q=None, **kwargs):
        attempts["count"] += 1
        raise RateLimitedError(500, {"Retry-After": "1"})

    stub = StubSpotifyAPI()
    stub.search = server_error
    sleeps = []
    client = SpotipyPlaylistClient(sp=stub, sleep_fn=sleeps.append)
    with pytest.raises(RateLimitedError):
        client._call(stub.search, q="x")
    assert attempts["count"] == 1
    assert sleeps == []


def test_retry_wrapper_supports_spotipy_exception():
    from spotipy.exceptions import SpotifyException

    attempts = {"count": 0}

    def flaky(q=None, **kwargs):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise SpotifyException(429, -1, "rate limited", headers={"Retry-After": "0"})
        return {"ok": True}

    stub = StubSpotifyAPI()
    stub.search = flaky
    sleeps = []
    client = SpotipyPlaylistClient(sp=stub, sleep_fn=sleeps.append)
    assert client._call(stub.search, q="x") == {"ok": True}
    assert attempts["count"] == 2
    assert sleeps == [0.0]


# ---------------------------------------------------------------------------
# build_spotify_client tests (OAuth construction mocked)
# ---------------------------------------------------------------------------


def test_build_spotify_client_missing_credentials_raises_and_prints(monkeypatch, capsys):
    monkeypatch.setattr(gen, "get_config_val", lambda section, key, default=None: None)
    with pytest.raises(RuntimeError, match="credentials missing"):
        build_spotify_client()
    captured = capsys.readouterr()
    assert "Spotify credentials missing" in captured.err


def test_build_spotify_client_constructs_oauth_and_spotify(monkeypatch):
    captured = {}

    class FakeOAuth:
        def __init__(self, **kwargs):
            captured["oauth"] = kwargs

    class FakeSpotify:
        def __init__(self, auth_manager=None):
            captured["spotify_auth"] = auth_manager

    def fake_config(section, key, default=None):
        values = {
            ("SPOTIFY", "CLIENT_ID"): "cid",
            ("SPOTIFY", "CLIENT_SECRET"): "csecret",
            ("SPOTIFY", "REDIRECT_URI"): default,
        }
        return values.get((section, key), default)

    monkeypatch.setattr(gen, "SpotifyOAuth", FakeOAuth)
    monkeypatch.setattr(gen, "Spotify", FakeSpotify)
    monkeypatch.setattr(gen, "get_config_val", fake_config)

    client = build_spotify_client()
    assert isinstance(client, SpotipyPlaylistClient)
    assert captured["oauth"] == {
        "client_id": "cid",
        "client_secret": "csecret",
        "redirect_uri": "http://127.0.0.1:8888/callback",
        "scope": SPOTIFY_SCOPES,
        "cache_path": str(DEFAULT_TOKEN_CACHE_PATH),
        "open_browser": True,
    }
    assert isinstance(captured["spotify_auth"], FakeOAuth)


def _oauth_config(monkeypatch, captured, overrides=None):
    """Patch spotipy + config for ``build_spotify_client`` and record kwargs."""

    class FakeOAuth:
        def __init__(self, **kwargs):
            captured["oauth"] = kwargs

    class FakeSpotify:
        def __init__(self, auth_manager=None):
            captured["spotify_auth"] = auth_manager

    values = {
        ("SPOTIFY", "CLIENT_ID"): "cid",
        ("SPOTIFY", "CLIENT_SECRET"): "csecret",
    }
    values.update(overrides or {})

    def fake_config(section, key, default=None):
        return values.get((section, key), default)

    monkeypatch.setattr(gen, "SpotifyOAuth", FakeOAuth)
    monkeypatch.setattr(gen, "Spotify", FakeSpotify)
    monkeypatch.setattr(gen, "get_config_val", fake_config)


def test_build_spotify_client_no_browser_passes_open_browser_false(monkeypatch):
    captured = {}
    _oauth_config(monkeypatch, captured)

    build_spotify_client(open_browser=False)

    assert captured["oauth"]["open_browser"] is False
    assert captured["oauth"]["redirect_uri"] == gen.DEFAULT_REDIRECT_URI


def test_build_spotify_client_explicit_redirect_uri_overrides_config(monkeypatch):
    captured = {}
    _oauth_config(
        monkeypatch,
        captured,
        {("SPOTIFY", "REDIRECT_URI"): "http://127.0.0.1:9999/callback"},
    )

    build_spotify_client(redirect_uri="http://127.0.0.1:8080/callback")

    assert captured["oauth"]["redirect_uri"] == "http://127.0.0.1:8080/callback"
    assert captured["oauth"]["open_browser"] is True


def test_build_spotify_client_config_open_browser_false_and_redirect(monkeypatch):
    captured = {}
    _oauth_config(
        monkeypatch,
        captured,
        {
            ("SPOTIFY", "OPEN_BROWSER"): "false",
            ("SPOTIFY", "REDIRECT_URI"): "http://127.0.0.1:8080/callback",
        },
    )

    build_spotify_client()

    assert captured["oauth"]["open_browser"] is False
    assert captured["oauth"]["redirect_uri"] == "http://127.0.0.1:8080/callback"


@pytest.mark.parametrize(
    ("value", "default", "expected"),
    [
        (True, True, True),
        (False, True, False),
        ("false", True, False),
        ("TRUE", True, True),
        ("0", True, False),
        ("yes", False, True),
        (None, True, True),
        (None, False, False),
        ("bogus", True, True),
        ("bogus", False, False),
        (0, True, False),
        (1, False, True),
    ],
)
def test_coerce_bool_variants(value, default, expected):
    assert gen._coerce_bool(value, default) is expected


# ---------------------------------------------------------------------------
# run_playlist_sync orchestration tests
# ---------------------------------------------------------------------------


def test_run_sync_creates_playlists_records_state_and_descriptions(tmp_path, capsys):
    state_path = tmp_path / "state.json"
    fake = FakeSpotifyClient()
    specs = [
        make_spec("Sfera", "Weekday", "2026-12-16", ["spA", "spG"]),
        make_spec("Rythmos", "Weekday", "2026-12-15", ["spA"]),
    ]
    summary = run_playlist_sync(
        spotify_client=fake, state_path=state_path, specs=specs
    )

    assert summary.ok and summary.exit_code == 0
    assert summary.processed == 2
    assert summary.created == 2
    assert summary.updated == 0
    assert summary.failed == 0
    assert summary.skipped == 0
    assert fake.user_calls == 1
    assert fake.list_calls == 1

    assert [name for name, _desc, _pid in fake.created] == [
        "Weekday_Sfera_2026-12-16",
        "Weekday_Rythmos_2026-12-15",
    ]
    first_desc = fake.created[0][1]
    assert first_desc == f"{PLAYLIST_FOLDER_LABEL} | Weekday Sfera 2026-12-16"
    assert fake.created[0][2] == fake.playlists["Weekday_Sfera_2026-12-16"]
    assert fake.items[fake.playlists["Weekday_Sfera_2026-12-16"]] == ["spA", "spG"]
    assert fake.items[fake.playlists["Weekday_Rythmos_2026-12-15"]] == ["spA"]

    state = load_state(state_path)
    assert state["version"] == 1
    entry = state["processed"]["Weekday_Sfera_2026-12-16"]
    assert entry["playlist_id"] == fake.playlists["Weekday_Sfera_2026-12-16"]
    assert entry["station"] == "Sfera"
    assert entry["playlist_type"] == "Weekday"
    assert entry["play_date"] == "2026-12-16"
    assert entry["track_count"] == 2
    assert entry["status"] == "processed"
    assert entry["processed_at"].endswith("Z")
    datetime.fromisoformat(entry["processed_at"].replace("Z", "+00:00"))
    assert state["processed"]["Weekday_Rythmos_2026-12-15"]["status"] == "processed"
    assert "Summary:" in capsys.readouterr().out


def test_rerun_skips_processed_playlists_and_creates_no_duplicates(tmp_path):
    state_path = tmp_path / "state.json"
    fake = FakeSpotifyClient()
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA", "spG"])]

    first = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert first.created == 1
    state_after_first = json.loads(state_path.read_text(encoding="utf-8"))

    second = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert second.skipped == 1
    assert second.processed == 0
    assert second.created == 0
    assert second.failed == 0
    assert len(fake.created) == 1
    assert len(fake.playlists) == 1
    assert len(fake.replace_calls) == 1
    assert json.loads(state_path.read_text(encoding="utf-8")) == state_after_first


def test_existing_playlist_reused_when_not_in_state_crash_recovery(tmp_path):
    state_path = tmp_path / "state.json"
    name = "Weekday_Sfera_2026-12-16"
    fake = FakeSpotifyClient(
        existing_playlists={name: "existing-id"},
        playlist_items={"existing-id": ["old-track"]},
    )
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA", "spG"])]

    summary = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)

    assert summary.created == 0
    assert summary.updated == 1
    assert summary.processed == 1
    assert summary.failed == 0
    assert fake.created == []
    assert fake.replace_calls == [("existing-id", ["spA", "spG"])]
    assert fake.items["existing-id"] == ["spA", "spG"]
    state = load_state(state_path)
    assert state["processed"][name]["playlist_id"] == "existing-id"
    assert state["processed"][name]["status"] == "processed"


def test_force_replaces_existing_items_even_if_state_processed(tmp_path):
    state_path = tmp_path / "state.json"
    name = "Weekday_Sfera_2026-12-16"
    fake = FakeSpotifyClient(
        existing_playlists={name: "existing-id"},
        playlist_items={"existing-id": ["old-track"]},
    )
    save_state_atomic(
        state_path,
        {
            "version": 1,
            "processed": {
                name: {
                    "playlist_id": "existing-id",
                    "station": "Sfera",
                    "playlist_type": "Weekday",
                    "play_date": "2026-12-16",
                    "track_count": 1,
                    "status": "processed",
                    "processed_at": "2026-12-16T00:00:00Z",
                }
            },
        },
    )
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA", "spG"])]

    skipped = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert skipped.skipped == 1
    assert fake.replace_calls == []
    assert fake.items["existing-id"] == ["old-track"]

    forced = run_playlist_sync(
        spotify_client=fake, state_path=state_path, specs=specs, force=True
    )
    assert forced.updated == 1
    assert forced.processed == 1
    assert forced.created == 0
    assert fake.created == []
    assert fake.replace_calls == [("existing-id", ["spA", "spG"])]
    assert fake.items["existing-id"] == ["spA", "spG"]
    state = load_state(state_path)
    assert state["processed"][name]["track_count"] == 2


def test_force_creates_if_missing_despite_state_entry_without_playlist(tmp_path):
    state_path = tmp_path / "state.json"
    name = "Weekday_Sfera_2026-12-16"
    save_state_atomic(
        state_path,
        {"version": 1, "processed": {name: {"status": "processed", "playlist_id": "gone"}}},
    )
    fake = FakeSpotifyClient()
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA"])]
    summary = run_playlist_sync(
        spotify_client=fake, state_path=state_path, specs=specs, force=True
    )
    assert summary.created == 1
    assert fake.playlists[name].startswith("pl-")


def test_unresolved_only_playlist_skipped_without_state_mark(tmp_path):
    state_path = tmp_path / "state.json"
    fake = FakeSpotifyClient()
    specs = [
        make_spec(
            "Sfera",
            "Weekend",
            "2026-12-12",
            [],
            unresolved=[("Beta Artist", "Beta Song"), ("Unresolved Artist", "Unresolved Song")],
        )
    ]
    summary = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)

    assert summary.skipped == 1
    assert summary.processed == 0
    assert summary.created == 0
    assert summary.failed == 0
    assert summary.unresolved == 2
    assert fake.created == []
    assert fake.replace_calls == []
    assert not state_path.exists() or load_state(state_path)["processed"] == {}


def test_dry_run_makes_zero_client_calls_and_writes_no_state(tmp_path, capsys):
    state_path = tmp_path / "state.json"
    fake = FakeSpotifyClient()
    specs = [
        make_spec(
            "Sfera",
            "Weekend",
            "2026-12-12",
            ["spW"],
            unresolved=[("Beta Artist", "Beta Song")],
            rows=[{"artist": "Weekend Artist", "title": "Weekend Song"}],
        ),
        make_spec("Rythmos", "Weekday", "2026-12-15", ["spA"]),
    ]
    summary = run_playlist_sync(
        spotify_client=fake,
        state_path=state_path,
        specs=specs,
        dry_run=True,
    )
    assert summary.dry_run is True
    assert summary.planned == 2
    assert summary.processed == 0
    assert summary.created == 0
    assert summary.unresolved == 1
    assert summary.failed == 0
    assert fake.calls == []
    assert not state_path.exists()
    out = capsys.readouterr().out
    assert "Weekend_Sfera_2026-12-12" in out
    assert "Weekday_Rythmos_2026-12-15" in out
    assert "1 track(s)" in out
    assert "1 unresolved" in out
    assert "samples: Weekend Artist - Weekend Song" in out
    assert "unresolved samples: Beta Artist - Beta Song" in out
    assert "No state written; Spotify not called" in out


def test_dry_run_ignores_corrupt_existing_state_and_absent_client(tmp_path, capsys):
    state_path = tmp_path / "state.json"
    state_path.write_text("corrupt!", encoding="utf-8")
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA"])]
    summary = run_playlist_sync(
        spotify_client=None, state_path=state_path, specs=specs, dry_run=True
    )
    assert summary.planned == 1
    assert state_path.read_text(encoding="utf-8") == "corrupt!"
    assert "Weekday_Sfera_2026-12-16" in capsys.readouterr().out


def test_corrupt_state_raises_before_calling_client(tmp_path):
    state_path = tmp_path / "state.json"
    state_path.write_text("{broken", encoding="utf-8")
    fake = FakeSpotifyClient()
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA"])]
    with pytest.raises(ValueError, match="Corrupt playlist state"):
        run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert fake.calls == []


def test_failure_continues_and_persists_partial_state(tmp_path):
    state_path = tmp_path / "state.json"
    failing = "Weekday_Sfera_2026-12-16"
    ok = "Weekday_Rythmos_2026-12-15"
    fake = FakeSpotifyClient(fail_create_names={failing})
    specs = [
        make_spec("Sfera", "Weekday", "2026-12-16", ["spA"]),
        make_spec("Rythmos", "Weekday", "2026-12-15", ["spA"]),
    ]
    summary = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)

    assert summary.failed == 1
    assert summary.processed == 1
    assert summary.created == 1
    assert summary.ok is False
    assert summary.exit_code == 1
    assert len(summary.failures) == 1
    assert failing in summary.failures[0]

    state = load_state(state_path)
    assert failing not in state["processed"]
    assert state["processed"][ok]["status"] == "processed"
    assert ok in fake.playlists
    assert failing not in fake.playlists

    # Next run retries only the previously failed playlist.
    fake.fail_create_names.clear()
    second = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert second.skipped == 1
    assert second.created == 1
    assert second.failed == 0
    assert failing in fake.playlists


def test_replace_failure_is_recovered_without_duplicate_playlist(tmp_path):
    state_path = tmp_path / "state.json"
    name = "Weekday_Sfera_2026-12-16"
    fake = FakeSpotifyClient(fail_replace_once_names={name})
    specs = [make_spec("Sfera", "Weekday", "2026-12-16", ["spA", "spG"])]

    first = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert first.failed == 1
    assert first.created == 0
    assert load_state(state_path)["processed"] == {}
    assert name in fake.playlists  # playlist was created before replace failed
    created_id = fake.playlists[name]

    second = run_playlist_sync(spotify_client=fake, state_path=state_path, specs=specs)
    assert second.failed == 0
    assert second.created == 0  # existing playlist reused, no duplicate
    assert second.updated == 1
    assert len(fake.playlists) == 1
    assert fake.playlists[name] == created_id
    assert fake.items[created_id] == ["spA", "spG"]
    state = load_state(state_path)
    assert state["processed"][name]["playlist_id"] == created_id


def test_date_and_station_filters(tmp_path):
    fake = FakeSpotifyClient()
    state_path = tmp_path / "state.json"
    specs = [
        make_spec("Sfera", "Weekday", "2026-12-16", ["spA"]),
        make_spec("Sfera", "Weekday", "2026-12-17", ["spG"]),
        make_spec("Rythmos", "Weekday", "2026-12-16", ["spA"]),
        make_spec("Rythmos", "Weekend", "2026-12-12", ["spG"]),
    ]
    summary = run_playlist_sync(
        spotify_client=fake,
        state_path=state_path,
        specs=specs,
        date_filter="2026-12-16",
        station_filter="Sfera",
    )
    assert summary.planned == 1
    assert summary.created == 1
    assert [name for name, _d, _p in fake.created] == ["Weekday_Sfera_2026-12-16"]

    # Station matching is case-insensitive.
    filtered = filter_specs(specs, date_filter="2026-12-16", station_filter="rythmos")
    assert [spec.name for spec in filtered] == ["Weekday_Rythmos_2026-12-16"]

    with pytest.raises(ValueError, match="Invalid date filter"):
        filter_specs(specs, date_filter="16-12-2026")

    # Invalid date fails before any Spotify call when running sync.
    fake2 = FakeSpotifyClient()
    with pytest.raises(ValueError, match="Invalid date filter"):
        run_playlist_sync(
            spotify_client=fake2,
            state_path=tmp_path / "state2.json",
            specs=specs,
            date_filter="bad-date",
        )
    assert fake2.calls == []


def test_run_sync_requires_client_when_not_dry_run(tmp_path):
    with pytest.raises(ValueError, match="spotify_client is required"):
        run_playlist_sync(
            spotify_client=None,
            state_path=tmp_path / "state.json",
            specs=[make_spec("Sfera", "Weekday", "2026-12-16", ["spA"])],
        )


def test_run_sync_loads_specs_from_db_and_resolves_with_search(tmp_path, db_conn, sample_db):
    db_path = sample_db[1]
    state_path = tmp_path / "state.json"
    fake = FakeSpotifyClient()

    def fake_search(artist, title):
        return None

    fake.search_track = fake_search
    summary = run_playlist_sync(
        spotify_client=fake,
        state_path=state_path,
        db_path=db_path,
        date_filter="2026-12-16",
        station_filter="Sfera",
    )
    assert summary.planned == 1
    assert summary.created == 1
    assert fake.created[0][0] == "Weekday_Sfera_2026-12-16"
    assert fake.items[fake.playlists["Weekday_Sfera_2026-12-16"]] == ["spA", "spG", "spFcase"]


def test_run_playlist_sync_real_path_wires_isrc_search_fn(tmp_path, db_conn, sample_db):
    """Real (non-dry-run) DB path must pass ``search_track_by_isrc`` to the resolver.

    Sfera view rows carry no ISRC columns and this track has no ``spotify_id``,
    so resolution must read ``sp_isrc`` from ``tracks`` and resolve it through
    the Spotify ISRC search (never the artist/title text search).
    """
    db_path = sample_db[1]
    state_path = tmp_path / "state.json"

    db_conn.execute(
        "INSERT INTO tracks (id, artist, title, spotify_id, sh_isrc, sp_isrc) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (13, "Isrc Only Artist", "Isrc Only Song", None, None, "US-S1Z-23-45678"),
    )
    db_conn.execute(
        "INSERT INTO broadcast_logs (station_id, track_id, timestamp) VALUES (?, ?, ?)",
        (3, 13, "2026-12-16 23:45:00"),
    )
    db_conn.commit()

    fake = FakeSpotifyClient(isrc_results={"USS1Z2345678": "isrcOnlyId"})

    def fake_text_search(artist, title):
        fake.calls.append(("search_track", artist, title))
        return None

    fake.search_track = fake_text_search

    summary = run_playlist_sync(
        spotify_client=fake,
        state_path=state_path,
        db_path=db_path,
        date_filter="2026-12-16",
        station_filter="Sfera",
    )

    assert summary.planned == 1
    assert summary.created == 1
    assert summary.failed == 0
    assert summary.unresolved == 0
    assert ("search_track_by_isrc", "USS1Z2345678") in fake.calls
    # The ISRC-resolved track must never fall back to the artist/title search
    # (other playlists may still text-search their own unresolved rows).
    assert ("search_track", "Isrc Only Artist", "Isrc Only Song") not in fake.calls
    playlist_id = fake.playlists["Weekday_Sfera_2026-12-16"]
    assert fake.items[playlist_id] == ["spA", "spG", "spFcase", "isrcOnlyId"]


# ---------------------------------------------------------------------------
# CLI tests (offline, temp DB)
# ---------------------------------------------------------------------------


def test_cli_dry_run_lists_plan_and_writes_no_state(tmp_path, sample_db, capsys):
    db_path = sample_db[1]
    state_path = tmp_path / "cli_state.json"
    exit_code = cli.main(
        ["--dry-run", "--db", str(db_path), "--state", str(state_path)]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Weekday_Sfera_2026-12-16" in out
    assert "Weekend_Sfera_2026-12-12" in out
    assert "Weekday_Rythmos_2026-12-15" in out
    assert "Weekend_Rythmos_2026-12-13: 0 track(s), 1 unresolved" in out
    assert not state_path.exists()


def test_cli_dry_run_respects_date_and_station(tmp_path, sample_db, capsys):
    db_path = sample_db[1]
    state_path = tmp_path / "cli_state.json"
    exit_code = cli.main(
        [
            "--dry-run",
            "--db",
            str(db_path),
            "--state",
            str(state_path),
            "--date",
            "2026-12-15",
            "--station",
            "Rythmos",
        ]
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Weekday_Rythmos_2026-12-15" in out
    assert "Weekday_Sfera_2026-12-16" not in out
    assert "Planned 1 playlist(s)" in out
    assert not state_path.exists()


def test_cli_missing_db_returns_nonzero(tmp_path, capsys):
    exit_code = cli.main(["--dry-run", "--db", str(tmp_path / "missing.db")])
    assert exit_code == 1
    assert "database not found" in capsys.readouterr().err.lower()


def test_cli_missing_views_returns_nonzero(tmp_path, capsys):
    db_path = tmp_path / "empty.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE dummy (x)")
    conn.commit()
    conn.close()
    exit_code = cli.main(["--dry-run", "--db", str(db_path), "--state", str(tmp_path / "s.json")])
    assert exit_code == 1
    assert "sfera_late_night_songs" in capsys.readouterr().err


class CliFakeSpotifyClient(FakeSpotifyClient):
    """``FakeSpotifyClient`` plus the text-search hook ``main`` wires in.

    ``main()`` reads ``client.search_track`` directly when it builds the
    resolver, so the CLI tests need a no-op text search. Returning ``None``
    keeps resolution at the DB/ISRC layers (the sample rows carry direct
    ``spotify_id`` values).
    """

    def search_track(self, artist, title):
        self.calls.append(("search_track", artist, title))
        return None


def test_cli_no_browser_and_redirect_uri_forwarded(monkeypatch, tmp_path, sample_db):
    captured = {}
    fake_client = CliFakeSpotifyClient()

    def fake_build_spotify_client(open_browser=None, redirect_uri=None):
        captured["open_browser"] = open_browser
        captured["redirect_uri"] = redirect_uri
        return fake_client

    # ``main`` resolves the module-global imported by name, so patch it on cli.
    monkeypatch.setattr(cli, "build_spotify_client", fake_build_spotify_client)

    state_path = tmp_path / "s1.json"
    exit_code = cli.main(
        [
            "--no-browser",
            "--redirect-uri",
            "http://127.0.0.1:8080/callback",
            "--db",
            str(sample_db[1]),
            "--state",
            str(state_path),
        ]
    )

    assert exit_code == 0
    assert captured == {
        "open_browser": False,
        "redirect_uri": "http://127.0.0.1:8080/callback",
    }
    assert fake_client.user_calls == 1
    assert fake_client.list_calls == 1
    created = [name for name, _description, _playlist_id in fake_client.created]
    assert "Weekday_Sfera_2026-12-16" in created
    assert "Weekend_Sfera_2026-12-12" in created
    assert "Weekday_Rythmos_2026-12-15" in created
    # Zero resolved tracks -> skipped, so it is never created.
    assert "Weekend_Rythmos_2026-12-13" not in created
    assert state_path.exists()

    # Defaults (no flags) are forwarded as None so the generator falls back to
    # config/env defaults.
    captured_defaults = {}
    default_client = CliFakeSpotifyClient()

    def fake_build_defaults(open_browser=None, redirect_uri=None):
        captured_defaults["open_browser"] = open_browser
        captured_defaults["redirect_uri"] = redirect_uri
        return default_client

    monkeypatch.setattr(cli, "build_spotify_client", fake_build_defaults)
    default_exit = cli.main(
        ["--db", str(sample_db[1]), "--state", str(tmp_path / "s1-defaults.json")]
    )

    assert default_exit == 0
    assert captured_defaults == {"open_browser": None, "redirect_uri": None}


def test_cli_auth_error_prints_hint_instead_of_traceback(
    monkeypatch, tmp_path, sample_db, capsys
):
    def failing_build_spotify_client(open_browser=None, redirect_uri=None):
        raise EOFError("No stdin available to paste the redirected authorization URL")

    monkeypatch.setattr(cli, "build_spotify_client", failing_build_spotify_client)

    state_path = tmp_path / "s.json"
    exit_code = cli.main(["--db", str(sample_db[1]), "--state", str(state_path)])

    assert exit_code == 1
    err = capsys.readouterr().err
    assert "No stdin available" in err
    assert "HINT:" in err
    assert cli._AUTH_HINT in err
    assert not state_path.exists()

    # Non-auth errors (bad --date ValueError during dry-run) get no auth hint.
    value_state = tmp_path / "s2.json"
    value_exit = cli.main(
        [
            "--dry-run",
            "--date",
            "2020-99-99",
            "--db",
            str(sample_db[1]),
            "--state",
            str(value_state),
        ]
    )
    assert value_exit == 1
    value_err = capsys.readouterr().err
    assert "HINT:" not in value_err
    assert not value_state.exists()
