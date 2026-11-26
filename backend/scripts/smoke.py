"""End-to-end smoke checks for the current local compose stack.

Run from the API container: `python -m scripts.smoke`.
All buyer records, orders, stock changes, and tracking events created here are removed.
An admin login audit entry is intentionally retained as a genuine audit record.
"""
from __future__ import annotations

import os
import secrets
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from app.db import engine


BASE_URL = os.getenv("SMOKE_BASE_URL", "http://127.0.0.1:8000")
EMAIL = f"smoke-{secrets.token_hex(6)}@example.test"
PASSWORD = "SmokePass123!"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}", flush=True)


def cleanup(email: str, anonymous_id: str | None, session_id: str | None) -> None:
    with engine.begin() as conn:
        customer_id = conn.execute(
            text("SELECT customer_id::text FROM commerce.customers WHERE email=:email"), {"email": email}
        ).scalar()
        if customer_id:
            conn.execute(text("""UPDATE commerce.products p
              SET stock=p.stock+usage.quantity,updated_at=now()
              FROM (SELECT i.product_id,sum(i.quantity)::int AS quantity
                    FROM commerce.order_items i JOIN commerce.orders o USING(order_id)
                    WHERE o.customer_id=:customer AND i.product_id IS NOT NULL GROUP BY i.product_id) usage
              WHERE p.product_id=usage.product_id"""), {"customer": customer_id})
            conn.execute(text("DELETE FROM commerce.orders WHERE customer_id=:customer"), {"customer": customer_id})
            conn.execute(text("DELETE FROM commerce.carts WHERE customer_id=:customer OR owner_key=:owner"),
                         {"customer": customer_id, "owner": f"customer:{customer_id}"})
        if anonymous_id:
            conn.execute(text("DELETE FROM analytics.events WHERE anonymous_id=:id OR session_id=:session"),
                         {"id": anonymous_id, "session": session_id})
            conn.execute(text("DELETE FROM commerce.carts WHERE owner_key=:owner"),
                         {"owner": f"anon:{anonymous_id}"})
            conn.execute(text("DELETE FROM analytics.sessions WHERE anonymous_id=:id"), {"id": anonymous_id})
            conn.execute(text("DELETE FROM analytics.identities WHERE anonymous_id=:id"), {"id": anonymous_id})
        if customer_id:
            conn.execute(text("DELETE FROM commerce.customers WHERE customer_id=:customer"),
                         {"customer": customer_id})


def run() -> None:
    anonymous_id = session_id = None
    with engine.connect() as conn:
        product = conn.execute(text("""SELECT product_id::text,slug,name FROM commerce.products
          WHERE active AND stock>0 ORDER BY created_at LIMIT 1""")).first()
    check(product is not None, "Có sản phẩm mẫu còn hàng trong PostgreSQL")
    product_id, slug, product_name = product

    try:
        with httpx.Client(base_url=BASE_URL, follow_redirects=True, timeout=30) as client:
            health = client.get("/health")
            check(health.status_code == 200 and health.json().get("ok") is True, "GET /health")

            home = client.get("/shop")
            check(home.status_code == 200 and "Mộc Market" in home.text, "GET /shop")
            anonymous_id = client.cookies.get("shop_visitor")
            session_id = client.cookies.get("shop_session")
            check(bool(anonymous_id and session_id), "Storefront assigns visitor and session cookies")

            searched = client.get("/shop", params={"q": f"smoke-{secrets.token_hex(4)}"})
            check(searched.status_code == 200, "GET /shop?q=…")

            detail = client.get(f"/shop/products/{slug}")
            check(detail.status_code == 200 and product_name in detail.text, "GET product detail")

            added = client.post(f"/shop/cart/add/{product_id}", data={"quantity": 1})
            check(added.status_code == 200 and product_name in added.text, "Add product to guest cart")

            registered = client.post("/shop/register", data={
                "email": EMAIL, "password": PASSWORD, "full_name": "Smoke Buyer", "phone": "0900000000",
            })
            check(registered.status_code == 200 and client.cookies.get("buyer_token"), "Buyer registration and login")
            cart = client.get("/shop/cart")
            check(cart.status_code == 200 and product_name in cart.text, "Guest cart merges after registration")

            logged_out = client.post("/shop/logout")
            check(logged_out.status_code == 200 and not client.cookies.get("buyer_token"), "Buyer logout")
            logged_in = client.post("/shop/login", data={
                "email": EMAIL, "password": PASSWORD, "next": "/shop/cart",
            })
            check(logged_in.status_code == 200 and client.cookies.get("buyer_token"), "Buyer login")

            checkout_page = client.get("/shop/checkout")
            check(checkout_page.status_code == 200 and "COD" in checkout_page.text,
                  "GET authenticated COD checkout")
            order_response = client.post("/shop/checkout", data={
                "shipping_name": "Smoke Buyer", "shipping_phone": "0900000000",
                "shipping_address": "123 Đường Kiểm Thử, TP. Hồ Chí Minh", "note": "",
            })
            check(order_response.status_code == 200 and "Đặt hàng thành công" in order_response.text,
                  "Place COD order and view confirmation")
            order_path = urlparse(str(order_response.url)).path
            order_id = order_path.rsplit("/", 1)[-1]
            order_detail = client.get(f"/shop/orders/{order_id}")
            orders = client.get("/shop/orders")
            check(order_detail.status_code == 200 and orders.status_code == 200,
                  "GET order detail and order list")

            login = client.post("/auth/login", json={"username": "admin", "password": "admin123"})
            check(login.status_code == 200, "Admin login")
            token = login.json()["token"]
            overview = client.get("/analytics/overview", headers={"Authorization": f"Bearer {token}"})
            check(overview.status_code == 200 and "totals" in overview.json(),
                  "Authorized analytics overview")

        with engine.connect() as conn:
            events = conn.execute(text("""SELECT event_name,properties FROM analytics.events
              WHERE session_id=:session"""), {"session": session_id}).all()
        recorded = {row[0] for row in events}
        for event_name in ("view_product", "add_to_cart", "purchase", "search"):
            check(event_name in recorded, f"Database contains {event_name} event for smoke session")
        check(any(row[0] == "search" and row[1].get("has_query") is True for row in events),
              "Search event stores the current has_query property")
    finally:
        cleanup(EMAIL, anonymous_id, session_id)
        print("CLEANUP: smoke buyer/order/stock/events removed; login audit retained", flush=True)


if __name__ == "__main__":
    run()
