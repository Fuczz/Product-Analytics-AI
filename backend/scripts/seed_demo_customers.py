"""Idempotently seed 500 clearly tagged synthetic commerce customers and behavior.

These accounts use the reserved .invalid email domain and cannot authenticate.
All generated events/orders carry an explicit synthetic marker. Existing data is
never updated or deleted. Run from the API container:
  python -m scripts.seed_demo_customers [--count 500]
"""
from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import text

from app.db import engine

SEED = "moc-market-demo-customers-v1"
BASE = "https://school-analytics.invalid/"
DISABLED_PASSWORD_HASH = "synthetic-demo-account-disabled-not-for-login"
PROFILES = ("high_value", "repeat_buyer", "potential", "at_risk")


def _id(kind: str, *parts: object) -> str:
    return str(uuid5(NAMESPACE_URL, BASE + "/".join([SEED, kind, *(str(p) for p in parts)])))


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _make_customer(index: int, profile: str, now: datetime, products: list[dict]):
    rng = random.Random(20261127 + index)
    customer_id = _id("customer", index)
    anonymous_id = _id("visitor", index)
    created_at = now - timedelta(days=rng.randint(200, 900))

    if profile == "high_value":
        order_count, last_order_age = rng.randint(7, 12), rng.randint(1, 7)
        session_count = rng.randint(10, 16)
    elif profile == "repeat_buyer":
        order_count, last_order_age = rng.randint(3, 6), rng.randint(8, 30)
        session_count = rng.randint(6, 10)
    elif profile == "potential":
        order_count, last_order_age = 0, None
        session_count = rng.randint(5, 11)
    else:
        order_count, last_order_age = rng.randint(1, 3), rng.randint(65, 160)
        session_count = rng.randint(1, 3)

    order_ages: list[int] = []
    if last_order_age is not None:
        age = last_order_age
        for _ in range(order_count):
            order_ages.append(min(age, max(1, (now - created_at).days - 1)))
            age += rng.randint(18, 65)
        order_ages.sort(reverse=True)

    customer = {
        "customer_id": customer_id,
        "email": f"demo.customer{index:04d}@example.invalid",
        "password_hash": DISABLED_PASSWORD_HASH,
        "full_name": f"Tài khoản demo {index:04d}",
        "phone": None,
        "created_at": created_at,
        "active": True,
    }
    identity = {"anonymous_id": anonymous_id, "customer_id": customer_id,
                "first_seen_at": created_at, "linked_at": created_at}
    sessions, events, orders, items, payments, histories = [], [], [], [], [], []

    # Purchase sessions are included so the behavioral stream and commerce
    # records agree. Each session has an ordered view → cart → checkout → purchase flow.
    for order_index, age in enumerate(order_ages):
        when = now - timedelta(days=age, hours=rng.randint(0, 20))
        product = rng.choice(products)
        quantity = 1 if rng.random() < .88 else 2
        subtotal = round(float(product["price"]) * quantity, 2)
        order_id = _id("order", index, order_index)
        session_id = _id("session-purchase", index, order_index)
        order = {
            "order_id": order_id, "customer_id": customer_id, "status": "completed",
            "payment_method": "demo", "payment_status": "paid", "subtotal": subtotal,
            "shipping_fee": 0, "total": subtotal,
            "shipping_name": f"Tài khoản demo {index:04d}", "shipping_phone": "0000000000",
            "shipping_address": f"Địa chỉ dữ liệu giả lập {index:04d}",
            "note": "demo_simulated=true", "created_at": when, "updated_at": when,
        }
        orders.append(order)
        items.append({"order_id": order_id, "product_id": product["product_id"],
                      "product_name": product["name"], "unit_price": product["price"],
                      "quantity": quantity, "line_total": subtotal})
        payments.append({"payment_id": _id("payment", index, order_index), "order_id": order_id,
                         "provider": "demo", "provider_reference": f"DEMO-{index:04d}-{order_index:02d}",
                         "amount": subtotal, "status": "paid", "created_at": when})
        histories.append({"order_id": order_id, "to_status": "completed", "actor_type": "system",
                          "note": "demo_simulated=true", "created_at": when})
        sessions.append({"session_id": session_id, "anonymous_id": anonymous_id,
                         "customer_id": customer_id, "started_at": when,
                         "ended_at": when + timedelta(minutes=7), "device": "demo",
                         "source": "demo_simulated"})
        for event_index, (event_name, minutes) in enumerate((
            ("view_category", 0), ("view_product", 1), ("add_to_cart", 2),
            ("begin_checkout", 4), ("purchase", 7),
        )):
            events.append({"event_id": _id("purchase-event", index, order_index, event_index),
                "anonymous_id": anonymous_id, "customer_id": customer_id, "session_id": session_id,
                "event_name": event_name, "ts": when + timedelta(minutes=minutes),
                "properties": _json({"demo_simulated": True, "demo_seed": SEED,
                    "profile": profile, "product_id": product["product_id"],
                    "product_name": product["name"], "order_id": order_id})})

    # Additional browse-only sessions vary by profile and keep cohort recency
    # meaningful even for people who have not purchased.
    for session_index in range(session_count):
        if order_ages and session_index < len(order_ages):
            continue
        if profile == "high_value":
            age = rng.randint(0, 18) if session_index < 5 else rng.randint(19, 150)
        elif profile == "repeat_buyer":
            age = rng.randint(8, 32) if session_index < 3 else rng.randint(33, 180)
        elif profile == "potential":
            age = rng.randint(0, 35) if session_index < 5 else rng.randint(36, 150)
        else:
            age = rng.randint(65, 180)
        when = max(created_at, now - timedelta(days=age, hours=rng.randint(0, 20)))
        session_id = _id("session-browse", index, session_index)
        sessions.append({"session_id": session_id, "anonymous_id": anonymous_id,
                         "customer_id": customer_id, "started_at": when,
                         "ended_at": when + timedelta(minutes=4), "device": "demo",
                         "source": "demo_simulated"})
        product = rng.choice(products)
        names = ["view_category", "view_product"]
        if rng.random() < .7:
            names.append("search")
        if profile == "potential" and rng.random() < .48:
            names.append("add_to_cart")
        for event_index, event_name in enumerate(names):
            props = {"demo_simulated": True, "demo_seed": SEED,
                     "profile": profile, "product_id": product["product_id"],
                     "product_name": product["name"]}
            if event_name == "search":
                props.update({"query": product["name"].split(":")[-1].strip(),
                              "mode": "hybrid", "result_count": 3})
            events.append({"event_id": _id("browse-event", index, session_index, event_index),
                "anonymous_id": anonymous_id, "customer_id": customer_id, "session_id": session_id,
                "event_name": event_name, "ts": when + timedelta(minutes=event_index),
                "properties": _json(props)})
    return customer, identity, sessions, events, orders, items, payments, histories


