"""Hành trình mua sắm — user flow by step position plus back-flow analysis."""
from collections import defaultdict

import pandas as pd
import streamlit as st

from lib import api, auth, ui

# Position of each event in the purchase path; a transition to a lower rank is a back-flow.
FUNNEL_RANK = {"page_view": 0, "view_category": 0, "search": 1, "view_product": 2,
               "add_to_cart": 3, "begin_checkout": 4, "purchase": 5}
EVENT_LABELS = {"page_view": "Vào trang", "view_category": "Xem danh mục", "search": "Tìm kiếm",
                "view_product": "Xem sản phẩm", "add_to_cart": "Thêm giỏ", "begin_checkout": "Thanh toán",
                "purchase": "Đặt hàng", "remove_from_cart": "Bỏ khỏi giỏ", "login": "Đăng nhập",
                "sign_up": "Đăng ký", "refund": "Hoàn tiền"}


def is_acyclic(links: list[dict]) -> bool:
    graph, indegree = defaultdict(list), defaultdict(int)
    for link in links:
        graph[link["source"]].append(link["target"])
        indegree[link["target"]] += 1
        indegree.setdefault(link["source"], 0)
    ready, seen = [n for n, d in indegree.items() if d == 0], 0
    while ready:
        node = ready.pop()
        seen += 1
        for nxt in graph[node]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
    return seen == len(indegree)


EVENT_COLORS = {"page_view": "#7b8db8", "view_category": "#8b6fe0", "search": "#3fb6d6",
                "view_product": "#4d6be4", "add_to_cart": "#e7a344", "begin_checkout": "#f07f4f",
                "purchase": "#20a989"}


def label(node: str) -> str:
    step, _, event = node.partition(" · ")
    return f"{step} · {EVENT_LABELS.get(event, event)}"


ui.header("Hành trình mua sắm",
          "Luồng hành động theo thứ tự bước trong phiên: khách đi đâu sau mỗi bước, và quay lại ở đâu.",
          eyebrow="MỘC MARKET / PHÂN TÍCH")

with st.container(horizontal=True, vertical_alignment="bottom"):
    depth = st.select_slider("Số bước hiển thị", options=list(range(3, 8)), value=5, width=320,
                             help="Chỉ xét các bước đầu của mỗi phiên; sự kiện lặp liên tiếp được gộp làm một.")
    top = st.select_slider("Số luồng lớn nhất", options=[20, 40, 60, 100], value=60, width=320)

steps = auth.fetch(api.journey_steps, depth, top)
pairs = auth.fetch(api.journey)
if steps is None or pairs is None:
    st.stop()
if not steps:
    st.info("Chưa có dữ liệu hành trình.", icon=":material/info:")
    st.stop()

# --- User flow (Sankey by step) --------------------------------------------------
with st.container(border=True):
    st.markdown("##### :material/route: Luồng người dùng theo bước")
    st.caption("Mỗi cột là một bước trong phiên (1 = sự kiện đầu tiên). Độ dày dải = số phiên đi qua.")
    if is_acyclic(steps):
        nodes = list(dict.fromkeys(n for l in steps for n in (l["source"], l["target"])))
        st.echarts_chart({
            "tooltip": {"trigger": "item"},
            "series": [{
                "type": "sankey", "left": 10, "right": 130, "top": 10, "bottom": 10,
                "nodeAlign": "left", "nodeGap": 10, "draggable": False,
                "data": [{"name": n, "label": {"formatter": label(n)},
                          "itemStyle": {"color": EVENT_COLORS.get(n.partition(" · ")[2], "#9aa6bf")}}
                         for n in nodes],
                "links": [{"source": l["source"], "target": l["target"], "value": l["count"]} for l in steps],
                "emphasis": {"focus": "adjacency"},
                "lineStyle": {"color": "gradient", "curveness": 0.5, "opacity": 0.35},
            }],
        }, height=560, alt=f"Luồng người dùng qua {depth} bước đầu của phiên")
    else:
        st.warning("Dữ liệu luồng có vòng lặp nên không vẽ được dạng Sankey; xem các bảng bên dưới.",
                   icon=":material/warning:")

# --- Back-flows ---------------------------------------------------------------------
df = pd.DataFrame(pairs)
df["source_vi"] = df["source"].map(lambda e: EVENT_LABELS.get(e, e))
df["target_vi"] = df["target"].map(lambda e: EVENT_LABELS.get(e, e))
df["src_rank"] = df["source"].map(FUNNEL_RANK)
df["dst_rank"] = df["target"].map(FUNNEL_RANK)
back = df[df["dst_rank"] < df["src_rank"]].sort_values("count", ascending=False)
forward_total = int(df.loc[df["dst_rank"] >= df["src_rank"], "count"].sum())
back_total = int(back["count"].sum())

left, right = st.columns([5, 7])
with left.container(border=True, height="stretch"):
    st.markdown("##### :material/u_turn_left: Luồng quay lại")
    st.caption("Khách lùi về bước trước trong hành trình mua — dấu hiệu do dự hoặc so sánh.")
    st.metric("Tỷ lệ chuyển tiếp quay lại", f"{back_total / max(back_total + forward_total, 1):.1%}",
              help=f"{back_total:,} / {back_total + forward_total:,} lượt chuyển tiếp trong top luồng".replace(",", "."))
    if not back.empty:
        top_back = back.iloc[0]
        st.markdown(f"Nhiều nhất: **{EVENT_LABELS.get(top_back['source'], top_back['source'])} → "
                    f"{EVENT_LABELS.get(top_back['target'], top_back['target'])}** "
                    f"({int(top_back['count']):,} lượt)".replace(",", "."))

with right.container(border=True, height="stretch"):
    st.dataframe(
        back[["source_vi", "target_vi", "count"]], hide_index=True,
        column_config={"source_vi": "Từ", "target_vi": "Quay về",
                       "count": st.column_config.ProgressColumn(
                           "Số lượt", format="localized", min_value=0,
                           max_value=int(back["count"].max()) if not back.empty else 1)},
        alt="Các luồng khách quay lại bước trước",
    )

with st.expander("Bảng chuyển tiếp giữa các sự kiện", icon=":material/table_rows:"):
    st.dataframe(
        df.sort_values("count", ascending=False)[["source_vi", "target_vi", "count"]], hide_index=True,
        column_config={"source_vi": "Từ", "target_vi": "Đến",
                       "count": st.column_config.NumberColumn("Số lần", format="localized")},
        alt="Các cặp sự kiện liên tiếp và số lần xảy ra",
    )
