import os
import json
import aiosqlite
import sqlite3
import httpx
from datetime import datetime, timedelta

from ..utils.config_loader import get_config_val

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_TYPE = get_config_val("DATABASE", "DB_TYPE", "sqlite")
SQLITE_PATH = get_config_val("DATABASE", "SQLITE_DB_PATH", "radio_analytics.db")
if not os.path.isabs(SQLITE_PATH):
    SQLITE_PATH = os.path.abspath(os.path.join(BASE_DIR, SQLITE_PATH))
SUPABASE_URL = get_config_val("DATABASE", "SUPABASE_URL", "")
SUPABASE_KEY = get_config_val("DATABASE", "SUPABASE_KEY", "")

class DatabaseClient:
    def __init__(self):
        self.headers = {"apikey": SUPABASE_KEY, "Authorization": f"Bearer {SUPABASE_KEY}", "Content-Type": "application/json", "Prefer": "return=representation"}
        self.client = httpx.AsyncClient(headers=self.headers, timeout=30.0)

    async def _query_sqlite(self, query: str, params: tuple = (), fetch: str = "all"):
        import asyncio
        import sqlite3
        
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
                            return cursor.lastrowid if fetch == "lastrowid" else None
                        return dict(r) if fetch == "one" and (r := await cursor.fetchone()) else None if fetch == "one" else [dict(r) for r in await cursor.fetchall()]
            except (sqlite3.OperationalError, aiosqlite.OperationalError) as e:
                if "database is locked" in str(e) and attempt < retries - 1:
                    await asyncio.sleep(delay)
                    delay *= 2
                    continue
                raise

    async def _query_sb(self, table: str, method: str, params: dict = None, filters = None):
        import urllib.parse
        url = f"{SUPABASE_URL}/rest/v1/{table}"
        
        if isinstance(filters, list):
            query_params = filters
        elif isinstance(filters, dict):
            query_params = list(filters.items())
        elif isinstance(filters, str):
            query_params = urllib.parse.parse_qsl(filters, keep_blank_values=True)
        else:
            query_params = []

        if method == "GET": res = await self.client.get(url, params=query_params)
        elif method == "POST": res = await self.client.post(url, json=params, params=query_params)
        elif method == "PATCH": res = await self.client.patch(url, json=params, params=query_params)
        elif method == "DELETE": res = await self.client.delete(url, params=query_params)
        res.raise_for_status()
        return res.json()

    # ---- Generic CRUD abstraction ----

    async def _insert(self, table: str, data: dict, or_ignore: bool = False) -> int | None:
        if DB_TYPE == "sqlite":
            cmd = "INSERT OR IGNORE INTO" if or_ignore else "INSERT INTO"
            keys = list(data.keys())
            values = list(data.values())
            cols = ", ".join(keys)
            placeholders = ", ".join(["?"] * len(keys))
            return await self._query_sqlite(
                f"{cmd} {table} ({cols}) VALUES ({placeholders})",
                tuple(values), "lastrowid"
            )
        try:
            res = await self._query_sb(table, "POST", data)
            return res[0]["id"] if res else None
        except Exception:
            return None

    async def _select(self, table: str, filters: dict = None, order: str = None, limit: int = None, offset: int = None) -> list:
        if DB_TYPE == "sqlite":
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
        sb_filters = []
        if filters:
            for k, v in filters.items():
                sb_filters.append((k, f"eq.{v}"))
        if order:
            sb_filters.append(("order", f"{order}.asc"))
        if limit is not None:
            sb_filters.append(("limit", str(limit)))
        if offset is not None:
            sb_filters.append(("offset", str(offset)))
        return await self._query_sb(table, "GET", filters=sb_filters)

    async def _update(self, table: str, id: int, data: dict):
        if DB_TYPE == "sqlite":
            sets = ", ".join([f"{k} = ?" for k in data])
            values = list(data.values()) + [id]
            await self._query_sqlite(f"UPDATE {table} SET {sets} WHERE id = ?", tuple(values))
        else:
            await self._query_sb(table, "PATCH", data, filters=[("id", f"eq.{id}")])

    async def _delete(self, table: str, id: int):
        if DB_TYPE == "sqlite":
            await self._query_sqlite(f"DELETE FROM {table} WHERE id = ?", (id,))
        else:
            await self._query_sb(table, "DELETE", filters=[("id", f"eq.{id}")])

    # ---- Stations ----

    async def get_stations(self, active_only: bool = False):
        if DB_TYPE == "sqlite": return await self._query_sqlite("SELECT * FROM stations" + (" WHERE is_active = 1" if active_only else ""))
        return await self._query_sb("stations", "GET", filters=[("is_active", "eq.true")] if active_only else None)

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
        # Fill missing keys in meta with default values to avoid NULL values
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

        if DB_TYPE == "sqlite":
            ex = await self._query_sqlite("SELECT id, artist, title, release_year, album, popularity, spotify_id, cover_url, sp_isrc, label, sh_isrc FROM tracks WHERE artist = ? AND title = ?", (artist, title), "one")
            if ex:
                upd = {k: meta.get(m) for k, m in [("cover_url", "cover_url"), ("spotify_id", "spotify_id"), ("popularity", "popularity"), ("release_year", "year"), ("album", "album"), ("sp_isrc", "sp_isrc"), ("label", "label"), ("sh_isrc", "sh_isrc")] if should_upd(ex.get(k), meta.get(m))}
                if upd:
                    cl = ", ".join([f"{k} = ?" for k in upd])
                    await self._query_sqlite(f"UPDATE tracks SET {cl} WHERE id = ?", tuple(upd.values()) + (ex["id"],))
                return ex["id"]
            try:
                return await self._query_sqlite("INSERT INTO tracks (artist, title, release_year, album, popularity, spotify_id, label, sh_isrc, sp_isrc, cover_url, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (artist, title, meta.get("year"), meta.get("album"), meta.get("popularity"), meta.get("spotify_id"), meta.get("label"), meta.get("sh_isrc"), meta.get("sp_isrc"), meta.get("cover_url"), datetime.now().isoformat()), "lastrowid")
            except sqlite3.IntegrityError:
                ex = await self._query_sqlite("SELECT id FROM tracks WHERE artist = ? AND title = ?", (artist, title), "one")
                return ex["id"]
        ex = await self._query_sb("tracks", "GET", filters=[("artist", f"eq.{artist}"), ("title", f"eq.{title}")])
        if ex:
            track = ex[0]
            upd = {k: meta.get(m) for k, m in [("cover_url", "cover_url"), ("spotify_id", "spotify_id"), ("popularity", "popularity"), ("release_year", "year"), ("album", "album"), ("sp_isrc", "sp_isrc"), ("label", "label"), ("sh_isrc", "sh_isrc")] if should_upd(track.get(k), meta.get(m))}
            if upd:
                await self._query_sb("tracks", "PATCH", upd, filters=[("id", f"eq.{track['id']}")])
            return track["id"]
        try:
            r = await self._query_sb("tracks", "POST", {"artist": artist, "title": title, "release_year": meta.get("year"), "album": meta.get("album"), "popularity": meta.get("popularity"), "spotify_id": meta.get("spotify_id"), "label": meta.get("label"), "sh_isrc": meta.get("sh_isrc"), "sp_isrc": meta.get("sp_isrc"), "cover_url": meta.get("cover_url"), "created_at": datetime.now().isoformat()})
            return r[0]["id"] if r else None
        except Exception as e:
            print(f"Supabase POST failed inside get_or_create_track: {repr(e)}")
            if hasattr(e, 'response'):
                print(f"Supabase error response: {e.response.text}")
            ex = await self._query_sb("tracks", "GET", filters=[("artist", f"eq.{artist}"), ("title", f"eq.{title}")])
            return ex[0]["id"] if ex else None

    async def add_related_track_relation(self, track_id: int, related_track_id: int):
        await self._insert("related_tracks", {"track_id": track_id, "related_track_id": related_track_id}, or_ignore=True)

    async def get_related_tracks(self, track_id: int):
        if DB_TYPE == "sqlite":
            return await self._query_sqlite("SELECT t.* FROM related_tracks r JOIN tracks t ON r.related_track_id = t.id WHERE r.track_id = ?", (track_id,))
        res = await self._query_sb("related_tracks", "GET", filters=[("track_id", f"eq.{track_id}")])
        ids = [r["related_track_id"] for r in res if r.get("related_track_id")]
        if not ids: return []
        return await self._query_sb("tracks", "GET", filters=[("id", f"in.({','.join(map(str, ids))})")])

    async def add_broadcast_log(self, station_id: int, track_id: int, timestamp: str):
        if DB_TYPE == "sqlite": await self._query_sqlite("INSERT INTO broadcast_logs (station_id, track_id, timestamp) VALUES (?, ?, ?)", (station_id, track_id, timestamp))
        else: await self._query_sb("broadcast_logs", "POST", {"station_id": station_id, "track_id": track_id, "timestamp": timestamp})

    async def get_broadcast_logs(self, limit: int = 50, offset: int = 0, start_date: str = None, end_date: str = None, artist: str = None, station_ids: list = None, min_pop: int = None, sort_by: str = "timestamp", sort_dir: str = "desc", min_count: int = None):
        if DB_TYPE == "sqlite":
            q = """WITH flagged_logs AS (
                SELECT station_id, track_id, timestamp,
                       LAG(timestamp) OVER (PARTITION BY station_id, track_id ORDER BY timestamp) as prev_timestamp
                FROM broadcast_logs
            ),
            deduplicated_logs AS (
                SELECT station_id, track_id, timestamp,
                       CASE 
                           WHEN prev_timestamp IS NULL THEN 1
                           WHEN (strftime('%s', timestamp) - strftime('%s', prev_timestamp)) > 120 THEN 1
                           ELSE 0
                       END as is_valid_play
                FROM flagged_logs
            )
            SELECT strftime('%Y-%W', d.timestamp) as play_week, t.id, t.artist, t.title, t.release_year, t.album, t.popularity, t.spotify_id, t.cover_url, SUM(d.is_valid_play) as total_weekly_plays
            FROM deduplicated_logs d
            JOIN tracks t ON d.track_id = t.id
            WHERE d.is_valid_play = 1"""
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
        # Call Supabase PostgreSQL RPC function for Weekly Analytics
        payload = {
            "p_limit": limit,
            "p_offset": offset,
            "p_start_date": start_date,
            "p_end_date": end_date,
            "p_artist": artist,
            "p_station_ids": station_ids,
            "p_min_pop": min_pop,
            "p_sort_by": sort_by,
            "p_sort_dir": sort_dir,
            "p_min_count": min_count
        }
        try:
            return await self._query_sb("rpc/get_weekly_play_analytics", "POST", payload)
        except Exception as e:
            # Fallback to empty list in case the function is not yet created in the DB
            print(f"Warning: Supabase weekly analytics query failed (ensure rpc/get_weekly_play_analytics is created): {e}")
            return []

    async def get_broadcast_logs_count(self, start_date: str = None, end_date: str = None, artist: str = None, station_ids: list = None, min_pop: int = None, min_count: int = None) -> int:
        if DB_TYPE != "sqlite":
            payload = {
                "p_start_date": start_date,
                "p_end_date": end_date,
                "p_artist": artist,
                "p_station_ids": station_ids,
                "p_min_pop": min_pop,
                "p_min_count": min_count
            }
            try:
                return await self._query_sb("rpc/get_weekly_play_analytics_count", "POST", payload)
            except Exception as e:
                print(f"Warning: Supabase weekly analytics count query failed: {e}")
                return 0
        q = """WITH flagged AS (SELECT station_id, track_id, timestamp, LAG(timestamp) OVER (PARTITION BY station_id, track_id ORDER BY timestamp) as prev_t FROM broadcast_logs),
        dedup AS (SELECT station_id, track_id, timestamp, CASE WHEN prev_t IS NULL THEN 1 WHEN (strftime('%s', timestamp) - strftime('%s', prev_t)) > 120 THEN 1 ELSE 0 END as is_valid FROM flagged)
        SELECT COUNT(DISTINCT strftime('%Y-%W', d.timestamp) || '-' || d.track_id) FROM dedup d JOIN tracks t ON d.track_id = t.id WHERE d.is_valid = 1"""
        params = []
        if start_date: q += " AND d.timestamp >= ?"; params.append(start_date)
        if end_date: q += " AND d.timestamp <= ?"; params.append(end_date)
        if artist: q += " AND t.artist LIKE ?"; params.append(f"%{artist}%")
        if min_pop: q += " AND t.popularity >= ?"; params.append(min_pop)
        if station_ids: q += f" AND d.station_id IN ({','.join(['?']*len(station_ids))})"; params.extend(station_ids)
        if min_count:
            q = f"SELECT COUNT(*) FROM ({q} GROUP BY strftime('%Y-%W', d.timestamp), d.track_id HAVING SUM(d.is_valid) >= ?)"
            params.append(min_count)
        res = await self._query_sqlite(q, tuple(params), "one")
        return res[list(res.keys())[0]] if res else 0

    async def get_latest_broadcast_log(self, station_id: int, track_id: int) -> dict:
        if DB_TYPE == "sqlite":
            return await self._query_sqlite("SELECT timestamp FROM broadcast_logs WHERE station_id = ? AND track_id = ? ORDER BY timestamp DESC LIMIT 1", (station_id, track_id), "one")
        res = await self._query_sb("broadcast_logs", "GET", filters=[("station_id", f"eq.{station_id}"), ("track_id", f"eq.{track_id}"), ("order", "timestamp.desc"), ("limit", "1")])
        return res[0] if res else None

    async def get_station_now_playing(self, station_id: int) -> dict:
        if DB_TYPE == "sqlite":
            q = """SELECT t.id as track_id, t.artist, t.title, t.release_year, t.album, t.popularity, t.spotify_id, t.cover_url, l.timestamp 
                   FROM broadcast_logs l JOIN tracks t ON l.track_id = t.id WHERE l.station_id = ? ORDER BY l.timestamp DESC LIMIT 1"""
            return await self._query_sqlite(q, (station_id,), "one")
        res = await self._query_sb("broadcast_logs", "GET", filters=[("select", "timestamp,track_id,tracks(id,artist,title,release_year,album,popularity,spotify_id,cover_url)"), ("station_id", f"eq.{station_id}"), ("order", "timestamp.desc"), ("limit", "1")])
        if res:
            log = res[0]
            t = log.get("tracks") or {}
            return {
                "track_id": t.get("id"),
                "artist": t.get("artist"),
                "title": t.get("title"),
                "release_year": t.get("release_year"),
                "album": t.get("album"),
                "popularity": t.get("popularity"),
                "spotify_id": t.get("spotify_id"),
                "cover_url": t.get("cover_url"),
                "timestamp": log.get("timestamp")
            }
        return None

    async def get_track_daily_stats(self, track_id: int, station_id: int) -> list:
        dates = [(datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(4, -1, -1)]
        if DB_TYPE == "sqlite":
            q = f"SELECT DATE(timestamp) as day, COUNT(*) as play_count FROM broadcast_logs WHERE track_id = ? AND station_id = ? AND DATE(timestamp) IN ({','.join(['?']*5)}) GROUP BY DATE(timestamp)"
            res = await self._query_sqlite(q, (track_id, station_id, *dates))
            c = {r["day"]: r["play_count"] for r in res}
        else:
            res = await self._query_sb("broadcast_logs", "GET", filters=[("track_id", f"eq.{track_id}"), ("station_id", f"eq.{station_id}")])
            c = {}
            for r in res:
                if r.get("timestamp"):
                    day = r["timestamp"][:10]
                    c[day] = c.get(day, 0) + 1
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
        if DB_TYPE == "sqlite":
            return await self._query_sqlite("SELECT s.* FROM favorites f JOIN stations s ON f.station_id = s.id WHERE f.user_id = ?", (user_id,))
        res = await self._query_sb("favorites", "GET", filters=[("user_id", f"eq.{user_id}")])
        ids = [r["station_id"] for r in res if r.get("station_id")]
        if not ids: return []
        return await self._query_sb("stations", "GET", filters=[("id", f"in.({','.join(map(str, ids))})")])

    async def add_favorite(self, user_id: int, station_id: int):
        await self._insert("favorites", {"user_id": user_id, "station_id": station_id}, or_ignore=True)

    async def remove_favorite(self, user_id: int, station_id: int):
        if DB_TYPE == "sqlite": await self._query_sqlite("DELETE FROM favorites WHERE user_id = ? AND station_id = ?", (user_id, station_id))
        else: await self._query_sb("favorites", "DELETE", filters=[("user_id", f"eq.{user_id}"), ("station_id", f"eq.{station_id}")])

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

    async def update_pending_enrichment(self, id: int, **updates):
        updates["updated_at"] = datetime.now().isoformat()
        await self._update("pending_enrichments", id, updates)

    async def count_pending_enrichments(self, status: str = "pending") -> int:
        if DB_TYPE == "sqlite":
            res = await self._query_sqlite("SELECT COUNT(*) as cnt FROM pending_enrichments WHERE status = ?", (status,), "one")
            return res["cnt"] if res else 0
        rows = await self._query_sb("pending_enrichments", "GET",
                                    filters=[("status", f"eq.{status}"), ("select", "count")])
        return rows[0]["count"] if rows else 0
