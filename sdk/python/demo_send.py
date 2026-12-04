"""Send one shopper session through the SDK, then show how to find it in PostgreSQL.

Set ANALYTICS_HOST and ANALYTICS_WRITE_KEY (same value as WRITE_KEY in .env).
Purchase events must reference an existing order, so a purchase is only sent
when DEMO_ORDER_ID names a real commerce.orders.order_id.
"""
import os
import sys

from commerce_sdk import CommerceAnalytics

product_id = os.getenv("DEMO_PRODUCT_ID", "sdk-demo-product")
order_id = os.getenv("DEMO_ORDER_ID")

sdk = CommerceAnalytics()
steps = [
    ("page_view", {"page": "storefront", "source": "sdk_demo"}),
    ("search", {"query": "bình giữ nhiệt", "mode": "keyword", "result_count": 3}),
    ("view_product", {"product_id": product_id, "currency": "VND"}),
    ("add_to_cart", {"product_id": product_id, "quantity": 1, "currency": "VND"}),
    ("begin_checkout", {"currency": "VND"}),
]
if order_id:
    steps.append(("purchase", {"order_id": order_id, "value": 245000, "currency": "VND"}))
for event, props in steps:
    sdk.track(event, props, source="sdk_demo")
try:
    result = sdk.flush()
except Exception as exc:  # show the API's validation message instead of a bare traceback
    body = getattr(getattr(exc, "response", None), "text", "")
    sys.exit(f"Gửi event thất bại: {exc} {body}")

print(f"API trả về: {result}")
print(f"session_id = {sdk.session_id}")
print("Kiểm tra trong DB:")
print(f"  docker compose exec db psql -U analytics -d analytics -c \"SELECT event_name, ts "
      f"FROM analytics.events WHERE session_id='{sdk.session_id}' ORDER BY ts\"")
