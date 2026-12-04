"""Add deterministic commerce demo customers, orders and behavior events.

Usage (in the API container):
    python -m scripts.generate_events                 # add/update the demo dataset
    python -m scripts.generate_events --cleanup       # remove only sessions/events made by this script
    python -m scripts.generate_events --reset         # cleanup, then generate again

Session and event IDs are uuid5 values in this script's namespace, so cleanup can
recognise exactly what it created and never touches storefront or other seed data.
Demo customers/orders are upserted by stable IDs and are left in place.
"""
import argparse
import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import numpy as np
import psycopg2
from psycopg2.extras import execute_values

NAMESPACE = uuid.UUID("b5094d84-c4d2-4c8f-93b4-31f26b7c87a2")
STEPS = ["page_view", "view_product", "add_to_cart", "begin_checkout", "purchase"]
REACH = [1.0, .72, .48, .63, .58]


def uid(value: str) -> str:
    return str(uuid.uuid5(NAMESPACE, value))


def connect():
    return psycopg2.connect(os.getenv("DATABASE_URL", "postgresql://analytics:analytics@localhost:5432/analytics"))


def cleanup(conn, chunk: int = 10_000) -> tuple[int, int]:
    """Delete sessions/events whose IDs this script generates (uid("session:<n>")).

    Session indices are contiguous from 0, so scan in chunks until a chunk matches
    nothing. Events are deleted by session_id: those sessions only ever hold events
    written by this script.
    """
    sessions_deleted = events_deleted = 0
    start = 0
    with conn, conn.cursor() as cur:
        while True:
            ids = [uid(f"session:{n}") for n in range(start, start + chunk)]
            cur.execute("DELETE FROM analytics.events WHERE session_id = ANY(%s::uuid[])", (ids,))
            events_deleted += cur.rowcount
            cur.execute("DELETE FROM analytics.sessions WHERE session_id = ANY(%s::uuid[])", (ids,))
            sessions_deleted += cur.rowcount
            if cur.rowcount == 0:
                break
            start += chunk
    return sessions_deleted, events_deleted


def demo_password_hash() -> str:
    salt=bytes.fromhex("d1e3a52f7c914d27a6b0c475ef1249aa")
    derived=hashlib.pbkdf2_hmac("sha256",b"DemoPass123!",salt,310_000)
    return f"pbkdf2_sha256${salt.hex()}${derived.hex()}"


