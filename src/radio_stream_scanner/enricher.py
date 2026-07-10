import asyncio
import json
import random
from datetime import datetime

from ..database.db_client import DatabaseClient
from .config import log_event
from .config import ENRICHER_RATE_PER_MINUTE, ENRICHER_BATCH_SIZE, ENRICHER_POLL_INTERVAL_SECS, ENRICHER_MAX_RETRIES, ENRICHER_CONCURRENCY
from .enrichment import get_spotify_info, fetch_cover_from_spotify, _duplispot_lookup

db = DatabaseClient()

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

async def process_enrichment(record: dict):
    rid = record["id"]
    await db.update_pending_enrichment(rid, status="processing")

    try:
        ds_data = await asyncio.to_thread(_duplispot_lookup, record["artist"], record["title"])
        sid = ds_data.get("spotify_id", "N/A") if ds_data else "N/A"

        cover_task = None
        if sid and sid != "N/A":
            cover_task = asyncio.create_task(
                asyncio.to_thread(fetch_cover_from_spotify, sid)
            )

        if ds_data and ds_data.get("label", "Unknown") != "Unknown":
            spotify_data = ds_data
            spotify_data["sh_isrc"] = "N/A"
        else:
            spotify_data = await asyncio.to_thread(get_spotify_info, record["artist"], record["title"])
            if ds_data:
                for k in ("label", "year", "album", "sp_isrc", "spotify_id"):
                    v = ds_data.get(k)
                    if v and v not in ("N/A", "Unknown"):
                        spotify_data[k] = v

        if spotify_data.get("label", "Unknown") == "Unknown":
            spotify_data["label"] = record.get("label", "Unknown")
        if spotify_data.get("sh_isrc", "N/A") == "N/A":
            spotify_data["sh_isrc"] = record.get("sh_isrc", "N/A")

        track_id = await db.get_or_create_track(record["artist"], record["title"], spotify_data)
        if track_id:
            await db.add_broadcast_log(record["station_id"], track_id, record["captured_at"])
            await process_related_tracks(track_id, record.get("related_tracks"))

            if cover_task is not None:
                cover_url = await cover_task
                if cover_url and cover_url != "N/A":
                    await db.update_track_cover(track_id, cover_url)
                    log_event(f"[ENRICHER] Cover updated for track {track_id}")

        await db._delete("pending_enrichments", rid)
        log_event(f"[ENRICHER] Completed: {record['artist']} - {record['title']}. Deleted.")
        return True
    except Exception as e:
        log_event(f"[ENRICHER] Failed: {record['artist']} - {record['title']} - {e}", "error")
        new_retries = (record.get("retries") or 0) + 1
        max_retries = record.get("max_retries") or ENRICHER_MAX_RETRIES
        if new_retries >= max_retries:
            await db._delete("pending_enrichments", rid)
            log_event(f"[ENRICHER] Max retries ({max_retries}) reached for {record['artist']} - {record['title']}. Deleted.")
        else:
            await db.update_pending_enrichment(rid, status="pending", retries=new_retries, error_message=str(e))
        return False

async def process_cover_enrichment():
    """Slow background loop: fetches cover images from Spotify.
    Runs at most 6 requests per minute to avoid rate limits."""
    COVER_DELAY = 10  # seconds between requests
    while True:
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

    throttle = 60.0 / max(ENRICHER_RATE_PER_MINUTE, 1)

    async def enrichment_loop():
        sem = asyncio.Semaphore(ENRICHER_CONCURRENCY)
        while True:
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

    await asyncio.gather(enrichment_loop(), process_cover_enrichment())

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log_event("--- ENRICHER SYSTEM SHUTDOWN ---")
