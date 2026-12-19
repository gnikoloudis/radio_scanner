import time

import pytest
import spotipy
from unittest.mock import AsyncMock, MagicMock, patch
from src.radio_stream_scanner import enrichment, enricher
from src.radio_stream_scanner.enrichment import get_spotify_info, get_spotify_info_async


_COUNTER_DEFAULTS = {
    "duplispot_lookups": 0,
    "spotify_searches": 0,
    "spotify_track_calls": 0,
    "spotify_429s": 0,
    "spotify_cooldown_blocks": 0,
}


@pytest.fixture(autouse=True)
def _reset_enrichment_state():
    """Isolate module-level state between tests and avoid rate-limit waits."""
    enrichment._spotify_cooldown_until = 0.0
    enrichment._spotify_backoff = 1.0
    enrichment._spotify_last_call = time.time() - 1000.0
    enrichment._ENRICH_COUNTERS = dict(_COUNTER_DEFAULTS)
    enricher._ENRICH_MISS_CACHE = {}
    yield
    enrichment._spotify_cooldown_until = 0.0
    enrichment._spotify_backoff = 1.0
    enrichment._spotify_last_call = time.time() - 1000.0
    enrichment._ENRICH_COUNTERS = dict(_COUNTER_DEFAULTS)
    enricher._ENRICH_MISS_CACHE = {}


@patch("src.radio_stream_scanner.enrichment.sp")
def test_spotify_enrichment_success(mock_sp):
    mock_sp.search.return_value = {
        "tracks": {
            "items": [
                {
                    "album": {"release_date": "2024-02-15", "name": "Standard Album", "images": [{"url": "https://cover.jpg"}]},
                    "popularity": 78,
                    "id": "mock_spotify_id_123",
                    "external_ids": {"isrc": "US-S1-23-45678"}
                }
            ]
        }
    }
    
    info = get_spotify_info("Dua Lipa", "Houdini")
    assert info["year"] == "2024"
    assert info["album"] == "Standard Album"
    assert info["popularity"] == 78
    assert info["spotify_id"] == "mock_spotify_id_123"
    assert info["sp_isrc"] == "US-S1-23-45678"
    assert info["cover_url"] == "https://cover.jpg"

@patch("src.radio_stream_scanner.enrichment.sp")
def test_spotify_enrichment_no_match(mock_sp):
    mock_sp.search.return_value = {"tracks": {"items": []}}
    info = get_spotify_info("Nonexistent", "Track")
    assert info["year"] == "Unknown"
    assert info["album"] == "N/A"
    assert info["popularity"] == 0
    assert info["spotify_id"] == "N/A"
    assert info["sp_isrc"] == "N/A"
    assert info["cover_url"] == "N/A"

@patch("src.radio_stream_scanner.enrichment.sp")
def test_spotify_enrichment_api_failure(mock_sp):
    mock_sp.search.side_effect = Exception("API connection timeout")
    info = get_spotify_info("Artist", "Track")
    assert info["year"] == "Unknown"
    assert info["album"] == "N/A"
    assert info["popularity"] == 0
    assert info["spotify_id"] == "N/A"
    assert info["sp_isrc"] == "N/A"
    assert info["cover_url"] == "N/A"

@patch("src.radio_stream_scanner.enrichment.sp")
def test_spotify_enrichment_release_date_variations(mock_sp):
    # Test case 1: release_date is None
    mock_sp.search.return_value = {
        "tracks": {
            "items": [
                {
                    "album": {"release_date": None, "name": "Test Album", "images": []},
                    "popularity": 50,
                    "id": "mock_id",
                    "external_ids": {"isrc": "US-S1"}
                }
            ]
        }
    }
    info = get_spotify_info("Artist", "Track")
    assert info["year"] == "Unknown"
    
    # Test case 2: release_date is empty string
    mock_sp.search.return_value["tracks"]["items"][0]["album"]["release_date"] = ""
    info = get_spotify_info("Artist", "Track")
    assert info["year"] == "Unknown"
    
    # Test case 3: release_date is missing
    del mock_sp.search.return_value["tracks"]["items"][0]["album"]["release_date"]
    info = get_spotify_info("Artist", "Track")
    assert info["year"] == "Unknown"

