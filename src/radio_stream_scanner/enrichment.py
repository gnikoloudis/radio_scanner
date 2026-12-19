import json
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
import threading

_spotify_last_call = 0.0
from .config import ENRICHER_RATE_PER_MINUTE
_spotify_min_interval = max(0.3, 60.0 / ENRICHER_RATE_PER_MINUTE)
_spotify_backoff = 1.0
_spotify_cooldown_until = 0.0

_spotify_lock = threading.Lock()
_ENRICH_COUNTERS = {
    "duplispot_lookups": 0,
    "spotify_searches": 0,
    "spotify_track_calls": 0,
    "spotify_429s": 0,
    "spotify_cooldown_blocks": 0,
}

_DEFAULT_META = {"year": "Unknown", "album": "N/A", "popularity": 0, "spotify_id": "N/A", "sp_isrc": "N/A", "cover_url": "N/A", "label": "Unknown"}


def _inc_enrich_counter(name: str, n: int = 1) -> None:
    with _spotify_lock:
        _ENRICH_COUNTERS[name] = _ENRICH_COUNTERS.get(name, 0) + n


def log_enrichment_counters() -> None:
    with _spotify_lock:
        snapshot = dict(_ENRICH_COUNTERS)
    log_event(f"[ENRICH] counters {snapshot}")


def _spotify_rate_limit() -> None:
    global _spotify_last_call
    interval = _spotify_min_interval * _spotify_backoff
    with _spotify_lock:
        now = time.time()
        sleep_for = max(0.0, interval - (now - _spotify_last_call))
        _spotify_last_call = now + sleep_for
    if sleep_for > 0:
        time.sleep(sleep_for)


def spotify_cooldown_remaining() -> float:
    with _spotify_lock:
        return max(0.0, _spotify_cooldown_until - time.time())


def spotify_request_with_retry(func, *args, **kwargs):
    """Executes a Spotify API function with global rate limiting.
    On 429: respects Retry-After, bumps backoff, sets cooldown so subsequent
    calls skip immediately. Returns defaults via raised exception."""
    global _spotify_backoff, _spotify_last_call, _spotify_cooldown_until
    with _spotify_lock:
        remaining = _spotify_cooldown_until - time.time()
        if remaining > 0:
            _ENRICH_COUNTERS["spotify_cooldown_blocks"] = _ENRICH_COUNTERS.get("spotify_cooldown_blocks", 0) + 1
            raise spotipy.exceptions.SpotifyException(
                429, "cooldown", f"Rate limited - in cooldown ({remaining:.1f}s remaining)"
            )
    _spotify_rate_limit()
    try:
        result = func(*args, **kwargs)
        with _spotify_lock:
            _spotify_backoff = max(1.0, _spotify_backoff * 0.95)
        return result
    except spotipy.exceptions.SpotifyException as e:
        if e.http_status == 429:
            headers = e.headers or {}
            retry_after = None
            for k, v in headers.items():
                if k.lower() == 'retry-after':
                    try: retry_after = int(v)
                    except ValueError: pass
                    break
            base_wait = min(retry_after or 5, 60)
            jitter = random.uniform(0.2, 1.0)
            wait_time = base_wait + jitter
            with _spotify_lock:
                _spotify_backoff = min(_spotify_backoff * 2, 16.0)
                _spotify_cooldown_until = time.time() + wait_time
                _spotify_last_call = time.time() + wait_time
                _ENRICH_COUNTERS["spotify_429s"] = _ENRICH_COUNTERS.get("spotify_429s", 0) + 1
                backoff_now = _spotify_backoff
            if "QUOTA_EXCEEDED" in (getattr(e, "msg", "") or "") or "QUOTA_EXCEEDED" in str(e):
                log_event(f"[Spotify 429] QUOTA_EXCEEDED: {e}", "warning")
            log_event(f"[Spotify 429] Cooldown {wait_time:.1f}s. Backoff={backoff_now:.1f}x", "warning")
            time.sleep(wait_time)
            with _spotify_lock:
                _spotify_last_call = time.time()
            raise
        else:
            raise


