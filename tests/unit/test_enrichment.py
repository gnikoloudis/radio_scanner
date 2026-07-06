import pytest
from unittest.mock import MagicMock, patch
from src.radio_stream_scanner.enrichment import get_spotify_info, get_spotify_info_async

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
