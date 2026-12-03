"""Session-scoped auth state (Streamlit port of dashboard/src/auth/AuthProvider.tsx).

The JWT lives in ``st.session_state`` on the server. It survives page
navigation but not a browser reload, which then asks for a new sign-in.
"""
from __future__ import annotations

from typing import Any, Callable, TypeVar

import streamlit as st

from . import api

T = TypeVar("T")

ROLE_LABELS = {"admin": "Quản trị viên", "product": "Sản phẩm", "marketing": "Marketing"}


def current_user() -> dict | None:
    return st.session_state.get("me")


def can(permission: str) -> bool:
    user = current_user()
    return bool(user and permission in user.get("permissions", []))


def sign_in(username: str, password: str) -> None:
    data = api.login(username, password)
    st.session_state.token = data["token"]
    try:
        st.session_state.me = api.me(data["token"])
    except api.ApiError:
        clear()
        raise


def clear() -> None:
    for key in ("token", "me"):
        st.session_state.pop(key, None)


def sign_out() -> None:
    try:
        api.logout()
    except api.ApiError:
        pass  # clear the local session even if the API is unavailable
    clear()


def fetch(fn: Callable[..., T], *args: Any) -> T | None:
    """Call the API, showing failures in place (like <QueryState>).

    A 401 signs the user out and returns to the login page; other errors render
    an inline message and return ``None`` so the rest of the page still draws.
    """
    try:
        return fn(*args)
    except api.AuthExpired:
        clear()
        st.rerun()
    except api.ApiError as exc:
        st.error(str(exc), icon=":material/error:")
    return None