def test_spotify_live_greek_songs_integration():
    from src.radio_stream_scanner.enrichment import sp
    if sp:
        info1 = get_spotify_info("Nikos Oikonomopoulos", "Me Liga Logia")
        assert info1["spotify_id"] != "N/A"
        assert info1["popularity"] > 0
        assert info1["cover_url"] != "N/A"
        
        info2 = get_spotify_info("Thodoris Ferris", "Eipes")
        assert info2["spotify_id"] != "N/A"
        assert info2["popularity"] > 0
        assert info2["cover_url"] != "N/A"

@pytest.mark.asyncio
@patch("src.radio_stream_scanner.enrichment.sp")
async def test_get_spotify_info_async_throttling(mock_sp):
    mock_sp.search.return_value = {
        "tracks": {
            "items": [
                {
                    "album": {"release_date": "2024-02-15", "name": "Standard Album", "images": []},
                    "popularity": 78,
                    "id": "mock_spotify_id",
                    "external_ids": {"isrc": "US-S1"}
                }
            ]
        }
    }
    
    # Verify that get_spotify_info_async runs successfully
    info = await get_spotify_info_async("Dua Lipa", "Houdini")
    assert info["spotify_id"] == "mock_spotify_id"
    assert mock_sp.search.call_count == 1


# ---------------------------------------------------------------------------
# Enricher cache / miss-cache / cover-enqueue behaviour
# ---------------------------------------------------------------------------

def _record(**overrides) -> dict:
    rec = {
        "id": 7,
        "station_id": 1,
        "artist": "Dua Lipa",
        "title": "Houdini",
        "captured_at": "2026-01-01 12:00:00",
        "label": "Shazam Label",
        "sh_isrc": "SH-ISRC",
        "retries": 0,
        "max_retries": 3,
    }
    rec.update(overrides)
    return rec


@pytest.mark.asyncio
async def test_process_enrichment_cache_hit_skips_apis_and_writes_broadcast_log():
    track = {
        "id": 42, "artist": "Dua Lipa", "title": "Houdini",
        "release_year": "2024", "album": "Album", "popularity": 78,
        "spotify_id": "sp123", "cover_url": "https://cover.jpg",
        "sp_isrc": "ISRC1", "label": "Label", "sh_isrc": "SH1",
    }
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=True)) as m_claim,
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=track)) as m_get,
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "add_pending_cover", new=AsyncMock()) as m_cover,
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher.db, "get_or_create_track", new=AsyncMock()) as m_create,
        patch.object(enricher.db, "add_related_track_relation", new=AsyncMock()),
        patch.object(enricher, "_duplispot_lookup") as m_ds,
        patch.object(enricher, "search_spotify_track_metadata") as m_search,
    ):
        ok = await enricher.process_enrichment(_record())

    assert ok is True
    m_claim.assert_awaited_once_with(7)
    m_get.assert_awaited_once_with("Dua Lipa", "Houdini")
    assert m_ds.call_count == 0
    assert m_search.call_count == 0
    assert m_create.call_count == 0
    m_log.assert_awaited_once_with(1, 42, "2026-01-01 12:00:00")
    m_del.assert_awaited_once_with("pending_enrichments", 7)
    assert m_cover.call_count == 0


@pytest.mark.asyncio
async def test_process_enrichment_cache_hit_enqueues_cover_when_cover_missing():
    track = {
        "id": 42, "artist": "Dua Lipa", "title": "Houdini",
        "release_year": "N/A", "album": "N/A", "popularity": 0,
        "spotify_id": "sp123", "cover_url": "N/A",
        "sp_isrc": "N/A", "label": "N/A", "sh_isrc": "N/A",
    }
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=True)),
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=track)),
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "add_pending_cover", new=AsyncMock()) as m_cover,
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher, "_duplispot_lookup") as m_ds,
        patch.object(enricher, "search_spotify_track_metadata") as m_search,
    ):
        ok = await enricher.process_enrichment(_record())

    assert ok is True
    assert m_ds.call_count == 0
    assert m_search.call_count == 0
    m_log.assert_awaited_once_with(1, 42, "2026-01-01 12:00:00")
    m_cover.assert_awaited_once_with(42, "sp123")
    m_del.assert_awaited_once_with("pending_enrichments", 7)


