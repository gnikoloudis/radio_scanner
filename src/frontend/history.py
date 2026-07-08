from fasthtml.common import *
from ..database.db_client import DatabaseClient
from .components import LayoutWrapper

db = DatabaseClient()

def render_week_label(week_start: str):
    if not week_start or week_start == "N/A":
        return week_start
    from datetime import datetime
    try:
        d = datetime.strptime(week_start, "%Y-%m-%d")
        week_end = d.strftime("%d/%m")
        return f"{d.strftime('%d/%m')} - {week_end}"
    except:
        return week_start

def HistoryTableRows(logs: list):
    rows = []
    for r in logs:
        tid = r.get("id")
        pop = r.get("popularity", 0) or 0
        pb = Div(Div(Div(cls="absolute h-full bg-tertiary", style=f"width: {pop}%"), cls="w-16 h-1 bg-surface-container relative"), Span(str(pop), cls="text-[10px] font-bold text-secondary"), cls="flex items-center gap-2")
        
        c_url = r.get("cover_url")
        cover_img = Img(src=c_url, cls="w-7 h-7 object-cover rounded-sm shadow-sm flex-shrink-0") if c_url and c_url != "N/A" else Span("music_note", cls="material-symbols-outlined text-secondary text-lg flex-shrink-0")
        title_cell = Div(cover_img, Span(r.get("title", ""), cls="font-medium text-xs text-on-surface"), cls="flex items-center gap-2")

        btn = Button(Span("recommend", cls="material-symbols-outlined text-lg"), title="Show Related Songs", hx_get=f"/history/related/{tid}", hx_target=f"#related-row-{tid}", hx_swap="outerHTML", cls="opacity-0 group-hover:opacity-100 p-1 hover:text-primary transition-all")
        rows.append(Tr(
            #Td(Input(type="checkbox", cls="rounded-none border-outline bg-surface text-primary h-4 w-4"), cls="p-3"),
            Td(render_week_label(r.get("play_week", "")), cls="p-3 text-secondary font-mono text-xs"),
            Td(r.get("artist", ""), cls="p-3 font-semibold text-xs"),
            Td(title_cell, cls="p-3 text-xs"),
            Td(r.get("release_year", "N/A"), cls="p-3 text-xs text-secondary"),
            Td(str(r.get("total_weekly_plays", 0)), cls="p-3 text-xs font-mono font-semibold text-tertiary"),
            Td(pb, cls="p-3"),
            Td(btn, cls="p-3 text-right"),
            cls="carbon-table-row transition-colors group border-b border-outline-variant"
        ))
        rows.append(Tr(id=f"related-row-{tid}", cls="hidden"))
    return rows

def SortableHeader(label: str, field: str, current_by: str, current_dir: str, current_qp: dict):
    is_act = current_by == field
    next_dir = "desc" if (is_act and current_dir == "asc") else "asc"
    arrow = Span("arrow_upward" if current_dir == "asc" else "arrow_downward", cls="material-symbols-outlined text-[10px] ml-1 text-primary") if is_act else ""
    qp = {**current_qp, "sort_by": field, "sort_dir": next_dir, "offset": 0}
    url = "/history?" + "&".join(f"{k}={v}" for k, v in qp.items() if v is not None and str(v) != "")
    return Th(A(Span(label, cls="font-semibold text-xs text-on-surface"), arrow, href=url, hx_get=url, hx_target="#main-canvas", hx_push_url="true", cls="flex items-center hover:text-primary transition-all"), cls="p-3")

async def GetHistoryTotalCount(start_date, end_date, artist, min_pop, s_ids, min_count, logs_len):
    total = await db.get_broadcast_logs_count(start_date or None, end_date or None, artist or None, s_ids, min_pop or None, min_count or None)
    return total if total else logs_len

