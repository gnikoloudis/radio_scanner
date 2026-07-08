import random
import asyncio
import requests
from shazamio import Shazam, HTTPClient
from aiohttp_retry import ExponentialRetry
from .config import log_event, SHAZAM_RETRY_ATTEMPTS, SHAZAM_RETRY_MAX_TIMEOUT, SHAZAM_RETRY_STATUSES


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

shazam_sem = asyncio.Semaphore(2)

async def identify_audio(file_path: str) -> dict:
    """Uses Shazam and Spotify to identify a song from an MP3 file."""
    shazam = Shazam(
        http_client=HTTPClient(
            retry_options=ExponentialRetry(
                attempts=SHAZAM_RETRY_ATTEMPTS, 
                max_timeout=SHAZAM_RETRY_MAX_TIMEOUT, 
                statuses=SHAZAM_RETRY_STATUSES
            ),
        ),
    )
    
    async with shazam_sem:
        await asyncio.sleep(random.uniform(0.5, 1.5))
        try:
            try:
                out = await asyncio.wait_for(shazam.recognize_song(file_path), timeout=30)
            except AttributeError:
                out = await asyncio.wait_for(shazam.recognize(file_path), timeout=30)
            if 'track' not in out or len(out['track']) == 0:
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
        except asyncio.TimeoutError:
            log_event(f"Shazam recognition timed out for {file_path}", "warning")
            return {"status": "timeout"}
        except Exception as e:
            log_event(f"Shazam recognition failed for {file_path}: {e}", "error")
    
    return None