@pytest.mark.asyncio
async def test_process_enrichment_no_duplicate_duplispot_lookup():
    ds_data = {
        "year": "2020", "album": "DS Album", "popularity": 0,
        "spotify_id": "dsid", "sp_isrc": "DSISRC", "cover_url": "N/A",
        "label": "DS Label", "sh_isrc": "N/A",
    }
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=True)),
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=None)),
        patch.object(enricher.db, "get_or_create_track", new=AsyncMock(return_value=55)) as m_create,
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "add_pending_cover", new=AsyncMock()) as m_cover,
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher, "_duplispot_lookup", return_value=ds_data) as m_ds,
        patch.object(enricher, "search_spotify_track_metadata", return_value=dict(enrichment._DEFAULT_META)) as m_search,
    ):
        ok = await enricher.process_enrichment(_record())

    assert ok is True
    assert m_ds.call_count == 1
    assert m_search.call_count == 0
    m_create.assert_awaited_once()
    m_log.assert_awaited_once_with(1, 55, "2026-01-01 12:00:00")
    m_cover.assert_awaited_once_with(55, "dsid")
    m_del.assert_awaited_once_with("pending_enrichments", 7)


@pytest.mark.asyncio
async def test_process_enrichment_miss_cache_skips_apis_within_ttl():
    key = ("unknown artist", "unknown title")
    ts = time.time()
    enricher._ENRICH_MISS_CACHE[key] = ts
    rec = _record(id=8, artist="Unknown Artist", title="Unknown Title")
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=True)),
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=None)),
        patch.object(enricher.db, "get_or_create_track", new=AsyncMock(return_value=60)) as m_create,
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "add_pending_cover", new=AsyncMock()) as m_cover,
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher, "_duplispot_lookup") as m_ds,
        patch.object(enricher, "search_spotify_track_metadata") as m_search,
    ):
        ok = await enricher.process_enrichment(rec)

    assert ok is True
    assert m_ds.call_count == 0
    assert m_search.call_count == 0
    meta = m_create.await_args.args[2]
    assert meta["label"] == "Shazam Label"
    assert meta["sh_isrc"] == "SH-ISRC"
    assert meta["spotify_id"] == "N/A"
    assert m_log.call_count == 1
    assert m_cover.call_count == 0
    m_del.assert_awaited_once_with("pending_enrichments", 8)
    # Timestamp is not refreshed while the entry is still within TTL.
    assert enricher._ENRICH_MISS_CACHE[key] == ts


@pytest.mark.asyncio
async def test_process_enrichment_claim_won_processes_and_writes_log():
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=True)) as m_claim,
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=None)) as m_get,
        patch.object(enricher.db, "get_or_create_track", new=AsyncMock(return_value=55)) as m_create,
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "add_pending_cover", new=AsyncMock()),
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher, "_duplispot_lookup") as m_ds,
        patch.object(enricher, "search_spotify_track_metadata") as m_search,
    ):
        ok = await enricher.process_enrichment(_record())

    assert ok is True
    m_claim.assert_awaited_once_with(7)
    m_get.assert_awaited_once_with("Dua Lipa", "Houdini")
    m_create.assert_awaited_once()
    m_log.assert_awaited_once_with(1, 55, "2026-01-01 12:00:00")
    m_del.assert_awaited_once_with("pending_enrichments", 7)


