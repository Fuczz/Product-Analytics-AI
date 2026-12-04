"""Quản lý tài khoản — port of UsersPage, plus staff email."""
import pandas as pd
import streamlit as st

from lib import api, auth, ui

ui.header("Quản lý tài khoản", "Tạo tài khoản nội bộ, gán email đăng nhập và cập nhật vai trò truy cập.")

users = auth.fetch(api.users) or []
roles = [r["name"] for r in (auth.fetch(api.roles) or [])]

left, right = st.columns([4, 8])
with left.container(border=True):
    st.markdown("##### :material/person_add: Tạo tài khoản")
    with st.form("create_user", border=False, clear_on_submit=True):
        username = st.text_input("Tên đăng nhập", max_chars=64)
        email = st.text_input("Email (không bắt buộc)", max_chars=254, placeholder="ten@moc.com",
                              help="Nhân viên có thể đăng nhập bằng tên đăng nhập hoặc email.")
        password = st.text_input("Mật khẩu", type="password", help="Ít nhất 8 ký tự")
        role = st.selectbox("Vai trò", roles, index=roles.index("product") if "product" in roles else 0)
        if st.form_submit_button("Tạo tài khoản", type="primary", width="stretch", icon=":material/add:"):
            if len(username.strip()) < 3 or len(password) < 8:
                st.warning("Tên đăng nhập ≥ 3 ký tự và mật khẩu ≥ 8 ký tự.")
            else:
                ui.run_action(lambda: api.create_user(username.strip(), password, role, email.strip()),
                              f"Đã tạo tài khoản {username.strip()}.")

with right.container(border=True):
    st.markdown(f"##### :material/group: Tài khoản hệ thống · {len(users)}")
    st.caption("Sửa vai trò hoặc email trực tiếp trong bảng rồi bấm **Lưu thay đổi**. Xóa trắng email để gỡ.")
    original = pd.DataFrame(users, columns=["username", "email", "role", "active"])
    original["email"] = original["email"].fillna("")
    version = st.session_state.get("users_editor__v", 0)
    edited = st.data_editor(
        original, hide_index=True, key=f"users_editor__{version}", disabled=["username", "active"],
        column_config={
            "username": "Tài khoản",
            "email": st.column_config.TextColumn("Email", max_chars=254),
            "role": st.column_config.SelectboxColumn("Vai trò", options=roles, required=True),
            "active": st.column_config.CheckboxColumn("Hoạt động"),
        },
        alt="Danh sách tài khoản nhân viên, email và vai trò",
    )
    changes = []
    for row, old in zip(edited.itertuples(), original.itertuples()):
        new_email = (row.email or "").strip().lower()
        role_changed = row.role != old.role
        email_changed = new_email != (old.email or "").strip().lower()
        if role_changed or email_changed:
            changes.append((row.username, row.role if role_changed else None, new_email if email_changed else None))
    if st.button(f"Lưu thay đổi ({len(changes)})", type="primary", disabled=not changes,
                 icon=":material/save:"):
        def save_all():
            for name, new_role, new_email in changes:
                api.update_user(name, role=new_role, email=new_email)
        st.session_state["users_editor__v"] = version + 1
        ui.run_action(save_all, f"Đã cập nhật {len(changes)} tài khoản.")
