import pytest
import sqlite3
from unittest.mock import AsyncMock, MagicMock, patch
from src.database.db_client import DatabaseClient

class MockExecuteContext:
    def __init__(self, cursor):
        self.cursor = cursor
    def __await__(self):
        async def _dummy():
            return self.cursor
        return _dummy().__await__()
    async def __aenter__(self):
        return self.cursor
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

@pytest.mark.asyncio
async def test_query_sqlite_retries_on_locked():
    client = DatabaseClient()
    
    mock_db = AsyncMock()
    mock_cursor = AsyncMock()
    
    # Configure mock cursor to return a dummy row
    mock_cursor.fetchone.return_value = {"id": 1, "name": "Best_926"}
    
    # db.execute must be a MagicMock (not AsyncMock) so calling it returns
    # the MockExecuteContext immediately rather than wrapping it in a coroutine.
    mock_db.execute = MagicMock(return_value=MockExecuteContext(mock_cursor))
    
    attempts = 0
    class MockConnectContext:
        async def __aenter__(self):
            nonlocal attempts
            attempts += 1
            if attempts < 3:
                raise sqlite3.OperationalError("database is locked")
            return mock_db
            
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    # Patch the sleep function to speed up tests
    with patch("aiosqlite.connect", return_value=MockConnectContext()):
        with patch("asyncio.sleep", AsyncMock()) as mock_sleep:
            res = await client._query_sqlite("SELECT * FROM stations WHERE name = ?", ("Best_926",), "one")
            assert attempts == 3
            assert res == {"id": 1, "name": "Best_926"}
            assert mock_sleep.call_count == 2

@pytest.mark.asyncio
async def test_query_sqlite_raises_after_max_retries():
    client = DatabaseClient()
    
    attempts = 0
    class MockConnectContextFail:
        async def __aenter__(self):
            nonlocal attempts
            attempts += 1
            raise sqlite3.OperationalError("database is locked")
            
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass

    with patch("aiosqlite.connect", return_value=MockConnectContextFail()):
        with patch("asyncio.sleep", AsyncMock()) as mock_sleep:
            with pytest.raises(sqlite3.OperationalError, match="database is locked"):
                await client._query_sqlite("SELECT * FROM stations", (), "all")
            assert attempts == 5
            assert mock_sleep.call_count == 4

@pytest.mark.asyncio
async def test_get_or_create_track_updates_missing_fields():
    client = DatabaseClient()
    
    existing_track = {
        "id": 101,
        "artist": "Coldplay",
        "title": "Viva La Vida",
        "release_year": "2008",
        "album": "Viva La Vida",
        "popularity": 90,
        "spotify_id": "1mea3bSkSGXuIRvnydlB5b",
        "cover_url": "https://cover.jpg",
        "sp_isrc": "GBAYE0800265",
        "label": None,      # Missing field
        "sh_isrc": None     # Missing field
    }
    
    # We want to patch _query_sqlite to mock DB calls
    async def mock_query(query, params=(), fetch="all"):
        if "SELECT id, artist" in query:
            return existing_track
        elif "UPDATE tracks SET" in query:
            # Check that label and sh_isrc are being updated
            assert "label = ?" in query
            assert "sh_isrc = ?" in query
            assert "Coldplay Label" in params
            assert "SHAZAM_123" in params
            return None
        return None

    meta = {
        "year": "2008",
        "album": "Viva La Vida",
        "popularity": 90,
        "spotify_id": "1mea3bSkSGXuIRvnydlB5b",
        "cover_url": "https://cover.jpg",
        "sp_isrc": "GBAYE0800265",
        "label": "Coldplay Label",
        "sh_isrc": "SHAZAM_123"
    }

    with patch.object(DatabaseClient, "_query_sqlite", side_effect=mock_query) as mock_q:
        with patch("src.database.db_client.DB_TYPE", "sqlite"):
            track_id = await client.get_or_create_track("Coldplay", "Viva La Vida", meta)
            assert track_id == 101
            assert mock_q.call_count == 2 # 1 select, 1 update

@pytest.mark.asyncio
async def test_get_or_create_track_updates_null_with_defaults():
    client = DatabaseClient()
    
    existing_track = {
        "id": 102,
        "artist": "Artist",
        "title": "Track",
        "release_year": None,
        "album": None,
        "popularity": None,
        "spotify_id": None,
        "cover_url": None,
        "sp_isrc": None,
        "label": None,
        "sh_isrc": None
    }
    
    # Verify that default values ("N/A", "Unknown", 0) are saved if database columns are currently NULL
    async def mock_query(query, params=(), fetch="all"):
        if "SELECT id, artist" in query:
            return existing_track
        elif "UPDATE tracks SET" in query:
            assert "spotify_id = ?" in query
            assert "release_year = ?" in query
            assert "album = ?" in query
            assert "popularity = ?" in query
            assert "N/A" in params
            assert "Unknown" in params
            assert 0 in params
            return None
        return None

    meta = {
        "year": "Unknown",
        "album": "N/A",
        "popularity": 0,
        "spotify_id": "N/A",
        "cover_url": "N/A",
        "sp_isrc": "N/A",
        "label": "Shazam Label",
        "sh_isrc": "SH_ISRC"
    }

    with patch.object(DatabaseClient, "_query_sqlite", side_effect=mock_query) as mock_q:
        with patch("src.database.db_client.DB_TYPE", "sqlite"):
            track_id = await client.get_or_create_track("Artist", "Track", meta)
            assert track_id == 102
            assert mock_q.call_count == 2

@pytest.mark.asyncio
async def test_get_or_create_track_handles_integrity_error():
    client = DatabaseClient()
    
    # Simulating a race condition: SELECT returns None, but INSERT raises IntegrityError
    # because another task inserted the track in the meantime. The function should
    # catch it and SELECT the newly inserted track's ID.
    async def mock_query(query, params=(), fetch="all"):
        if "SELECT id" in query:
            if "WHERE artist = ?" in query:
                # First SELECT returns None, indicating the track doesn't exist
                if len(params) == 2 and params[0] == "Coldplay":
                    # If this is the recovery SELECT, return the record
                    if "SELECT id FROM tracks" in query:
                        return {"id": 105}
                    return None
            return None
        elif "INSERT INTO tracks" in query:
            raise sqlite3.IntegrityError("UNIQUE constraint failed: tracks.artist, tracks.title")
        return None

    meta = {
        "year": "2008",
        "album": "Viva La Vida",
        "popularity": 90,
        "spotify_id": "1mea3bSkSGXuIRvnydlB5b"
    }

    with patch.object(DatabaseClient, "_query_sqlite", side_effect=mock_query) as mock_q:
        with patch("src.database.db_client.DB_TYPE", "sqlite"):
            track_id = await client.get_or_create_track("Coldplay", "Viva La Vida", meta)
            assert track_id == 105
            assert mock_q.call_count == 3 # 1 select (fail), 1 insert (exception), 1 select (recovery)
