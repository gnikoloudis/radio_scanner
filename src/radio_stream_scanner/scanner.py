import os
import shutil
import random
import asyncio
from datetime import datetime
from ..database.db_client import DatabaseClient
from .config import CHECK_INTERVAL, CAPTURE_DURATION, TEMP_DIR, log_event, SHAZAM_QUEUE_RETRIES, SHAZAM_QUEUE_PERIOD_SECS, SHAZAM_QUEUE_MAX_AGE_HOURS, SKIP_CYCLES_AFTER_MATCH
from .identification import identify_audio

db = DatabaseClient()
last_identified_song = {}
retry_queue = []

async def check_double_enrichment(station_id: int, artist: str, title: str) -> bool:
    pending = await db.get_pending_enrichments_by_status(("pending", "processing"), limit=10)
    for p in pending:
        if (p["station_id"] == station_id
                and p["artist"].lower() == artist.lower()
                and p["title"].lower() == title.lower()):
            return True
    return False

async def save_successful_retry(item, song):
    if not await check_double_enrichment(item["station_id"], song["artist"], song["title"]):
        await db.add_pending_enrichment(
            station_id=item["station_id"],
            artist=song["artist"], title=song["title"],
            label=song.get("label"), sh_isrc=song.get("sh_isrc"),
            year=song.get("year"), album=song.get("album"),
            related_tracks=song.get("related_tracks"),
            captured_at=item["timestamp"]
        )
        last_identified_song[item["station_id"]] = f"{song['artist']} - {song['title']}".lower()
        log_event(f"[SCANNER][{item['station_name']}] SUCCESSFUL RETRY [MUSIC]: {song['artist']} - {song['title']}")
    else:
        log_event(f"[SCANNER][{item['station_name']}] Skip duplicate retry (pending enrichment exists)")
    try: os.remove(item["file_path"])
    except: pass
    retry_queue.remove(item)

def handle_failed_retry_attempt(item):
    item["retries_left"] -= 1
    if item["retries_left"] > 0:
        item["next_retry_time"] = asyncio.get_event_loop().time() + SHAZAM_QUEUE_PERIOD_SECS + random.uniform(-10, 10)
    else:
        log_event(f"[SCANNER][{item['station_name']}] Max retries/age limit reached. Discarding.")
        try: os.remove(item["file_path"])
        except: pass
        retry_queue.remove(item)

async def handle_retry_item(item):
    now = asyncio.get_event_loop().time()
    if now < item["next_retry_time"]: return
    
    active_stations = await db.get_stations(active_only=True)
    if item["station_id"] not in {s["id"] for s in active_stations}:
        try: os.remove(item["file_path"])
        except: pass
        retry_queue.remove(item)
        return

    item_age = (datetime.now() - datetime.fromisoformat(item.get("queued_at", datetime.now().isoformat()))).total_seconds()
    if item_age > (SHAZAM_QUEUE_MAX_AGE_HOURS * 3600):
        log_event(f"[SCANNER][{item['station_name']}] Max age ({SHAZAM_QUEUE_MAX_AGE_HOURS}h) exceeded. Final retry/cleanup.")
        item["retries_left"] = 1

    log_event(f"[SCANNER][{item['station_name']}] Retrying Shazam (Attempts left: {item['retries_left']})")
    song = await identify_audio(item["file_path"])
    if song and song.get("status") == "rate_limited":
        log_event(f"[SCANNER][{item['station_name']}] Rate limited. Queueing for retry.")
        handle_failed_retry_attempt(item)
    elif song and song.get("status") != "timeout":
        await save_successful_retry(item, song)
    elif song and song.get("status") == "timeout":
        handle_failed_retry_attempt(item)
    else:
        log_event(f"[SCANNER][{item['station_name']}] Retry got clean (no match). Discarding.")
        try: os.remove(item["file_path"])
        except: pass
        retry_queue.remove(item)

async def process_retry_queue():
    while True:
        try:
            for item in list(retry_queue):
                await handle_retry_item(item)
        except Exception as e: log_event(f"[SCANNER] Error in retry queue processor: {e}", "error")
        await asyncio.sleep(5)

async def save_new_enrichment(name, station_id, song_info, current_song_id):
    if last_identified_song.get(station_id) != current_song_id:
        t_stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        if not await check_double_enrichment(station_id, song_info["artist"], song_info["title"]):
            log_event(f"[SCANNER][{name}] NEW SONG [MUSIC]: {song_info['artist']} - {song_info['title']} ({song_info.get('year', '')})")
            await db.add_pending_enrichment(
                station_id=station_id,
                artist=song_info["artist"], title=song_info["title"],
                label=song_info.get("label"), sh_isrc=song_info.get("sh_isrc"),
                year=song_info.get("year"), album=song_info.get("album"),
                related_tracks=song_info.get("related_tracks"),
                captured_at=t_stamp
            )
            last_identified_song[station_id] = current_song_id
        else:
            log_event(f"[SCANNER][{name}] Skip duplicate (pending enrichment exists)")

