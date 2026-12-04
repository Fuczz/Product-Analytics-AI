"""Cảnh báo thương mại — port of AlertsPage."""
import pandas as pd
import streamlit as st

from lib import api, auth, ui

with st.container(horizontal=True, vertical_alignment="bottom"):
    with st.container():
        ui.header("Cảnh báo thương mại",
                  "Phát hiện sụt giảm bất thường về khách truy cập, xem sản phẩm, thêm giỏ và đặt hàng.",
                  eyebrow="MỘC MARKET / PHÂN TÍCH")
    if auth.can("alerts:run") and st.button("Kiểm tra ngay", icon=":material/radar:", type="primary"):
        with st.spinner("Đang so sánh với baseline 14 ngày…"):
            result = ui.run_action(api.check_alerts, "Đã chạy kiểm tra cảnh báo.", rerun=False)
        if result is not None:
            found = len(result.get("triggered", []))
            st.session_state[ui.FLASH_KEY] = (f"Phát hiện {found} cảnh báo mới." if found
                                              else "Không có biến động bất thường.")
            st.rerun()

alerts = auth.fetch(api.alerts)
if alerts is None:
    st.stop()
if not alerts:
    st.success("Chưa có cảnh báo nào.", icon=":material/check_circle:")
    st.stop()

df = pd.DataFrame(alerts)
df["mức độ"] = df["zscore"].abs().map(lambda z: ["Nghiêm trọng" if z > 3 else "Cảnh báo"])
with st.container(border=True):
    st.markdown(f"##### :material/notifications: {len(df)} cảnh báo gần đây")
    st.dataframe(
        df[["created_at", "mức độ", "metric", "day", "value", "baseline", "zscore", "message"]],
        hide_index=True,
        column_config={
            "created_at": st.column_config.DatetimeColumn("Thời gian", format="DD/MM/YYYY HH:mm"),
            "mức độ": st.column_config.MultiselectColumn(
                "Mức độ", options=["Nghiêm trọng", "Cảnh báo"], color=["red", "orange"]),
            "metric": "Chỉ số", "day": "Ngày",
            "value": st.column_config.NumberColumn("Giá trị", format="localized"),
            "baseline": st.column_config.NumberColumn("Baseline", format="%.1f"),
            "zscore": st.column_config.NumberColumn("Z-score", format="%.2f"),
            "message": st.column_config.TextColumn("Thông điệp", width="large"),
        },
        alt="Danh sách cảnh báo bất thường",
    )
