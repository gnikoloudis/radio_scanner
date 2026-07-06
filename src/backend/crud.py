from ..database.db_client import DatabaseClient
from .auth import hash_password, verify_password

db = DatabaseClient()

# --- Auth CRUD ---
async def register_user(email: str, password_raw: str, full_name: str, role: str):
    hashed_pw = hash_password(password_raw)
    return await db.create_user(email, hashed_pw, full_name, role)

async def authenticate_user(email: str, password_raw: str):
    user = await db.get_user_by_email(email)
    if not user:
        return None
    if verify_password(password_raw, user["hashed_password"]):
        return user
    return None

async def update_user_profile(user_id: int, profile_data: dict):
    # Filter out empty or None values
    updates = {k: v for k, v in profile_data.items() if v is not None}
    if updates:
        await db.update_user(user_id, updates)
    return await db.get_user_by_email((await db._query_sqlite("SELECT email FROM users WHERE id = ?", (user_id,), "one"))["email"])

# --- Stations CRUD ---
async def get_stations(active_only: bool = False):
    return await db.get_stations(active_only)

async def create_station(name: str, display_name: str, stream_url: str, region: str, genre: str, logo_url: str = ""):
    return await db.add_station(name, display_name, stream_url, region, genre, logo_url)

async def update_station(station_id: int, updates: dict):
    clean_updates = {k: v for k, v in updates.items() if v is not None}
    if clean_updates:
        await db.update_station(station_id, clean_updates)

async def delete_station(station_id: int):
    await db.delete_station(station_id)

# --- Logs CRUD ---
async def get_logs(limit: int = 50, offset: int = 0, start_date: str = None, end_date: str = None, artist: str = None, station_ids: list = None, min_pop: int = None):
    return await db.get_broadcast_logs(limit, offset, start_date, end_date, artist, station_ids, min_pop)

# --- Favorites & Reports CRUD ---
async def get_favorites(user_id: int):
    return await db.get_favorites(user_id)

async def add_favorite(user_id: int, station_id: int):
    await db.add_favorite(user_id, station_id)

async def remove_favorite(user_id: int, station_id: int):
    await db.remove_favorite(user_id, station_id)

async def get_reports(user_id: int):
    return await db.get_reports(user_id)

async def create_report(user_id: int, name: str, filters: dict, report_type: str):
    return await db.add_report(user_id, name, filters, report_type)
