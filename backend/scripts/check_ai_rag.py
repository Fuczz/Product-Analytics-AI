"""Offline checks for AI insights / A/B briefs. No network: every HTTP call is mocked.

Run in the API container:  docker compose exec api python -m scripts.check_ai_rag
"""
from __future__ import annotations

import copy
import json
import os

import pandas as pd

from app import ai, llm
from app import analytics as an

CTX = {
    "overview": {"events": 1000, "sessions": 400}, "days": 7,
    "funnel": [
        {"step": "page_view", "label": "Xem trang", "sessions": 1000, "conv_from_prev": 1.0},
        {"step": "view_product", "label": "Xem sản phẩm", "sessions": 700, "conv_from_prev": .7},
        {"step": "add_to_cart", "label": "Thêm giỏ", "sessions": 350, "conv_from_prev": .5},
        {"step": "begin_checkout", "label": "Thanh toán", "sessions": 220, "conv_from_prev": .6286},
    ],
    "devices": [{"device": "mobile", "sessions": 660, "share": .66, "purchase_rate": .1},
                {"device": "desktop", "sessions": 340, "share": .34, "purchase_rate": .12}],
    "retention_week_1_avg": .3, "segments": [], "alerts": [],
    "search": {"total_searches": 0, "no_result_rate": 0, "click_rate": 0, "purchase_rate": 0, "by_mode": []},
    "data_quality": {"funnel_order": {"sessions_checked": 900, "out_of_order": 0, "rate": 0.0},
                     "demo_sessions_excluded": 0, "exclude_demo": True},
    "data_caveats": [],
}

GENERATED = {
    "summary": ("Điểm nghẽn lớn nhất là Xem sản phẩm → Thêm giỏ với tỷ lệ 50,0%. "
                "Doanh thu sẽ tăng 37% nếu sửa ngay."),          # 37% is not in the data
    "hypotheses": ["Khách chưa thấy phí giao hàng trước khi thêm giỏ.",
                   "Có 12.345 phiên bị lỗi nút thêm giỏ."],      # 12.345 is not in the data
    "search_recommendation": "",
    "ab_brief": {"title": "Làm rõ phí giao hàng cạnh nút thêm giỏ",
                 "problem": "350 phiên không thêm giỏ sau khi xem sản phẩm trong 7 ngày.",
                 "hypothesis": "Hiện phí sớm giúp khách quyết định nhanh hơn.",
                 "variant_b": "Hiển thị phí giao hàng và ưu đãi ngay dưới nút thêm giỏ."},
}


class FakeResponse:
    def __init__(self, status: int = 200, payload: dict | None = None):
        self.status_code = status
        self._payload = payload if payload is not None else {
            "candidates": [{"content": {"parts": [{"text": json.dumps(GENERATED, ensure_ascii=False)}]}}]}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            request = llm.httpx.Request("POST", "https://example.test")
            raise llm.httpx.HTTPStatusError(f"status {self.status_code}", request=request,
                                            response=llm.httpx.Response(self.status_code, request=request))

    def json(self) -> dict:
        return self._payload


class Env:
    KEYS = ("LLM_PROVIDER", "AI_INSIGHT_PROVIDER", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_RETRIES",
            "OLLAMA_BASE_URL", "OLLAMA_MODEL")

    def __enter__(self):
        self.saved = {k: os.environ.get(k) for k in self.KEYS}
        for k in self.KEYS:
            os.environ.pop(k, None)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def check_experiment_maths() -> None:
    base10 = ai._rule_based(CTX, None, .10)["ab_brief"]
    base20 = ai._rule_based(CTX, None, .20)["ab_brief"]
    assert base10["baseline"] == .5 and base10["mde_abs"] == .05
    assert base20["mde_abs"] == .1 and base20["sample_per_group"] < base10["sample_per_group"]
    for brief in (base10, base20):
        assert brief["duration_days"] % 7 == 0 and brief["duration_days"] >= 14, brief["duration_days"]
        assert brief["duration_days"] >= brief["days_needed"]
    assert "5,0 điểm phần trăm" in base10["success_criteria"], base10["success_criteria"]
    assert "10,0 điểm phần trăm" in base20["success_criteria"]
    low = copy.deepcopy(CTX)
    low["funnel"][2]["conv_from_prev"] = .1
    assert ai._rule_based(low, "add_to_cart", .10)["ab_brief"]["mde_abs"] == .02, "MDE floor is 2 points"
    assert base10["guardrail_metrics"] != ai._rule_based(CTX, "begin_checkout", .1)["ab_brief"]["guardrail_metrics"]
    assert any("remove_from_cart" in g for g in base10["guardrail_metrics"])
    assert base10["target_segment"].startswith("Phiên đã đến bước 'Xem sản phẩm'") and "mobile" in base10["target_segment"]
    assert base10["assumptions"]["alpha"] == .05 and base10["assumptions"]["power"] == .8
    print("PASS: MDE drives sample/duration; duration whole weeks ≥14; per-step guardrails; segment by step+device")


