import asyncio
import json
import random
import threading
import time
from datetime import datetime

from ..database.db_client import DatabaseClient
from .config import log_event
from .config import ENRICHER_RATE_PER_MINUTE, ENRICHER_BATCH_SIZE, ENRICHER_POLL_INTERVAL_SECS, ENRICHER_MAX_RETRIES, ENRICHER_CONCURRENCY
from .config import ENRICHER_MISS_TTL_SECS, ENRICHER_COVER_PACING_SECS
from .enrichment import (
    get_spotify_info,
    fetch_cover_from_spotify,
    _duplispot_lookup,
    search_spotify_track_metadata,
    spotify_cooldown_remaining,
    _DEFAULT_META,
)

db = DatabaseClient()

_ENRICH_MISS_CACHE: dict = {}
_ENRICH_MISS_CACHE_LOCK = threading.Lock()


def _track_row_is_usable(track: dict | None) -> bool:
    """True if an existing tracks row carries at least one real metadata value."""
    if not track:
        return False
    for k in ("spotify_id", "label", "cover_url", "sp_isrc", "sh_isrc"):
        v = track.get(k)
        if v is not None and v not in ("", "N/A", "Unknown"):
            return True
    return False


def _meta_has_real_value(meta: dict | None) -> bool:
    """True if enrichment result contains at least one non-default value."""
    if not meta:
        return False
    for k in ("spotify_id", "label", "sp_isrc", "cover_url", "album", "year"):
        v = meta.get(k)
        if v is not None and v not in ("", "N/A", "Unknown"):
            return True
    p = meta.get("popularity")
    return isinstance(p, (int, float)) and p > 0


async def process_related_tracks(track_id: int, related_tracks_raw: str):
    if not related_tracks_raw:
        return
    try:
        related_list = json.loads(related_tracks_raw)
    except (json.JSONDecodeError, TypeError):
        return

    sem = asyncio.Semaphore(5)

    async def _link_one(entry: str):
        async with sem:
            try:
                parts = entry.split(" - ", 1)
                if len(parts) != 2:
                    return
                rel_artist, rel_title = parts[0].strip(), parts[1].strip()
                rel_track_id = await db.get_or_create_track(rel_artist, rel_title, {
                    "label": "Unknown", "sh_isrc": "N/A"
                })
                if rel_track_id:
                    await db.add_related_track_relation(track_id, rel_track_id)
            except Exception as e:
                log_event(f"[ENRICHER] Failed to link related track '{entry}': {e}", "warning")

    await asyncio.gather(*[_link_one(e) for e in related_list])
    log_event(f"[ENRICHER] Linked {len(related_list)} related tracks for track_id={track_id}")


async def process_enrichment(record: dict) -> bool:
    rid = record["id"]
    artist = record["artist"]
    title = record["title"]
    station_id = record["station_id"]
    captured_at = record["captured_at"]

    claimed = await db.claim_pending_enrichment(rid)
    if not claimed:
        log_event(f"[ENRICHER] Skipped id={rid}: already claimed by another worker.")
        return False

    try:
        # 2. Cache-hit check against the tracks table.
        track = await db.get_track_by_artist_title(artist, title)
        if _track_row_is_usable(track):
            track_id = int(track["id"])
            await db.add_broadcast_log(station_id, track_id, captured_at)
            cached_sid = track.get("spotify_id")
            if cached_sid and cached_sid != "N/A" and track.get("cover_url") in ("", "N/A", None):
                await db.add_pending_cover(track_id, cached_sid)
            await db._delete("pending_enrichments", rid)
            log_event(f"[ENRICHER] Cache hit: {artist} - {title} -> track {track_id}. Deleted.")
            return True

        # 4. Cache miss: short-circuit repeated lookups for tracks known to have no metadata.
        key = (artist.strip().lower(), title.strip().lower())
        with _ENRICH_MISS_CACHE_LOCK:
            missed_at = _ENRICH_MISS_CACHE.get(key)
        from_miss_cache = missed_at is not None and (time.time() - missed_at) < ENRICHER_MISS_TTL_SECS

        if from_miss_cache:
            ds_data = None
            spotify_data = dict(_DEFAULT_META)
            sid = "N/A"
        else:
            ds_data = await asyncio.to_thread(_duplispot_lookup, artist, title)
            sid = ds_data.get("spotify_id", "N/A") if ds_data else "N/A"

            if ds_data and ds_data.get("label", "Unknown") != "Unknown":
                spotify_data = ds_data
                spotify_data["sh_isrc"] = "N/A"
            else:
                spotify_data = await asyncio.to_thread(search_spotify_track_metadata, artist, title)
                if ds_data:
                    for k in ("label", "year", "album", "sp_isrc", "spotify_id"):
                        v = ds_data.get(k)
                        if v and v not in ("N/A", "Unknown"):
                            spotify_data[k] = v

            if not _meta_has_real_value(spotify_data):
                with _ENRICH_MISS_CACHE_LOCK:
                    _ENRICH_MISS_CACHE[key] = time.time()

        # 5. Fallback fill from the record captured at identification time.
        if spotify_data.get("label", "Unknown") == "Unknown":
            spotify_data["label"] = record.get("label", "Unknown")
        if spotify_data.get("sh_isrc", "N/A") == "N/A":
            spotify_data["sh_isrc"] = record.get("sh_isrc", "N/A")

        # 6. Persist track, broadcast log, related tracks, and enqueue cover fetch.
        track_id = await db.get_or_create_track(artist, title, spotify_data)
        if track_id:
            await db.add_broadcast_log(station_id, track_id, captured_at)
            await process_related_tracks(track_id, record.get("related_tracks"))

            cover_url = spotify_data.get("cover_url", "N/A")
            if sid and sid != "N/A" and cover_url in ("", "N/A", None):
                await db.add_pending_cover(track_id, sid)

        # 7. Done — remove the pending row.
        await db._delete("pending_enrichments", rid)
        log_event(f"[ENRICHER] Completed: {artist} - {title}. Deleted.")
        return True
    except Exception as e:
        log_event(f"[ENRICHER] Failed: {artist} - {title} - {e}", "error")
        new_retries = (record.get("retries") or 0) + 1
        max_retries = record.get("max_retries") or ENRICHER_MAX_RETRIES
        if new_retries >= max_retries:
            await db._delete("pending_enrichments", rid)
            log_event(f"[ENRICHER] Max retries ({max_retries}) reached for {artist} - {title}. Deleted.")
        else:
            await db.update_pending_enrichment(rid, status="pending", retries=new_retries, error_message=str(e))
        return False


