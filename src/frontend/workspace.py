from fasthtml.common import *
from datetime import datetime, timedelta
from ..database.db_client import DatabaseClient
from .components import LayoutWrapper

db = DatabaseClient()

async def get_system_sync_status():
    """Checks the latest broadcast log to determine if scanner is actively running."""
    res = await db._query_sqlite("SELECT timestamp FROM broadcast_logs ORDER BY timestamp DESC LIMIT 1", (), "one")
    if not res:
        return "No recent scans", "orange"
        
    try:
        last_time = datetime.strptime(res["timestamp"], "%Y-%m-%d %H:%M:%S")
        diff = datetime.now() - last_time
        if diff < timedelta(minutes=5):
            return "Online / Sync Active", "green"
        elif diff < timedelta(hours=1):
            return f"Sync Delayed ({int(diff.total_seconds()//60)}m ago)", "orange"
        return "Scanner Idle", "red"
    except Exception:
        return "Unknown", "orange"

async def WorkspaceView(request, user_info: dict = None):
    user_info = user_info or {}
    user_id = user_info.get("id")
    name = user_info.get("full_name", "User")

    # 1. Fetch Favorites
    fav_stations = await db.get_favorites(user_id) if user_id else []
    
    # 2. Fetch Saved Reports (seed default if empty)
    reports = []
    if user_id:
        reports = await db.get_reports(user_id)
        if not reports:
            # Seed default workspace reports
            await db.add_report(user_id, "Q3 Listener Retention Analysis", {"artist": "Dua Lipa", "min_pop": 50}, "Listener Retention")
            await db.add_report(user_id, "Monthly Competitor Benchmark", {"station_ids": "1,2,3"}, "Competitor Benchmarks")
            await db.add_report(user_id, "Downtime Critical Alert History", {"min_pop": 80}, "Alert History")
            reports = await db.get_reports(user_id)

    # Render favorites
    fav_cards = []
    for f in fav_stations:
        fav_cards.append(Div(
            Div(Span("radio", cls="material-symbols-outlined text-primary text-2xl mb-3"), cls="w-16 h-16 bg-white flex items-center justify-center mb-3 carbon-shadow"),
            Span(f["display_name"], cls="text-xs font-semibold"),
            Span(f"{f['region']}, GR", cls="text-[10px] text-secondary"),
            Div(
                A(Span("favorite", cls="material-symbols-outlined text-xs text-primary fill-current"), href=f"/favorite/toggle/{f['id']}?redirect=workspace", hx_post=f"/favorite/toggle/{f['id']}?redirect=workspace", hx_target="#main-canvas"),
                A(Span("analytics", cls="material-symbols-outlined text-xs text-secondary"), href=f"/history?station_ids={f['id']}"),
                cls="mt-2 flex gap-1.5 opacity-0 group-hover:opacity-100 transition-opacity"
            ),
            cls="bg-surface-container p-4 flex flex-col items-center group cursor-pointer transition-all hover:shadow-md border border-outline-variant"
        ))

    if not fav_cards:
        fav_cards = [Div("You have not favorited any stations yet. Visit the Dashboard to select your favorites.", cls="col-span-full p-6 text-center text-xs text-secondary bg-surface-variant")]

    # Render reports
    report_items = []
    for r in reports:
        import json
        filters_dict = json.loads(r["filters"])
        filter_str = " • ".join([f"{k.replace('_', ' ').title()}: {v}" for k, v in filters_dict.items()])
        
        # Color based on report type
        col = "text-primary" if r["report_type"] == "Listener Retention" else "text-tertiary" if r["report_type"] == "Competitor Benchmarks" else "text-error"
        icon = "description" if r["report_type"] == "Listener Retention" else "bar_chart" if r["report_type"] == "Competitor Benchmarks" else "emergency"

        report_items.append(Div(
            Div(
                Div(Span(icon, cls=f"material-symbols-outlined {col}"), cls="p-2 bg-white carbon-shadow"),
                Div(
                    H4(r["name"], cls="text-sm font-semibold"),
                    P(f"Applied filters: {filter_str}", cls="text-[10px] text-secondary mt-0.5")
                ),
                cls="flex items-center gap-4"
            ),
            Div(
                Div(P(r["created_at"][:10], cls="text-xs font-semibold"), P("Last modified", cls="text-[9px] text-secondary"), cls="text-right hidden md:block"),
                Button(Span("more_vert", cls="material-symbols-outlined text-secondary hover:text-on-surface"), cls="opacity-0 group-hover:opacity-100 transition-opacity"),
                cls="flex items-center gap-6"
            ),
            cls="bg-surface-container p-4 flex items-center justify-between group hover:bg-surface-container-high transition-colors border-l-2 border-transparent hover:border-primary border border-outline-variant mb-1"
        ))

    # Dynamic status
    sync_status, status_color = await get_system_sync_status()
    color_map = {"green": "bg-tertiary", "orange": "bg-amber-500", "red": "bg-error"}
    status_dot_cls = f"w-2 h-2 rounded-full animate-pulse {color_map[status_color]}"

    content = [
        Div(
            Div(
                H2("Personal Workspace", cls="text-3xl font-light text-on-surface"),
                P(f"Welcome back, {name}. Here's your custom overview.", cls="text-xs text-secondary mt-1")
            ),
            Div(
                A("New Report", href="/history", cls="px-4 py-2 bg-primary text-white text-xs font-semibold hover:bg-opacity-90 transition-colors flex items-center gap-2"),
                cls="flex gap-2"
            ),
            cls="mb-8 flex justify-between items-end"
        ),
        # Favorited grid
        Section(
            Div(H3("Favorited Stations", cls="text-[10px] font-bold uppercase tracking-widest text-on-surface"), A("View Live", href="/", cls="text-primary text-xs font-semibold hover:underline"), cls="flex items-center justify-between mb-4"),
            Div(*fav_cards, cls="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-4"),
            cls="mb-8"
        ),
        # Reports
        Section(
            Div(H3("Recent Custom Reports", cls="text-[10px] font-bold uppercase tracking-widest text-on-surface mb-4")),
            Div(*report_items, cls="space-y-px"),
            cls="mb-12"
        ),
        # Health indicators
        Footer(
            Div(
                Span("Server Status: Online"),
                Span(cls=status_dot_cls),
                Span(f"Data Source: {sync_status}"),
                cls="flex items-center gap-3"
            ),
            Div("© 2026 CARBON ANALYTICS • GREEK RADIO INSIGHTS"),
            cls="pt-6 border-t border-outline-variant flex justify-between items-center text-[9px] text-secondary uppercase tracking-widest"
        )
    ]
    return LayoutWrapper(request, "workspaces", "Personal Workspace | Carbon", user_info, Div(*content, cls="p-8"))
