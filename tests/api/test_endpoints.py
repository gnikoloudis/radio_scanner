import pytest
import random
from fastapi.testclient import TestClient
from src.frontend.app import app

client = TestClient(app)

def test_list_stations_endpoint():
    response = client.get("/api/stations")
    assert response.status_code == 200
    stations = response.json()
    assert isinstance(stations, list)
    assert len(stations) > 0
    # Seeded data assertions
    names = [s["name"] for s in stations]
    assert "MAD_Radio" in names
    assert "Best_926" in names

def test_history_endpoint():
    response = client.get("/api/history?limit=10")
    assert response.status_code == 200
    logs = response.json()
    assert isinstance(logs, list)

def test_auth_lifecycle_endpoints():
    test_email = f"user_{random.randint(1000, 9999)}@example.com"
    # 1. Register User
    reg_response = client.post("/api/auth/register", json={
        "email": test_email,
        "password": "userpassword123",
        "full_name": "Test User",
        "role": "Music Enthusiast"
    })
    assert reg_response.status_code == 200
    assert "id" in reg_response.json()

    # 2. Login User
    login_response = client.post("/api/auth/login", json={
        "email": test_email,
        "password": "userpassword123"
    })
    assert login_response.status_code == 200
    data = login_response.json()
    assert "access_token" in data
    assert data["role"] == "Music Enthusiast"
    assert data["email"] == test_email

    # 3. Login User Fail
    fail_response = client.post("/api/auth/login", json={
        "email": test_email,
        "password": "incorrectpassword"
    })
    assert fail_response.status_code == 401
