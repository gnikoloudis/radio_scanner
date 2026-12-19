import os
import json
from datetime import datetime, timedelta

from ..utils.config_loader import get_config_val

TURSO_URL = get_config_val("DATABASE", "TURSO_URL", "")
TURSO_AUTH_TOKEN = get_config_val("DATABASE", "TURSO_AUTH_TOKEN", "")
DB_TYPE = (get_config_val("DATABASE", "DB_TYPE", "") or "").lower()

import sys
_using_turso = bool(TURSO_URL and TURSO_AUTH_TOKEN) and DB_TYPE != "local"
if os.environ.get("VERCEL") == "1" and not _using_turso:
    print(f"[DB] Vercel: TURSO_URL={'set' if TURSO_URL else 'MISSING'} AUTH={'set' if TURSO_AUTH_TOKEN else 'MISSING'} DB_TYPE={DB_TYPE}", file=sys.stderr)

if _using_turso:
    import sqlite3
    import httpx as _httpx
    _IntegrityError = sqlite3.IntegrityError
    _turso_http_url = TURSO_URL.replace("libsql://", "https://")
    _turso_headers = {"Authorization": f"Bearer {TURSO_AUTH_TOKEN}", "Content-Type": "application/json"}
else:
    import aiosqlite
    import sqlite3
    _IntegrityError = sqlite3.IntegrityError
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    SQLITE_PATH = get_config_val("DATABASE", "SQLITE_DB_PATH", "radio_analytics.db")
    if not os.path.isabs(SQLITE_PATH):
        SQLITE_PATH = os.path.abspath(os.path.join(BASE_DIR, SQLITE_PATH))

def _turso_arg(val):
    t = type(val).__name__
    if val is None:
        return {"type": "null"}
    if isinstance(val, bool):
        return {"type": "integer", "value": "1" if val else "0"}
    if t == "int":
        return {"type": "integer", "value": str(val)}
    if t == "float":
        return {"type": "float", "value": str(val)}
    return {"type": "text", "value": str(val)}

def _turso_val(val):
    if val is None:
        return None
    t = val.get("type")
    v = val.get("value")
    if t == "integer":
        return int(v)
    if t == "float":
        return float(v)
    if t == "null":
        return None
    return v

async def _turso_execute(query, params=None):
    args = [_turso_arg(p) for p in params] if params else []
    payload = {"requests": [{"type": "execute", "stmt": {"sql": query, "args": args}}]}
    async with _httpx.AsyncClient() as c:
        resp = await c.post(f"{_turso_http_url}/v2/pipeline", json=payload, headers=_turso_headers, timeout=30)
    data = resp.json()
    if "results" not in data or not data["results"]:
        raise sqlite3.OperationalError(f"Turso response missing 'results': {resp.status_code} {str(data)[:200]}")
    res = data["results"][0]
    if res["type"] == "error":
        msg = res["error"]["message"]
        code = res["error"]["code"]
        if "UNIQUE" in msg or "unique" in msg:
            raise sqlite3.IntegrityError(msg)
        raise sqlite3.OperationalError(msg)
    inner = res["response"]["result"]
    cols = [c["name"] for c in inner["cols"]]
    rows = [[_turso_val(c) for c in r] for r in inner["rows"]]
    return cols, rows, inner.get("last_insert_rowid"), inner.get("rows_written")

