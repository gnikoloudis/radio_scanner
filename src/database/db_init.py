import asyncio
import os
import json

from ..utils.config_loader import get_config_val

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TURSO_URL = get_config_val("DATABASE", "TURSO_URL", "")
TURSO_AUTH_TOKEN = get_config_val("DATABASE", "TURSO_AUTH_TOKEN", "")
DB_TYPE = (get_config_val("DATABASE", "DB_TYPE", "") or "").lower()

_using_turso = bool(TURSO_URL and TURSO_AUTH_TOKEN) and DB_TYPE != "local"

if _using_turso:
    SQLITE_PATH = None
else:
    import aiosqlite
    import sqlite3
    path = get_config_val("DATABASE", "SQLITE_DB_PATH", "radio_analytics.db")
    if not os.path.isabs(path):
        path = os.path.abspath(os.path.join(BASE_DIR, path))
    SQLITE_PATH = path

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS stations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE,
    display_name TEXT,
    stream_url TEXT,
    region TEXT,
    genre TEXT,
    logo_url TEXT,
    is_active BOOLEAN DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    release_year TEXT,
    album TEXT,
    popularity INTEGER,
    spotify_id TEXT,
    label TEXT,
    sh_isrc TEXT,
    sp_isrc TEXT,
    cover_url TEXT,
    created_at TEXT,
    UNIQUE(artist, title)
);

CREATE INDEX IF NOT EXISTS idx_tracks_artist_title_ci ON tracks(LOWER(artist), LOWER(title));

CREATE TABLE IF NOT EXISTS broadcast_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id INTEGER,
    track_id INTEGER,
    timestamp TEXT,
    FOREIGN KEY(station_id) REFERENCES stations(id),
    FOREIGN KEY(track_id) REFERENCES tracks(id)
);

CREATE TABLE IF NOT EXISTS related_tracks (
    track_id INTEGER,
    related_track_id INTEGER,
    PRIMARY KEY(track_id, related_track_id),
    FOREIGN KEY(track_id) REFERENCES tracks(id),
    FOREIGN KEY(related_track_id) REFERENCES tracks(id)
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE,
    hashed_password TEXT,
    full_name TEXT,
    role TEXT,
    timezone TEXT DEFAULT 'Europe/Athens',
    mfa_enabled BOOLEAN DEFAULT 0,
    social_x TEXT,
    social_facebook TEXT,
    social_instagram TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS favorites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    station_id INTEGER,
    UNIQUE(user_id, station_id),
    FOREIGN KEY(user_id) REFERENCES users(id),
    FOREIGN KEY(station_id) REFERENCES stations(id)
);

CREATE TABLE IF NOT EXISTS saved_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    name TEXT,
    filters TEXT,
    report_type TEXT,
    created_at TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS pending_enrichments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id INTEGER NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    label TEXT,
    sh_isrc TEXT,
    year TEXT,
    album TEXT,
    captured_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    retries INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 3,
    error_message TEXT,
    related_tracks TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_penrich_status ON pending_enrichments(status);

