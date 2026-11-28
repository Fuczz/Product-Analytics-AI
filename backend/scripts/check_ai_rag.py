"""Verify analytics generation uses only the local Ollama RAG endpoint."""
from __future__ import annotations

import json
import os

from app import ai


CTX = {
    "overview": {}, "days": 7,
    "funnel": [
        {"step": "page_view", "label": "Xem trang", "sessions": 100, "conv_from_prev": 1.0},
        {"step": "view_product", "label": "Xem sản phẩm", "sessions": 20, "conv_from_prev": .2},
        {"step": "add_to_cart", "label": "Thêm giỏ", "sessions": 5, "conv_from_prev": .25},
    ],
    "retention_week_1_avg": .3, "segments": [], "alerts": [],
    "search": {"total_searches": 0, "no_result_rate": 0, "click_rate": 0,
               "purchase_rate": 0, "by_mode": []},
}

GENERATED = {
    "summary": "Dữ liệu truy xuất cho thấy điểm rơi sau khi xem trang.",
    "bottleneck": {"from": "Xem trang", "to": "Xem sản phẩm", "step": "view_product",
                   "conv": .2, "sessions_lost": 80},
    "hypotheses": ["Có thể cần làm rõ liên kết tới sản phẩm."],
    "search_recommendation": None,
    "ab_brief": {"title": "Kiểm tra khám phá sản phẩm", "problem": "Tỷ lệ chuyển tiếp thấp.",
                  "hypothesis": "Liên kết sản phẩm chưa rõ.",
                  "variants": {"A": "Hiện tại", "B": "Làm rõ CTA"},
                  "primary_metric": "Tỷ lệ xem sản phẩm"},
}


class FakeResponse:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"message": {"content": json.dumps(GENERATED, ensure_ascii=False)}}


def main() -> None:
    previous_context = ai.context
    previous_post = ai.httpx.post
    old_url, old_model = os.environ.get("OLLAMA_BASE_URL"), os.environ.get("OLLAMA_MODEL")
    calls: list[str] = []
    try:
        ai.context = lambda days=30: CTX

        def mock_post(url: str, **kwargs):
            calls.append(url)
            assert kwargs["json"]["messages"][0]["role"] == "system"
            assert "dữ liệu" in kwargs["json"]["messages"][0]["content"].lower()
            return FakeResponse()

        ai.httpx.post = mock_post
        os.environ["OLLAMA_BASE_URL"] = "http://ollama:11434"
        os.environ["OLLAMA_MODEL"] = "test-local-model"
        result = ai.generate(days=7)
        assert result["source"] == "ollama_rag"
        assert result["bottleneck"]["sessions_lost"] == 80
        assert result["ab_brief"]["baseline"] == .2
        assert calls == ["http://ollama:11434/api/chat"]

        os.environ["OLLAMA_BASE_URL"] = "https://api.external.example"
        fallback = ai.generate(days=7)
        assert fallback["source"] == "rule-based"
        assert len(calls) == 1, "External host must be rejected without a request"
    finally:
        ai.context = previous_context
        ai.httpx.post = previous_post
        if old_url is None:
            os.environ.pop("OLLAMA_BASE_URL", None)
        else:
            os.environ["OLLAMA_BASE_URL"] = old_url
        if old_model is None:
            os.environ.pop("OLLAMA_MODEL", None)
        else:
            os.environ["OLLAMA_MODEL"] = old_model

    print("PASS: analytics RAG uses only the local Ollama endpoint")
    print("PASS: measured funnel values stay anchored to database calculations")
    print("PASS: non-local model hosts are rejected and rule fallback remains available")


if __name__ == "__main__":
    main()
