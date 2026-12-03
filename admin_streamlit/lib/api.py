"""Thin HTTP client for the FastAPI backend (Streamlit port of dashboard/src/api/client.ts).

All calls go server-side from the Streamlit process, so the API URL is the
internal one (``http://api:8000`` in Docker) and no CORS is involved.
"""
from __future__ import annotations

import os
from typing import Any
from urllib.parse import quote

import httpx
import streamlit as st

API_URL = os.getenv("API_URL", "http://localhost:8000").rstrip("/")
TIMEOUT = float(os.getenv("API_TIMEOUT", "30"))
# Browser-facing API origin, used to show /static/... images served by the API.
PUBLIC_API_URL = os.getenv("PUBLIC_API_URL", "http://localhost:8000").rstrip("/")


class ApiError(Exception):
    """Request failed with a message safe to show to the user."""


class AuthExpired(ApiError):
    """Token missing, expired or revoked (HTTP 401)."""


class Forbidden(ApiError):
    """Authenticated user lacks the permission (HTTP 403)."""


def _detail(response: httpx.Response) -> str | None:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return None
    return detail if isinstance(detail, str) else None


def _raise_for(response: httpx.Response) -> None:
    if response.status_code == 401:
        raise AuthExpired(_detail(response) or "Phiên đăng nhập đã hết hạn.")
    if response.status_code == 403:
        raise Forbidden("Bạn không có quyền truy cập chức năng này.")
    if response.status_code == 429:
        raise ApiError(_detail(response) or "Thử quá nhiều lần. Vui lòng đợi rồi thử lại.")
    if response.is_error:
        raise ApiError(_detail(response) or f"Yêu cầu thất bại ({response.status_code})")


def login(username: str, password: str) -> dict:
    """Sign in; a 401 here means wrong credentials, not an expired session."""
    try:
        return request("POST", "/auth/login", json={"username": username, "password": password})
    except AuthExpired as exc:
        raise ApiError(str(exc)) from exc


def request(method: str, path: str, token: str | None = None, **kwargs: Any) -> Any:
    headers = kwargs.pop("headers", {}) or {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    timeout = kwargs.pop("timeout", TIMEOUT)
    try:
        response = httpx.request(method, f"{API_URL}{path}", headers=headers, timeout=timeout, **kwargs)
    except httpx.HTTPError as exc:
        raise ApiError("Không thể kết nối API. Hãy kiểm tra backend và thử lại.") from exc
    _raise_for(response)
    return None if response.status_code == 204 else response.json()


@st.cache_data(ttl=30, max_entries=256, show_spinner=False)
def _cached_get(path: str, token: str) -> Any:
    return request("GET", path, token)


def _token() -> str | None:
    return st.session_state.get("token")


def get(path: str, *, cache: bool = True) -> Any:
    """GET with the current user's token; cached 30s per (path, token) like react-query."""
    token = _token()
    return _cached_get(path, token) if cache and token else request("GET", path, token)


def send(method: str, path: str, **kwargs: Any) -> Any:
    """Mutating call; clears the GET cache so pages show fresh data afterwards."""
    result = request(method, path, _token(), **kwargs)
    _cached_get.clear()
    return result


# --- Auth -----------------------------------------------------------------
def me(token: str) -> dict:
    return request("GET", "/auth/me", token)


def logout() -> None:
    request("POST", "/auth/logout", _token())


# --- Analytics --------------------------------------------------------------
def overview(days: int) -> dict:
    return get(f"/analytics/overview?days={days}")


def funnel(days: int) -> list[dict]:
    return get(f"/analytics/funnel?days={days}")


def segments() -> list[dict]:
    return get("/analytics/segments")


def preference_segments() -> list[dict]:
    return get("/analytics/segments?mode=preference")


def retention() -> dict:
    return get("/analytics/retention")


def journey() -> list[dict]:
    """Event-to-event transitions (may contain cycles)."""
    return get("/analytics/journey")


def journey_steps(depth: int, top: int = 100) -> list[dict]:
    """Transitions keyed by step position ("1 · page_view"); acyclic, Sankey-ready."""
    return get(f"/analytics/journey?mode=steps&depth={depth}&top={top}")


def alerts() -> list[dict]:
    return get("/alerts")


def check_alerts() -> dict:
    return send("POST", "/alerts/check")


# --- AI ---------------------------------------------------------------------
def insight(days: int, step: str | None = None, mde: float = 0.10) -> dict:
    path = f"/ai/insights?days={days}&mde={mde}" + (f"&step={quote(step)}" if step else "")
    return request("GET", path, st.session_state.get("token"), timeout=180)


def brief(days: int, step: str | None = None, mde: float = 0.10) -> dict:
    path = f"/ai/ab-brief?days={days}&mde={mde}" + (f"&step={quote(step)}" if step else "")
    return request("POST", path, st.session_state.get("token"), timeout=180)


# --- Admin ------------------------------------------------------------------
def users() -> list[dict]:
    return get("/admin/users")


def create_user(username: str, password: str, role: str, email: str | None = None) -> Any:
    return send("POST", "/admin/users",
                json={"username": username, "password": password, "role": role, "email": email or None})


def update_user(username: str, role: str | None = None, email: str | None = None) -> Any:
    """Change role and/or email; pass email="" to remove it."""
    params = {k: v for k, v in {"role": role, "email": email}.items() if v is not None}
    return send("PATCH", f"/admin/users/{quote(username, safe='')}", params=params)


def permissions() -> list[str]:
    return get("/admin/permissions")


def roles() -> list[dict]:
    return get("/admin/roles")


def create_role(name: str, perms: list[str]) -> Any:
    return send("POST", "/admin/roles", json={"name": name, "permissions": perms})


def update_role(name: str, perms: list[str]) -> Any:
    return send("PATCH", f"/admin/roles/{quote(name, safe='')}", json={"name": name, "permissions": perms})


def delete_role(name: str) -> Any:
    return send("DELETE", f"/admin/roles/{quote(name, safe='')}")


def audit_logs() -> list[dict]:
    return get("/admin/audit-logs", cache=False)


def settings() -> dict:
    return get("/admin/settings", cache=False)


def save_settings(values: dict) -> Any:
    return send("PUT", "/admin/settings", json=values)


# --- Commerce ---------------------------------------------------------------
# Generic CRUD for the commerce admin resources: categories, brands, banners,
# coupons. ``send`` clears cached GETs so the tables refresh after a change.
def commerce(resource: str) -> list[dict]:
    return get(f"/commerce/admin/{resource}")


def commerce_create(resource: str, body: dict) -> Any:
    return send("POST", f"/commerce/admin/{resource}", json=body)


def commerce_update(resource: str, item_id: Any, body: dict, method: str = "PUT") -> Any:
    return send(method, f"/commerce/admin/{resource}/{quote(str(item_id), safe='')}", json=body)


def commerce_delete(resource: str, item_id: Any) -> Any:
    return send("DELETE", f"/commerce/admin/{resource}/{quote(str(item_id), safe='')}")


def embedding_status() -> dict:
    return get("/commerce/admin/embeddings", cache=False)


def rebuild_embeddings() -> dict:
    return send("POST", "/commerce/admin/embeddings/rebuild")


def media_status() -> dict:
    return get("/commerce/admin/media/status")


def test_media_connection() -> dict:
    return send("POST", "/commerce/admin/media/test-connection")


def upload_product_images(product_id: str, files: list) -> dict:
    payload = [("files", (f.name, f.getvalue(), f.type or "application/octet-stream")) for f in files]
    return send("POST", f"/commerce/admin/products/{quote(product_id, safe='')}/images/upload", files=payload)
