import asyncio
from src.database.db_client import DatabaseClient

async def main():
    db = DatabaseClient()
    tables = ["related_tracks", "broadcast_logs", "tracks", "pending_enrichments"]
    for t in tables:
        sql = f"DELETE FROM {t}"
        await db._query_sqlite(sql)
        print(f"✅ {sql}")
    print("Done. Run scanner first, then enricher.")

asyncio.run(main())