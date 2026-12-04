"""End-to-end smoke checks for the current local compose stack.

Run from the API container: `python -m scripts.smoke`.
All buyer records, orders, stock changes, and tracking events created here are removed.
An admin login audit entry is intentionally retained as a genuine audit record.
"""
from __future__ import annotations

import os
import json
import secrets
import time
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from app.db import engine
from app.store import _auth_key


BASE_URL = os.getenv("SMOKE_BASE_URL", "http://127.0.0.1:8000")
EMAIL = f"smoke-{secrets.token_hex(6)}@example.test"
PASSWORD = "SmokePass123!"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)
    print(f"PASS: {message}", flush=True)


def wait_for_embedding(product_id: str, timeout: float = 45.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with engine.connect() as conn:
            ready = conn.execute(text("""SELECT embedding IS NOT NULL AND embedding_source_hash IS NOT NULL
              FROM commerce.products WHERE product_id=:id"""), {"id": product_id}).scalar()
        if ready:
            return True
        time.sleep(0.5)
    return False


def cleanup(email: str, anonymous_id: str | None, session_id: str | None, search_query: str) -> None:
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM commerce.buyer_auth_attempts WHERE email_key=:email OR ip_key=:ip"),
                     {"email":_auth_key(email),"ip":_auth_key("127.0.0.1")})
        customer_id = conn.execute(
            text("SELECT customer_id::text FROM commerce.customers WHERE email=:email"), {"email": email}
        ).scalar()
        if customer_id:
            conn.execute(text("""UPDATE commerce.products p
              SET stock=p.stock+usage.quantity,updated_at=now()
              FROM (SELECT i.product_id,sum(i.quantity)::int AS quantity
                    FROM commerce.order_items i JOIN commerce.orders o USING(order_id)
                    WHERE o.customer_id=:customer AND o.status<>'cancelled' AND i.product_id IS NOT NULL GROUP BY i.product_id) usage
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
        # Search instrumentation can rotate a session cookie during auth redirects.
        # The unique random query gives cleanup a precise second key for this fixture.
        conn.execute(text("DELETE FROM analytics.events WHERE properties->>'query'=:query"),
                     {"query":search_query})
        if customer_id:
            conn.execute(text("DELETE FROM commerce.customers WHERE customer_id=:customer"),
                         {"customer": customer_id})


def check_admin_catalog(client: httpx.Client, token: str) -> None:
    suffix=secrets.token_hex(5)
    slug=f"smoke-category-{suffix}";brand_slug=f"smoke-brand-{suffix}"
    product_slug=f"smoke-product-{suffix}";coupon_code=f"SMOKE-{suffix.upper()}";banner_title=f"Smoke banner {suffix}"
    headers={"Authorization":f"Bearer {token}"}
    category_id=brand_id=product_id=coupon_id=banner_id=review_id=None
    try:
        for path in ("categories","brands","banners","coupons","reviews"):
            expected_permission="catalog:view" if path in {"categories","brands"} else ("promotions:view" if path in {"banners","coupons"} else "reviews:view")
            response=client.get(f"/commerce/admin/{path}",headers=headers)
            check(response.status_code==200,f"Admin can list commerce {path} ({expected_permission})")
        category=client.post("/commerce/admin/categories",headers=headers,json={"name":f"Smoke category {suffix}","slug":slug,"active":True})
        check(category.status_code==200,"Admin can create a catalog category")
        category_id=category.json()["category_id"]
        category_update=client.put(f"/commerce/admin/categories/{category_id}",headers=headers,json={"name":f"Smoke category {suffix}",
          "slug":slug,"parent_id":None,"sort_order":1,"active":True})
        check(category_update.status_code==200,"Admin can update catalog category hierarchy and sort order")
        brand=client.post("/commerce/admin/brands",headers=headers,json={"name":f"Smoke brand {suffix}","slug":brand_slug,"active":True})
        check(brand.status_code==200,"Admin can create a brand")
        brand_id=brand.json()["brand_id"]
        brand_update=client.put(f"/commerce/admin/brands/{brand_id}",headers=headers,json={"name":f"Smoke brand {suffix}",
          "slug":brand_slug,"logo_url":"/static/headphones.svg","active":True})
        check(brand_update.status_code==200,"Admin can update brand metadata")
        product=client.post("/commerce/admin/products",headers=headers,json={"name":f"Smoke product {suffix}",
          "category_id":category_id,"brand_id":brand_id,"price":125000,"original_price":150000,"stock":8,
          "description":"Admin catalog smoke fixture","short_description":"Metadata fixture","image_url":"/static/headphones.svg",
          "images":["/static/headphones.svg","/static/bottle.svg","/static/planner.svg","/static/products/cong-nghe.svg"],"specs":{"material":"Smoke cotton"},"tags":["smoke","fixture"],
          "is_featured":True,"active":True})
        check(product.status_code==200,"Admin can create product with catalog metadata")
        product_id=product.json()["product_id"];product_slug=product.json()["slug"]
        check(wait_for_embedding(product_id),"New admin product gets an embedding in the background")
        product_page=client.get(f"/shop/products/{product_slug}")
        check(product_page.status_code==200 and "Smoke cotton" in product_page.text,"Created product metadata renders in buyer storefront")
        updated=client.put(f"/commerce/admin/products/{product_id}",headers=headers,json={"name":f"Smoke product {suffix}",
          "category_id":category_id,"brand_id":brand_id,"price":125000,"original_price":150000,"stock":8,
          "description":"Admin catalog smoke fixture","short_description":"Metadata fixture","image_url":"/static/headphones.svg",
          "images":["/static/headphones.svg","/static/bottle.svg","/static/planner.svg","/static/products/cong-nghe.svg"],"specs":{"material":"Smoke cotton","color":"Blue"},
          "tags":["smoke","fixture","updated"],"is_featured":True,"active":True})
        check(updated.status_code==200,"Admin can update complete product metadata")
        check(wait_for_embedding(product_id),"Edited admin product refreshes its embedding")
        embedding_status=client.get("/commerce/admin/embeddings",headers=headers)
        check(embedding_status.status_code==200 and embedding_status.json()["pending_products"]==0,
              "Admin embedding status reports the fully indexed active catalog")
        rebuild=client.post("/commerce/admin/embeddings/rebuild",headers=headers)
        check(rebuild.status_code==202 and rebuild.json()["accepted"],
              "Admin can request an audited background embedding rebuild")
        listed=client.get("/commerce/admin/products",headers=headers)
        fixture=next((p for p in listed.json() if p["product_id"]==product_id),None)
        check(fixture is not None and len(fixture["images"])==4 and fixture["original_price"]==150000 and
              fixture["tags"]==["smoke","fixture","updated"],"Admin product list returns saved gallery, sale price and tags")
        with engine.begin() as conn:
            review_id=conn.execute(text("""INSERT INTO commerce.reviews(product_id,rating,title,body,seed_key)
              VALUES (:product,4,'Smoke review','Temporary moderation fixture',:key) RETURNING review_id"""),
              {"product":product_id,"key":f"smoke-review-{suffix}"}).scalar_one()
        hidden=client.patch(f"/commerce/admin/reviews/{review_id}",headers=headers,json={"active":False})
        check(hidden.status_code==200,"Admin can hide a customer review")
        listed=client.get("/commerce/admin/products",headers=headers)
        fixture=next((p for p in listed.json() if p["product_id"]==product_id),None)
        check(fixture is not None and fixture["rating_count"]==0,"Hidden review is removed from storefront rating aggregate")
        removed=client.delete(f"/commerce/admin/reviews/{review_id}",headers=headers)
        check(removed.status_code==200,"Admin can delete a review")
        banner=client.post("/commerce/admin/banners",headers=headers,json={"title":banner_title,"subtitle":"Smoke fixture",
          "link_url":"/shop","position":"smoke_slot","sort_order":0,"active":True})
        check(banner.status_code==200,"Admin can create a scheduled banner")
        banner_id=banner.json()["banner_id"]
        banner_update=client.put(f"/commerce/admin/banners/{banner_id}",headers=headers,json={"title":banner_title,
          "subtitle":"Updated smoke fixture","link_url":"/shop","position":"smoke_slot","sort_order":1,"active":True})
        check(banner_update.status_code==200,"Admin can update banner schedule and content")
        coupon=client.post("/commerce/admin/coupons",headers=headers,json={"code":coupon_code,"discount_type":"percent",
          "discount_value":10,"minimum_subtotal":50000,"usage_limit":5,"active":True})
        check(coupon.status_code==200,"Admin can create a constrained coupon")
        coupon_id=coupon.json()["coupon_id"]
        coupon_update=client.put(f"/commerce/admin/coupons/{coupon_id}",headers=headers,json={"code":coupon_code,
          "discount_type":"percent","discount_value":15,"minimum_subtotal":50000,"usage_limit":5,"active":True})
        check(coupon_update.status_code==200,"Admin can update coupon conditions")
        coupon_off=client.delete(f"/commerce/admin/coupons/{coupon_id}",headers=headers)
        check(coupon_off.status_code==200,"Admin can deactivate a coupon")
        banner_removed=client.delete(f"/commerce/admin/banners/{banner_id}",headers=headers)
        check(banner_removed.status_code==200,"Admin can remove an expired banner")
        category_off=client.delete(f"/commerce/admin/categories/{category_id}",headers=headers)
        brand_off=client.delete(f"/commerce/admin/brands/{brand_id}",headers=headers)
        check(category_off.status_code==200 and brand_off.status_code==200,"Admin can archive catalog taxonomy entries")
        product_login=client.post("/auth/login",json={"username":"product","password":"product123"})
        check(product_login.status_code==200,"Product role can authenticate")
        product_home=client.get("/shop")
        check("aria-label=\"Đến cổng quản trị\"" in product_home.text,
              "Product staff can switch sites under their assigned role")
        product_headers={"Authorization":f"Bearer {product_login.json()['token']}"}
        denied=client.get("/commerce/admin/banners",headers=product_headers)
        check(denied.status_code==403,"Role without promotions:view is denied banner access")
    finally:
        with engine.begin() as conn:
            if product_id:
                conn.execute(text("DELETE FROM commerce.products WHERE product_id=:id"),{"id":product_id})
            if category_id:
                conn.execute(text("DELETE FROM commerce.categories WHERE category_id=:id"),{"id":category_id})
            if brand_id:
                conn.execute(text("DELETE FROM commerce.brands WHERE brand_id=:id"),{"id":brand_id})
            if banner_id:
                conn.execute(text("DELETE FROM commerce.banners WHERE banner_id=:id"),{"id":banner_id})
            if coupon_id:
                conn.execute(text("DELETE FROM commerce.coupons WHERE coupon_id=:id"),{"id":coupon_id})
            audit_targets=[str(x) for x in (category_id,brand_id,product_id,banner_id,coupon_code,review_id) if x is not None]
            if review_id: audit_targets.append(f"{review_id}:False")
            conn.execute(text("DELETE FROM audit_logs WHERE target=ANY(:targets)"),{"targets":audit_targets})


def run() -> None:
    anonymous_id = session_id = None
    search_query = f"smoke-{secrets.token_hex(4)}"
    with engine.connect() as conn:
        product = conn.execute(text("""SELECT product_id::text,slug,name FROM commerce.products
          WHERE active AND stock>0 ORDER BY created_at LIMIT 1""")).first()
    check(product is not None, "Có sản phẩm mẫu còn hàng trong PostgreSQL")
    product_id, slug, product_name = product
    with engine.connect() as conn:
        stock_before = conn.execute(text("SELECT stock FROM commerce.products WHERE product_id=:id"),
                                    {"id":product_id}).scalar_one()

    try:
        with httpx.Client(base_url=BASE_URL, follow_redirects=True, timeout=120) as client:
            health = client.get("/health")
            check(health.status_code == 200 and health.json().get("ok") is True, "GET /health")

            home = client.get("/shop")
            check(home.status_code == 200 and "Mộc Market" in home.text, "GET /shop")
            buyer_login=client.get("/shop/login")
            check(buyer_login.status_code==200 and "Bạn là nhân viên?" not in buyer_login.text and
                  "Đến cổng quản trị" not in buyer_login.text and "staff-login-note" not in buyer_login.text,
                  "Buyer login has no staff-only instructions or admin link")
            check("aria-label=\"Đến cổng quản trị\"" not in home.text,
                  "Unauthenticated buyers do not see the admin site switch")
            anonymous_id = client.cookies.get("shop_visitor")
            session_id = client.cookies.get("shop_session")
            check(bool(anonymous_id and session_id), "Storefront assigns visitor and session cookies")
            csrf_token = client.cookies.get("shop_csrf")
            check(bool(csrf_token), "Storefront assigns signed CSRF cookie")

            searched = client.get("/shop", params={"q": search_query})
            check(searched.status_code == 200, "GET /shop?q=…")
            unaccented = client.get("/shop", params={"q":"binh giu nhiet"})
            check(unaccented.status_code==200 and "Bình giữ nhiệt" in unaccented.text,
                  "Hybrid search finds Vietnamese products without diacritics")
            suggestions=client.get("/shop/api/suggest",params={"q":"binh"})
            check(suggestions.status_code==200 and any("Bình giữ nhiệt" in p["name"] for p in suggestions.json()["products"]),
                  "Autocomplete suggests matching products")

            assistant=client.post("/shop/api/assistant",data={"question":"bình giữ nhiệt inox","csrf_token":csrf_token})
            assistant_data=assistant.json() if assistant.status_code==200 else {}
            check(assistant.status_code==200 and assistant_data.get("search_type")=="text" and
                  any(item.get("slug")=="binh-giu-nhiet" for item in assistant_data.get("products",[])),
                  "Chatbox text search returns the relevant catalog product")
            check("catalog-text" in assistant_data.get("search_methods",[]) and
                  "text-to-image" in assistant_data.get("search_methods",[]),
                  "Chatbox combines multilingual catalog and CLIP text-to-image retrieval")
            context_ids=[item["product_id"] for item in assistant_data["products"] if item.get("slug")=="binh-giu-nhiet"]
            followup=client.post("/shop/api/assistant",data={"question":"món bình giữ nhiệt đó giá bao nhiêu?",
                "context_product_ids":json.dumps(context_ids),"conversation":json.dumps([
                  {"role":"user","content":"bình giữ nhiệt inox"},{"role":"assistant","content":assistant_data["answer"]}]),
                "csrf_token":csrf_token})
            followup_data=followup.json() if followup.status_code==200 else {}
            check(followup.status_code==200 and any(item.get("slug")=="binh-giu-nhiet" for item in followup_data.get("products",[])),
                  "Sales chat retrieves current catalog facts for a follow-up about the previous result")
            greeting=client.post("/shop/api/assistant",data={"question":"Xin chào bạn",
                "conversation":json.dumps([{"role":"user","content":"bình giữ nhiệt inox"},
                    {"role":"assistant","content":assistant_data.get("answer","")}]),"csrf_token":csrf_token})
            greeting_data=greeting.json() if greeting.status_code==200 else {}
            greeting_answer=greeting_data.get("answer","").strip()
            # The fixed database reply names the shop; Ollama wording varies, so only require a reply.
            greeting_worded=("Mộc Market" in greeting_answer if greeting_data.get("source")!="ollama_rag"
                             else bool(greeting_answer))
            check(greeting.status_code==200 and greeting_data.get("intent")=="conversation" and greeting_worded and
                  greeting_data.get("products")==[],"Chatbox handles greetings as a sales conversation, not a search")

            detail = client.get(f"/shop/products/{slug}")
            check(detail.status_code == 200 and product_name in detail.text, "GET product detail")
            from_search=client.get(f"/shop/products/{slug}",params={"ref":"search","q":"smoke query","pos":1,"mode":"hybrid"})
            check(from_search.status_code==200,"Search result click attribution URL renders")
            from_assistant=client.get("/shop/products/binh-giu-nhiet",params={
              "ref":"assistant","q":"bình giữ nhiệt inox","pos":1,"mode":"assistant-text"})
            check(from_assistant.status_code==200,"Chatbox recommendation click attribution URL renders")

            forged_add = client.post(f"/shop/cart/add/{product_id}", data={"quantity": 1})
            check(forged_add.status_code == 403, "POST without CSRF token is rejected")
            added = client.post(f"/shop/cart/add/{product_id}", data={"quantity": 1,"csrf_token":csrf_token})
            check(added.status_code == 200 and product_name in added.text, "Add product to guest cart")

            registered = client.post("/shop/register", data={
                "email": EMAIL, "password": PASSWORD, "full_name": "Smoke Buyer", "phone": "0900000000",
                "csrf_token":csrf_token,
            })
            check(registered.status_code == 200 and client.cookies.get("buyer_token"), "Buyer registration and login")
            cart = client.get("/shop/cart")
            check(cart.status_code == 200 and product_name in cart.text, "Guest cart merges after registration")

            logged_out = client.post("/shop/logout",data={"csrf_token":csrf_token})
            check(logged_out.status_code == 200 and not client.cookies.get("buyer_token"), "Buyer logout")
            for attempt_number in range(5):
                failed_login = client.post("/shop/login",data={"email":EMAIL,"password":"WrongPassword!",
                  "next":"/shop/cart","csrf_token":csrf_token})
                check(failed_login.status_code == 401,f"Invalid buyer login attempt {attempt_number + 1} is recorded")
            throttled_login = client.post("/shop/login",data={"email":EMAIL,"password":PASSWORD,
              "next":"/shop/cart","csrf_token":csrf_token})
            check(throttled_login.status_code == 429 and throttled_login.headers.get("retry-after")=="900",
                  "Login rate limit blocks further attempts and returns Retry-After")
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM commerce.buyer_auth_attempts WHERE email_key=:email OR ip_key=:ip"),
                             {"email":_auth_key(EMAIL),"ip":_auth_key("127.0.0.1")})
            logged_in = client.post("/shop/login", data={
                "email": EMAIL, "password": PASSWORD, "next": "/shop/cart",
                "csrf_token":csrf_token,
            })
            check(logged_in.status_code == 200 and client.cookies.get("buyer_token"), "Buyer login")

            checkout_page = client.get("/shop/checkout")
            check(checkout_page.status_code == 200 and "COD" in checkout_page.text,
                  "GET authenticated COD checkout")
            order_response = client.post("/shop/checkout", data={
                "shipping_name": "Smoke Buyer", "shipping_phone": "0900000000",
                "shipping_address": "123 Đường Kiểm Thử, TP. Hồ Chí Minh", "note": "", "csrf_token":csrf_token,
            })
            check(order_response.status_code == 200 and "Đặt hàng thành công" in order_response.text,
                  "Place COD order and view confirmation")
            order_path = urlparse(str(order_response.url)).path
            order_id = order_path.rsplit("/", 1)[-1]
            order_detail = client.get(f"/shop/orders/{order_id}")
            orders = client.get("/shop/orders")
            check(order_detail.status_code == 200 and orders.status_code == 200,
                  "GET order detail and order list")
            cancelled = client.post(f"/shop/orders/{order_id}/cancel",data={"csrf_token":csrf_token})
            check(cancelled.status_code == 200 and "Đơn hàng đã được hủy" in cancelled.text,
                  "Buyer can cancel an unconfirmed COD order")
            with engine.connect() as conn:
                order_state = conn.execute(text("SELECT status FROM commerce.orders WHERE order_id=:id"),
                                           {"id":order_id}).scalar_one()
                stock_after_cancel = conn.execute(text("SELECT stock FROM commerce.products WHERE product_id=:id"),
                                                  {"id":product_id}).scalar_one()
                history = conn.execute(text("SELECT to_status FROM commerce.order_status_history WHERE order_id=:id ORDER BY history_id"),
                                       {"id":order_id}).scalars().all()
            check(order_state == "cancelled" and stock_after_cancel == stock_before and
                  history == ["pending", "cancelled"],
                  "Cancellation records timeline and restores exact stock once")
            duplicate_cancel = client.post(f"/shop/orders/{order_id}/cancel",data={"csrf_token":csrf_token})
            check("không thể tự hủy" in duplicate_cancel.text.lower(),
                  "Repeated cancellation is rejected without restoring stock again")

            login = client.post("/auth/login", json={"username": "admin@moc.com", "password": "admin@123"},
                                headers={"Origin":"http://localhost:8501"})
            check(login.status_code == 200, "Admin email login")
            check(login.headers.get("access-control-allow-origin")=="http://localhost:8501" and
                  login.headers.get("access-control-allow-credentials")=="true" and
                  "analytics_staff_session=" in login.headers.get("set-cookie","").lower() and
                  "httponly" in login.headers.get("set-cookie","").lower(),
                  "Admin login sets a shared HttpOnly staff session for the storefront")
            token = login.json()["token"]
            cookie_auth=client.get("/auth/me")
            check(cookie_auth.status_code==200 and cookie_auth.json().get("username")=="admin@moc.com",
                  "Admin API session can be recovered from the HttpOnly cookie without another login")
            staff_home=client.get("/shop")
            check("aria-label=\"Đến cổng quản trị\"" in staff_home.text,
                  "Authenticated staff can switch from storefront to the admin portal")
            client.get("/shop/login")
            staff_store_login=client.post("/shop/login",data={"email":"admin@moc.com","password":"admin@123",
                "next":"/shop","csrf_token":client.cookies.get("shop_csrf")})
            check(staff_store_login.status_code==200 and client.cookies.get("analytics_staff_session") and
                  not client.cookies.get("buyer_token"),
                  "Staff can log in from storefront and receives a staff-only session")
            store_cookie_auth=client.get("/auth/me")
            check(store_cookie_auth.status_code==200 and store_cookie_auth.json().get("role")=="admin",
                  "Storefront staff session authenticates the admin API without a password prompt")
            staff_store_home=client.get("/shop")
            check("aria-label=\"Đến cổng quản trị\"" in staff_store_home.text,
                  "Staff storefront login enables switching to the admin portal")
            overview = client.get("/analytics/overview", headers={"Authorization": f"Bearer {token}"})
            check(overview.status_code == 200 and "totals" in overview.json(),
                  "Authorized analytics overview")
            check_admin_catalog(client,token)
            logout=client.post("/auth/logout",headers={"Authorization":f"Bearer {token}"})
            check(logout.status_code==200 and "analytics_staff_session" in logout.headers.get("set-cookie","")
                  and "max-age=0" in logout.headers.get("set-cookie","").lower(),
                  "Staff logout expires the shared HttpOnly site-switch session")
            after_staff_logout=client.get("/shop")
            check("aria-label=\"Đến cổng quản trị\"" not in after_staff_logout.text,
                  "The storefront hides the admin switch after staff logout")

        with engine.connect() as conn:
            events = conn.execute(text("""SELECT event_name,properties FROM analytics.events
              WHERE session_id=:session"""), {"session": session_id}).all()
        recorded = {row[0] for row in events}
        for event_name in ("view_product", "add_to_cart", "purchase", "search", "assistant_message"):
            check(event_name in recorded, f"Database contains {event_name} event for smoke session")
        check(any(row[0] == "assistant_message" and row[1].get("intent") == "product_search" for row in events),
              "Sales assistant conversation turn is tracked separately from search")
        check(any(row[0] == "search" and row[1].get("has_query") is True for row in events),
              "Search event stores the current has_query property")
        check(any(row[0] == "search" and row[1].get("mode") in {"hybrid","keyword"}
                  and "result_count" in row[1] and "used_fallback" in row[1] for row in events),
              "Search event records mode, count and fallback status")
        check(any(row[0] == "view_product" and row[1].get("ref")=="search"
                  and row[1].get("position")==1 for row in events),
              "Product view records search-result position attribution")
        check(any(row[0] == "view_product" and row[1].get("ref")=="assistant"
                  and row[1].get("position")==1 for row in events),
              "Product view records assistant-result position attribution")
    finally:
        cleanup(EMAIL, anonymous_id, session_id, search_query)
        print("CLEANUP: smoke buyer/order/stock/events/catalog/auth attempts removed; admin login audit retained", flush=True)


if __name__ == "__main__":
    run()
