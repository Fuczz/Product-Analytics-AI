"""Cài đặt hệ thống — port of SettingsPage."""
import streamlit as st

from lib import api, auth, ui

ui.header("Cài đặt hệ thống", "Điều chỉnh tham số phân tích và vận hành cảnh báo.")

values = auth.fetch(api.settings)
if values is None:
    st.stop()

with st.container(border=True, width=620):
    st.markdown("##### :material/tune: Ngưỡng cảnh báo bất thường")
    st.caption("Một chỉ số bị gắn cảnh báo khi z-score so với 14 ngày trước thấp hơn ngưỡng "
               "**và** mức giảm vượt tỷ lệ tối thiểu.")
    with st.form("settings", border=False):
        z = st.number_input("Ngưỡng z-score cảnh báo", min_value=0.5, max_value=10.0, step=0.1,
                            value=abs(float(values.get("alert_zscore", 2))), format="%.1f")
        drop = st.number_input("Ngưỡng giảm tối thiểu (%)", min_value=1, max_value=100, step=1,
                               value=int(float(values.get("alert_drop_pct", 30))))
        if st.form_submit_button("Lưu cài đặt", type="primary", icon=":material/save:"):
            ui.run_action(lambda: api.save_settings({"alert_zscore": z, "alert_drop_pct": drop}),
                          "Đã lưu cài đặt.")