def seed(count: int = 500) -> dict[str, int]:
    if not 1 <= count <= 5000:
        raise ValueError("count must be between 1 and 5000")
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        products = [dict(row) for row in conn.execute(text("""SELECT product_id::text AS product_id,
            name,price::float AS price FROM commerce.products WHERE active ORDER BY product_id""")).mappings()]
        if not products:
            raise RuntimeError("No active products; seed/load the catalog first")
        existing = set(conn.execute(text("SELECT email FROM commerce.customers WHERE email LIKE 'demo.customer%@example.invalid'")).scalars())

    customers, identities, sessions, events, orders, items, payments, histories = [], [], [], [], [], [], [], []
    for index in range(1, count + 1):
        profile = PROFILES[(index - 1) % len(PROFILES)]
        bundle = _make_customer(index, profile, now, products)
        customers.append(bundle[0]); identities.append(bundle[1])
        sessions.extend(bundle[2]); events.extend(bundle[3]); orders.extend(bundle[4])
        items.extend(bundle[5]); payments.extend(bundle[6]); histories.extend(bundle[7])

    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO commerce.customers(customer_id,email,password_hash,full_name,phone,created_at,active)
            VALUES (:customer_id,:email,:password_hash,:full_name,:phone,:created_at,:active)
            ON CONFLICT(customer_id) DO NOTHING"""), customers)
        conn.execute(text("""INSERT INTO analytics.identities(anonymous_id,customer_id,first_seen_at,linked_at)
            VALUES (:anonymous_id,:customer_id,:first_seen_at,:linked_at)
            ON CONFLICT(anonymous_id) DO NOTHING"""), identities)
        conn.execute(text("""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at,device,source)
            VALUES (:session_id,:anonymous_id,:customer_id,:started_at,:ended_at,:device,:source)
            ON CONFLICT(session_id) DO NOTHING"""), sessions)
        conn.execute(text("""INSERT INTO commerce.orders(order_id,customer_id,status,payment_method,payment_status,
            subtotal,shipping_fee,total,shipping_name,shipping_phone,shipping_address,note,created_at,updated_at)
            VALUES (:order_id,:customer_id,:status,:payment_method,:payment_status,:subtotal,:shipping_fee,:total,
            :shipping_name,:shipping_phone,:shipping_address,:note,:created_at,:updated_at)
            ON CONFLICT(order_id) DO NOTHING"""), orders)
        conn.execute(text("""INSERT INTO commerce.order_items(order_id,product_id,product_name,unit_price,quantity,line_total)
            VALUES (:order_id,:product_id,:product_name,:unit_price,:quantity,:line_total)
            ON CONFLICT(order_id,product_id) DO NOTHING"""), items)
        conn.execute(text("""INSERT INTO commerce.payments(payment_id,order_id,provider,provider_reference,amount,status,created_at)
            VALUES (:payment_id,:order_id,:provider,:provider_reference,:amount,:status,:created_at)
            ON CONFLICT(payment_id) DO NOTHING"""), payments)
        conn.execute(text("""INSERT INTO commerce.order_status_history(order_id,from_status,to_status,actor_type,note,created_at)
            SELECT :order_id,NULL,:to_status,:actor_type,:note,:created_at
            WHERE NOT EXISTS (SELECT 1 FROM commerce.order_status_history
              WHERE order_id=:order_id AND to_status=:to_status AND note=:note)"""), histories)
        conn.execute(text("""INSERT INTO analytics.events(event_id,anonymous_id,customer_id,session_id,event_name,ts,properties)
            VALUES (:event_id,:anonymous_id,:customer_id,:session_id,:event_name,:ts,CAST(:properties AS jsonb))
            ON CONFLICT(event_id) DO NOTHING"""), events)

    with engine.connect() as conn:
        customers_added = conn.execute(text("SELECT count(*) FROM commerce.customers WHERE email LIKE 'demo.customer%@example.invalid'")).scalar_one()
        events_added = conn.execute(text("SELECT count(*) FROM analytics.events WHERE properties->>'demo_seed'=:seed"), {"seed": SEED}).scalar_one()
        orders_added = conn.execute(text("SELECT count(*) FROM commerce.orders WHERE note='demo_simulated=true'")).scalar_one()
    return {"demo_customers_total": customers_added, "demo_customers_new_this_run": len(set(c["email"] for c in customers) - existing),
            "demo_orders_total": orders_added, "demo_events_total": events_added,
            "sessions_generated": len(sessions), "events_generated": len(events), "orders_generated": len(orders)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=500)
    args = parser.parse_args()
    print(seed(args.count))
