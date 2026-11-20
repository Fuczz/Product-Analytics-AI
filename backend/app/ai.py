"""Rule-based/LLM product analytics insights and A/B experiment briefs."""
import json
import math
import os

import httpx

from . import analytics as an

HYPOTHESES = {
    "view_product": ["Thông tin giá, tồn kho hoặc lợi ích sản phẩm chưa đủ rõ.", "Ảnh và mô tả chưa giúp khách hiểu sản phẩm phù hợp với nhu cầu."],
    "add_to_cart": ["Giá vận chuyển hoặc ưu đãi chưa xuất hiện đủ sớm.", "Nút thêm giỏ hàng khó thấy hoặc trải nghiệm trên điện thoại chưa thuận tiện."],
    "begin_checkout": ["Tổng phí chỉ xuất hiện muộn trong quy trình.", "Biểu mẫu thanh toán yêu cầu quá nhiều thông tin."],
    "purchase": ["Khách thiếu phương thức thanh toán phù hợp hoặc chưa tin cậy chính sách đổi trả.", "Lỗi hoặc bước xác nhận dài làm khách bỏ dở checkout."],
}
TREATMENT = {
    "view_product": "Thử bố cục nổi bật cho giá, lợi ích, tồn kho và chính sách đổi trả.",
    "add_to_cart": "Thử hiển thị phí giao hàng/ưu đãi cạnh nút thêm giỏ.",
    "begin_checkout": "Thử checkout một trang với ít trường bắt buộc hơn.",
    "purchase": "Thử làm rõ phương thức thanh toán, thời gian giao và chính sách đổi trả.",
}


def context(days: int = 30) -> dict:
    overview = an.overview(days)
    cohorts=an.retention()
    week_one=[row[1] for row in cohorts.get("matrix",[]) if len(row)>1 and row[1] is not None]
    return {"overview": overview["totals"], "funnel": an.funnel(days),
            "retention_week_1_avg":round(sum(week_one)/len(week_one),3) if week_one else None,
            "segments": an.segments(), "alerts": an.recent_alerts(3), "days": days}


def _rule_based(ctx: dict, step: str | None) -> dict:
    funnel = ctx["funnel"]
    if len(funnel) < 2:
        return {"summary": "Chưa đủ dữ liệu hành vi để xác định điểm nghẽn.", "bottleneck": None,
                "hypotheses": [], "ab_brief": None}
    pairs = list(zip(funnel[:-1], funnel[1:]))
    selected = next(((a,b) for a,b in pairs if b["step"] == step), None)
    previous, current = selected or min(pairs, key=lambda pair: pair[1]["conv_from_prev"])
    rate = max(float(current["conv_from_prev"]), .01)
    sample = math.ceil(16 * rate * (1-rate) / .05**2)
    daily = max(previous["sessions"] / max(ctx["days"],1),1)
    hypotheses = HYPOTHESES.get(current["step"], ["Cần thêm dữ liệu định tính từ khách hàng."])
    segments = ctx.get("segments", [])
    risk = next((segment for segment in segments if "kích hoạt lại" in segment["segment"].lower()),None)
    lost = previous["sessions"] - current["sessions"]
    return {"summary": f"Điểm nghẽn là '{previous['label']}' → '{current['label']}' ({rate:.0%} chuyển tiếp; {lost} phiên không đi tiếp).",
      "bottleneck": {"from":previous["label"],"to":current["label"],"step":current["step"],"conv":rate,"sessions_lost":lost},
      "hypotheses":hypotheses,
      "ab_brief":{"title":f"Tăng chuyển đổi '{previous['label']}' → '{current['label']}'",
        "problem":f"Tỷ lệ chuyển tiếp hiện tại {rate:.1%}; {lost} phiên không chuyển sang bước kế tiếp.",
        "hypothesis":hypotheses[0],"variants":{"A (đối chứng)":"Giữ nguyên trải nghiệm hiện tại",
          "B (thử nghiệm)":TREATMENT.get(current["step"],"Làm rõ lợi ích và lời kêu gọi hành động")},
        "primary_metric":f"Tỷ lệ {previous['label']} → {current['label']}",
        "guardrail_metrics":["Tỷ lệ hủy đơn","Giá trị đơn trung bình","Tỷ lệ hoàn/đổi"],
        "target_segment":risk["segment"] if risk else "Tất cả khách hàng",
        "baseline":rate,"mde_abs":.05,"sample_per_group":sample,
        "duration_days":math.ceil(2*sample/daily),
        "success_criteria":"Biến thể B cải thiện ít nhất 5 điểm phần trăm và không làm xấu chỉ số bảo vệ.",
        "owner_roles":["product","marketing"]}}


def _llm(prompt: str) -> dict | None:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    try:
        response = httpx.post("https://api.anthropic.com/v1/messages", timeout=60,
          headers={"x-api-key":key,"anthropic-version":"2023-06-01"},
          json={"model":os.getenv("LLM_MODEL","claude-sonnet-5-5"),"max_tokens":1800,
                "messages":[{"role":"user","content":prompt}]})
        response.raise_for_status()
        content = response.json()["content"][0]["text"]
        return json.loads(content[content.index("{"):content.rindex("}")+1])
    except Exception:
        return None


def generate(days: int = 30, step: str | None = None) -> dict:
    ctx = context(days)
    base = _rule_based(ctx, step)
    prompt = ("Bạn là product analyst cho cửa hàng thương mại điện tử. Chỉ phân tích dữ liệu JSON được cung cấp, "
      "không bịa số. Trả về duy nhất JSON cùng cấu trúc mẫu, bằng tiếng Việt.\n"
      f"DỮ LIỆU: {json.dumps(ctx,ensure_ascii=False,default=str)}\nMẪU: {json.dumps(base,ensure_ascii=False)}")
    generated = _llm(prompt) if base["bottleneck"] else None
    result = generated or base
    result["source"] = "llm" if generated else "rule-based"
    return result
