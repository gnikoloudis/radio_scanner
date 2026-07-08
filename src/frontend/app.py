import os
from fasthtml.common import *
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import RedirectResponse
from ..backend.routers import router as api_router
from ..backend import crud
from .dashboard import DashboardView, DashboardCards
from .history import HistoryView
from .workspace import WorkspaceView
from .profile import ProfileView
from .admin import AdminStationsView
from .auth import LoginView, RegisterView, ResetView
from fh_dev_utils.serve import serve_dev # Import dev server

import sys
is_testing = "pytest" in sys.modules
#app = FastHTML(title="Greek Radio Analytics", live=(not is_testing), hdrs=(Link(rel="stylesheet", href="/static/output.css"),), ws_hdr=True)
#app, rt = fast_app(pico=False, live=True, hdrs=(Link(rel="stylesheet", href="/static/output.css"),))
# 1. Instantiate using idiomatic fast_app
from pathlib import Path
_tmp_dir = Path("/tmp") if os.name != "nt" else Path(".")
_sesskey_path = str(_tmp_dir / ".sesskey")

app, rt = fast_app(
    title="Greek Radio Analytics",
    pico=False,                 # Disable PicoCSS so Tailwind rules unchallenged
    live=(not is_testing),      # Keeps live-reload capability active unless testing
    ws_hdr=True,                # Keeps WebSocket headers configuration enabled
    hdrs=(Link(rel="stylesheet", href="/static/output.css"),),
    key_fname=_sesskey_path,
)

# 2. Mount your FastAPI Sub-App
fastapi_app = FastAPI()
fastapi_app.include_router(api_router)
app.mount("/api", fastapi_app)


def get_user(req: Request) -> dict:
    t = req.cookies.get("access_token")
    if not t: return None
    from ..backend.auth import decode_access_token
    return decode_access_token(t)

@app.get("/")
async def homepage(req: Request, region: str = "all", genre: str = "all"): return await DashboardView(req, region, genre, get_user(req))

@app.get("/dashboard/cards")
async def dashboard_cards(req: Request, region: str = "all", genre: str = "all"):
    u = get_user(req); return await DashboardCards(region, genre, u.get("id") if u else None)

@app.get("/workspace")
async def workspace(req: Request):
    u = get_user(req); return RedirectResponse("/login", status_code=303) if not u else await WorkspaceView(req, u)

@app.get("/history")
async def history(req: Request, limit: int = 50, offset: int = 0, start_date: str = "", end_date: str = "", artist: str = "", min_pop: int = 0, station_ids: str = "", sort_by: str = "timestamp", sort_dir: str = "desc", min_count: int = 0):
    return await HistoryView(req, limit, offset, start_date, end_date, artist, min_pop, station_ids, get_user(req), sort_by, sort_dir, min_count)

@app.get("/history/related/{track_id}")
async def history_related(track_id: int):
    related = await crud.db.get_related_tracks(track_id)
    if not related:
        return Tr(Td(cls="p-0"), Td(Div("No recommended tracks found for this track.", cls="p-4 text-xs text-secondary bg-surface-container-high/40 font-semibold"), colSpan=7), id=f"related-row-{track_id}")
    items = []
    for r in related:
        c_url = r.get("cover_url")
        c_el = Img(src=c_url, cls="w-6 h-6 object-cover rounded-sm shadow-sm") if c_url and c_url != "N/A" else Span("music_note", cls="material-symbols-outlined text-sm text-secondary")
        items.append(Div(c_el, Div(P(r["title"], cls="text-xs font-semibold leading-none"), P(r["artist"], cls="text-[10px] text-secondary leading-none mt-0.5"), cls="flex-1"), cls="flex items-center gap-2 bg-white p-2 border border-outline-variant shadow-sm rounded-sm"))
    return Tr(Td(cls="p-0"), Td(Div(Div(H4("RECOMMENDED TRACKS", cls="text-[10px] font-bold text-secondary tracking-widest"), Button(Span("close", cls="material-symbols-outlined text-[14px]"), hx_get=f"/history/related/close/{track_id}", hx_target=f"#related-row-{track_id}", hx_swap="outerHTML", cls="p-1 text-secondary hover:text-primary transition-all"), cls="flex justify-between items-center mb-3"), Div(*items, cls="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3"), cls="p-4 bg-surface-container-high/30 border-b border-outline-variant"), colSpan=7), id=f"related-row-{track_id}")

@app.get("/history/related/close/{track_id}")
async def close_history_related(track_id: int): return Tr(id=f"related-row-{track_id}", cls="hidden")

@app.get("/profile")
async def profile(req: Request, msg: str = ""):
    u = get_user(req); return RedirectResponse("/login", status_code=303) if not u else await ProfileView(req, msg, u)