def queue_timed_out_track(name: str, station_id: int, temp_file: str):
    retry_file = os.path.join(TEMP_DIR, f"temp_{name}_retry_{int(asyncio.get_event_loop().time())}.mp3")
    try:
        shutil.copy2(temp_file, retry_file)
        retry_queue.append({
            "station_id": station_id, 
            "station_name": name, 
            "file_path": retry_file, 
            "retries_left": SHAZAM_QUEUE_RETRIES, 
            "next_retry_time": asyncio.get_event_loop().time() + SHAZAM_QUEUE_PERIOD_SECS + random.uniform(-10, 10), 
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), 
            "queued_at": datetime.now().isoformat()
        })
        log_event(f"[SCANNER][{name}] Identification timed out. Queued for retry.", "warning")
    except Exception as ex: log_event(f"[SCANNER][{name}] Failed to queue failed identification: {ex}", "error")

async def monitor_single_stream(name: str, station_id: int):
    # Stagger startups to spread CPU/network load and prevent parallel ffmpeg/Shazam bottlenecks
    await asyncio.sleep(random.uniform(0, CHECK_INTERVAL))
    
    log_event(f"[SCANNER][*] Monitoring started: {name} (ID: {station_id})")
    skip_remaining = 0
    while True:
        if skip_remaining > 0:
            skip_remaining -= 1
            await asyncio.sleep(CHECK_INTERVAL)
            continue

        try:
            stations = await db.get_stations(active_only=True)
            if station_id not in {s["id"] for s in stations}:
                log_event(f"[SCANNER][-] {name} (ID: {station_id}) deactivated or deleted. Stopping monitor."); break
            url = next((s["stream_url"] for s in stations if s["id"] == station_id), None)
            if not url: break
            url = url.strip()

            timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            temp_file = os.path.join(TEMP_DIR, f"temp_{name}_{timestamp}.mp3")
            cmd = f'ffmpeg -y -i "{url}" -t {CAPTURE_DURATION} -codec:a libmp3lame "{temp_file}" -loglevel error'
            proc = await asyncio.create_subprocess_shell(cmd)
            await proc.wait()

            song_info = await identify_audio(temp_file)
            if song_info and song_info.get("status") in ("rate_limited", "timeout"):
                queue_timed_out_track(name, station_id, temp_file)
            elif song_info and song_info.get("status") != "timeout":
                current_song_id = f"{song_info['artist']} - {song_info['title']}".lower()
                await save_new_enrichment(name, station_id, song_info, current_song_id)
                skip_remaining = SKIP_CYCLES_AFTER_MATCH
                log_event(f"[SCANNER][{name}] Skipping next {SKIP_CYCLES_AFTER_MATCH} cycle(s) (same song)")
            elif song_info and song_info.get("status") == "timeout":
                queue_timed_out_track(name, station_id, temp_file)
            else: log_event(f"[SCANNER][{name}] ... listening (no match) ...")
            try: os.remove(temp_file)
            except: pass
        except Exception as e: log_event(f"[SCANNER][{name}] Loop Error: {e}", "error")
        await asyncio.sleep(CHECK_INTERVAL)

async def main():
    log_event("[SCANNER] --- SYSTEM STARTUP ---")
    for f in os.listdir(TEMP_DIR):
        fpath = os.path.join(TEMP_DIR, f)
        try:
            age_hours = (datetime.now() - datetime.fromtimestamp(os.path.getmtime(fpath))).total_seconds() / 3600
            if age_hours > 24:
                os.remove(fpath)
                log_event(f"[SCANNER] Cleaned up orphaned temp file: {f} ({age_hours:.1f}h old)")
        except: pass
    asyncio.create_task(process_retry_queue())
    running_tasks = {}
    while True:
        try:
            active_stations = await db.get_stations(active_only=True)
            active_ids = {s["id"] for s in active_stations}
            for sid, task in list(running_tasks.items()):
                if sid not in active_ids or task.done(): running_tasks.pop(sid)
            for s in active_stations:
                sid, name = s["id"], s["name"]
                if sid not in running_tasks: running_tasks[sid] = asyncio.create_task(monitor_single_stream(name, sid))
        except Exception as e: log_event(f"[SCANNER] Main loop error: {e}", "error")
        await asyncio.sleep(15)

if __name__ == "__main__":
    try: asyncio.run(main())
    except KeyboardInterrupt: log_event("[SCANNER] --- SYSTEM SHUTDOWN ---")
