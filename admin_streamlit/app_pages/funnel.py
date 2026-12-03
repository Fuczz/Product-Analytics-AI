"""Funnel chuyển đổi — port of FunnelPage."""
import pandas as pd
import streamlit as st

from lib import api, auth, ui

days: int = st.session_state.get("days", 30)
ui.header("Funnel chuyển đổi", "Theo dõi phiên từ lúc vào cửa hàng đến khi đặt hàng thành công.",
          eyebrow=f"MỘC MARKET / PHÂN TÍCH / {days} NGÀY")

steps = auth.fetch(api.funnel, days)
if steps is None:
    st.stop()
if not steps:
    st.info("Chưa có dữ liệu funnel trong khoảng thời gian này.", icon=":material/info:")
    st.stop()

df = pd.DataFrame(steps)
with st.container(horizontal=True):
    st.metric("Phiên bắt đầu", f"{df['sessions'].iloc[0]:,}".replace(",", "."), border=True)
    st.metric("Phiên đặt hàng", f"{df['sessions'].iloc[-1]:,}".replace(",", "."), border=True)
    st.metric("Chuyển đổi toàn funnel", f"{df['conv_from_start'].iloc[-1]:.1%}", border=True)
    worst = df.iloc[1:].nsmallest(1, "conv_from_prev")
    if not worst.empty:
        st.metric("Bước rơi nhiều nhất", worst["label"].iloc[0], border=True,
                  help=f"Chỉ {worst['conv_from_prev'].iloc[0]:.1%} phiên đi tiếp từ bước trước")

with st.container(border=True):
    st.echarts_chart({
        "tooltip": {"trigger": "item", "formatter": "{b}: {c} phiên"},
        "series": [{
            "type": "funnel", "left": "10%", "top": 20, "bottom": 20, "width": "80%",
            "sort": "descending", "gap": 8, "minSize": "15%",
            "label": {"show": True, "position": "inside", "formatter": "{b} · {c}", "color": "#fff"},
            "data": [{"name": s["label"], "value": s["sessions"]} for s in steps],
        }],
    }, height=420, alt="Số phiên qua từng bước của funnel mua hàng")

    st.dataframe(
        df[["label", "sessions", "users", "conv_from_prev", "conv_from_start"]],
        hide_index=True,
        column_config={
            "label": "Bước",
            "sessions": st.column_config.NumberColumn("Phiên", format="localized"),
            "users": st.column_config.NumberColumn("Khách", format="localized"),
            "conv_from_prev": st.column_config.ProgressColumn("Từ bước trước", format="percent",
                                                              min_value=0, max_value=1),
            "conv_from_start": st.column_config.ProgressColumn("So với bắt đầu", format="percent",
                                                               min_value=0, max_value=1),
        },
        alt="Bảng số phiên và tỷ lệ chuyển đổi theo bước",
    )
