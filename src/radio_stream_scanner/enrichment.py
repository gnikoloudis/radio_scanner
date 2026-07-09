import spotipy
from spotipy.oauth2 import SpotifyClientCredentials
import requests
from requests.adapters import HTTPAdapter
from .config import log_event
from ..utils.config_loader import get_config_val

try:
    from urllib3.util import Retry
    
    session = requests.Session()
    retry_strategy = Retry(
        total=3,
        connect=None,
        read=False,
        allowed_methods=frozenset(['GET', 'POST', 'PUT', 'DELETE']),
        status=3,
        backoff_factor=0.5,
        status_forcelist=(500, 502, 503, 504),
        retry_after_max=5
    )
    adapter = HTTPAdapter(pool_connections=100, pool_maxsize=100, max_retries=retry_strategy)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    auth_manager = SpotifyClientCredentials(
        client_id=get_config_val("SPOTIFY", "CLIENT_ID"), 
        client_secret=get_config_val("SPOTIFY", "CLIENT_SECRET"),
        requests_session=session
    )
    sp = spotipy.Spotify(client_credentials_manager=auth_manager, requests_session=session)
except Exception as e:
    log_event(f"Failed to initialize Spotify credentials: {e}", "warning")
    sp = None

import time
import random

_spotify_last_call = 0.0
from .config import ENRICHER_RATE_PER_MINUTE
_spotify_min_interval = max(0.3, 60.0 / ENRICHER_RATE_PER_MINUTE)
_spotify_backoff = 1.0

def _spotify_rate_limit():
    global _spotify_last_call, _spotify_backoff, _spotify_min_interval
    interval = _spotify_min_interval * _spotify_backoff
    now = time.time()
    since_last = now - _spotify_last_call
    if since_last < interval:
        time.sleep(interval - since_last)
    _spotify_last_call = time.time()
    # slowly decay backoff on successful calls
    _spotify_backoff = max(1.0, _spotify_backoff * 0.95)

def spotify_request_with_retry(func, *args, **kwargs):
    """Executes a Spotify API function with global rate limiting and 429 backoff."""
    global _spotify_backoff, _spotify_last_call
    _spotify_rate_limit()
    max_attempts = 3
    base_delay = 2.0
    for attempt in range(max_attempts):
        try:
            return func(*args, **kwargs)
        except spotipy.exceptions.SpotifyException as e:
            if e.http_status == 429:
                headers = e.headers or {}
                retry_after = None
                for k, v in headers.items():
                    if k.lower() == 'retry-after':
                        try: retry_after = int(v)
                        except ValueError: pass
                        break
                wait_time = retry_after or (base_delay * (2 ** attempt)) + random.uniform(0.5, 1.5)
                wait_time = min(wait_time, 60)
                log_event(f"[Spotify 429] Sleeping {wait_time}s globally. Backoff={_spotify_backoff:.1f}x", "warning")
                time.sleep(wait_time)
                _spotify_backoff = min(_spotify_backoff * (retry_after or 2), 64.0)
                _spotify_last_call = time.time() + (_spotify_min_interval * _spotify_backoff)
            else:
                raise e
    log_event(f"[Spotify 429] Max retries reached. Giving up.", "warning")
    raise Exception("Max retry attempts reached for Spotify API request")

def get_spotify_info(artist: str, title: str) -> dict:
    """Enriches identification with Spotify metadata and Track ID."""
    defaults = {"year": "Unknown", "album": "N/A", "popularity": 0, "spotify_id": "N/A", "sp_isrc": "N/A", "cover_url": "N/A"}
    if not sp:
        log_event(f"Spotify client not initialized (check credentials)", "warning")
        return defaults
        
    try:
        results = spotify_request_with_retry(sp.search, q=f"track:{title} artist:{artist}", limit=1, type='track')
        items = results['tracks']['items'] if (results and 'tracks' in results) else []
        
        if not items:
            results = spotify_request_with_retry(sp.search, q=f"{artist} {title}", limit=1, type='track')
            items = results['tracks']['items'] if (results and 'tracks' in results) else []

        if not items:
            log_event(f"No Spotify match for {artist} - {title}", "warning")

        if items:
            track = items[0]
            ext_ids = track.get('external_ids', {})
            sp_isrc = ext_ids.get('isrc', track.get('isrc', 'N/A'))
            
            album = track.get('album') or {}
            images = album.get('images') or []
            
            # Prioritize 300x300 resolution for bandwidth efficiency; fallback to first available
            medium_img = next((img['url'] for img in images if img.get('height') == 300 or img.get('width') == 300), None)
            cover_url = medium_img or (images[0]['url'] if images else "N/A")
            
            release_date = album.get('release_date') or ''
            year = release_date[:4] if len(release_date) >= 4 else 'Unknown'
            
            return {
                "year": year,
                "album": album.get('name', 'N/A'),
                "popularity": track.get('popularity', 0),
                "spotify_id": track.get('id', 'N/A'),
                "sp_isrc": sp_isrc,
                "cover_url": cover_url
            }
    except Exception as e:
        log_event(f"Spotify search failed for {artist} - {title}: {e}", "warning")
        
    return defaults

import asyncio
_spotify_semaphore = None

def get_spotify_semaphore():
    global _spotify_semaphore
    if _spotify_semaphore is None:
        _spotify_semaphore = asyncio.Semaphore(3)  # Max 3 concurrent Spotify API requests
    return _spotify_semaphore

async def get_spotify_info_async(artist: str, title: str) -> dict:
    """Async wrapper that enforces a concurrency limit and staggering delay."""
    sem = get_spotify_semaphore()
    async with sem:
        await asyncio.sleep(0.1)  # Stagger requests by 100ms
        return await asyncio.to_thread(get_spotify_info, artist, title)