def main(n_events: int, days: int):
    if n_events <= 0 or days < 8:
        raise ValueError("--events phải lớn hơn 0 và --days tối thiểu là 8 để kiểm tra cảnh báo")
    conn = connect()
    with conn.cursor() as cur:
        cur.execute("SELECT product_id,name,price FROM commerce.products WHERE active ORDER BY created_at LIMIT 20")
        catalog = cur.fetchall()
    if not catalog:
        conn.close()
        raise RuntimeError("Chưa có sản phẩm. Khởi động API để tạo dữ liệu cửa hàng mẫu trước.")
    rng = np.random.default_rng(2026)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    customer_rows, order_rows, item_rows, payment_rows = [], [], [], []
    customers = []
    # Four deliberately distinct purchase patterns make RFM/KMeans visible in the demo.
    for i in range(400):
        customer_id = uid(f"customer:{i}")
        customers.append(customer_id)
        customer_rows.append((customer_id, f"demo.customer{i:04d}@example.test",
          demo_password_hash(), f"Khách Demo {i+1:03d}", f"090{i:07d}"))
        if i < 100:
            n_orders, age_max = int(rng.integers(5, 12)), min(days, 35)
        elif i < 210:
            n_orders, age_max = int(rng.integers(2, 6)), min(days, 65)
        elif i < 310:
            n_orders, age_max = int(rng.integers(1, 3)), days
        else:
            n_orders, age_max = 0, days
        for j in range(n_orders):
            order_id = uid(f"order:{i}:{j}")
            age = int(rng.integers(0, max(age_max, 1)))
            created = now - timedelta(days=age, seconds=int(rng.integers(0, 86400)))
            product_id,product_name,price=catalog[int(rng.integers(0,len(catalog)))]
            quantity=int(rng.integers(1,3));amount=int(Decimal(price)*quantity)
            order_rows.append((order_id, customer_id, "completed", "cod", "paid", amount, 0, amount,
                               f"Người nhận {i+1}", f"090{i:07d}", f"Địa chỉ demo {i+1}", "Dữ liệu demo", created))
            item_rows.append((order_id, product_id, product_name, price, quantity, amount))
            payment_rows.append((uid(f"payment:{i}:{j}"), order_id, "demo", f"demo-{i}-{j}", amount, "paid", created))

    events, sessions = [], []
    n_visitors = 2500
    session_index = 0
    event_count = 0
    # Build timestamped paths. Every path starts with a store visit; later steps drop off naturally.
    while event_count < n_events:
        visitor_index = int(rng.integers(0, n_visitors))
        anonymous_id = uid(f"visitor:{visitor_index}")
        customer_id = customers[visitor_index % len(customers)] if visitor_index % 10 < 7 else None
        session_id = uid(f"session:{session_index}")
        session_index += 1
        offset = int(rng.integers(0, days))
        ts = now - timedelta(days=offset, seconds=int(rng.integers(60, 86000)))
        depth = 1
        for i in range(1, len(STEPS)):
            if rng.random() > REACH[i]:
                break
            depth += 1
        path = STEPS[:depth]
        # Orders require an account in the commerce schema. Anonymous sessions
        # can browse/cart/checkout, but cannot emit a paid purchase event.
        if customer_id is None and "purchase" in path:
            path.remove("purchase")
        if depth < 5 and rng.random() < .3:
            path += ["search"]
        device = str(rng.choice(["mobile", "desktop", "tablet"], p=[.66, .31, .03]))
        product_id,product_name,price=catalog[int(rng.integers(0,len(catalog)))]
        elapsed_seconds=0
        event_ts = ts
        for step_index, name in enumerate(path):
            if event_count >= n_events:
                break
            elapsed_seconds += int(rng.integers(20, 180))
            event_ts = ts + timedelta(seconds=elapsed_seconds)
            if name == "purchase":
                order_id = uid(f"event-order:{session_id}")
                quantity=int(rng.integers(1,3));amount=int(Decimal(price)*quantity)
                properties = {"product_id":str(product_id),"order_id":order_id,
                  "value":amount,"currency":"VND"}
                order_rows.append((order_id,customer_id,"completed","cod","paid",amount,0,amount,
                  "Khách demo","0900000000","Địa chỉ dữ liệu demo","Đơn liên kết với purchase event",event_ts))
                item_rows.append((order_id,product_id,product_name,price,quantity,amount))
                payment_rows.append((uid(f"event-payment:{session_id}"),order_id,"demo",
                  f"demo-session-{session_id}",amount,"paid",event_ts))
            elif name in ("view_product", "add_to_cart"):
                properties = {"product_id":str(product_id),"currency":"VND"}
                if name == "add_to_cart":
                    properties["quantity"] = 1
            elif name == "search":
                properties = {"query":str(rng.choice(["bình giữ nhiệt","tai nghe không dây","sổ kế hoạch"])),
                  "mode":"keyword","result_count":int(rng.integers(0,12))}
            else:
                properties = {"source": str(rng.choice(["direct", "search", "social", "email"]))}
            eid = uid(f"event:{session_id}:{step_index}")
            events.append((eid, anonymous_id, customer_id, session_id, name, event_ts, json.dumps(properties)))
            event_count += 1
        ended = event_ts + timedelta(seconds=int(rng.integers(10, 300)))
        sessions.append((session_id, anonymous_id, customer_id, ts, ended, device,
                         str(rng.choice(["direct", "search", "social", "email"]))))

    with conn, conn.cursor() as cur:
        execute_values(cur,"""INSERT INTO commerce.customers(customer_id,email,password_hash,full_name,phone)
          VALUES %s ON CONFLICT(email) DO UPDATE SET password_hash=EXCLUDED.password_hash""",customer_rows,page_size=1000)
        execute_values(cur,"""INSERT INTO commerce.orders(order_id,customer_id,status,payment_method,payment_status,subtotal,shipping_fee,total,
          shipping_name,shipping_phone,shipping_address,note,created_at) VALUES %s ON CONFLICT(order_id) DO NOTHING""",order_rows,page_size=1000)
        execute_values(cur,"""INSERT INTO commerce.order_items(order_id,product_id,product_name,unit_price,quantity,line_total)
          VALUES %s ON CONFLICT(order_id,product_id) DO NOTHING""",item_rows,page_size=1000)
        execute_values(cur,"""INSERT INTO commerce.payments(payment_id,order_id,provider,provider_reference,amount,status,created_at)
          VALUES %s ON CONFLICT(payment_id) DO NOTHING""",payment_rows,page_size=1000)
        identity_rows=list({(row[1],row[2]) for row in sessions})
        execute_values(cur,"""INSERT INTO analytics.identities(anonymous_id,customer_id)
          VALUES %s ON CONFLICT(anonymous_id) DO UPDATE SET customer_id=coalesce(EXCLUDED.customer_id,analytics.identities.customer_id)""",identity_rows,page_size=5000)
        execute_values(cur,"""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at,device,source)
          VALUES %s ON CONFLICT(session_id) DO NOTHING""",sessions,page_size=5000)
        execute_values(cur,"""INSERT INTO analytics.events(event_id,anonymous_id,customer_id,session_id,event_name,ts,properties)
          VALUES %s ON CONFLICT(event_id) DO UPDATE SET customer_id=EXCLUDED.customer_id,
          event_name=EXCLUDED.event_name,ts=EXCLUDED.ts,properties=EXCLUDED.properties""",events,page_size=10000)
    print(f"Đã tạo/cập nhật bộ demo thương mại: {len(customer_rows)} khách hàng, {len(order_rows)} đơn hàng, {len(sessions)} phiên, {len(events)} event.")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--events",type=int,default=100_000)
    parser.add_argument("--days",type=int,default=60)
    parser.add_argument("--cleanup",action="store_true",help="chỉ xoá phiên/event do script này tạo rồi thoát")
    parser.add_argument("--reset",action="store_true",help="xoá phiên/event do script này tạo rồi sinh lại")
    args=parser.parse_args()
    if args.cleanup or args.reset:
        connection=connect()
        try:
            removed_sessions,removed_events=cleanup(connection)
        finally:
            connection.close()
        print(f"Đã xoá {removed_sessions} phiên và {removed_events} event do generate_events tạo.")
    if not args.cleanup:
        main(args.events,args.days)
