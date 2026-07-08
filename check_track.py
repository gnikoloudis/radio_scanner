import asyncio, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src.database.db_client import DatabaseClient, _using_turso

async def c():
    db = DatabaseClient()
    r = await db._query_sqlite("SELECT id, artist, title, spotify_id, album, popularity, release_year FROM tracks WHERE artist LIKE '%Three Drives%'")
    for t in (r or []):
        print(t)
    print("_using_turso:", _using_turso)

asyncio.run(c())