async def enrichment_loop(stop_after: int | None = None) -> None:
    sem = asyncio.Semaphore(ENRICHER_CONCURRENCY)
    throttle = 60.0 / max(ENRICHER_RATE_PER_MINUTE, 1)
    iterations = 0
    while True:
        if stop_after is not None and iterations >= stop_after:
            return
        iterations += 1

        rem = spotify_cooldown_remaining()
        if rem > 0:
            await asyncio.sleep(rem)
            continue

        try:
            records = await db.get_pending_enrichments(limit=ENRICHER_BATCH_SIZE, status="pending")
            if records:
                log_event(f"[ENRICHER] Processing {len(records)} pending enrichment(s) (concurrency={ENRICHER_CONCURRENCY})...")
                async def _process_one(rec):
                    async with sem:
                        await process_enrichment(rec)
                await asyncio.gather(*[_process_one(r) for r in records])
                await asyncio.sleep(throttle + random.uniform(-0.05, 0.05))
            else:
                await asyncio.sleep(ENRICHER_POLL_INTERVAL_SECS)
        except Exception as e:
            log_event(f"[ENRICHER] Loop error: {e}", "error")
            await asyncio.sleep(ENRICHER_POLL_INTERVAL_SECS)


async def process_cover_enrichment(stop_after: int | None = None) -> None:
    """Slow background loop: fetches cover images from Spotify.
    Runs at most 6 requests per minute to avoid rate limits."""
    COVER_DELAY = ENRICHER_COVER_PACING_SECS
    iterations = 0
    while True:
        if stop_after is not None and iterations >= stop_after:
            return
        iterations += 1

        rem = spotify_cooldown_remaining()
        if rem > 0:
            await asyncio.sleep(rem)
            continue

        try:
            records = await db.get_pending_covers(limit=3)
            if not records:
                await asyncio.sleep(COVER_DELAY)
                continue
            for rec in records:
                await db.update_pending_cover(rec["id"], status="processing")
                cover = await asyncio.to_thread(fetch_cover_from_spotify, rec["spotify_id"])
                if cover and cover != "N/A":
                    await db.update_track_cover(rec["track_id"], cover)
                    await db.update_pending_cover(rec["id"], status="completed", retries=0)
                    log_event(f"[COVER] Track {rec['track_id']}: cover updated")
                else:
                    new_retries = (rec.get("retries") or 0) + 1
                    if new_retries >= (rec.get("max_retries") or 5):
                        await db.update_pending_cover(rec["id"], status="failed", retries=new_retries)
                        log_event(f"[COVER] Track {rec['track_id']}: max retries, gave up")
                    else:
                        await db.update_pending_cover(rec["id"], status="pending", retries=new_retries)
                        log_event(f"[COVER] Track {rec['track_id']}: no cover, retry {new_retries}")
                await asyncio.sleep(COVER_DELAY)
        except Exception as e:
            log_event(f"[COVER] Loop error: {e}", "error")
            await asyncio.sleep(COVER_DELAY)


async def main():
    log_event("--- ENRICHER SYSTEM STARTUP ---")
    await asyncio.gather(enrichment_loop(), process_cover_enrichment())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log_event("--- ENRICHER SYSTEM SHUTDOWN ---")
