"""Safe runtime checks for tracking validation and staff permission boundaries."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import jwt
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import ai, search
from app.main import SECRET, WRITE_KEY, app, engine
from app.schemas import EventIn


def main() -> None:
    anonymous_id, session_id = str(uuid4()), str(uuid4())
    base = {"anonymous_id": anonymous_id, "session_id": session_id}
    for event_name, properties in (("search", {}), ("search", {"query": "  "}),
                                   ("purchase", {})):
        try:
            EventIn.model_validate({**base, "event_name": event_name, "properties": properties})
        except Exception:
            continue
        raise AssertionError(f"Invalid {event_name} event was accepted")

    before = None
    with engine.connect() as conn:
        before = conn.execute(text("SELECT count(*) FROM analytics.events")).scalar_one()
    client = TestClient(app)
    bad_purchase = {**base, "event_name": "purchase", "properties": {
        "order_id": str(uuid4()), "value": 12345}}
    response = client.post("/track", headers={"X-Write-Key": WRITE_KEY}, json=bad_purchase)
    assert response.status_code == 422, f"Unknown order should be rejected, got {response.status_code}"
    with engine.connect() as conn:
        after = conn.execute(text("SELECT count(*) FROM analytics.events")).scalar_one()
    assert after == before, "Rejected purchase unexpectedly wrote an event"
    cleaned_query, extracted_filters = search.parse_commerce_intent(
        "Bình giữ nhiệt inox giá bao nhiêu và còn hàng không?")
    assert extracted_filters.get("color") is None, (
        f"Negation 'không' was misread as a color: {extracted_filters}")

    expected = {
        "admin": {"overview": 200, "funnel": 200, "quality": 200, "users": 200, "orders": 200},
        "product": {"overview": 200, "funnel": 200, "quality": 200, "users": 403, "orders": 403},
        "marketing": {"overview": 200, "funnel": 200, "quality": 403, "users": 403, "orders": 403},
    }
    paths = {"overview": "/analytics/overview?days=7", "funnel": "/analytics/funnel?days=7",
             "quality": "/analytics/data-quality", "users": "/admin/users",
             "orders": "/commerce/admin/orders"}
    with engine.connect() as conn:
        usernames = {role: conn.execute(text("SELECT username FROM app_users WHERE role=:r AND active=TRUE LIMIT 1"),
                                        {"r": role}).scalar() for role in expected}
    assert all(usernames.values()), "A required active role account is missing"
    for role, rules in expected.items():
        token = jwt.encode({"sub": usernames[role], "role": role, "scope": "staff",
                            "exp": datetime.now(timezone.utc) + timedelta(minutes=5)}, SECRET, algorithm="HS256")
        for key, path in paths.items():
            response = client.get(path, headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == rules[key], (
                f"{role} {key}: expected {rules[key]}, got {response.status_code}")

    old_context, old_post = ai.context, ai.httpx.post
    old_provider, old_key = ai.os.environ.get("AI_INSIGHT_PROVIDER"), ai.os.environ.get("GEMINI_API_KEY")
    captured: list[dict] = []
    try:
        fixture_context = {"days": 7, "funnel": [
            {"step":"view_product", "label":"Xem sản phẩm", "sessions":1000,"conv_from_prev":1.0},
            {"step":"add_to_cart", "label":"Thêm giỏ", "sessions":100,"conv_from_prev":.1}],
            "search":{}, "tracking_quality":{"purchase_link_rate":.29}, "segments":[]}
        ai.context = lambda _days: fixture_context
        base = ai._rule_based(fixture_context, None)
        class GeminiResponse:
            def raise_for_status(self) -> None: return None
            @staticmethod
            def json() -> dict: return {"output_text": __import__("json").dumps(base, ensure_ascii=False)}
        def fake_gemini_post(url: str, **kwargs):
            captured.append({"url":url,"headers":kwargs["headers"],"json":kwargs["json"]})
            return GeminiResponse()
        ai.httpx.post = fake_gemini_post
        ai.os.environ["AI_INSIGHT_PROVIDER"] = "gemini"
        ai.os.environ["GEMINI_API_KEY"] = "test-key-not-a-real-secret"
        result = ai.generate(days=7)
        assert result["source"] == "gemini_rag"
        assert captured[0]["json"]["store"] is False
        assert captured[0]["headers"]["x-goog-api-key"] == "test-key-not-a-real-secret"
        assert result["ab_brief"]["confidence_level"] == .95 and result["ab_brief"]["statistical_power"] == .8
        assert result["ab_brief"]["duration_days"] >= 14
    finally:
        ai.context, ai.httpx.post = old_context, old_post
        if old_provider is None: ai.os.environ.pop("AI_INSIGHT_PROVIDER", None)
        else: ai.os.environ["AI_INSIGHT_PROVIDER"] = old_provider
        if old_key is None: ai.os.environ.pop("GEMINI_API_KEY", None)
        else: ai.os.environ["GEMINI_API_KEY"] = old_key
    print("PASS: search events require non-empty query; purchases require order_id")
    print("PASS: unknown purchase order rejected with no event write")
    print("PASS: product-search parser does not infer pink from 'không'")
    print("PASS: admin/product/marketing access matrix matches configured permissions")
    print("PASS: Gemini opt-in provider contract and realistic A/B brief fields")
    print(f"INFO: event count unchanged by rejected purchase ({before})")


if __name__ == "__main__":
    main()
