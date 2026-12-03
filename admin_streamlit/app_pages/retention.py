"""Retention & Cohort — port of RetentionPage."""
import streamlit as st

from lib import api, auth, ui

ui.header("Retention & Cohort", "Tỷ lệ khách truy cập quay lại theo tuần kể từ lần đầu vào cửa hàng.",
          eyebrow="MỘC MARKET / PHÂN TÍCH")

data = auth.fetch(api.retention)
if data is None:
    st.stop()
if not data.get("cohorts"):
    st.info("Chưa có cohort nào.", icon=":material/info:")
    st.stop()

cohorts, weeks, matrix, sizes = data["cohorts"], data["weeks"], data["matrix"], data.get("sizes", [])
# Cells that have not happened yet (None) are left out so they render blank.
cells = [[x, y, round(v * 100, 1)] for y, row in enumerate(matrix) for x, v in enumerate(row) if v is not None]
labels = [f"{c} · {sizes[i]} khách" if i < len(sizes) else c for i, c in enumerate(cohorts)]

with st.container(border=True):
    st.markdown("##### :material/grid_on: Ma trận quay lại (%)")
    st.caption("Hàng: tuần khách lần đầu truy cập · Cột: số tuần sau đó")
    st.echarts_chart({
        "tooltip": {"position": "top", "formatter": "Tuần {b}: {@[2]}%"},
        "grid": {"left": 10, "right": 10, "top": 10, "bottom": 50, "containLabel": True},
        "xAxis": {"type": "category", "data": [str(w) for w in weeks], "splitArea": {"show": True},
                  "name": "Tuần", "nameLocation": "middle", "nameGap": 28},
        "yAxis": {"type": "category", "data": labels, "inverse": True, "splitArea": {"show": True}},
        "visualMap": {"min": 0, "max": 100, "show": False,
                      "inRange": {"color": ["#eef2ff", "#7992ec", "#3152ca"]}},
        "series": [{"type": "heatmap", "data": cells,
                    "label": {"show": True, "formatter": "{@[2]}%", "fontSize": 11},
                    "itemStyle": {"borderColor": "rgba(255,255,255,.6)", "borderWidth": 2}}],
    }, height=max(340, len(cohorts) * 38 + 100), alt="Tỷ lệ quay lại theo cohort tuần")
