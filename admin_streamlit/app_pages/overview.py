"""Tổng quan thương mại — port of dashboard/src/pages/Dashboard.tsx."""
import pandas as pd
import streamlit as st

from lib import api, auth
from lib.fmt import money, number

days: int = st.session_state.get("days", 30)

overview = auth.fetch(api.overview, days)
daily = pd.DataFrame(overview["daily"]) if overview else pd.DataFrame()

# --- Header -----------------------------------------------------------------
with st.container(horizontal=True, vertical_alignment="bottom"):
    with st.container(gap="xsmall"):
        st.badge(f"{days} ngày gần nhất", icon=":material/calendar_month:", color="blue")
        st.title("Tổng quan thương mại")
        st.caption("Doanh thu, đơn hàng và hành trình mua sắm của khách hàng Mộc Market.")
    if not daily.empty:
        st.download_button(
            "Xuất CSV", icon=":material/download:", file_name="commerce-analytics.csv", mime="text/csv",
            on_click="ignore",
            data=daily[["day", "dau", "events", "product_views", "add_to_cart", "purchases"]]
            .rename(columns={"dau": "visitors"}).to_csv(index=False),
        )

# --- KPI row (sparklines from the daily series) -------------------------------
if overview:
    totals = overview["totals"]
    series = (lambda col: daily[col].tolist()) if not daily.empty else (lambda col: None)
    with st.container(horizontal=True):
        st.metric("Doanh thu đã thanh toán", money(totals["revenue"]), border=True, height="stretch",
                  help="Tổng thanh toán thành công trong khoảng thời gian chọn",
                  chart_data=series("purchases"), chart_type="area")
        st.metric("Đơn hàng", number(totals["orders"]), border=True, height="stretch",
                  help="Đơn chưa bị hủy · biểu đồ: sự kiện purchase theo ngày",
                  chart_data=series("purchases"), chart_type="bar")
        st.metric("Khách truy cập", number(totals["active_users"]), border=True, height="stretch",
                  help="Khách/thiết bị có ít nhất một sự kiện",
                  chart_data=series("dau"), chart_type="line")
        st.metric("Phiên truy cập", number(totals["sessions"]), border=True, height="stretch",
                  help=f"{number(totals['events'])} sự kiện được ghi nhận",
                  chart_data=series("events"), chart_type="line")


def card_header(title: str, subtitle: str, icon: str) -> None:
    st.markdown(f"##### {icon} {title}")
    st.caption(subtitle)


# --- Activity + segments --------------------------------------------------------
left, right = st.columns([2, 1])
with left.container(border=True, height="stretch"):
    card_header("Hành vi mua sắm theo ngày", "Lượt xem sản phẩm, thêm giỏ và đặt hàng", ":material/show_chart:")
    if daily.empty:
        st.info("Chưa có dữ liệu trong khoảng thời gian này.", icon=":material/info:")
    else:
        st.echarts_chart({
            "tooltip": {"trigger": "axis"},
            "legend": {"top": 0},
            "grid": {"left": 8, "right": 8, "top": 36, "bottom": 8, "containLabel": True},
            "xAxis": {"type": "category", "boundaryGap": False,
                      "data": daily["day"].astype(str).tolist(), "axisLabel": {"hideOverlap": True}},
            "yAxis": {"type": "value"},
            "series": [
                {"name": "Xem sản phẩm", "type": "line", "smooth": True, "showSymbol": False,
                 "areaStyle": {"opacity": 0.12}, "data": daily["product_views"].tolist()},
                {"name": "Thêm giỏ", "type": "line", "smooth": True, "showSymbol": False,
                 "data": daily["add_to_cart"].tolist()},
                {"name": "Đặt hàng", "type": "line", "smooth": True, "showSymbol": False,
                 "data": daily["purchases"].tolist()},
            ],
        }, height=300, alt="Lượt xem sản phẩm, thêm giỏ và đặt hàng theo ngày")

with right.container(border=True, height="stretch"):
    card_header("Phân khúc khách hàng", "RFM · KMeans", ":material/donut_large:")
    segments = auth.fetch(api.segments)
    if segments:
        st.echarts_chart({
            "tooltip": {"trigger": "item", "formatter": "{b}: {c} khách ({d}%)"},
            "legend": {"bottom": 0, "type": "scroll"},
            "series": [{"type": "pie", "radius": ["48%", "72%"], "center": ["50%", "45%"],
                        "itemStyle": {"borderRadius": 6, "borderWidth": 2},
                        "label": {"show": False},
                        "data": [{"name": s["segment"], "value": s["customers"]} for s in segments]}],
        }, height=300, alt="Tỷ lệ khách hàng theo phân khúc RFM")
    elif segments is not None:
        st.info("Chưa có dữ liệu phân khúc.", icon=":material/info:")

# --- Funnel + alerts --------------------------------------------------------------
show_alerts = auth.can("alerts:view")
left, right = st.columns([7, 5]) if show_alerts else (st.container(), None)
with left.container(border=True, height="stretch"):
    card_header("Funnel mua hàng", "Số phiên qua từng bước — tìm nơi khách rời đi", ":material/filter_alt:")
    funnel = auth.fetch(api.funnel, days)
    if funnel:
        st.echarts_chart({
            "tooltip": {"trigger": "item", "formatter": "{b}: {c} phiên"},
            "series": [{
                "type": "funnel", "left": "6%", "top": 10, "bottom": 10, "width": "88%",
                "sort": "descending", "gap": 6, "minSize": "18%",
                "label": {"show": True, "position": "inside", "formatter": "{b} · {c}", "color": "#fff"},
                "itemStyle": {"borderWidth": 0},
                "data": [{"name": s["label"], "value": s["sessions"]} for s in funnel],
            }],
        }, height=320, alt="Số phiên qua từng bước của funnel mua hàng")
        start = funnel[0]["sessions"] or 1
        st.caption(f"Tỷ lệ chuyển đổi toàn funnel: **{funnel[-1]['sessions'] / start:.1%}**")
    elif funnel is not None:
        st.info("Chưa có dữ liệu funnel.", icon=":material/info:")

if right is not None:
    with right.container(border=True, height="stretch"):
        card_header("Cảnh báo gần đây", "Sụt giảm bất thường về lưu lượng và chuyển đổi",
                    ":material/notifications:")
        alerts = auth.fetch(api.alerts)
        if alerts:
            for a in alerts[:5]:
                severe = abs(a["zscore"]) > 3
                with st.container(border=True, gap="xsmall"):
                    with st.container(horizontal=True, vertical_alignment="center"):
                        st.markdown(f"**{a['metric'].replace('_', ' ').capitalize()} giảm**")
                        st.badge(f"z = {a['zscore']}", color="red" if severe else "orange")
                    st.caption(f"{a['day']} · {a['message']}")
        elif alerts is not None:
            st.success("Không có cảnh báo nào.", icon=":material/check_circle:")
