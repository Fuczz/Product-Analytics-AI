"""Top bar shared by every page (port of the React Layout header).

Breadcrumb · storefront link · feature search · period · alerts · appearance · profile.
All data comes from the existing API: /alerts for the bell, /auth/me for the
profile, /auth/logout for sign-out, and the public /shop URL for the storefront.
"""
from __future__ import annotations

import streamlit as st

from . import api, auth
from .menu import MenuItem

PERIODS = [7, 14, 30, 60]
SEARCH_KEY = "topbar_search"
TARGET_KEY = "_topbar_target"


def _on_search() -> None:
    choice = st.session_state.get(SEARCH_KEY)
    if choice:
        st.session_state[TARGET_KEY] = choice
    st.session_state[SEARCH_KEY] = None  # clear the box for next time


def _alerts() -> list[dict] | None:
    if not auth.can("alerts:view"):
        return None
    try:
        return api.alerts()
    except api.AuthExpired:
        auth.clear()
        st.rerun()
    except api.ApiError:
        return []


def render(current: st.Page, pages: dict[str, st.Page], items: dict[str, MenuItem]) -> None:
    """Draw the bar; ``pages``/``items`` are keyed by url slug and hold only permitted pages."""
    target = st.session_state.pop(TARGET_KEY, None)
    if target in pages:
        st.switch_page(pages[target])

    user = auth.current_user() or {}
    # wrap=True: on narrow screens (phones) controls move to the next line instead of
    # squeezing the breadcrumb into a one-character-wide column.
    with st.container(horizontal=True, vertical_alignment="center", gap="small", wrap=True, key="topbar"):
        st.markdown(f":gray[Mộc Analytics] &nbsp;/&nbsp; **{current.title}**", width="content")
        st.space("stretch")

        st.link_button("Site bán hàng", f"{api.PUBLIC_API_URL}/shop", icon=":material/storefront:")

        st.selectbox(
            "Tìm chức năng", options=list(items), index=None, key=SEARCH_KEY,
            format_func=lambda slug: items[slug].label, placeholder="Tìm chức năng…",
            label_visibility="collapsed", width=180, on_change=_on_search,
        )

        st.selectbox("Khoảng thời gian", PERIODS, index=PERIODS.index(30), key="days",
                     format_func=lambda d: f"{d} ngày", label_visibility="collapsed", width=110)

        alerts = _alerts()
        if alerts is not None:
            count = len(alerts)
            with st.popover("9+" if count > 9 else str(count),
                            icon=":material/notifications_active:" if count else ":material/notifications:",
                            type="secondary", help=f"{count} cảnh báo gần đây"):
                st.markdown("**Cảnh báo gần đây**")
                if not alerts:
                    st.caption("Không có cảnh báo nào.")
                for a in alerts[:5]:
                    severe = abs(a.get("zscore", 0)) > 3
                    st.markdown(f":{'red' if severe else 'orange'}[**{a['metric'].replace('_', ' ')}**] "
                                f":gray[{a.get('day', '')} · z = {a.get('zscore')}]  \n{a.get('message', '')}")
                if "alerts" in pages:
                    st.page_link(pages["alerts"], label="Xem tất cả cảnh báo", icon=":material/arrow_forward:")

        dark = st.context.theme.type == "dark"
        with st.popover("Giao diện", icon=":material/light_mode:" if dark else ":material/dark_mode:",
                        help="Đổi giao diện sáng/tối"):
            st.markdown(f"Đang dùng giao diện **{'tối' if dark else 'sáng'}**.")
            st.caption("Streamlit chỉ cho đổi giao diện từ menu của trình duyệt: bấm **⋮** ở góc trên "
                       "bên phải → **Settings** → **Choose app theme** → Light / Dark / Use system setting.")

        with st.popover(user.get("email") or user.get("username", ""), icon=":material/account_circle:"):
            st.markdown(f"**{user.get('username', '')}**")
            if user.get("email"):
                st.caption(user["email"])
            st.badge(auth.ROLE_LABELS.get(user.get("role"), user.get("role", "")), color="blue",
                     icon=":material/badge:")
            st.caption(f"{len(user.get('permissions', []))} quyền được cấp")
            st.button("Đăng xuất", icon=":material/logout:", on_click=auth.sign_out, width="stretch",
                      key="topbar_logout")