def check_numeric_validation() -> None:
    base = ai._rule_based(CTX, None, .1)
    allowed = ai.allowed_numbers(CTX, base)
    assert ai.numbers_ok("Tỷ lệ 50,0% và 350 phiên trong 7 ngày", allowed)
    assert ai.numbers_ok("Tỷ lệ 0,5 trên 1.000 phiên", allowed)
    assert not ai.numbers_ok("Tăng 37% doanh thu", allowed)
    merged, removed = ai.merge_generated(base, GENERATED, allowed)
    assert removed == 2, removed
    assert "37%" not in merged["summary"] and "50,0%" in merged["summary"]
    assert merged["hypotheses"] == [GENERATED["hypotheses"][0]]
    assert merged["bottleneck"] == base["bottleneck"]
    assert merged["ab_brief"]["sample_per_group"] == base["ab_brief"]["sample_per_group"]
    print("PASS: numbers not in the data are dropped sentence by sentence; metrics stay from SQL")


def check_gemini_structured_cache_and_fallbacks() -> None:
    calls: list[dict] = []
    responses: list[FakeResponse] = []
    original_post, original_sleep, original_context = llm.httpx.post, llm.time.sleep, ai.context

    def mock_post(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return responses.pop(0) if responses else FakeResponse()

    try:
        llm.httpx.post = mock_post
        llm.time.sleep = lambda _s: None
        ai.context = lambda days=30, exclude_demo=True: copy.deepcopy(CTX)
        with Env():
            os.environ.update({"LLM_PROVIDER": "none"})
            ai.clear_cache()
            assert ai.generate(7)["source"] == "rule-based" and not calls
            print("PASS: LLM_PROVIDER=none returns rule-based without any request")

            os.environ.update({"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "gemini-test",
                               "GEMINI_RETRIES": "1"})
            ai.clear_cache()
            result = ai.generate(7)
            assert result["source"] == "gemini_rag" and result["model"] == "gemini-test", result["source"]
            call = calls[-1]
            assert call["url"].endswith("/models/gemini-test:generateContent")
            assert call["headers"]["x-goog-api-key"] == "test-key"
            config = call["json"]["generationConfig"]
            assert config["responseMimeType"] == "application/json"
            assert config["responseJsonSchema"] == ai.OUTPUT_SCHEMA
            prompt = call["json"]["contents"][0]["parts"][0]["text"]
            assert "@" not in prompt and "top_queries" not in prompt and "test-key" not in prompt
            assert result["llm_numeric_removed"] == 2 and "37%" not in result["summary"]
            print("PASS: Gemini uses responseJsonSchema = OUTPUT_SCHEMA, key in header, aggregated prompt only")

            n = len(calls)
            again = ai.generate(7)
            assert again["cached"] and len(calls) == n, "second identical call must hit the cache"
            ai.generate(7, mde=.2)
            assert len(calls) == n + 1, "different MDE is a different cache key"
            print("PASS: results cached per (days, step, mde, context hash)")

            ai.clear_cache()
            responses[:] = [FakeResponse(503, {}), FakeResponse()]
            assert ai.generate(7)["source"] == "gemini_rag"
            ai.clear_cache()
            responses[:] = [FakeResponse(400, {}), FakeResponse()]
            assert ai.generate(7)["source"] == "gemini_rag"
            legacy = calls[-1]["json"]["generationConfig"]
            assert "responseSchema" in legacy and "responseJsonSchema" not in legacy
            assert "additionalProperties" not in json.dumps(legacy["responseSchema"])
            print("PASS: 503 is retried; 400 retries once with responseSchema")

            ai.clear_cache()
            responses[:] = [FakeResponse(401, {"error": {"message": "API key not valid"}})] * 3
            bad_key = ai.generate(7)
            assert bad_key["source"] == "rule-based" and bad_key["ab_brief"], "wrong key falls back, no 500"
            responses.clear()
            ai.clear_cache()
            responses[:] = [FakeResponse(200, {"candidates": [{"content": {"parts": [{"text": "không phải JSON"}]}}]})]
            assert ai.generate(7)["source"] == "rule-based"
            print("PASS: invalid key or malformed output falls back to rule-based")

            os.environ.update({"LLM_PROVIDER": "gemini"})
            os.environ.pop("GEMINI_API_KEY")
            ai.clear_cache()
            n = len(calls)
            assert ai.generate(7)["source"] == "rule-based" and len(calls) == n
            os.environ.update({"LLM_PROVIDER": "ollama", "OLLAMA_BASE_URL": "https://api.external.example"})
            ai.clear_cache()
            assert ai.generate(7)["source"] == "rule-based" and len(calls) == n
            print("PASS: missing key / non-local Ollama host send no request")
    finally:
        llm.httpx.post, llm.time.sleep, ai.context = original_post, original_sleep, original_context
        ai.clear_cache()


def check_data_quality_and_demo_exclusion() -> None:
    t = pd.Timestamp("2026-01-01", tz="UTC")
    pivot = pd.DataFrame({
        "page_view": [t, t, t],
        "view_product": [t + pd.Timedelta(seconds=30), t + pd.Timedelta(seconds=30), pd.NaT],
        "add_to_cart": [t + pd.Timedelta(seconds=90), pd.NaT, pd.NaT],
        "begin_checkout": [t + pd.Timedelta(seconds=200), t + pd.Timedelta(seconds=60), pd.NaT],
        "purchase": [t + pd.Timedelta(seconds=150), pd.NaT, pd.NaT],   # session 0: purchase before checkout
    }, index=["s0", "s1", "s2"])
    issues = an.funnel_order_issues(pivot)
    assert issues == {"sessions_checked": 2, "out_of_order": 1, "rate": .5}, issues
    ctx = copy.deepcopy(CTX)
    ctx["data_quality"] = {"funnel_order": issues, "demo_sessions_excluded": 42, "exclude_demo": True}
    caveats = ai.data_caveats(ctx)
    assert any("đảo thứ tự" in c for c in caveats) and any("42 phiên giả lập" in c for c in caveats)

    seen = {}
    originals = {name: getattr(an, name) for name in
                 ("overview", "retention", "search_insights", "segments", "funnel_with_quality",
                  "demo_session_count", "device_breakdown", "recent_alerts")}
    try:
        an.overview = lambda days: {"totals": {}}
        an.retention = lambda: {"matrix": []}
        an.search_insights = lambda days: {"total_searches": 5, "no_result_rate": 0, "click_rate": 0,
                                           "purchase_rate": 0, "by_mode": [], "top_queries": [{"query": "raw"}]}
        an.segments = lambda **kw: []
        an.funnel_with_quality = lambda days, exclude_demo=False: (seen.setdefault("funnel", exclude_demo), ([], issues))[1]
        an.demo_session_count = lambda days: 17
        an.device_breakdown = lambda days, exclude_demo=False: seen.setdefault("devices", exclude_demo) and []
        an.recent_alerts = lambda n: []
        built = ai.context(7)
        assert seen == {"funnel": True, "devices": True}, seen
        assert built["data_quality"]["demo_sessions_excluded"] == 17
        assert any("17 phiên giả lập" in c for c in built["data_caveats"])
        assert any("click kết quả tìm kiếm" in c for c in built["data_caveats"])
        assert "top_queries" not in built["search"], "raw search queries never reach the model"
        seen.clear()
        kept = ai.context(7, exclude_demo=False)
        assert seen == {"funnel": False, "devices": False} and kept["data_quality"]["demo_sessions_excluded"] == 0
    finally:
        for name, fn in originals.items():
            setattr(an, name, fn)
    print("PASS: out-of-order sessions detected (>1% caveat); demo sessions excluded from funnel/devices by default")


def main() -> None:
    check_experiment_maths()
    check_numeric_validation()
    check_gemini_structured_cache_and_fallbacks()
    check_data_quality_and_demo_exclusion()


if __name__ == "__main__":
    main()
