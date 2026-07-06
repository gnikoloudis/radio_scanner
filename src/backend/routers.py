from fastapi import APIRouter, Depends, HTTPException, status
from typing import List, Optional
from .models import UserRegister, UserLogin, UserProfileUpdate, StationCreate, StationUpdate, ReportCreate, TokenResponse
from . import crud
from .auth import create_access_token, get_current_user

router = APIRouter()

# --- Auth ---
@router.post("/auth/register")
async def register(payload: UserRegister):
    try:
        user_id = await crud.register_user(payload.email, payload.password, payload.full_name, payload.role)
        return {"id": user_id, "email": payload.email, "message": "User registered successfully"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Registration failed: {e}")

@router.post("/auth/login", response_model=TokenResponse)
async def login(payload: UserLogin):
    user = await crud.authenticate_user(payload.email, payload.password)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    
    token = create_access_token({"sub": user["email"], "id": user["id"], "role": user["role"], "full_name": user["full_name"]})
    return {
        "access_token": token,
        "token_type": "bearer",
        "role": user["role"],
        "email": user["email"],
        "full_name": user["full_name"]
    }

@router.get("/auth/profile")
async def get_profile(current_user: dict = Depends(get_current_user)):
    user = await crud.db.get_user_by_email(current_user["sub"])
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    # Hide password
    user.pop("hashed_password", None)
    return user

@router.put("/auth/profile")
async def update_profile(payload: UserProfileUpdate, current_user: dict = Depends(get_current_user)):
    user = await crud.update_user_profile(current_user["id"], payload.dict())
    user.pop("hashed_password", None)
    return user

# --- Stations ---
@router.get("/stations")
async def list_stations(active_only: bool = False):
    return await crud.get_stations(active_only)

@router.post("/stations")
async def create_station(payload: StationCreate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "Admin":
        raise HTTPException(status_code=403, detail="Only administrators can manage stations")
    station_id = await crud.create_station(payload.name, payload.display_name, payload.stream_url, payload.region, payload.genre, payload.logo_url)
    return {"id": station_id, "message": "Station created"}

@router.patch("/stations/{station_id}")
async def update_station(station_id: int, payload: StationUpdate, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "Admin":
        raise HTTPException(status_code=403, detail="Only administrators can manage stations")
    await crud.update_station(station_id, payload.dict())
    return {"message": "Station updated"}

@router.delete("/stations/{station_id}")
async def delete_station(station_id: int, current_user: dict = Depends(get_current_user)):
    if current_user["role"] != "Admin":
        raise HTTPException(status_code=403, detail="Only administrators can manage stations")
    await crud.delete_station(station_id)
    return {"message": "Station deleted"}

# --- Playlist Logs ---
@router.get("/history")
async def get_history(limit: int = 50, offset: int = 0, start_date: str = None, end_date: str = None, artist: str = None, station_id: Optional[List[int]] = Depends(lambda: None), min_pop: int = None):
    # Retrieve logs with query options
    return await crud.get_logs(limit, offset, start_date, end_date, artist, station_id, min_pop)

@router.get("/export/csv")
async def export_csv(start_date: str = None, end_date: str = None, artist: str = None, station_ids: str = None, min_pop: int = None):
    import csv
    import io
    from fastapi.responses import StreamingResponse
    
    s_ids = [int(x) for x in station_ids.split(",") if x.isdigit()] if station_ids else None
    logs = await crud.db.get_broadcast_logs(limit=1000, start_date=start_date or None, end_date=end_date or None, artist=artist or None, station_ids=s_ids, min_pop=min_pop or None)
    
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["Play Week", "Artist", "Track Title", "Popularity", "Total Weekly Plays"])
    for l in logs:
        writer.writerow([l["play_week"], l["artist"], l["title"], l["popularity"], l["total_weekly_plays"]])
    
    output.seek(0)
    return StreamingResponse(
        io.BytesIO(output.getvalue().encode("utf-8")),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=broadcast_history.csv"}
    )


# --- Favorites & Reports ---
@router.get("/favorites")
async def list_favorites(current_user: dict = Depends(get_current_user)):
    return await crud.get_favorites(current_user["id"])

@router.post("/favorites/{station_id}")
async def add_favorite(station_id: int, current_user: dict = Depends(get_current_user)):
    await crud.add_favorite(current_user["id"], station_id)
    return {"message": "Added to favorites"}

@router.delete("/favorites/{station_id}")
async def remove_favorite(station_id: int, current_user: dict = Depends(get_current_user)):
    await crud.remove_favorite(current_user["id"], station_id)
    return {"message": "Removed from favorites"}

@router.get("/reports")
async def list_reports(current_user: dict = Depends(get_current_user)):
    return await crud.get_reports(current_user["id"])

@router.post("/reports")
async def save_report(payload: ReportCreate, current_user: dict = Depends(get_current_user)):
    report_id = await crud.create_report(current_user["id"], payload.name, payload.filters, payload.report_type)
    return {"id": report_id, "message": "Report saved"}
