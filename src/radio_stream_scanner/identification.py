import random
import asyncio
import json
import uuid
import time
import aiohttp
import requests
from shazamio.utils import get_song
from shazamio.converter import Converter
from shazamio.misc import ShazamUrl, Device, Request
from .config import log_event


def extract_shazam_label(track_data: dict) -> str:
    try:
        sections = track_data.get('sections', [])
        for section in sections:
            if 'metadata' in section:
                for meta in section['metadata']:
                    if meta.get('title', '').lower() == 'label':
                        return meta.get('text', 'Unknown')
    except Exception:
        pass
    return "Unknown"

def fetch_related_tracks_sync(url: str, artist: str, title: str) -> list:
    related = []
    try:
        res = requests.get(url, timeout=10)
        if res.status_code == 200:
            for t in res.json().get('tracks', []):
                rel_a, rel_t = t.get('subtitle'), t.get('title')
                if rel_a and rel_t:
                    related.append(f"{rel_a} - {rel_t}")
                    log_event(f"Related Track|{artist} - {title}|{rel_a} - {rel_t}")
    except Exception as e:
        log_event(f"Related tracks fetch error: {e}", "warning")
    return related

async def fetch_related_tracks(track_data: dict, artist: str, title: str) -> list:
    url = track_data.get('relatedtracksurl')
    if not url:
        return []
    return await asyncio.to_thread(fetch_related_tracks_sync, url, artist, title)

_USER_AGENTS = [
    "Mozilla/5.0 (iPhone; CPU iPhone OS 14_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/14.0.1 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 Mobile/15E148 Safari/604.1",
    "Mozilla/5.0 (Linux; Android 12; SM-S908B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/96.0.4664.45 Mobile/Safari/537.36",
]

shazam_sem = asyncio.Semaphore(2)
_shazam_last_call = 0
_shazam_min_interval = 8.0
_shazam_backoff = 1.0

async def _shazam_rate_limit():
    global _shazam_last_call, _shazam_min_interval, _shazam_backoff
    interval = _shazam_min_interval * _shazam_backoff
    now = asyncio.get_event_loop().time()
    since_last = now - _shazam_last_call
    if since_last < interval:
        await asyncio.sleep(interval - since_last)
    _shazam_last_call = asyncio.get_event_loop().time()

def _handle_429():
    global _shazam_backoff
    _shazam_backoff = min(_shazam_backoff * 2, 16.0)
    log_event(f"[Shazam] 429 detected. Backoff multiplier now {_shazam_backoff}x ({_shazam_min_interval * _shazam_backoff:.0f}s between calls)", "warning")

async def identify_audio(file_path: str) -> dict:
    """Build Shazam signature locally and POST to API with rate limiting."""
    global _shazam_backoff
    async with shazam_sem:
        await _shazam_rate_limit()
        # Decay backoff after successful calls (slowly shrink toward 1.0)
        _shazam_backoff = max(1.0, _shazam_backoff * 0.93)

        try:
            song = await get_song(data=file_path)
            audio = Converter.normalize_audio_data(song)
            sg = Converter.create_signature_generator(audio)
            sig = sg.get_next_signature()
            if sig is None:
                return None
        except Exception as e:
            log_event(f"Shazam signature generation failed: {e}", "error")
            return None

        uri = sig.encode_to_uri()
        raw_data = Converter.data_search(
            Request.TIME_ZONE, uri,
            int(sig.number_samples / sig.sample_rate_hz * 1000),
            int(time.time() * 1000),
        )

        url = ShazamUrl.SEARCH_FROM_FILE.format(
            language="en-US",
            device=Device.random().value,
            endpoint_country="GR",
            uuid_1=str(uuid.uuid4()).upper(),
            uuid_2=str(uuid.uuid4()).upper(),
        )
        headers = {
            "X-Shazam-Platform": "IPHONE",
            "X-Shazam-AppVersion": "14.1.0",
            "Accept": "*/*",
            "Accept-Language": "en-US",
            "Content-Type": "application/json",
            "User-Agent": random.choice(_USER_AGENTS),
        }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, headers=headers, json=raw_data, timeout=aiohttp.ClientTimeout(total=25)) as resp:
                    if resp.status != 200:
                        text = await resp.text()
                        log_event(f"Shazam API returned HTTP {resp.status}: {text[:120]}", "warning")
                        if resp.status == 429:
                            _handle_429()
                            return {"status": "rate_limited"}
                        return {"status": "timeout"} if resp.status in (503, 502) else None
                    out = await resp.json()
        except asyncio.TimeoutError:
            log_event(f"Shazam recognition timed out for {file_path}", "warning")
            return {"status": "timeout"}
        except Exception as e:
            log_event(f"Shazam recognition failed for {file_path}: {e}", "error")
            return None

        if 'track' not in out or not out.get('track'):
            log_event(f"Shazam could not identify the track for {file_path}", "warning")
            return None

        t_data = out['track']
        artist, title = t_data.get('subtitle'), t_data.get('title')
        label = extract_shazam_label(t_data)
        sections = t_data.get('sections', [])
        album = ''
        if sections:
            metadata = sections[0].get('metadata', [])
            if metadata:
                album = metadata[0].get('text', '')
        related_tracks = await fetch_related_tracks(t_data, artist, title)
        return {
            "artist": artist, "title": title, "label": label,
            "sh_isrc": t_data.get('isrc', 'N/A'), "related_tracks": related_tracks,
            "year": t_data.get('year', ''), "album": album
        }
