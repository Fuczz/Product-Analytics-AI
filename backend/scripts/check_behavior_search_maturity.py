"""Contract checks for mature lifecycle analytics and commerce intent search."""
from __future__ import annotations

from collections import Counter

from app.analytics import (BEHAVIOR_SEGMENTS, behavior_segments, behavior_segment_history,
                           capture_behavior_snapshot, search_insights)
from app.search import parse_commerce_intent, filter_ranked_products


def main() -> None:
    groups=behavior_segments(include_customers=True)
    members=[customer for group in groups for customer in group["customer_details"]]
    ids=[customer["customer_id"] for customer in members]
    assert len(ids)==len(set(ids)),"A customer must be assigned to exactly one lifecycle group"
    assert sum(group["customers"] for group in groups)==len(ids)
    assert {group["key"] for group in groups} <= set(BEHAVIOR_SEGMENTS)
    assert all(0<=row["churn_risk_score"]<=100 and 0<=row["purchase_intent_score"]<=100 for row in members)
    assert all(row["classification_reason"] and row["score_factors"] for row in members)

    clean,filters=parse_commerce_intent("túi như ảnh, màu đen, dưới 1 triệu")
    assert filters.get("max_price")==1_000_000 and filters.get("color")=="den"
    assert "mau" not in clean and "duoi" not in clean
    clean_category,category_filters=parse_commerce_intent("đồ trang sức dưới 500k")
    assert category_filters.get("category")=="womens-jewellery" and category_filters.get("max_price")==500_000
    assert clean_category=="",clean_category
    filtered=filter_ranked_products([
      {"product_id":"1","price":800_000,"stock":1,"name":"Túi đen","category":"Túi nữ"},
      {"product_id":"2","price":1_200_000,"stock":1,"name":"Túi đen","category":"Túi nữ"},
      {"product_id":"3","price":800_000,"stock":0,"name":"Túi đỏ","category":"Túi nữ"}],
      {"max_price":1_000_000,"in_stock":True,"color":"den"})
    assert [row["product_id"] for row in filtered]==["1"]

    snapshot=capture_behavior_snapshot()
    history=behavior_segment_history(90)
    insights=search_insights(30)
    assert snapshot["customers"]==len(ids)
    assert history["daily"] and "cohort_performance" in history and "transitions" in history
    assert {"add_to_cart_rate","purchase_rate"} <= set(insights)
    print(f"PASS: {len(ids)} customers have one explained lifecycle group and bounded scorecards")
    print(f"PASS: daily snapshot captured for {snapshot['snapshot_date']}; {len(history['transitions'])} transitions in window")
    print("PASS: Vietnamese category/color/price intent parsing and hard multimodal result filters")
    print("PASS: search click, add-to-cart, and paid-purchase outcome aggregates")


if __name__=="__main__":
    main()
