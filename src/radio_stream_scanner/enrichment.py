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
        status_forcelist=(429, 500, 502, 503, 504),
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

def spotify_request_with_retry(func, *args, **kwargs):
    """Executes a Spotify API function with robust 429 Retry-After and Exponential Backoff."""
    max_attempts = 4
    base_delay = 1.0
    for attempt in range(max_attempts):
        try:
            return func(*args, **kwargs)
        except spotipy.exceptions.SpotifyException as e:
            if e.http_status == 429:
                headers = e.headers or {}
                retry_after = None
                for k, v in headers.items():
                    if k.lower() == 'retry-after':
                        try:
                            retry_after = int(v)
                        except ValueError:
                            pass
                        break
                
                if retry_after is not None:
                    wait_time = retry_after
                    log_event(f"[Spotify 429] Rate limited. Respecting Retry-After: sleeping for {wait_time}s (Attempt {attempt+1}/{max_attempts})", "warning")
                else:
                    # Exponential backoff with jitter
                    wait_time = (base_delay * (2 ** attempt)) + random.uniform(0.1, 1.0)
                    log_event(f"[Spotify 429] Rate limited (Retry-After missing). Exponential backoff: sleeping for {wait_time:.2f}s (Attempt {attempt+1}/{max_attempts})", "warning")
                
                # Cap maximum sleep time to avoid starving scanner threads
                if wait_time > 15:
                    log_event(f"[Spotify 429] Sleep time {wait_time}s exceeds maximum limit of 15s. Aborting request.", "warning")
                    raise e
                    
                time.sleep(wait_time)
            else:
                raise e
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