class DatabaseClient:
    def __init__(self):
        pass

    async def _query_sqlite(self, query: str, params: tuple = (), fetch: str = "all"):
        if _using_turso:
            return await self._query_turso(query, params, fetch)
        import asyncio
        import aiosqlite
        retries = 5
        delay = 0.1
        for attempt in range(retries):
            try:
                async with aiosqlite.connect(SQLITE_PATH, timeout=10.0) as db:
                    await db.execute("PRAGMA journal_mode=WAL")
                    await db.execute("PRAGMA synchronous=NORMAL")
                    await db.execute("PRAGMA foreign_keys=ON")
                    db.row_factory = aiosqlite.Row
                    async with db.execute(query, params) as cursor:
                        is_modify = any(query.strip().upper().startswith(x) for x in ["INSERT", "UPDATE", "DELETE", "REPLACE"])
                        if is_modify:
                            await db.commit()
                            if fetch == "lastrowid":
                                return cursor.lastrowid
                            return cursor.rowcount
                        if fetch == "one":
                            r = await cursor.fetchone()
                            return dict(r) if r else None
                        return [dict(r) for r in await cursor.fetchall()]
            except (sqlite3.OperationalError, aiosqlite.OperationalError) as e:
                if "database is locked" in str(e) and attempt < retries - 1:
                    await asyncio.sleep(delay)
                    delay *= 2
                    continue
                raise

    async def _query_turso(self, query: str, params: tuple = (), fetch: str = "all"):
        cols, rows, last_id, rows_written = await _turso_execute(query, params if params else None)
        is_modify = any(query.strip().upper().startswith(x) for x in ["INSERT", "UPDATE", "DELETE", "REPLACE"])
        if is_modify:
            if fetch == "lastrowid":
                return last_id
            return rows_written
        if not rows:
            return None if fetch == "one" else []
        dict_rows = [dict(zip(cols, r)) for r in rows]
        if fetch == "one":
            return dict_rows[0]
        return dict_rows

    async def _insert(self, table: str, data: dict, or_ignore: bool = False) -> int | None:
        cmd = "INSERT OR IGNORE INTO" if or_ignore else "INSERT INTO"
        keys = list(data.keys())
        values = list(data.values())
        cols = ", ".join(keys)
        placeholders = ", ".join(["?"] * len(keys))
        return await self._query_sqlite(
            f"{cmd} {table} ({cols}) VALUES ({placeholders})",
            tuple(values), "lastrowid"
        )

    async def _select(self, table: str, filters: dict = None, order: str = None, limit: int = None, offset: int = None) -> list:
        q = f"SELECT * FROM {table}"
        params = []
        if filters:
            conds = " AND ".join([f"{k} = ?" for k in filters])
            q += f" WHERE {conds}"
            params = list(filters.values())
        if order:
            q += f" ORDER BY {order}"
        if limit is not None:
            q += " LIMIT ?"; params.append(limit)
        if offset is not None:
            q += " OFFSET ?"; params.append(offset)
        return await self._query_sqlite(q, tuple(params))

    async def _update(self, table: str, id: int, data: dict):
        sets = ", ".join([f"{k} = ?" for k in data])
        values = list(data.values()) + [id]
        await self._query_sqlite(f"UPDATE {table} SET {sets} WHERE id = ?", tuple(values))

    async def _delete(self, table: str, id: int):
        await self._query_sqlite(f"DELETE FROM {table} WHERE id = ?", (id,))

    # ---- Stations ----

    async def get_stations(self, active_only: bool = False):
        return await self._query_sqlite("SELECT * FROM stations" + (" WHERE is_active = 1" if active_only else ""))

    async def add_station(self, name: str, display_name: str, stream_url: str, region: str, genre: str, logo_url: str = ""):
        return await self._insert("stations", {
            "name": name, "display_name": display_name, "stream_url": stream_url,
            "region": region, "genre": genre, "logo_url": logo_url, "is_active": True
        })

    async def update_station(self, station_id: int, updates: dict):
        await self._update("stations", station_id, updates)

    async def delete_station(self, station_id: int):
        await self._delete("stations", station_id)

    async def get_or_create_track(self, artist: str, title: str, meta: dict = None) -> int:
        meta = meta or {}
        meta_defaults = {
            "year": "Unknown", "album": "N/A", "popularity": 0,
            "spotify_id": "N/A", "sp_isrc": "N/A", "cover_url": "N/A",
            "label": "Unknown", "sh_isrc": "N/A"
        }
        for k, v in meta_defaults.items():
            if k not in meta or meta[k] is None:
                meta[k] = v

        def should_upd(db_v, new_v):
            return new_v is not None and (db_v is None or (db_v in ["N/A", 0, "Unknown"] and new_v not in [None, "N/A", 0, "Unknown"]))

        ex = await self._query_sqlite("SELECT id, artist, title, release_year, album, popularity, spotify_id, cover_url, sp_isrc, label, sh_isrc FROM tracks WHERE artist = ? AND title = ?", (artist, title), "one")
        if ex:
            upd = {k: meta.get(m) for k, m in [("cover_url", "cover_url"), ("spotify_id", "spotify_id"), ("popularity", "popularity"), ("release_year", "year"), ("album", "album"), ("sp_isrc", "sp_isrc"), ("label", "label"), ("sh_isrc", "sh_isrc")] if should_upd(ex.get(k), meta.get(m))}
            if upd:
                cl = ", ".join([f"{k} = ?" for k in upd])
                await self._query_sqlite(f"UPDATE tracks SET {cl} WHERE id = ?", tuple(upd.values()) + (ex["id"],))
            return ex["id"]
        try:
            return await self._query_sqlite("INSERT INTO tracks (artist, title, release_year, album, popularity, spotify_id, label, sh_isrc, sp_isrc, cover_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (artist, title, meta.get("year"), meta.get("album"), meta.get("popularity"), meta.get("spotify_id"), meta.get("label"), meta.get("sh_isrc"), meta.get("sp_isrc"), meta.get("cover_url"), datetime.now().isoformat()), "lastrowid")
        except _IntegrityError:
            ex = await self._query_sqlite("SELECT id FROM tracks WHERE artist = ? AND title = ?", (artist, title), "one")
            return ex["id"]

    async def get_track_by_artist_title(self, artist: str, title: str) -> dict | None:
        a = (artist or "").strip()
        t = (title or "").strip()
        if not a or not t:
            return None
        return await self._query_sqlite(
            "SELECT id, artist, title, release_year, album, popularity, spotify_id, "
            "cover_url, sp_isrc, label, sh_isrc FROM tracks "
            "WHERE LOWER(artist) = LOWER(?) AND LOWER(title) = LOWER(?) LIMIT 1",
            (a, t), "one")

    async def add_related_track_relation(self, track_id: int, related_track_id: int):
        await self._insert("related_tracks", {"track_id": track_id, "related_track_id": related_track_id}, or_ignore=True)

    async def get_related_tracks(self, track_id: int):
        return await self._query_sqlite("SELECT t.* FROM related_tracks r JOIN tracks t ON r.related_track_id = t.id WHERE r.track_id = ?", (track_id,))

    async def add_broadcast_log(self, station_id: int, track_id: int, timestamp: str):
        await self._query_sqlite("INSERT INTO broadcast_logs (station_id, track_id, timestamp) VALUES (?, ?, ?)", (station_id, track_id, timestamp))

    async def get_broadcast_logs(self, limit: int = 50, offset: int = 0, start_date: str = None, end_date: str = None, artist: str = None, station_ids: list = None, min_pop: int = None, sort_by: str = "timestamp", sort_dir: str = "desc", min_count: int = None):
        q = """WITH flagged_logs AS (
            SELECT station_id, track_id, timestamp,
                   LAG(timestamp) OVER (PARTITION BY station_id, track_id ORDER BY timestamp) as prev_timestamp
            FROM broadcast_logs
        ),
        deduplicated_logs AS (
            SELECT station_id, track_id, timestamp,
                   CASE 
                       WHEN prev_timestamp IS NULL THEN 1
                       WHEN (strftime('%%s', timestamp) - strftime('%%s', prev_timestamp)) > 120 THEN 1
                       ELSE 0
                   END as is_valid_play
            FROM flagged_logs
        )
SELECT date(d.timestamp, 'weekday 1', '-7 days') as play_week, t.id, t.artist, t.title, t.release_year, t.album, t.popularity, t.spotify_id, t.cover_url, SUM(d.is_valid_play) as total_weekly_plays
    FROM deduplicated_logs d
    JOIN tracks t ON d.track_id = t.id
    WHERE d.is_valid_play = 1
    AND ((t.sh_isrc IS NOT NULL AND t.sh_isrc != 'N/A') OR (t.sp_isrc IS NOT NULL AND t.sp_isrc != 'N/A'))"""
        params = []
        if start_date: q += " AND d.timestamp >= ?"; params.append(start_date)
        if end_date: q += " AND d.timestamp <= ?"; params.append(end_date)
        if artist: q += " AND t.artist LIKE ?"; params.append(f"%{artist}%")
        if min_pop: q += " AND t.popularity >= ?"; params.append(min_pop)
        if station_ids: q += f" AND d.station_id IN ({','.join(['?']*len(station_ids))})"; params.extend(station_ids)
        q += " GROUP BY play_week, d.track_id"
        if min_count: q += " HAVING SUM(d.is_valid_play) >= ?"; params.append(min_count)

        allowed = {"timestamp": "play_week", "play_week": "play_week", "artist": "t.artist", "title": "t.title", "release_year": "t.release_year", "daily_play_count": "total_weekly_plays", "total_weekly_plays": "total_weekly_plays", "popularity": "t.popularity"}
        col = allowed.get(sort_by, "play_week")
        dir_str = "ASC" if sort_dir.lower() == "asc" else "DESC"
        q += f" ORDER BY {col} {dir_str}, total_weekly_plays DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        return await self._query_sqlite(q, tuple(params))

    async def get_broadcast_logs_count(self, start_date: str = None, end_date: str = None, artist: str = None, station_ids: list = None, min_pop: int = None, min_count: int = None) -> int:
        q = """WITH flagged AS (SELECT station_id, track_id, timestamp, LAG(timestamp) OVER (PARTITION BY station_id, track_id ORDER BY timestamp) as prev_t FROM broadcast_logs),
        dedup AS (SELECT station_id, track_id, timestamp, CASE WHEN prev_t IS NULL THEN 1 WHEN (strftime('%%s', timestamp) - strftime('%%s', prev_t)) > 120 THEN 1 ELSE 0 END as is_valid FROM flagged)
        SELECT COUNT(DISTINCT strftime('%%Y-%%W', d.timestamp) || '-' || d.track_id) FROM dedup d JOIN tracks t ON d.track_id = t.id WHERE d.is_valid = 1 AND ((t.sh_isrc IS NOT NULL AND t.sh_isrc != 'N/A') OR (t.sp_isrc IS NOT NULL AND t.sp_isrc != 'N/A'))"""
        params = []
        if start_date: q += " AND d.timestamp >= ?"; params.append(start_date)
        if end_date: q += " AND d.timestamp <= ?"; params.append(end_date)
        if artist: q += " AND t.artist LIKE ?"; params.append(f"%{artist}%")
        if min_pop: q += " AND t.popularity >= ?"; params.append(min_pop)
        if station_ids: q += f" AND d.station_id IN ({','.join(['?']*len(station_ids))})"; params.extend(station_ids)
        if min_count:
            q = f"SELECT COUNT(*) FROM ({q} GROUP BY strftime('%%Y-%%W', d.timestamp), d.track_id HAVING SUM(d.is_valid) >= ?)"
            params.append(min_count)
        res = await self._query_sqlite(q, tuple(params), "one")
        vals = list(res.values()) if res else []
        return vals[0] if vals else 0

    async def get_latest_broadcast_log(self, station_id: int, track_id: int) -> dict:
        return await self._query_sqlite("SELECT timestamp FROM broadcast_logs WHERE station_id = ? AND track_id = ? ORDER BY timestamp DESC LIMIT 1", (station_id, track_id), "one")

    async def get_station_now_playing(self, station_id: int) -> dict:
        q = """SELECT t.id as track_id, t.artist, t.title, t.release_year, t.album, t.popularity, t.spotify_id, t.cover_url, l.timestamp 
               FROM broadcast_logs l JOIN tracks t ON l.track_id = t.id WHERE l.station_id = ? ORDER BY l.timestamp DESC LIMIT 1"""
        return await self._query_sqlite(q, (station_id,), "one")

    async def get_track_daily_stats(self, track_id: int, station_id: int) -> list:
        dates = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(4, -1, -1)]
        q = f"SELECT DATE(timestamp) as day, COUNT(*) as play_count FROM broadcast_logs WHERE track_id = ? AND station_id = ? AND DATE(timestamp) IN ({','.join(['?']*5)}) GROUP BY DATE(timestamp)"
        res = await self._query_sqlite(q, (track_id, station_id, *dates))
        c = {r["day"]: r["play_count"] for r in res}
        return [c.get(d, 0) for d in dates]

    async def get_user_by_email(self, email: str):
        rows = await self._select("users", filters={"email": email})
        return rows[0] if rows else None

    async def create_user(self, email: str, hashed_pw: str, name: str, role: str):
        return await self._insert("users", {
            "email": email, "hashed_password": hashed_pw, "full_name": name,
            "role": role, "created_at": datetime.now().isoformat()
        })

    async def update_user(self, user_id: int, updates: dict):
        await self._update("users", user_id, updates)

    async def get_favorites(self, user_id: int):
        return await self._query_sqlite("SELECT s.* FROM favorites f JOIN stations s ON f.station_id = s.id WHERE f.user_id = ?", (user_id,))

    async def add_favorite(self, user_id: int, station_id: int):
        await self._insert("favorites", {"user_id": user_id, "station_id": station_id}, or_ignore=True)

    async def remove_favorite(self, user_id: int, station_id: int):
        await self._query_sqlite("DELETE FROM favorites WHERE user_id = ? AND station_id = ?", (user_id, station_id))

    async def get_reports(self, user_id: int):
        return await self._select("saved_reports", filters={"user_id": user_id})

    async def add_report(self, user_id: int, name: str, filters: dict, report_type: str):
        return await self._insert("saved_reports", {
            "user_id": user_id, "name": name, "filters": json.dumps(filters),
            "report_type": report_type, "created_at": datetime.now().isoformat()
        })

    # ---- Pending Enrichments ----

    async def add_pending_enrichment(self, station_id: int, artist: str, title: str,
                                      label: str = None, sh_isrc: str = None,
                                      year: str = None, album: str = None,
                                      related_tracks: list = None,
                                      captured_at: str = None) -> int | None:
        return await self._insert("pending_enrichments", {
            "station_id": station_id, "artist": artist, "title": title,
            "label": label or "", "sh_isrc": sh_isrc or "",
            "year": year or "", "album": album or "",
            "related_tracks": json.dumps(related_tracks) if related_tracks else None,
            "captured_at": captured_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        })

    async def get_pending_enrichments(self, limit: int = 10, status: str = "pending") -> list:
        return await self._select("pending_enrichments", filters={"status": status},
                                   order="created_at", limit=limit)

    async def get_pending_enrichments_by_status(self, statuses: tuple, limit: int = 10) -> list:
        ph = ", ".join(["?"] * len(statuses))
        return await self._query_sqlite(
            f"SELECT * FROM pending_enrichments WHERE status IN ({ph}) ORDER BY created_at LIMIT ?",
            (*statuses, limit),
        )

    async def update_pending_enrichment(self, id: int, **updates):
        updates["updated_at"] = datetime.now().isoformat()
        await self._update("pending_enrichments", id, updates)

    async def claim_pending_enrichment(self, id: int) -> bool:
        """Atomically transition a pending enrichment row to 'processing'.
        Returns True only for the worker that wins the pending -> processing transition."""
        res = await self._query_sqlite(
            "UPDATE pending_enrichments SET status = 'processing', updated_at = ? "
            "WHERE id = ? AND status = 'pending'",
            (datetime.now().isoformat(), id),
        )
        if res is None:
            # Turso fallback: backend did not report rows_written. Verify by read-back
            # so enrichment doesn't silently stall for all rows.
            row = await self._query_sqlite(
                "SELECT status FROM pending_enrichments WHERE id = ?", (id,), "one"
            )
            return bool(row) and row.get("status") == "processing"
        return bool(res)

    async def count_pending_enrichments(self, status: str = "pending") -> int:
        res = await self._query_sqlite("SELECT COUNT(*) as cnt FROM pending_enrichments WHERE status = ?", (status,), "one")
        return res["cnt"] if res else 0

    async def add_pending_cover(self, track_id: int, spotify_id: str):
        await self._insert("pending_covers", {"track_id": track_id, "spotify_id": spotify_id})

    async def get_pending_covers(self, limit: int = 5) -> list:
        return await self._select("pending_covers", filters={"status": "pending"}, order="created_at", limit=limit)

    async def update_pending_cover(self, id: int, **updates):
        updates["updated_at"] = datetime.now().isoformat()
        await self._update("pending_covers", id, updates)

    async def update_track_cover(self, track_id: int, cover_url: str):
        await self._query_sqlite("UPDATE tracks SET cover_url = ? WHERE id = ?", (cover_url, track_id))
