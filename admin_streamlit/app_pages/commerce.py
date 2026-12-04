"""Quản lý cửa hàng — port of CommerceAdminPage.tsx."""
import streamlit as st

from lib import auth, ui
from lib.commerce_view import TABS

ui.header("Quản lý cửa hàng", "Quản trị catalog, nội dung khuyến mại, đánh giá và đơn hàng.",
          eyebrow="MỘC MARKET / VẬN HÀNH")

tabs = {key: (label, icon, render) for key, label, icon, perm, render in TABS if auth.can(perm)}
# segmented_control (not st.tabs) so only the visible tab calls the API on each rerun.
tab = st.segmented_control(
    "Khu vực quản lý", list(tabs), key="commerce_tab", default=next(iter(tabs)), required=True,
    format_func=lambda k: f"{tabs[k][1]} {tabs[k][0]}", label_visibility="collapsed",
)
tabs[tab][2]()
