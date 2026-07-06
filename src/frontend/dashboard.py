from fasthtml.common import *
import asyncio
from ..database.db_client import DatabaseClient
from .components import LayoutWrapper

db = DatabaseClient()

async def get_card_cover_img(now_playing, spotify_id):
    if now_playing and now_playing.get("cover_url") and now_playing["cover_url"] not in [None, "N/A", ""]:
        return Img(src=now_playing["cover_url"], cls="w-full h-full object-cover")
            
    return Div(Span("music_note", cls="material-symbols-outlined text-secondary text-2xl"), cls="w-full h-full bg-surface-container flex items-center justify-center")

async def get_card_chart(now_playing, station_id):
    if not now_playing: return ""
    counts = await db.get_track_daily_stats(now_playing["track_id"], station_id)
    m_val = max(counts) if max(counts) > 0 else 1
    bars = [Div(cls="bg-primary w-1.5 rounded-t-sm hover:bg-tertiary transition-all", style=f"height: {4 + int((c / m_val) * 24) if c > 0 else 4}px;", title=f"{c} plays") for c in counts]
    return Div(*bars, cls="flex items-end gap-1 h-8 mt-1 justify-end", title="Past 5 days play stats")

async def BuildDashboardCard(s, fav_ids, region, genre):
    now_playing = await db.get_station_now_playing(s["id"])
    artist = now_playing["artist"] if now_playing else "Scanning Stream..."
    title = now_playing["title"] if now_playing else "Awaiting Track"
    year = now_playing["release_year"] if now_playing else ""
    spotify_id = now_playing["spotify_id"] if now_playing else None
    
    chart = await get_card_chart(now_playing, s["id"])
    cover_img = await get_card_cover_img(now_playing, spotify_id)
    logo_el = Img(src=s["logo_url"], cls="w-full h-full object-cover") if s.get("logo_url") else Span("radio", cls="material-symbols-outlined text-primary text-xl")
    logo_box = Div(logo_el, cls="w-12 h-12 bg-white flex items-center justify-center p-2 carbon-shadow overflow-hidden")
    
    is_fav = s["id"] in fav_ids
    fav_icon = Span("favorite", cls="material-symbols-outlined text-xs favorite-icon " + ("text-primary fill-current" if is_fav else "text-secondary"))
    
    return Div(
        Div(
            Div(logo_box, Div(H3(s["display_name"], cls="font-semibold text-sm"), Span(f"{s['genre']} • {s['region']}", cls="text-[10px] uppercase tracking-wider text-secondary"), cls="flex-1 min-w-0"), cls="flex items-center gap-3 flex-1 min-w-0"),
            A(fav_icon, href="#", hx_post=f"/favorite/toggle/{s['id']}?region={region}&genre={genre}", hx_target="#dashboard-grid-container", hx_swap="outerHTML", cls="p-1 hover:bg-white/50 active:scale-90 transition-all"),
            cls="flex justify-between items-start w-full gap-2"
        ),
        Div(
            Div(cover_img, cls="w-20 h-20 bg-surface shadow-sm overflow-hidden flex-shrink-0"),
            Div(P("NOW PLAYING", cls="text-[9px] text-tertiary font-bold mb-1 tracking-wider"), H4(title, cls="text-sm font-semibold truncate leading-tight", title=title), P(artist, cls="text-xs text-secondary truncate", title=artist), Div(P(f"({year})" if year else "", cls="text-[10px] text-secondary flex-1"), chart, cls="flex items-end justify-between mt-1.5"), cls="flex-1 min-w-0"),
            cls="flex gap-4 items-center mt-3"
        ), cls="bg-surface-variant p-4 flex flex-col h-full gap-2 transition-all hover:bg-secondary-container cursor-pointer", id=f"station-card-{s['id']}"
    )

async def DashboardCards(region: str = "all", genre: str = "all", user_id: int = None):
    stations = await db.get_stations(active_only=True)
    fav_ids = {f["id"] for f in await db.get_favorites(user_id)} if user_id else set()
    cards = []
    for s in stations:
        if region != "all" and s["region"].lower() != region.lower(): continue
        if genre != "all" and s["genre"].lower() != genre.lower(): continue
        cards.append(await BuildDashboardCard(s, fav_ids, region, genre))
    if not cards: return Div("No stations match the selected criteria.", cls="col-span-full p-8 text-center text-secondary text-sm bg-surface-variant")
    return Div(*cards, id="dashboard-grid-container", cls="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-6")

async def DashboardView(request, region: str = "all", genre: str = "all", user_info: dict = None, **kwargs):
    user_info = user_info or {}
    regions = ["All", "Athens", "Thessaloniki", "Patra","Larissa"]
    genres = ["All", "Pop", "Rock", "Laika", "Electronic", "Entekhno", "Hits"]
    r_btns = [A(r, cls="px-4 py-1.5 text-xs font-semibold " + ("bg-white shadow-sm border border-outline-variant text-primary" if r.lower() == region.lower() else "text-secondary hover:bg-white/50"), href=f"/?region={r.lower()}&genre={genre.lower()}", hx_get=f"/?region={r.lower()}&genre={genre.lower()}", hx_target="#main-canvas", hx_push_url="true") for r in regions]
    g_btns = [A(g, cls="px-3 py-1 text-xs border " + ("border-primary text-primary bg-primary-container/20" if g.lower() == genre.lower() else "border-outline-variant hover:border-secondary"), href=f"/?region={region.lower()}&genre={g.lower()}", hx_get=f"/?region={region.lower()}&genre={g.lower()}", hx_target="#main-canvas", hx_push_url="true") for g in genres]
    cards_grid = await DashboardCards(region, genre, user_info.get("id"))
    content = [
        Section(Div(Div(H2("Live Monitoring", cls="text-2xl font-light text-on-surface"), P("Real-time broadcast tracking across Greece", cls="text-xs text-secondary"), cls="flex-1"), Div(Span(Span(cls="w-2 h-2 rounded-full bg-tertiary animate-pulse"), "LIVE UPDATING", cls="flex items-center gap-1.5 text-xs font-semibold text-tertiary"), cls="flex items-center gap-2"), cls="flex items-center justify-between"), Div(Div(*r_btns, cls="flex bg-surface-container p-0.5 border border-outline-variant"), Div(cls="h-6 w-[1px] bg-outline-variant"), Div(*g_btns, cls="flex gap-2 overflow-x-auto no-scrollbar"), cls="flex flex-wrap gap-4 items-center mt-6"), cls="p-6 bg-surface border-b border-outline-variant"),
        Section(cards_grid, cls="p-6 flex-1", hx_get=f"/dashboard/cards?region={region}&genre={genre}", hx_trigger="every 15s", hx_target="#dashboard-grid-container", hx_swap="outerHTML")
    ]
    return LayoutWrapper(request, "dashboards", "Live Now Playing | Carbon", user_info, *content)
