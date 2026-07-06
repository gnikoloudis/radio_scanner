from fasthtml.common import *
from ..database.db_client import DatabaseClient
from .components import LayoutWrapper

db = DatabaseClient()

async def AdminStationsView(request, message: str = "", user_info: dict = None, edit_station_id: int = None):
    user_info = user_info or {}
    if user_info.get("role") != "Admin":
        return LayoutWrapper(request, "stations", "Admin | Carbon", user_info, Div("Access Denied. Admin role required.", cls="p-8 text-center text-error"))

    stations = await db.get_stations()
    msg_box = Div(message, cls="bg-green-50 text-tertiary text-xs p-3 mb-6 border border-tertiary") if message else ""

    edit_s = next((x for x in stations if x["id"] == edit_station_id), None) if edit_station_id else None
    form_title = "Edit Station Settings" if edit_s else "Add New Station"
    submit_label = "Save Changes" if edit_s else "Register Station"
    form_action = f"/admin/stations/edit/{edit_s['id']}" if edit_s else "/admin/stations"

    name_val = edit_s["name"] if edit_s else ""
    display_name_val = edit_s["display_name"] if edit_s else ""
    stream_url_val = edit_s["stream_url"] if edit_s else ""
    logo_url_val = edit_s["logo_url"] if edit_s else ""
    region_val = edit_s["region"] if edit_s else "Athens"
    genre_val = edit_s["genre"] if edit_s else "Pop"

    station_rows = []
    for s in stations:
        act = s["is_active"]
        logo_src = s["logo_url"] if s.get("logo_url") else "https://images.unsplash.com/photo-1470225620780-dba8ba36b745?w=24&h=24&fit=crop"
        station_rows.append(Tr(
            Td(s["id"], cls="p-3 text-secondary font-mono text-xs"),
            Td(Div(Img(src=logo_src, cls="w-6 h-6 object-cover border border-outline"), Span(s["display_name"], cls="font-semibold text-xs"), cls="flex items-center gap-2.5"), cls="p-3"),
            Td(s["name"], cls="p-3 text-xs font-mono text-secondary"),
            Td(s["region"], cls="p-3 text-xs"),
            Td(s["genre"], cls="p-3 text-xs"),
            Td(s["stream_url"], cls="p-3 text-xs text-secondary truncate max-w-xs", title=s["stream_url"]),
            Td(Div(Span(cls=f"w-1.5 h-1.5 rounded-full " + ("bg-tertiary" if act else "bg-secondary")), Span("Active" if act else "Inactive"), cls="flex items-center gap-1.5 text-xs"), cls="p-3"),
            Td(Div(A(Span("edit", cls="material-symbols-outlined text-lg"), href="#", hx_get=f"/admin/stations/edit/{s['id']}", hx_target="#main-canvas", title="Edit Station", cls="hover:text-primary p-1 cursor-pointer"), Button(Span("toggle_on" if act else "toggle_off", cls="material-symbols-outlined text-lg"), hx_post=f"/admin/stations/toggle/{s['id']}", hx_target="#main-canvas", title="Toggle Active", cls="hover:text-primary p-1"), Button(Span("delete", cls="material-symbols-outlined text-lg"), hx_post=f"/admin/stations/delete/{s['id']}", hx_target="#main-canvas", hx_confirm=f"Delete station {s['display_name']}?", title="Delete Station", cls="hover:text-error p-1"), cls="flex gap-1 justify-end"), cls="p-3"),
            cls="carbon-table-row transition-colors border-b border-outline-variant"
        ))

    content = [
        Div(H2("Radio Stations Admin", cls="text-3xl font-light text-on-surface"), P("Add, update and remove radio stations from the registry.", cls="text-xs text-secondary mt-1"), cls="mb-8"),
        msg_box,
        Div(
            # Edit/Add Form
            Div(
                H3(form_title, cls="text-[10px] font-bold uppercase tracking-widest text-secondary mb-4 pb-2 border-b border-outline-variant"),
                Form(
                    Div(Label("System Identifier Name", _for="name", cls="block text-xs font-semibold text-slate-600 mb-1"), Input(type="text", id="name", name="name", required=True, value=name_val, placeholder="e.g. Best_926", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="mb-3"),
                    Div(Label("Display Label Title", _for="display_name", cls="block text-xs font-semibold text-slate-600 mb-1"), Input(type="text", id="display_name", name="display_name", required=True, value=display_name_val, placeholder="e.g. Best 92.6", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="mb-3"),
                    Div(Label("Radio Stream URL", _for="stream_url", cls="block text-xs font-semibold text-slate-600 mb-1"), Input(type="url", id="stream_url", name="stream_url", required=True, value=stream_url_val, placeholder="https://...", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="mb-3"),
                    Div(Label("Station Logo Image URL", _for="logo_url", cls="block text-xs font-semibold text-slate-600 mb-1"), Input(type="url", id="logo_url", name="logo_url", value=logo_url_val, placeholder="https://.../logo.png", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="mb-3"),
                    Div(
                        Div(Label("Region", _for="region", cls="block text-xs font-semibold text-slate-600 mb-1"), Select(*[Option(r, selected=(r.lower() == region_val.lower())) for r in ["Athens", "Thessaloniki", "Patra", "Crete","Larissa"]], id="region", name="region", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="w-1/2"),
                        Div(Label("Primary Genre", _for="genre", cls="block text-xs font-semibold text-slate-600 mb-1"), Select(*[Option(g, selected=(g.lower() == genre_val.lower())) for g in ["Pop", "Rock", "Laika", "Electronic", "Entekhno", "Hits"]], id="genre", name="genre", cls="w-full bg-slate-50 border-b-2 border-slate-300 p-2 text-sm focus:border-primary"), cls="w-1/2"),
                        cls="flex gap-4 mb-4"
                    ),
                    A("Cancel Edit Mode", href="/admin/stations", hx_get="/admin/stations", hx_target="#main-canvas", cls="text-center block text-xs text-secondary hover:underline mb-3") if edit_s else "",
                    Button(submit_label, type="submit", cls="w-full bg-primary text-white py-3 text-xs font-semibold hover:bg-opacity-90 active:scale-[0.98] transition-all"),
                    method="post", action=form_action, hx_post=form_action, hx_target="#main-canvas"
                ), cls="col-span-12 lg:col-span-4 bg-slate-50 p-6 border border-slate-200"
            ),
            # Table Registry
            Div(
                H3("Station Registry Log", cls="text-[10px] font-bold uppercase tracking-widest text-secondary mb-4 pb-2 border-b border-outline-variant"),
                Div(
                    Table(
                        Thead(Tr(Th("ID", cls="p-3 text-xs font-semibold text-left w-12"), Th("Display Name", cls="p-3 text-xs font-semibold text-left"), Th("Name Key", cls="p-3 text-xs font-semibold text-left"), Th("Region", cls="p-3 text-xs font-semibold text-left"), Th("Genre", cls="p-3 text-xs font-semibold text-left"), Th("Stream URL", cls="p-3 text-xs font-semibold text-left"), Th("Status", cls="p-3 text-xs font-semibold text-left w-20"), Th("Actions", cls="p-3 text-xs font-semibold text-right w-24"), cls="border-b border-outline-variant bg-slate-100")),
                        Tbody(*station_rows),
                        cls="w-full border-collapse"
                    ), cls="overflow-x-auto"
                ), cls="col-span-12 lg:col-span-8 bg-white border border-outline-variant p-6"
            ), cls="grid grid-cols-12 gap-8"
        )
    ]
    return LayoutWrapper(request, "stations", "Admin Registry | Carbon", user_info, Div(*content, cls="p-8"))
