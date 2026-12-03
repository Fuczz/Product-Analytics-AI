"""Nhật ký hoạt động — port of AuditPage."""
import pandas as pd
import streamlit as st

from lib import api, auth, ui

ui.header("Nhật ký hoạt động", "Theo dõi đăng nhập, thay đổi tài khoản và cập nhật quyền.")

logs = auth.fetch(api.audit_logs)
if logs is None:
    st.stop()
if not logs:
    st.info("Chưa có bản ghi nào.", icon=":material/info:")
    st.stop()

df = pd.DataFrame(logs)
df["created_at"] = pd.to_datetime(df["created_at"], errors="coerce", utc=True)

with st.container(horizontal=True, vertical_alignment="bottom"):
    actors = st.multiselect("Người thực hiện", sorted(df["actor"].dropna().unique()), placeholder="Tất cả")
    actions = st.multiselect("Hành động", sorted(df["action"].dropna().unique()), placeholder="Tất cả")
    failures_only = st.toggle("Chỉ lỗi / thất bại")

view = df
if actors:
    view = view[view["actor"].isin(actors)]
if actions:
    view = view[view["action"].isin(actions)]
if failures_only:
    view = view[view["result"].fillna("").str.lower() != "success"]

with st.container(border=True):
    st.caption(f"{len(view)} / {len(df)} bản ghi gần nhất")
    st.dataframe(
        view, hide_index=True,
        column_config={
            "created_at": st.column_config.DatetimeColumn("Thời gian", format="DD/MM/YYYY HH:mm:ss"),
            "actor": "Người thực hiện", "action": "Hành động", "target": "Đối tượng",
            "result": "Kết quả", "ip": "IP",
        },
        alt="Nhật ký hoạt động của nhân viên",
    )