def _duplispot_lookup(artist: str, title: str) -> dict | None:
    """Look up track via Dupli-Spot MCP. Returns enriched dict or None."""
    try:
        _inc_enrich_counter("duplispot_lookups")
        resp = requests.post("https://www.duplispot.com/api/mcp", json={
            "jsonrpc": "2.0", "id": 1,
            "method": "tools/call",
            "params": {
                "name": "lookup_track",
                "arguments": {"query": f"{artist} {title}"}
            }
        }, timeout=15)
        data = resp.json()
        content_items = data.get("result", {}).get("content", [])
        results = []
        for item in content_items:
            if item.get("type") == "text":
                try:
                    payload = json.loads(item.get("text", "{}"))
                    results = payload.get("results", [])
                    break
                except (json.JSONDecodeError, TypeError):
                    continue
        if not results:
            return None
        best = results[0]
        for r in results:
            if r.get("artist", "").lower() == artist.lower():
                best = r
                break
        sid = ""
        url = best.get("spotify_url", "")
        if "/track/" in url:
            sid = url.split("/track/")[-1].split("?")[0]
        rd = best.get("release_date", "")
        return {
            "year": rd[:4] if len(rd) >= 4 else "Unknown",
            "album": best.get("album", "N/A"),
            "popularity": 0,
            "spotify_id": sid or "N/A",
            "sp_isrc": best.get("isrc", "N/A"),
            "cover_url": "N/A",
            "label": best.get("label", "Unknown"),
            "sh_isrc": "N/A"
        }
    except Exception as e:
        log_event(f"[Dupli-Spot] lookup failed for {artist} - {title}: {e}", "warning")
        return None


def search_spotify_track_metadata(artist: str, title: str) -> dict:
    """Query Spotify search for track metadata. Returns defaults on failure."""
    _inc_enrich_counter("spotify_searches")
    if not sp:
        return dict(_DEFAULT_META)
    try:
        results = spotify_request_with_retry(sp.search, q=f"track:{title} artist:{artist}", limit=1, type="track")
        items = results['tracks']['items'] if (results and 'tracks' in results) else []

        if not items:
            results = spotify_request_with_retry(sp.search, q=f"{artist} {title}", limit=1, type="track")
            items = results['tracks']['items'] if (results and 'tracks' in results) else []

        if items:
            track = items[0]
            ext_ids = track.get('external_ids', {}) or {}
            sp_isrc = ext_ids.get('isrc', track.get('isrc', 'N/A'))
            album = track.get('album') or {}
            release_date = album.get('release_date') or ''
            year = release_date[:4] if len(release_date) >= 4 else 'Unknown'
            images = album.get('images') or []
            cover_url = images[0]["url"] if images and images[0].get("url") else "N/A"
            return {
                "year": year,
                "album": album.get('name', 'N/A'),
                "popularity": track.get('popularity', 0),
                "spotify_id": track.get('id', 'N/A'),
                "sp_isrc": sp_isrc,
                "cover_url": cover_url,
                "label": "Unknown",
                "sh_isrc": "N/A"
            }
    except Exception as e:
        log_event(f"Spotify search failed for {artist} - {title}: {e}", "warning")
    return dict(_DEFAULT_META)


def fetch_cover_from_spotify(spotify_id: str) -> str:
    """Fetch cover URL from Spotify track endpoint. Used by cover enrichment loop."""
    if not sp or not spotify_id or spotify_id == "N/A":
        return "N/A"
    _inc_enrich_counter("spotify_track_calls")
    try:
        track = spotify_request_with_retry(sp.track, spotify_id)
        album = track.get("album") or {}
        images = album.get("images") or []
        medium = next((img["url"] for img in images if img.get("height") == 300 or img.get("width") == 300), None)
        return medium or (images[0]["url"] if images else "N/A")
    except spotipy.exceptions.SpotifyException as e:
        if e.http_status == 429:
            log_event(f"[COVER] Spotify 429 for {spotify_id}", "warning")
        return "N/A"
    except Exception:
        return "N/A"


def get_spotify_info(artist: str, title: str) -> dict:
    """Enriches identification with metadata.
    Tries Dupli-Spot MCP first, falls back to Spotify search.
    Cover image NOT fetched here — handled by a separate slow process."""
    defaults = dict(_DEFAULT_META)

    ds = _duplispot_lookup(artist, title)
    if ds is not None:
        log_event(f"[Dupli-Spot] {artist} - {title}: label={ds.get('label')} id={ds.get('spotify_id')}")
        return ds

    if not sp:
        log_event(f"Spotify client not initialized (check credentials)", "warning")
        return defaults

    meta = search_spotify_track_metadata(artist, title)
    if meta.get("spotify_id", "N/A") != "N/A":
        return meta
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
