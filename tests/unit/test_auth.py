import pytest
from datetime import timedelta
from src.backend.auth import hash_password, verify_password, create_access_token, decode_access_token

def test_password_hashing():
    pwd = "my-secure-password"
    hashed = hash_password(pwd)
    assert hashed != pwd
    assert verify_password(pwd, hashed)
    assert not verify_password("wrong-password", hashed)

def test_jwt_tokens():
    payload = {"sub": "test@user.com", "id": 42, "role": "User"}
    token = create_access_token(payload, expires_delta=timedelta(minutes=5))
    assert token is not None
    
    decoded = decode_access_token(token)
    assert decoded is not None
    assert decoded["sub"] == "test@user.com"
    assert decoded["id"] == 42
    assert decoded["role"] == "User"

def test_invalid_jwt_token():
    invalid_token = "invalid.token.payload"
    decoded = decode_access_token(invalid_token)
    assert decoded is None