@app.post("/profile")
async def profile_save(req: Request):
    u = get_user(req)
    if not u: return RedirectResponse("/login", status_code=303)
    f = await req.form(); updates = {k: f.get(k) for k in ["full_name", "timezone", "social_x", "social_facebook", "social_instagram"]}
    updates["mfa_enabled"] = f.get("mfa_enabled") == "1"
    await crud.update_user_profile(u["id"], updates); return await ProfileView(req, "Profile settings updated successfully!", u)

def require_admin(req: Request):
    if not (u := get_user(req)) or u.get("role") != "Admin": raise HTTPException(status_code=401, detail="Unauthorized")
    return u

@app.get("/admin/stations")
async def admin_stations(req: Request, msg: str = ""):
    try: u = require_admin(req)
    except: return RedirectResponse("/login", status_code=303)
    return await AdminStationsView(req, msg, u)

@app.post("/admin/stations")
async def admin_create_station(req: Request):
    try: u = require_admin(req); f = await req.form()
    except: return RedirectResponse("/login", status_code=303)
    try:
        await crud.create_station(f.get("name"), f.get("display_name"), f.get("stream_url"), f.get("region"), f.get("genre"), f.get("logo_url") or "")
        return await AdminStationsView(req, f"Station {f.get('display_name')} created successfully", u)
    except Exception as e: return await AdminStationsView(req, f"Error: {e}", u)

@app.get("/admin/stations/edit/{sid}")
async def admin_edit_station(req: Request, sid: int):
    try: u = require_admin(req)
    except: return RedirectResponse("/login", status_code=303)
    return await AdminStationsView(req, "", u, edit_station_id=sid)

@app.post("/admin/stations/edit/{sid}")
async def admin_save_station(req: Request, sid: int):
    try: u = require_admin(req); f = await req.form()
    except: return RedirectResponse("/login", status_code=303)
    try:
        updates = {k: f.get(k) for k in ["name", "display_name", "stream_url", "region", "genre"]}
        updates["logo_url"] = f.get("logo_url") or ""
        await crud.update_station(sid, updates); return await AdminStationsView(req, f"Station {f.get('display_name')} updated successfully", u)
    except Exception as e: return await AdminStationsView(req, f"Error: {e}", u, edit_station_id=sid)

@app.post("/admin/stations/toggle/{sid}")
async def admin_toggle_station(req: Request, sid: int):
    try: u = require_admin(req)
    except: return RedirectResponse("/login", status_code=303)
    stations = await crud.get_stations(); s = next((x for x in stations if x["id"] == sid), None)
    if s: await crud.update_station(sid, {"is_active": not s["is_active"]})
    return await AdminStationsView(req, f"Station status toggled", u)

@app.post("/admin/stations/delete/{sid}")
async def admin_delete_station(req: Request, sid: int):
    try: u = require_admin(req)
    except: return RedirectResponse("/login", status_code=303)
    await crud.delete_station(sid); return await AdminStationsView(req, "Station deleted from registry", u)

@app.post("/favorite/toggle/{sid}")
async def favorite_toggle(req: Request, sid: int, region: str = "all", genre: str = "all", redirect: str = ""):
    if not (u := get_user(req)): return RedirectResponse("/login", status_code=303)
    favs = await crud.get_favorites(u["id"]); await crud.remove_favorite(u["id"], sid) if any(f["id"] == sid for f in favs) else await crud.add_favorite(u["id"], sid)
    return await WorkspaceView(req, u) if redirect == "workspace" else await DashboardCards(region, genre, u["id"])

@app.get("/login")
def login(req: Request, err: str = ""): return LoginView(err)

@app.post("/login")
async def login_post(req: Request):
    f = await req.form(); user = await crud.authenticate_user(f.get("email"), f.get("password"))
    if not user: return LoginView("Invalid email address or password.")
    from ..backend.auth import create_access_token
    token = create_access_token({"sub": user["email"], "id": user["id"], "role": user["role"], "full_name": user["full_name"]})
    res = RedirectResponse("/", status_code=303); res.set_cookie("access_token", token, httponly=True); return res

@app.get("/register")
def register(req: Request, err: str = ""): return RegisterView(err)

@app.post("/register")
async def register_post(req: Request):
    f = await req.form()
    try: await crud.register_user(f.get("email"), f.get("password"), f.get("full_name"), f.get("role")); return RedirectResponse("/login", status_code=303)
    except Exception as e: return RegisterView(str(e))

@app.get("/reset")
def reset(req: Request): return ResetView()

@app.post("/reset")
async def reset_post(req: Request):
    f = await req.form(); u = await crud.db.get_user_by_email(f.get("email"))
    if not u: return ResetView(error="Email address not registered.")
    from ..backend.auth import hash_password
    await crud.db.update_user(u["id"], {"hashed_password": hash_password(f.get("new_password"))}); return ResetView(message="Password reset successfully. Please log in.")

@app.get("/logout")
def logout(): r = RedirectResponse("/login", status_code=303); r.delete_cookie("access_token"); return r
if __name__ == "__main__": serve(appname="src.frontend.app", port=8000, reload=True)
