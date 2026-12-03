"""Render every page against a running API (docker compose up api).

Skipped when the API is not reachable. Uses the demo admin account from README;
override with ADMIN_USER / ADMIN_PASSWORD.
"""
import os
from pathlib import Path
import sys

import httpx
import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib import api, auth  # noqa: E402
from lib.menu import MENU  # noqa: E402


def _api_up() -> bool:
    try:
        return httpx.get(f"{api.API_URL}/health", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _api_up(), reason="API not running")
PAGES = [item.script for items in MENU.values() for item in items]


@pytest.fixture(scope="module")
def session():
    data = api.login(os.getenv("ADMIN_USER", "admin"), os.getenv("ADMIN_PASSWORD", "admin123"))
    return {"token": data["token"], "me": api.me(data["token"])}


@pytest.mark.parametrize("script", PAGES)
def test_page_renders(session, script):
    api._cached_get.clear()
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60)
    at.session_state["token"] = session["token"]
    at.session_state["me"] = session["me"]
    at.run()
    at.switch_page(script).run()
    assert not at.exception, [e.message for e in at.exception]
    errors = [e.value for e in at.error]
    assert not errors, errors
    assert at.title, "page should render a title"


@pytest.mark.parametrize("tab", ["categories", "brands", "banners", "coupons", "reviews", "orders", "customers"])
def test_commerce_tabs_render(session, tab):
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=60)
    at.session_state["token"] = session["token"]
    at.session_state["me"] = session["me"]
    at.session_state["commerce_tab"] = tab
    at.run()
    at.switch_page("app_pages/commerce.py").run()
    assert not at.exception, [e.message for e in at.exception]
    assert not at.error, [e.value for e in at.error]


def test_login_with_email():
    """Demo staff accounts get <username>@moc.com; the API accepts it as the sign-in name."""
    data = api.login(os.getenv("ADMIN_EMAIL", "admin@moc.com"), os.getenv("ADMIN_PASSWORD", "admin123"))
    me = api.me(data["token"])
    assert me["username"] == "admin" and me["email"] == "admin@moc.com"


def test_brief_generates_structured_layout(session):
    """Click "Sinh brief A/B" against the live API and check the readable layout (no raw JSON)."""
    api._cached_get.clear()
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=240)
    at.session_state["token"] = session["token"]
    at.session_state["me"] = session["me"]
    at.run()
    at.switch_page("app_pages/brief.py").run()
    next(b for b in at.button if b.label == "Sinh brief A/B").click().run()
    assert not at.exception, [e.message for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    labels = [m.label for m in at.metric]
    assert labels[:4] == ["Baseline", "MDE", "Mẫu mỗi nhóm", "Thời gian"], labels
    days = int(at.metric[3].value.split()[0])
    assert days >= 14 and days % 7 == 0
    assert at.table, "variants should render as a table"
    assert any("Nguồn:" in b.label for b in at.get("badge")) if at.get("badge") else True
