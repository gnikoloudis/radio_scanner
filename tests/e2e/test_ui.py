import time
import threading
import uvicorn
import pytest
from playwright.sync_api import sync_playwright
from src.frontend.app import app

# Port for our E2E server
TEST_PORT = 8089
SERVER_URL = f"http://127.0.0.1:{TEST_PORT}"

def run_test_server():
    """Runs uvicorn test instance in a daemon thread."""
    uvicorn.run(app, host="127.0.0.1", port=TEST_PORT, log_level="warning")

@pytest.fixture(scope="module", autouse=True)
def test_server():
    server_thread = threading.Thread(target=run_test_server, daemon=True)
    server_thread.start()
    time.sleep(2.0)  # Wait for server to bind
    yield

def test_login_success_and_dashboard_navigation():
    with sync_playwright() as p:
        # Launch Chromium headless browser
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        
        # 1. Access Login page
        page.goto(f"{SERVER_URL}/login")
        assert "Greek Radio Analytics" in page.title() or "Login | Carbon Analytics" in page.content()
        assert page.locator("input[name='email']").is_visible()
        
        # 2. Perform Login with default seeded admin
        page.fill("input[name='email']", "admin@greekradio.gr")
        page.fill("input[name='password']", "admin123")
        page.click("button[type='submit']")
        
        # 3. Wait for redirect to dashboard
        page.wait_for_url(f"{SERVER_URL}/", wait_until="domcontentloaded")
        
        # 4. Assert dashboard visual elements
        assert "Live Monitoring" in page.content()
        assert "Athens" in page.content()
        assert "Thessaloniki" in page.content()
        
        # 5. Check side menu options
        assert page.locator("text=Dashboards").is_visible()
        assert page.locator("a[href='/history']").is_visible()
        
        # 6. Click on Analytics using HTMx transition
        page.locator("a[href='/history']").click()
        page.wait_for_url(f"{SERVER_URL}/history", wait_until="domcontentloaded")
        assert "Weekly Play Analytics" in page.content()
        
        browser.close()
