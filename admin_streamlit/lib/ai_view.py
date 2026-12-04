"""Shared UI for AI Insight and Brief A/B (port of AIPage)."""
from __future__ import annotations

import json

import streamlit as st

from . import api, auth, ui

STEPS = {"": "Tự chọn điểm nghẽn", "view_product": "Xem sản phẩm", "add_to_cart": "Thêm vào giỏ",
         "begin_checkout": "Bắt đầu thanh toán", "purchase": "Đặt hàng"}
SOURCES = {"gemini_rag": "Gemini", "ollama_rag": "Ollama", "rule-based": "Rule-based"}


def _vn(value: float, digits: int = 1) -> str:
    return f"{value:,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _pct(value: float, digits: int = 1) -> str:
    return _vn(value * 100, digits) + "%"


def _int(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _generate(brief_only: bool, days: int, step: str, mde: float) -> dict | None:
    try:
        with st.spinner("Đang truy xuất dữ liệu và tạo nội dung…"):
            return (api.brief if brief_only else api.insight)(days, step or None, mde)
    except api.AuthExpired:
        auth.clear()
        st.rerun()
    except api.ApiError as exc:
        st.error(str(exc), icon=":material/error:")
    return None


def _source_badge(result: dict) -> None:
    source = str(result.get("source", ""))
    llm = source in ("gemini_rag", "ollama_rag")
    label = f"Nguồn: {SOURCES.get(source, source)}"
    if result.get("model"):
        label += f" · {result['model']}"
    if result.get("cached"):
        label += " · cache"
    st.badge(label, icon=":material/smart_toy:" if llm else ":material/rule:", color="violet" if llm else "gray")


def _bullets(items) -> None:
    if items:
        st.markdown("\n".join(f"- {item}" for item in items))
    else:
        st.caption("—")


def _caveats(items) -> None:
    if items:
        st.warning("\n".join(f"- {item}" for item in items), icon=":material/data_alert:", title="Lưu ý dữ liệu")


def _launch_status(brief: dict) -> None:
    """Show whether the experiment may start, before the details (API field launch_status)."""
    status = brief.get("launch_status")
    if status == "blocked":
        st.error(brief.get("data_quality_warning") or "Dữ liệu chưa đủ tin cậy để chạy thử nghiệm.",
                 icon=":material/block:", title="Chưa nên chạy thử nghiệm")
    elif status == "review_before_launch":
        st.info(f"Kế hoạch tham khảo. Trước khi chạy cần thống nhất đơn vị phân bổ "
                f"({brief.get('randomization_unit', 'visitor/customer')}) với đơn vị đo "
                f"({brief.get('measurement_unit', 'session')}).",
                icon=":material/fact_check:", title="Cần rà soát trước khi chạy")


def _render_brief(result: dict) -> None:
    brief = result.get("ab_brief")
    if not brief:
        st.info("Chưa đủ dữ liệu hành vi để tạo brief.", icon=":material/info:")
        return
    st.subheader(brief.get("title", "Brief A/B"))
    _launch_status(brief)
    left, right = st.columns(2)
    with left:
        st.markdown(f"**Vấn đề**  \n{brief.get('problem', '—')}")
    with right:
        st.markdown(f"**Giả thuyết**  \n{brief.get('hypothesis', '—')}")

    st.markdown("**Biến thể**")
    variants = brief.get("variants") or {}
    st.table([{"Nhóm": name, "Trải nghiệm": desc} for name, desc in variants.items()], hide_index=True)

    primary, secondary, guard = st.columns(3)
    with primary:
        st.markdown(f"**Chỉ số chính**  \n{brief.get('primary_metric', '—')}")
    with secondary:
        st.markdown("**Chỉ số phụ**")
        _bullets(brief.get("secondary_metrics"))
    with guard:
        st.markdown("**Chỉ số bảo vệ**")
        _bullets(brief.get("guardrail_metrics"))

    st.markdown("**Cỡ mẫu và thời gian**")
    with st.container(horizontal=True):
        baseline = brief["baseline"]
        planning = brief.get("planning_baseline", baseline)
        st.metric("Baseline", _pct(baseline, 2 if baseline < .01 else 1), border=True,
                  help=(f"Cỡ mẫu tính với baseline {_pct(planning)} (giới hạn 1–98%)"
                        if abs(planning - baseline) > 1e-9 else None))
        st.metric("MDE", f"+{_pct(brief['mde_relative'], 0)}", border=True,
                  help=f"{_vn(brief['mde_abs'] * 100)} điểm % tuyệt đối (sàn 2 điểm %)")
        st.metric("Mẫu mỗi nhóm", _int(brief["sample_per_group"]), border=True,
                  help=f"Tổng {_int(brief['total_sample'])} phiên")
        st.metric("Thời gian", f"{brief['duration_days']} ngày", border=True,
                  help=f"Lưu lượng hiện tại cần {brief['days_needed']} ngày; làm tròn lên theo tuần, tối thiểu 14 ngày")
    a = brief.get("assumptions") or {}
    st.caption(f"Nhóm mục tiêu: {brief.get('target_segment', '—')}. Giả định: α = {a.get('alpha')}, "
               f"power = {a.get('power')}; {a.get('test', '')}; {a.get('formula', '')}. {a.get('traffic', '')}.")
    st.markdown(f"**Tiêu chí thành công**  \n{brief.get('success_criteria', '—')}")
    st.markdown("**Rủi ro**")
    _bullets(brief.get("risks"))
    _caveats(result.get("data_caveats"))

    with st.container(horizontal=True):
        st.download_button("Tải brief JSON", data=json.dumps(brief, ensure_ascii=False, indent=2),
                           file_name="commerce-ab-brief.json", mime="application/json",
                           icon=":material/download:", on_click="ignore")
        st.download_button("Tải Markdown", data=result.get("markdown", ""), file_name="commerce-ab-brief.md",
                           mime="text/markdown", icon=":material/description:", on_click="ignore")


def render(*, brief_only: bool) -> None:
    days: int = st.session_state.get("days", 30)
    if brief_only:
        ui.header("Brief A/B", "Tạo đề xuất thử nghiệm từ điểm nghẽn trong hành trình mua hàng.",
                  eyebrow=f"MỘC MARKET / AI & THỬ NGHIỆM / {days} NGÀY")
    else:
        ui.header("AI Insight", "Tóm tắt hành vi khách hàng, điểm nghẽn mua sắm và giả thuyết cải thiện.",
                  eyebrow=f"MỘC MARKET / AI & THỬ NGHIỆM / {days} NGÀY")

    key = "brief_result" if brief_only else "insight_result"
    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="bottom"):
            step = st.selectbox("Bước cần tối ưu", list(STEPS), format_func=STEPS.get, width=240,
                                key=f"{key}_step")
            mde = st.number_input("MDE tương đối (%)", min_value=1, max_value=100, value=10, step=1, width=170,
                                  key=f"{key}_mde",
                                  help="Mức cải thiện tối thiểu muốn phát hiện, theo % của baseline. "
                                       "Sàn 2 điểm % tuyệt đối.")
            if st.button("Sinh brief A/B" if brief_only else "Tạo insight", type="primary",
                         icon=":material/auto_awesome:"):
                st.session_state[key] = _generate(brief_only, days, step, mde / 100)
        st.caption("Số liệu luôn tính từ PostgreSQL. Gemini (nếu cấu hình) chỉ viết lại câu chữ; "
                   "mọi con số được đối chiếu với dữ liệu, sai lệch sẽ bị loại.")

    result = st.session_state.get(key)
    if not result:
        return
    with st.container(border=True):
        _source_badge(result)
        if brief_only:
            _render_brief(result)
            return
        st.subheader("Điểm nghẽn")
        st.markdown(result.get("summary", "—"))
        bottleneck = result.get("bottleneck")
        if bottleneck:
            with st.container(horizontal=True):
                st.metric("Chuyển tiếp", _pct(bottleneck["conv"]), border=True,
                          help=f"{bottleneck['from']} → {bottleneck['to']}")
                st.metric("Phiên không đi tiếp", _int(bottleneck["sessions_lost"]), border=True)
        if result.get("hypotheses"):
            st.subheader("Giả thuyết")
            _bullets(result["hypotheses"])
        if result.get("search_recommendation"):
            st.info(result["search_recommendation"], icon=":material/search:", title="Tìm kiếm")
        _caveats(result.get("data_caveats"))
