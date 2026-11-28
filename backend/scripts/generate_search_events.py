"""Create clearly tagged, reversible demo-only search journeys.

Usage: python -m scripts.generate_search_events --count 160 [--days 30]
Remove only this fixture with: python -m scripts.generate_search_events --remove
"""
from __future__ import annotations

import argparse
import random
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import text

from app.db import engine
from app.preferences import refresh_customer_embeddings

QUERIES = [
    ("tai nghe không dây", "tai-nghe-khong-day", .10),
    ("đồ nghe nhạc không dây", "tai-nghe-khong-day", .07),
    ("headphone bluetooth", "tai-nghe-khong-day", .06),
    ("bình giữ nhiệt", "binh-giu-nhiet", .12),
    ("bình giữ lạnh đi học", "binh-giu-nhiet", .08),
    ("sổ kế hoạch tuần", "so-ke-hoach-tuan", .10),
    ("ghi chú lịch học", "so-ke-hoach-tuan", .07),
    ("tai nghe wireless", "tai-nghe-khong-day", .08),
    ("áo khoác phi hành gia", None, .06),
    ("máy pha cà phê mini", None, .05),
    ("quà sinh nhật cho người thích âm nhạc", "tai-nghe-khong-day", .08),
    ("balo túi xách nữ", None, .05),
]


def remove() -> int:
    with engine.begin() as conn:
        rows=conn.execute(text("""SELECT DISTINCT anonymous_id::text,session_id::text
          FROM analytics.events WHERE properties->>'demo_simulated'='true'""")).all()
        for anonymous_id,session_id in rows:
            conn.execute(text("DELETE FROM analytics.sessions WHERE session_id=:s"),{"s":session_id})
            conn.execute(text("DELETE FROM analytics.identities WHERE anonymous_id=:a"),{"a":anonymous_id})
        count=sum(1 for _ in rows)
    if count:
        refresh_customer_embeddings()
    return count


def generate(count: int, days: int, seed: int) -> dict[str,int]:
    if count<1 or count>5000 or days<1 or days>365:
        raise ValueError("count must be 1-5000 and days 1-365")
    rng=random.Random(seed)
    with engine.begin() as conn:
        old=int(conn.execute(text("SELECT count(*) FROM analytics.events WHERE properties->>'demo_simulated'='true'")).scalar_one())
        if old:
            raise RuntimeError(f"Found {old} demo events already. Run --remove or remove them manually before generating again.")
        customer_ids=conn.execute(text("SELECT customer_id::text FROM commerce.customers ORDER BY customer_id")).scalars().all()
        if not customer_ids:
            raise RuntimeError("No commerce customer rows available for linking demo sessions")
        slugs={row[0]:row[1] for row in conn.execute(text("""SELECT slug,product_id::text FROM commerce.products
          WHERE active AND embedding IS NOT NULL""")).all()}
        for slug in {slug for _,slug,_ in QUERIES if slug}:
            if slug not in slugs:
                raise RuntimeError(f"Required active demo product is missing: {slug}")
        event_count=0
        for _ in range(count):
            query,slug,weight=rng.choices(QUERIES,weights=[q[2] for q in QUERIES],k=1)[0]
            customer_id=rng.choice(customer_ids)
            anonymous_id,session_id=str(uuid4()),str(uuid4())
            started=datetime.now(timezone.utc)-timedelta(days=rng.random()*days,hours=rng.random()*20)
            mode=rng.choices(["hybrid","keyword","semantic"],[.7,.2,.1],k=1)[0]
            result_count=(0 if slug is None else rng.randint(1,8))
            product_id=slugs.get(slug) if slug else None
            conn.execute(text("""INSERT INTO analytics.identities(anonymous_id,customer_id,first_seen_at,linked_at)
              VALUES (:a,:c,:ts,:ts)"""),{"a":anonymous_id,"c":customer_id,"ts":started})
            conn.execute(text("""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at,device,source)
              VALUES (:s,:a,:c,:ts,:end,'demo','synthetic-search')"""),
              {"s":session_id,"a":anonymous_id,"c":customer_id,"ts":started,"end":started+timedelta(minutes=2)})
            events=[("search",started,{"query":query,"mode":mode,"result_count":result_count,
                     "used_fallback":False,"has_query":True,"demo_simulated":True})]
            if product_id and rng.random()<.68:
                events.append(("view_product",started+timedelta(seconds=12),{"product_id":product_id,"ref":"search",
                  "query":query,"position":1,"mode":mode,"demo_simulated":True}))
                if rng.random()<.34:
                    events.append(("add_to_cart",started+timedelta(seconds=35),{"product_id":product_id,"quantity":1,"demo_simulated":True}))
                    if rng.random()<.26:
                        events.append(("purchase",started+timedelta(seconds=90),{"product_id":product_id,
                          "value":float(rng.randint(20,200))*1000,"currency":"VND","demo_simulated":True}))
            for name,ts,properties in events:
                conn.execute(text("""INSERT INTO analytics.events(event_id,anonymous_id,customer_id,session_id,event_name,ts,properties)
                  VALUES (:event,:a,:c,:s,:name,:ts,CAST(:properties AS jsonb))"""),{
                    "event":str(uuid4()),"a":anonymous_id,"c":customer_id,"s":session_id,"name":name,"ts":ts,
                    "properties":__import__("json").dumps(properties,ensure_ascii=False)})
            event_count+=len(events)
    return {"synthetic_sessions":count,"synthetic_events":event_count,"days":days,"seed":seed}


def main() -> None:
    parser=argparse.ArgumentParser(description="Generate reversible, tagged synthetic search sessions")
    parser.add_argument("--count",type=int,default=160)
    parser.add_argument("--days",type=int,default=30)
    parser.add_argument("--seed",type=int,default=42)
    parser.add_argument("--remove",action="store_true",help="delete only events marked demo_simulated=true")
    args=parser.parse_args()
    print({"removed_sessions":remove()} if args.remove else generate(args.count,args.days,args.seed))


if __name__=="__main__":
    main()
