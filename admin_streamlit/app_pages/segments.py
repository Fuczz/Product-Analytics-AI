"""Phân nhóm khách hàng — port of SegmentsPage."""
import pandas as pd
import streamlit as st

from lib import api, auth, ui

ui.header("Phân nhóm khách hàng", "RFM/KMeans theo lần mua gần nhất, số đơn và doanh thu đã thanh toán.",
          eyebrow="MỘC MARKET / PHÂN TÍCH")

segments = auth.fetch(api.segments)
if segments is None:
    st.stop()
if not segments:
    st.info("Chưa có dữ liệu phân khúc.", icon=":material/info:")
    st.stop()

df = pd.DataFrame(segments)
left, right = st.columns([5, 7])
with left.container(border=True, height="stretch"):
    st.markdown("##### :material/donut_large: Tỷ trọng khách hàng")
    st.echarts_chart({
        "tooltip": {"trigger": "item", "formatter": "{b}: {c} khách ({d}%)"},
        "legend": {"bottom": 0, "type": "scroll"},
        "series": [{"type": "pie", "radius": ["42%", "72%"], "center": ["50%", "45%"],
                    "itemStyle": {"borderRadius": 6, "borderWidth": 2},
                    "data": [{"name": s["segment"], "value": s["customers"]} for s in segments]}],
    }, height=370, alt="Tỷ lệ khách hàng theo phân khúc")

with right.container(border=True, height="stretch"):
    st.markdown("##### :material/table_chart: Hồ sơ trung bình từng phân khúc")
    cols = [c for c in ["segment", "customers", "pct", "avg_recency_days", "avg_orders", "avg_revenue"] if c in df]
    st.dataframe(
        df[cols], hide_index=True,
        column_config={
            "segment": "Phân khúc",
            "customers": st.column_config.NumberColumn("Khách hàng", format="localized"),
            "pct": st.column_config.ProgressColumn("Tỷ lệ", format="percent", min_value=0, max_value=1),
            "avg_recency_days": st.column_config.NumberColumn("Ngày từ lần mua cuối", format="%.0f"),
            "avg_orders": st.column_config.NumberColumn("Đơn TB", format="%.1f"),
            "avg_revenue": st.column_config.NumberColumn("Doanh thu TB (₫)", format="localized"),
        },
        alt="Bảng phân khúc khách hàng",
    )
