"""Vai trò & phân quyền — port of RolesPage."""
import streamlit as st

from lib import api, auth, ui

GROUPS = {
    "Tổng quan": ["overview"],
    "Phân tích": ["funnel", "retention", "segments", "journey"],
    "Cảnh báo": ["alerts"],
    "AI & thử nghiệm": ["ai", "ab_brief"],
    "Dữ liệu & tích hợp": ["tracking"],
    "Thương mại": ["catalog", "orders", "customers", "promotions", "reviews"],
    "Quản trị": ["users", "roles", "audit", "settings"],
}
CELLS = [("Xem", "view"), ("Xuất", "export"), ("Chạy", "run"), ("Quản lý", "manage")]

ui.header("Vai trò & phân quyền",
          "Ma trận quyền theo chức năng. Vai trò hệ thống được khóa; vai trò tùy chỉnh có thể chỉnh sửa.")

roles = auth.fetch(api.roles)
all_perms = auth.fetch(api.permissions)
if roles is None or all_perms is None:
    st.stop()

by_resource: dict[str, dict[str, str]] = {}
for perm in all_perms:
    resource, _, action = perm.partition(":")
    by_resource.setdefault(resource, {})[action] = perm


def perm_for(resource: str, action: str) -> str | None:
    actions = by_resource.get(resource, {})
    fallback = {"run": "generate", "manage": "edit"}.get(action)
    return actions.get(action) or (actions.get(fallback) if fallback else None)


# A widget's own key can't be set after it renders, so actions queue the next selection here.
names = [r["name"] for r in roles]
pending = st.session_state.pop("_role_next", None)
if pending is not None or st.session_state.get("role_selected") not in names:
    st.session_state.role_selected = pending if pending in names else names[0]

left, right = st.columns([3, 9])
with left.container(border=True):
    st.markdown(f"##### :material/badge: Vai trò · {len(roles)}")
    selected = st.radio("Chọn vai trò", names, key="role_selected", label_visibility="collapsed",
                        format_func=lambda n: f"{n} · {'hệ thống' if next(r for r in roles if r['name'] == n)['system'] else 'tùy chỉnh'}")
    with st.form("create_role", border=False, clear_on_submit=True):
        new_name = st.text_input("Tên vai trò mới", max_chars=48)
        if st.form_submit_button("Tạo vai trò", width="stretch", icon=":material/add:") and new_name.strip():
            st.session_state._role_next = new_name.strip()
            ui.run_action(lambda: api.create_role(new_name.strip(), []), "Đã tạo vai trò tùy chỉnh.")

current = next((r for r in roles if r["name"] == selected), None)
if current is None:
    st.stop()
locked = current["system"]

with right.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container():
            st.markdown(f"##### :material/shield_person: {current['name']}")
            st.caption("Vai trò hệ thống · chỉ xem quyền" if locked else "Tùy chỉnh các quyền được cấp cho vai trò này.")
        if not locked:
            save = st.button("Lưu thay đổi", type="primary", icon=":material/save:")
            with st.popover("Xóa vai trò", icon=":material/delete:"):
                st.markdown(f"Xóa vai trò **{current['name']}**? Tài khoản đang dùng vai trò này có thể mất quyền.")
                if st.button("Xác nhận xóa", type="primary"):
                    st.session_state._role_next = names[0]
                    ui.run_action(lambda: api.delete_role(current["name"]), "Đã xóa vai trò.")
        else:
            save = False

    granted = set(current["permissions"])
    draft: set[str] = set()
    for group, resources in GROUPS.items():
        st.markdown(f"**{group}**")
        head = st.columns([3, 1, 1, 1, 1])
        head[0].caption("Chức năng")
        for col, (label, _) in zip(head[1:], CELLS):
            col.caption(label)
        for resource in resources:
            row = st.columns([3, 1, 1, 1, 1], vertical_alignment="center")
            row[0].markdown(f"{resource.replace('_', ' ').capitalize()}  \n:gray[`{resource}`]")
            for col, (label, action) in zip(row[1:], CELLS):
                perm = perm_for(resource, action)
                if not perm:
                    col.markdown(":gray[—]")
                    continue
                checked = col.checkbox(f"{resource} {label}", value=perm in granted, disabled=locked,
                                       key=f"perm::{current['name']}::{perm}", label_visibility="collapsed")
                if checked:
                    draft.add(perm)

    if save:
        # Keep permissions that exist on the role but are not shown in the matrix.
        shown = {perm_for(r, a) for rs in GROUPS.values() for r in rs for _, a in CELLS} - {None}
        final = sorted(draft | (granted - shown))
        ui.run_action(lambda: api.update_role(current["name"], final), "Đã lưu quyền cho vai trò.")