def RenderHistorySidebar(sort_by, sort_dir, start_date, end_date, artist, min_count, min_pop, station_ids, station_checkboxes):
    return Aside(
        Div(H3("Define Your Criteria", cls="font-semibold text-sm text-on-surface"), A("Reset", href="/history", hx_get="/history", hx_target="#main-canvas", hx_push_url="true", cls="text-primary text-xs hover:underline"), cls="p-4 border-b border-outline-variant flex justify-between items-center"),
        Form(
            Input(type="hidden", name="sort_by", value=sort_by), Input(type="hidden", name="sort_dir", value=sort_dir),
            Div(Label("Date Range", cls="text-[10px] font-bold uppercase tracking-widest text-secondary block mb-2"), Input(type="text", name="start_date", value=start_date, placeholder="YYYY-MM-DD HH:MM", cls="w-full bg-surface-container border-b border-outline p-2 text-xs focus:border-primary focus:ring-0 mb-2"), Input(type="text", name="end_date", value=end_date, placeholder="YYYY-MM-DD HH:MM", cls="w-full bg-surface-container border-b border-outline p-2 text-xs focus:border-primary focus:ring-0"), cls="mb-5"),
            Div(Label("Stations", cls="text-[10px] font-bold uppercase tracking-widest text-secondary block mb-2"), Input(type="hidden", id="station_ids", name="station_ids", value=station_ids), Div(*station_checkboxes, cls="max-h-36 overflow-y-auto pr-2 custom-scrollbar"), cls="mb-5"),
            Div(Label("Artist Search", cls="text-[10px] font-bold uppercase tracking-widest text-secondary block mb-2"), Input(type="text", name="artist", value=artist, placeholder="e.g. Dua Lipa", cls="w-full bg-surface-container border-b border-outline p-2 text-xs focus:border-primary focus:ring-0"), cls="mb-5"),
            Div(Label("Min. Weekly Plays", cls="text-[10px] font-bold uppercase tracking-widest text-secondary block mb-2"), Input(type="number", name="min_count", value=str(min_count or ""), placeholder="e.g. 1", min="0", cls="w-full bg-surface-container border-b border-outline p-2 text-xs focus:border-primary focus:ring-0"), cls="mb-5"),
            Div(Label("Min. Popularity Score", cls="text-[10px] font-bold uppercase tracking-widest text-secondary block mb-2"), Input(type="range", name="min_pop", value=str(min_pop), min="0", max="100", cls="w-full accent-primary h-1 bg-surface-container cursor-pointer"), Div(Span("0"), Span("50"), Span("100"), cls="flex justify-between text-[8px] font-mono text-secondary mt-1"), cls="mb-6"),
            Button("Apply Filters", type="submit", cls="w-full bg-on-surface text-surface py-3 text-xs font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
            method="get", action="/history", hx_get="/history", hx_target="#main-canvas", hx_push_url="true", cls="p-4"
        ), cls="w-80 border-l border-outline-variant bg-surface flex flex-col"
    )

def RenderHistoryTable(limit, offset, start_date, end_date, artist, station_ids, min_pop, sort_by, sort_dir, min_count, total_count, logs, headers):
    return Section(
        Div(Div(H2("Weekly Play Analytics", cls="text-2xl font-light text-on-surface"), P(f"Showing {len(logs)} of {total_count} weekly entries", cls="text-[10px] text-secondary mt-1"), cls="flex-1"), Div(A(Span("download", cls="material-symbols-outlined text-sm"), "Export CSV", href=f"/api/export/csv?start_date={start_date}&end_date={end_date}&artist={artist}&station_ids={station_ids}&min_pop={min_pop}&min_count={min_count}", cls="bg-surface-container hover:bg-surface-container-high text-on-surface-variant text-xs px-4 py-2 flex items-center gap-2 transition-colors"), Button(Span("refresh", cls="material-symbols-outlined text-sm"), "Update View", hx_get=f"/history?limit={limit}&offset={offset}&start_date={start_date}&end_date={end_date}&artist={artist}&min_pop={min_pop}&station_ids={station_ids}&sort_by={sort_by}&sort_dir={sort_dir}&min_count={min_count}", hx_target="#main-canvas", cls="bg-primary hover:bg-on-primary-fixed-variant text-white text-xs px-4 py-2 flex items-center gap-2 transition-colors"), cls="flex gap-2"), cls="p-6 pb-0 flex justify-between items-end"),
        Div(Table(Thead(Tr(*headers, cls="border-b border-outline-variant text-left bg-slate-50"), cls="sticky top-0 bg-surface z-10"), Tbody(*HistoryTableRows(logs), cls="divide-y divide-outline-variant"), cls="w-full border-collapse"), cls="flex-1 overflow-auto p-6"),
        Footer(Div(Span("Items per page: 50"), Span(f"{offset+1}-{min(offset+limit, total_count)} of {total_count} items", cls="ml-4"), cls="flex items-center gap-4 text-xs text-secondary"), Div(Button(Span("chevron_left", cls="material-symbols-outlined text-sm"), cls="p-2 hover:bg-surface-container active:scale-95 disabled:opacity-30", disabled=(offset == 0), hx_get=f"/history?limit={limit}&offset={max(0, offset-limit)}&start_date={start_date}&end_date={end_date}&artist={artist}&min_pop={min_pop}&station_ids={station_ids}&sort_by={sort_by}&sort_dir={sort_dir}&min_count={min_count}", hx_target="#main-canvas"), Button(Span("chevron_right", cls="material-symbols-outlined text-sm"), cls="p-2 hover:bg-surface-container active:scale-95 disabled:opacity-30", disabled=(offset + limit >= total_count), hx_get=f"/history?limit={limit}&offset={offset+limit}&start_date={start_date}&end_date={end_date}&artist={artist}&min_pop={min_pop}&station_ids={station_ids}&sort_by={sort_by}&sort_dir={sort_dir}&min_count={min_count}", hx_target="#main-canvas"), cls="flex items-center gap-1"), cls="h-12 border-t border-outline-variant bg-surface-variant/50 flex items-center justify-between px-6"),
        cls="flex-1 flex flex-col overflow-hidden"
    )

async def HistoryView(request, limit: int = 50, offset: int = 0, start_date: str = "", end_date: str = "", artist: str = "", min_pop: int = 0, station_ids: str = "", user_info: dict = None, sort_by: str = "timestamp", sort_dir: str = "desc", min_count: int = 0, agg_song: int = 0):
    s_ids = [int(x) for x in station_ids.split(",") if x.isdigit()] if station_ids else None
    logs = await db.get_broadcast_logs(limit, offset, start_date or None, end_date or None, artist or None, s_ids, min_pop or None, sort_by, sort_dir, min_count or None)
    
    total_count = await GetHistoryTotalCount(start_date, end_date, artist, min_pop, s_ids, min_count, len(logs))
    
    qp = {"limit": limit, "offset": offset, "start_date": start_date, "end_date": end_date, "artist": artist, "min_pop": min_pop, "station_ids": station_ids, "sort_by": sort_by, "sort_dir": sort_dir, "min_count": min_count}
    all_stations = await db.get_stations(active_only=True)
    station_checkboxes = [Label(Input(type="checkbox", name="station_ids_check", value=str(s["id"]), checked=s_ids and s["id"] in s_ids, cls="rounded-none border-outline bg-surface text-primary focus:ring-primary h-4 w-4", onclick="updateStationIds()"), Span(s["display_name"], cls="text-xs group-hover:text-primary transition-colors"), cls="flex items-center gap-3 cursor-pointer group mb-1.5") for s in all_stations]
    
    js_sync = Script("function updateStationIds() { let checked = Array.from(document.querySelectorAll('input[name=\"station_ids_check\"]:checked')).map(el => el.value); document.getElementById('station_ids').value = checked.join(','); }")
    
    headers = [
        #Th(Input(type="checkbox", cls="rounded-none border-outline bg-surface text-primary h-4 w-4"), cls="p-3 w-12"),
        SortableHeader("Week", "play_week", sort_by, sort_dir, qp),
        SortableHeader("Artist", "artist", sort_by, sort_dir, qp),
        SortableHeader("Track Title", "title", sort_by, sort_dir, qp),
        SortableHeader("Year", "release_year", sort_by, sort_dir, qp),
        SortableHeader("Weekly Plays", "total_weekly_plays", sort_by, sort_dir, qp),
        SortableHeader("Popularity", "popularity", sort_by, sort_dir, qp),
        Th("Actions", cls="p-3 text-on-surface text-xs font-semibold text-right w-16")
    ]

    sidebar = RenderHistorySidebar(sort_by, sort_dir, start_date, end_date, artist, min_count, min_pop, station_ids, station_checkboxes)
    table_section = RenderHistoryTable(limit, offset, start_date, end_date, artist, station_ids, min_pop, sort_by, sort_dir, min_count, total_count, logs, headers)
    
    return LayoutWrapper(request, "analytics", "Playlist History | Carbon", user_info, Div(js_sync, table_section, sidebar, cls="flex-1 flex overflow-hidden h-screen"))
