"""Headless smoke tests: python -m pytest admin_streamlit/tests"""
from pathlib import Path
import sys

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib import api  # noqa: E402

ALL_PERMS = ["overview:view", "funnel:view", "segments:view", "alerts:view", "users:manage", "catalog:view"]
DATA = {
    "/analytics/overview?days=30": {
        "totals": {"events": 1200, "active_users": 80, "sessions": 150, "orders": 12, "revenue": 3_500_000},
        "daily": [{"day": "2026-12-01", "dau": 40, "events": 600, "product_views": 90, "add_to_cart": 20, "purchases": 5},
                  {"day": "2026-12-02", "dau": 45, "events": 600, "product_views": 95, "add_to_cart": 22, "purchases": 7}],
    },
    "/analytics/funnel?days=30": [{"step": "page_view", "label": "Xem trang", "sessions": 150, "users": 80,
                                   "conv_from_prev": 1, "conv_from_start": 1}],
    "/analytics/segments": [{"segment": "Trung thành", "customers": 10, "pct": 0.5}],
    "/alerts": [{"created_at": "x", "metric": "add_to_cart", "day": "2026-12-02", "value": 1,
                 "baseline": 10, "zscore": -3.2, "message": "Giảm mạnh"}],
}


@pytest.fixture
def fake_api(monkeypatch):
    state = {"expired": False, "perms": ALL_PERMS}

    def request(method, path, token=None, **kwargs):
        if path == "/auth/login":
            if kwargs["json"]["password"] != "ok":
                raise api.AuthExpired("Sai tài khoản hoặc mật khẩu")  # API answers 401
            return {"token": "t", "role": "admin"}
        if state["expired"]:
            raise api.AuthExpired("expired")
        if path == "/auth/me":
            return {"username": "admin", "email": "admin@moc.com", "role": "admin", "permissions": state["perms"], "scope": {"type": "all"}}
        return DATA[path]

    monkeypatch.setattr(api, "request", request)
    api._cached_get.clear()
    return state


def _login(at: AppTest, password: str = "ok") -> AppTest:
    at.text_input[0].input("admin")
    at.text_input[1].input(password)
    return at.button[0].click().run()


def new_app() -> AppTest:
    return AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=20).run()


def test_login_required(fake_api):
    at = new_app()
    assert not at.exception
    assert at.markdown and "Chào mừng" in "".join(m.value for m in at.markdown)
    assert len(at.text_input) == 2


def test_wrong_password_shows_error(fake_api):
    at = _login(new_app(), password="bad")
    assert at.error and "Sai tài khoản" in at.error[0].value
    assert "hết hạn" not in at.error[0].value


def test_overview_after_login(fake_api):
    at = _login(new_app())
    assert not at.exception, at.exception
    assert at.title[0].value == "Tổng quan thương mại"
    assert [m.label for m in at.metric][:2] == ["Doanh thu đã thanh toán", "Đơn hàng"]
    assert at.metric[0].value == "3.500.000 ₫"


def test_page_hidden_without_permission(fake_api):
    fake_api["perms"] = ["funnel:view"]
    at = _login(new_app())
    assert not at.exception, at.exception
    # Default page becomes the first permitted one (a placeholder for now).
    assert any(t.value == "Funnel chuyển đổi" for t in at.title)


def test_expired_token_returns_to_login(fake_api):
    at = _login(new_app())
    fake_api["expired"] = True
    api._cached_get.clear()
    at = at.run()
    assert "token" not in at.session_state
    assert at.markdown and "Chào mừng" in "".join(m.value for m in at.markdown)


def test_topbar_search_and_period(fake_api):
    at = _login(new_app())
    assert not at.exception, at.exception
    assert at.selectbox(key="days").value == 30
    at.selectbox(key="topbar_search").select("funnel").run()
    assert not at.exception, at.exception
    assert any(t.value == "Funnel chuyển đổi" for t in at.title)
    assert at.selectbox(key="topbar_search").value is None


def test_topbar_profile_shows_email(fake_api):
    at = _login(new_app())
    assert not at.exception, at.exception
    assert any("admin@moc.com" in c.value for c in at.caption)
