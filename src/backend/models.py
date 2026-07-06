from pydantic import BaseModel, EmailStr, Field
from typing import Optional, List, Dict, Any

# --- Auth Models ---
class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6)
    full_name: str
    role: str = "Music Enthusiast"

class UserLogin(BaseModel):
    email: EmailStr
    password: str

class UserPasswordReset(BaseModel):
    email: EmailStr
    new_password: str = Field(..., min_length=6)

class UserProfileUpdate(BaseModel):
    full_name: Optional[str] = None
    timezone: Optional[str] = None
    mfa_enabled: Optional[bool] = None
    social_x: Optional[str] = None
    social_facebook: Optional[str] = None
    social_instagram: Optional[str] = None

class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    email: str
    full_name: str

# --- Station Models ---
class StationCreate(BaseModel):
    name: str = Field(..., description="Unique alphanumeric key, e.g.MAD_Radio")
    display_name: str = Field(..., description="Print name, e.g. MAD Radio 106.2")
    stream_url: str
    region: str
    genre: str
    logo_url: Optional[str] = ""

class StationUpdate(BaseModel):
    display_name: Optional[str] = None
    stream_url: Optional[str] = None
    region: Optional[str] = None
    genre: Optional[str] = None
    logo_url: Optional[str] = None
    is_active: Optional[bool] = None

# --- Report Models ---
class ReportCreate(BaseModel):
    name: str
    filters: Dict[str, Any]
    report_type: str
