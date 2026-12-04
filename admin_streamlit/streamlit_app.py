"""Mộc Analytics admin — Streamlit entry point (replaces the React app page by page).

Run locally:  streamlit run admin_streamlit/streamlit_app.py --server.port 8502
"""
from pathlib import Path

import streamlit as st

from lib import auth, login_view, topbar, ui
from lib.menu import MENU, MenuItem

STATIC = Path(__file__).parent / "static"

st.set_page_config(page_title="Mộc Analytics", page_icon=str(STATIC / "mark.svg"), layout="wide")
st.logo(str(STATIC / "logo.svg"), icon_image=str(STATIC / "mark.svg"), size="large")


def _placeholder(item: MenuItem):
    def render() -> None:
        st.caption("MỘC MARKET / ĐANG CHUYỂN ĐỔI")
        st.title(item.label)
        with st.container(border=True):
            st.markdown(f"### :material/construction: Trang đang được chuyển sang Streamlit")
            st.markdown(
                "Chức năng này vẫn hoạt động đầy đủ trên bản React trong lúc chuyển đổi. "
                "Quyền yêu cầu: " + f"`{item.permission}`"
            )
            st.link_button("Mở bản React", f"http://localhost:8501/{item.slug}",
                           icon=":material/open_in_new:", type="primary")

    render.__name__ = f"placeholder_{item.slug}"
    return render


def _page(item: MenuItem, *, default: bool = False) -> st.Page:
    target = item.script or _placeholder(item)
    return st.Page(target, title=item.label, icon=item.icon, url_path=item.slug, default=default)


user = auth.current_user()

def _login_alias(item: MenuItem):
    def render() -> None:
        login_view.render()

    render.__name__ = f"login_{item.slug}"
    return render


if user is None:
    # Every protected URL resolves to the login form, so a deep link such as /commerce
    # signs in and then lands on that page instead of showing "Page not found".
    aliases = [st.Page(_login_alias(item), title="Đăng nhập", url_path=item.slug)
               for items in MENU.values() for item in items if item.slug != "overview"]
    st.navigation([st.Page("app_pages/login.py", title="Đăng nhập", icon=":material/login:", default=True),
                   *aliases], position="hidden").run()
    st.stop()

# Only pages the user's role can open are registered, mirroring <Gate permission=...>.
pages: dict[str, list[st.Page]] = {}
first = True
for group, items in MENU.items():
    allowed = [item for item in items if auth.can(item.permission)]
    if allowed:
        pages[group] = [_page(item, default=first and i == 0) for i, item in enumerate(allowed)]
        first = False

if not pages:
    st.error("Tài khoản chưa được cấp quyền xem trang nào.", icon=":material/block:")
    st.button("Đăng xuất", on_click=auth.sign_out)
    st.stop()

page = st.navigation(pages, expanded=True)

by_slug = {p.url_path: p for ps in pages.values() for p in ps}
items_by_slug = {item.slug: item for items in MENU.values() for item in items if item.slug in by_slug}
topbar.render(page, by_slug, items_by_slug)

with st.sidebar:
    st.caption(f":material/account_circle: {user['username']} · "
               f"{auth.ROLE_LABELS.get(user['role'], user['role'])}")

ui.show_flash()
page.run()
