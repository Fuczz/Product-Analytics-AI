"""Tracking hành vi — port of TrackingPage."""
import streamlit as st

from lib import ui

EVENTS = ["page_view", "view_category", "view_product", "search", "sign_up", "login",
          "add_to_cart", "remove_from_cart", "begin_checkout", "purchase", "refund"]

ui.header("Tracking hành vi",
          "Sự kiện từ website cửa hàng được ghi vào PostgreSQL để phân tích funnel và hành trình mua sắm.",
          eyebrow="MỘC MARKET / DỮ LIỆU & TÍCH HỢP")

left, right = st.columns([5, 7])
with left.container(border=True, height="stretch"):
    st.markdown("##### :material/bolt: Event được hỗ trợ")
    st.markdown(" ".join(f":blue-badge[{e}]" for e in EVENTS))
    st.caption("Cửa hàng ghi event trực tiếp phía server; không nhúng write key vào JavaScript trình duyệt.")

with right.container(border=True, height="stretch"):
    st.markdown("##### :material/data_object: Event payload")
    st.code("""POST /track
X-Write-Key: <write-key>

{
  "anonymous_id": "UUID",
  "session_id": "UUID",
  "event_name": "view_product",
  "properties": {"product_id": "UUID"}
}""", language="http")
    st.caption("Gửi nhiều event một lần qua `POST /track/batch`. Sự kiện đơn hàng thành công được tạo "
               "phía server sau khi checkout ghi đơn thành công.")
