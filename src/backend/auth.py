import os
import json
import jwt
import bcrypt
from datetime import datetime, timedelta
from fastapi import Request, HTTPException, Depends
from fastapi.security import APIKeyCookie, APIKeyHeader

from ..utils.config_loader import get_config_val

def load_jwt_secret() -> str:
    return get_config_val("BACKEND", "JWT_SECRET", "vb2qbbkEKfAoAbeWX05IcwmG6yt0TBPE4vnGlEx8H5r")

SECRET_KEY = load_jwt_secret()
ALGORITHM = "HS256"

cookie_scheme = APIKeyCookie(name="access_token", auto_error=False)
header_scheme = APIKeyHeader(name="Authorization", auto_error=False)

def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False

def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + (expires_delta or timedelta(hours=24))
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None

def get_current_user_optional(cookie: str = Depends(cookie_scheme), header: str = Depends(header_scheme)) -> dict:
    token = None
    if header and header.startswith("Bearer "):
        token = header.split(" ")[1]
    elif cookie:
        token = cookie
        
    if not token:
        return None
        
    return decode_access_token(token)

def get_current_user(payload: dict = Depends(get_current_user_optional)) -> dict:
    if not payload:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return payload
