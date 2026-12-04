"""Login form, shared by the login page and the hidden aliases of protected URLs."""
from pathlib import Path

import streamlit as st

from . import api, auth

MARK = Path(__file__).resolve().parents[1] / "static" / "mark.svg"


def render() -> None:
    st.space("large")
    _, center, _ = st.columns([1, 1.1, 1])
    with center:
        with st.container(border=True, gap="medium"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                st.image(str(MARK), width=44)
                st.markdown("#### Mộc Analytics  \n:gray[Cổng quản trị Mộc Market]")
            st.markdown("## Chào mừng trở lại")
            st.caption("Đăng nhập bằng tài khoản nhân viên để xem phân tích và quản lý cửa hàng.")
            with st.form("login", border=False):
                username = st.text_input("Tên đăng nhập hoặc email", autocomplete="username",
                                         icon=":material/person:", placeholder="admin hoặc admin@moc.com",
                                         help="Dùng tên đăng nhập hoặc email của tài khoản nhân viên.")
                password = st.text_input("Mật khẩu", type="password", autocomplete="current-password",
                                         icon=":material/lock:", placeholder="••••••••")
                submitted = st.form_submit_button("Đăng nhập", type="primary", width="stretch",
                                                  icon=":material/login:")
            if submitted:
                if not username or not password:
                    st.warning("Nhập tên đăng nhập và mật khẩu.", icon=":material/warning:")
                else:
                    try:
                        with st.spinner("Đang đăng nhập…"):
                            auth.sign_in(username.strip(), password)
                    except api.ApiError as exc:
                        st.error(str(exc), icon=":material/error:")
                    else:
                        st.rerun()
        st.caption(":material/shield: Phiên đăng nhập lưu trên máy chủ Streamlit; tải lại trang sẽ cần đăng nhập lại.")