CREATE TABLE IF NOT EXISTS pending_covers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id INTEGER NOT NULL,
    spotify_id TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    retries INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 5,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);"""

SEED_STATIONS = [
	{
		"id" : 1,
		"name" : "Best_926",
		"display_name" : "Best 92.6",
		"stream_url" : "https://best.live24.gr/best1222",
		"region" : "Athens",
		"genre" : "Electronic",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/best/best-player-header.png",
		"is_active" : 1
	},
	{
		"id" : 2,
		"name" : "Love_Radio",
		"display_name" : "Love Radio 97.0",
		"stream_url" : "https://loveradio.live24.gr/loveradio-1000",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/loveradio/header-loveradio-new.png",
		"is_active" : 1
	},
	{
		"id" : 3,
		"name" : "Sfera",
		"display_name" : "Sfera 102.2",
		"stream_url" : "https://sfera.live24.gr/sfera4132",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/sfera/images/logo.png",
		"is_active" : 1
	},
	{
		"id" : 4,
		"name" : "Dromos",
		"display_name" : "Dromos 89.8",
		"stream_url" : "https://netradio.live24.gr/dromos2",
		"region" : "Athens",
		"genre" : "Laika",
		"logo_url" : "https://www.dromosfm.gr/wp-content/uploads/2017/03/dromosfmlogo3d-retina.png",
		"is_active" : 1
	},
	{
		"id" : 5,
		"name" : "Rythmos",
		"display_name" : "Rythmos 94.9",
		"stream_url" : "https://rythmos.live24.gr/rythmos",
		"region" : "Athens",
		"genre" : "Laika",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/7fcee722-9f5c-4333-b68e-bd4436f946e2.png",
		"is_active" : 1
	},
	{
		"id" : 6,
		"name" : "Notes",
		"display_name" : "Notes Live 101.3",
		"stream_url" : "https://radio.streams.gr/ic/notesradio/stream",
		"region" : "Patra",
		"genre" : "Laika",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/87e2f915-f956-48d3-a0f2-b016580b26fe.png",
		"is_active" : 1
	},
	{
		"id" : 7,
		"name" : "Ellinikos",
		"display_name" : "Ellinikos 93.2",
		"stream_url" : "https://orange.live24.gr/orange9320",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/ellinikos/logo.jpg",
		"is_active" : 1
	},
	{
		"id" : 8,
		"name" : "MyRadio",
		"display_name" : "MyRadio 104.6",
		"stream_url" : "https://streaming.myradio1046.fm/myradio1046",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/6affe598-3e11-4475-ae36-937e044b3a1c.png",
		"is_active" : 1
	},
	{
		"id" : 9,
		"name" : "MAD_Radio",
		"display_name" : "MAD Radio 106.2",
		"stream_url" : "https://mediaserver.mad.tv/stream",
		"region" : "Thessaloniki",
		"genre" : "Hits",
		"logo_url" : "https://www.mad.gr/wp-content/uploads/2020/06/madradio-logo-2025.png",
		"is_active" : 0
	},
	{
		"id" : 10,
		"name" : "Happy_Radio",
		"display_name" : "Happy Radio 104.0",
		"stream_url" : "https://ath10400fm.live24.gr/ath10400fm",
		"region" : "Thessaloniki",
		"genre" : "Pop",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/b645533c-e045-47a4-a26c-68ff22064b7c.png",
		"is_active" : 1
	},
	{
		"id" : 11,
		"name" : "Rock_FM",
		"display_name" : "Rock FM 96.9",
		"stream_url" : "https://loveradio.live24.gr/loveradio-1000",
		"region" : "Athens",
		"genre" : "Rock",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/fee95347-f0eb-4299-9edd-9d9b42ee23f6.png",
		"is_active" : 1
	},
	{
		"id" : 12,
		"name" : "Melodia",
		"display_name" : "Melodia 99.2",
		"stream_url" : "https://n04-eu.rcs.revma.com/zmmwrmft4c3vv?rj-ttl=5&rj-tok=AAABnwpgOjoAJK9bJHvk4Wiemw",
		"region" : "Athens",
		"genre" : "Entekhno",
		"logo_url" : "https://mmo.aiircdn.com/342/5e57ce3581e25.png",
		"is_active" : 1
	},
	{
		"id" : 13,
		"name" : "ERA_2",
		"display_name" : "ERA 2 103.7",
		"stream_url" : "https://radiostreaming.ert.gr/ert-deftero",
		"region" : "Thessaloniki",
		"genre" : "Culture",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/ce59fde0-c321-454b-beb6-27cfd9d30361.png",
		"is_active" : 1
	},
	{
		"id" : 14,
		"name" : "Kiss929",
		"display_name" : "Kiss 92.9",
		"stream_url" : "https://kissfm.live24.gr/kissfmathens",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/kissfm3/images/header_3.png",
		"is_active" : 1
	},
	{
		"id" : 15,
		"name" : "989",
		"display_name" : "989",
		"stream_url" : "https://politismedia-sec.live24.gr/streameepride?listenerid=3efa2a732fe75131a87ee80362d43af9&awparams=companionAds%3Atrue",
		"region" : "Athens",
		"genre" : "Electronic",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/pride986/header986.png",
		"is_active" : 1
	},
	{
		"id" : 16,
		"name" : "Chromafm1058",
		"display_name" : "Χρώμα FM 105.8",
		"stream_url" : "https://hroma1058thess.live24.gr/hroma1058thess",
		"region" : "Thessaloniki",
		"genre" : "Pop",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/b0f228ce-6570-4edd-a590-fd1480f4e203.png",
		"is_active" : 1
	},
	{
		"id" : 17,
		"name" : "Avanti1076",
		"display_name" : "Avanti FM 107.6",
		"stream_url" : "https://avantifm.live24.gr/avantifm",
		"region" : "Larissa",
		"genre" : "Pop",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/238973d3-182d-4982-b338-f55c13d3bb5a.png",
		"is_active" : 1
	},
	{
		"id" : 18,
		"name" : "galaxy92",
		"display_name" : "Galaxy92",
		"stream_url" : "https://galaxy.live24.gr/galaxy9292",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/galaxy/GalaxyHeaderLogo.png",
		"is_active" : 1
	},
	{
		"id" : 19,
		"name" : "Menta88",
		"display_name" : "Menta 88.0",
		"stream_url" : "https://netradio.live24.gr/menta88ath",
		"region" : "Athens",
		"genre" : "Entekhno",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/menta/menta-player-logo.png",
		"is_active" : 1
	},
	{
		"id" : 20,
		"name" : "Easy972",
		"display_name" : "Easy 97.2",
		"stream_url" : "https://easy972.live24.gr/easy972",
		"region" : "Athens",
		"genre" : "Pop",
		"logo_url" : "https://resources.live24.gr/resources/images/stations/3bd13d11-b2c8-43c4-b335-36fe7c7dc357.png",
		"is_active" : 1
	},
	{
		"id" : 21,
		"name" : "DRS953",
		"display_name" : "DRS 95.3",
		"stream_url" : "https://drs953.live24.gr/drs953",
		"region" : "Athens",
		"genre" : "Rock",
		"logo_url" : "https://live24.gr/resrc/styles/custom-popups/drs/images/logo.png",
		"is_active" : 1
	}
]

async def migrate_tracks_spotify_id_constraint(db):
    try:
        await db.execute("ALTER TABLE tracks ADD COLUMN cover_url TEXT")
        await db.commit()
    except Exception:
        pass

    cursor = await db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='tracks'")
    row = await cursor.fetchone()
    if row and "spotify_id TEXT UNIQUE" in row[0]:
        print("[*] Migrating tracks table to remove UNIQUE constraint on spotify_id...")
        await db.execute("PRAGMA foreign_keys=OFF")
        await db.execute("BEGIN TRANSACTION")
        new_tracks_sql = """CREATE TABLE tracks_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            artist TEXT NOT NULL,
            title TEXT NOT NULL,
            release_year TEXT,
            album TEXT,
            popularity INTEGER,
            spotify_id TEXT,
            label TEXT,
            sh_isrc TEXT,
            sp_isrc TEXT,
            cover_url TEXT,
            created_at TEXT,
            UNIQUE(artist, title)
        )"""
        await db.execute(new_tracks_sql)
        await db.execute("INSERT INTO tracks_new (id, artist, title, release_year, album, popularity, spotify_id, label, sh_isrc, sp_isrc, cover_url, created_at) SELECT id, artist, title, release_year, album, popularity, spotify_id, label, sh_isrc, sp_isrc, cover_url, created_at FROM tracks")
        await db.execute("DROP TABLE tracks")
        await db.execute("ALTER TABLE tracks_new RENAME TO tracks")
        await db.execute("COMMIT")
        await db.execute("PRAGMA foreign_keys=ON")
        print("[+] Migration successful: UNIQUE constraint on spotify_id removed!")

async def seed_stations(db):
    cursor = await db.execute("SELECT COUNT(*) FROM stations")
    count = (await cursor.fetchone())[0]
    if count == 0:
        print("[*] Seeding default radio stations...")
        for s in SEED_STATIONS:
            await db.execute("INSERT INTO stations (id, name, display_name, stream_url, region, genre, logo_url, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (s["id"], s["name"], s["display_name"], s["stream_url"], s["region"], s["genre"], s["logo_url"], s["is_active"]))
        await db.commit()

async def migrate_pending_enrichments_add_related_tracks(db):
    try:
        cursor = await db.execute("PRAGMA table_info(pending_enrichments)")
        columns = [row[1] for row in await cursor.fetchall()]
        if "related_tracks" not in columns:
            await db.execute("ALTER TABLE pending_enrichments ADD COLUMN related_tracks TEXT")
            await db.commit()
            print("[+] Migration: added related_tracks column to pending_enrichments")
    except Exception:
        pass

async def migrate_pending_covers_table(db):
    try:
        cursor = await db.execute("PRAGMA table_info(pending_covers)")
        columns = [row[1] for row in await cursor.fetchall()]
        print("[*] pending_covers table already exists")
    except Exception:
        await db.execute("""CREATE TABLE IF NOT EXISTS pending_covers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            track_id INTEGER NOT NULL,
            spotify_id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            retries INTEGER NOT NULL DEFAULT 0,
            max_retries INTEGER NOT NULL DEFAULT 5,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )""")
        await db.commit()
        print("[+] Migration: created pending_covers table")

async def migrate_tracks_artist_title_index(db):
    try:
        await db.execute("CREATE INDEX IF NOT EXISTS idx_tracks_artist_title_ci ON tracks(LOWER(artist), LOWER(title))")
        await db.commit()
    except Exception:
        pass

async def seed_admin(db):
    cursor = await db.execute("SELECT COUNT(*) FROM users WHERE email = 'admin@greekradio.gr'")
    admin_exists = (await cursor.fetchone())[0]
    if admin_exists == 0:
        print("[*] Seeding default admin user...")
        import bcrypt
        admin_hash = bcrypt.hashpw(b"admin123", bcrypt.gensalt()).decode("utf-8")
        await db.execute("INSERT INTO users (email, hashed_password, full_name, role, created_at) VALUES (?, ?, ?, ?, ?)",
                         ("admin@greekradio.gr", admin_hash, "Alexander Director", "Admin", "2026-06-27T12:00:00"))
        await db.commit()

async def _init_sqlite_db():
    print(f"[*] Initializing SQLite database at: {SQLITE_PATH}")
    async with aiosqlite.connect(SQLITE_PATH) as db:
        await db.executescript(SCHEMA_SQL)
        await db.commit()
        await migrate_tracks_spotify_id_constraint(db)
        await migrate_pending_enrichments_add_related_tracks(db)
        await migrate_pending_covers_table(db)
        await migrate_tracks_artist_title_index(db)
        await seed_stations(db)
        await seed_admin(db)

async def _turso_pipeline(sql, params=None):
    import httpx
    http_url = TURSO_URL.replace("libsql://", "https://")
    headers = {"Authorization": f"Bearer {TURSO_AUTH_TOKEN}", "Content-Type": "application/json"}
    args = []
    if params:
        for p in params:
            if p is None:
                args.append({"type": "null"})
            elif isinstance(p, int):
                args.append({"type": "integer", "value": str(p)})
            elif isinstance(p, float):
                args.append({"type": "float", "value": str(p)})
            else:
                args.append({"type": "text", "value": str(p)})
    payload = {"requests": [{"type": "execute", "stmt": {"sql": sql, "args": args}}]}
    async with httpx.AsyncClient() as c:
        resp = await c.post(f"{http_url}/v2/pipeline", json=payload, headers=headers, timeout=30)
    data = resp.json()
    res = data["results"][0]
    if res["type"] == "error":
        msg = res["error"]["message"]
        if "already exists" in msg.lower():
            return None
        raise Exception(msg)
    inner = res["response"]["result"]
    cols = [c["name"] for c in inner["cols"]]
    rows = []
    for r in inner["rows"]:
        row = []
        for cell in r:
            t = cell.get("type")
            v = cell.get("value")
            if t == "integer":
                row.append(int(v))
            elif t == "float":
                row.append(float(v))
            elif t == "null":
                row.append(None)
            else:
                row.append(v)
        rows.append(row)
    return cols, rows

async def _init_turso_db():
    import httpx
    http_url = TURSO_URL.replace("libsql://", "https://")
    headers = {"Authorization": f"Bearer {TURSO_AUTH_TOKEN}", "Content-Type": "application/json"}
    print(f"[*] Initializing Turso database at: {TURSO_URL}")

    # Schema - send each statement individually
    for stmt in SCHEMA_SQL.split(";"):
        s = stmt.strip()
        if s:
            try:
                await _turso_pipeline(s)
            except Exception:
                pass

    # Seed stations
    cols, rows = await _turso_pipeline("SELECT COUNT(*) as cnt FROM stations")
    if rows and rows[0][0] == 0:
        print("[*] Seeding default radio stations...")
        for s in SEED_STATIONS:
            await _turso_pipeline(
                "INSERT INTO stations (id, name, display_name, stream_url, region, genre, logo_url, is_active) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (s["id"], s["name"], s["display_name"], s["stream_url"], s["region"], s["genre"], s["logo_url"], s["is_active"])
            )

    # Seed admin
    cols, rows = await _turso_pipeline("SELECT COUNT(*) as cnt FROM users WHERE email = 'admin@greekradio.gr'")
    if rows and rows[0][0] == 0:
        print("[*] Seeding default admin user...")
        import bcrypt
        admin_hash = bcrypt.hashpw(b"admin123", bcrypt.gensalt()).decode("utf-8")
        await _turso_pipeline(
            "INSERT INTO users (email, hashed_password, full_name, role, created_at) VALUES (?, ?, ?, ?, ?)",
            ("admin@greekradio.gr", admin_hash, "Alexander Director", "Admin", "2026-06-27T12:00:00")
        )

async def init_db():
    if _using_turso:
        await _init_turso_db()
    else:
        await _init_sqlite_db()
    print("[+] Database initialization complete!")

if __name__ == "__main__":
    asyncio.run(init_db())
