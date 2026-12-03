"""Shared page chrome and mutation helpers."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

import streamlit as st

from . import api, auth

FLASH_KEY = "_flash"


def header(title: str, desc: str, eyebrow: str = "MỘC MARKET / QUẢN TRỊ") -> None:
    st.caption(eyebrow)
    st.title(title)
    st.markdown(f":gray[{desc}]")


def show_flash() -> None:
    """Show the message queued by the last successful action (survives st.rerun)."""
    message = st.session_state.pop(FLASH_KEY, None)
    if message:
        st.toast(message, icon=":material/check_circle:")


def run_action(fn: Callable[[], Any], success: str, *, rerun: bool = True) -> Any:
    """Run a mutating API call; on success queue a toast and rerun so tables refresh."""
    try:
        result = fn()
    except api.AuthExpired:
        auth.clear()
        st.rerun()
    except api.ApiError as exc:
        st.error(str(exc), icon=":material/error:")
        return None
    st.session_state[FLASH_KEY] = success
    if rerun:
        st.rerun()
    return result


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()  # interpret naive picker values as local time, like the React form
    return dt.astimezone(timezone.utc).isoformat()