@pytest.mark.asyncio
async def test_process_enrichment_claim_lost_skips_everything():
    with (
        patch.object(enricher.db, "claim_pending_enrichment", new=AsyncMock(return_value=False)) as m_claim,
        patch.object(enricher.db, "add_broadcast_log", new=AsyncMock()) as m_log,
        patch.object(enricher.db, "get_or_create_track", new=AsyncMock(return_value=55)) as m_create,
        patch.object(enricher.db, "get_track_by_artist_title", new=AsyncMock(return_value=None)) as m_get,
        patch.object(enricher.db, "_delete", new=AsyncMock()) as m_del,
        patch.object(enricher.db, "update_pending_enrichment", new=AsyncMock()) as m_upd,
        patch.object(enricher, "_duplispot_lookup") as m_ds,
        patch.object(enricher, "search_spotify_track_metadata") as m_search,
    ):
        ok = await enricher.process_enrichment(_record())

    assert ok is False
    m_claim.assert_awaited_once_with(7)
    assert m_log.call_count == 0
    assert m_create.call_count == 0
    assert m_get.call_count == 0
    assert m_del.call_count == 0
    assert m_upd.call_count == 0
    assert m_ds.call_count == 0
    assert m_search.call_count == 0


@pytest.mark.asyncio
async def test_claim_pending_enrichment_returns_bool(tmp_path):
    import src.database.db_client as dbc
    import aiosqlite

    db_path = tmp_path / "claim_test.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.execute("""
            CREATE TABLE pending_enrichments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                status TEXT,
                updated_at TEXT
            )
        """)
        await conn.execute(
            "INSERT INTO pending_enrichments (id, status, updated_at) VALUES (?, ?, ?)",
            (1, "pending", "2026-01-01T00:00:00"),
        )
        await conn.execute(
            "INSERT INTO pending_enrichments (id, status, updated_at) VALUES (?, ?, ?)",
            (2, "processing", "2026-01-01T00:00:00"),
        )
        await conn.commit()

    client = dbc.DatabaseClient()
    with patch.object(dbc, "_using_turso", False), \
         patch.object(dbc, "SQLITE_PATH", str(db_path), create=True):
        first = await client.claim_pending_enrichment(1)
        second = await client.claim_pending_enrichment(1)
        already_processing = await client.claim_pending_enrichment(2)
        missing = await client.claim_pending_enrichment(999)

    assert first is True
    assert second is False
    assert already_processing is False
    assert missing is False


# ---------------------------------------------------------------------------
# Spotify rate-limit / retry wrapper
# ---------------------------------------------------------------------------

def test_spotify_request_with_retry_immediate_raise_during_cooldown():
    enrichment._spotify_cooldown_until = time.time() + 60.0
    func = MagicMock(return_value={"ok": True})
    with patch("src.radio_stream_scanner.enrichment.time.sleep") as m_sleep:
        with pytest.raises(spotipy.exceptions.SpotifyException) as exc:
            enrichment.spotify_request_with_retry(func)

    assert exc.value.http_status == 429
    assert exc.value.code == "cooldown"
    assert "in cooldown" in (exc.value.msg or "")
    assert "remaining" in (exc.value.msg or "")
    assert func.call_count == 0
    assert m_sleep.call_count == 0
    assert enrichment._ENRICH_COUNTERS["spotify_cooldown_blocks"] == 1


def test_spotify_request_with_retry_429_retries_after_with_jitter():
    err = spotipy.exceptions.SpotifyException(429, -1, "rate limited", headers={"Retry-After": "3"})
    func = MagicMock(side_effect=err)
    with (
        patch("src.radio_stream_scanner.enrichment.time.sleep") as m_sleep,
        patch("src.radio_stream_scanner.enrichment.random.uniform", return_value=0.5),
    ):
        with pytest.raises(spotipy.exceptions.SpotifyException):
            enrichment.spotify_request_with_retry(func)

    assert func.call_count == 1
    # base_wait = min(3, 60) = 3; wait_time = 3 + 0.5 = 3.5
    m_sleep.assert_called_once_with(3.5)
    assert enrichment._ENRICH_COUNTERS["spotify_429s"] == 1
    assert enrichment._spotify_backoff == 2.0
    assert enrichment._spotify_cooldown_until > time.time()


def test_fetch_cover_routes_through_retry_wrapper():
    mock_sp = MagicMock()
    mock_sp.track.return_value = {
        "album": {
            "images": [
                {"url": "https://small.jpg", "height": 64, "width": 64},
                {"url": "https://medium.jpg", "height": 300, "width": 300},
                {"url": "https://large.jpg", "height": 640, "width": 640},
            ]
        }
    }
    real_wrapper = enrichment.spotify_request_with_retry
    with (
        patch.object(enrichment, "sp", mock_sp),
        patch.object(enrichment, "spotify_request_with_retry", wraps=real_wrapper) as m_wrap,
    ):
        cover = enrichment.fetch_cover_from_spotify("sid123")

    assert cover == "https://medium.jpg"
    m_wrap.assert_called_once_with(mock_sp.track, "sid123")
    assert mock_sp.track.call_count == 1
    assert enrichment._ENRICH_COUNTERS["spotify_track_calls"] == 1


# ---------------------------------------------------------------------------
# Cooldown pausing in the async loops
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_enrichment_loop_pauses_during_cooldown():
    with (
        patch.object(enricher.db, "get_pending_enrichments", new=AsyncMock(return_value=[])) as m_pending,
        patch.object(enricher, "spotify_cooldown_remaining", return_value=5.0),
        patch("src.radio_stream_scanner.enricher.asyncio.sleep", new=AsyncMock()) as m_sleep,
    ):
        await enricher.enrichment_loop(stop_after=1)

    m_pending.assert_not_awaited()
    assert m_sleep.await_count >= 1
    m_sleep.assert_awaited_once_with(5.0)


@pytest.mark.asyncio
async def test_process_cover_enrichment_pauses_during_cooldown():
    with (
        patch.object(enricher.db, "get_pending_covers", new=AsyncMock(return_value=[])) as m_covers,
        patch.object(enricher, "spotify_cooldown_remaining", return_value=7.0),
        patch("src.radio_stream_scanner.enricher.asyncio.sleep", new=AsyncMock()) as m_sleep,
    ):
        await enricher.process_cover_enrichment(stop_after=1)

    m_covers.assert_not_awaited()
    assert m_sleep.await_count >= 1
    m_sleep.assert_awaited_once_with(7.0)


# ---------------------------------------------------------------------------
# Case-insensitive track lookup
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_get_track_by_artist_title_case_insensitive(tmp_path):
    import src.database.db_client as dbc
    import aiosqlite

    db_path = tmp_path / "case_test.db"
    async with aiosqlite.connect(db_path) as conn:
        await conn.execute("""
            CREATE TABLE tracks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artist TEXT NOT NULL,
                title TEXT NOT NULL,
                release_year TEXT,
                album TEXT,
                popularity INTEGER,
                spotify_id TEXT,
                label TEXT,
                sh_isrc TEXT,
                sp_isrc TEXT,
                cover_url TEXT,
                created_at TEXT,
                UNIQUE(artist, title)
            )
        """)
        await conn.execute(
            "INSERT INTO tracks (artist, title, release_year, album, popularity, spotify_id, label, sh_isrc, sp_isrc, cover_url, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("Coldplay", "Viva La Vida", "2008", "Viva", 90, "sp1", "Label", "SH1", "ISRC1", "N/A", "2026-01-01"),
        )
        await conn.commit()

    client = dbc.DatabaseClient()
    with patch.object(dbc, "_using_turso", False), \
         patch.object(dbc, "SQLITE_PATH", str(db_path), create=True):
        row = await client.get_track_by_artist_title("  coldplay ", "VIVA la vida")
        missing = await client.get_track_by_artist_title("", "Viva La Vida")

    assert row is not None
    assert row["artist"] == "Coldplay"
    assert row["title"] == "Viva La Vida"
    assert row["spotify_id"] == "sp1"
    assert missing is None
