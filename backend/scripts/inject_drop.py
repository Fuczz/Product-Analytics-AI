"""Safely add synthetic baseline/drop events for the commerce alert demo.

No real customer events are removed. Run with --cleanup to remove only this script's tagged rows.
"""
import argparse
import json
from datetime import datetime, timedelta, timezone
import uuid

from psycopg2.extras import execute_values
from sqlalchemy import text

from app.analytics import check_alerts
from app.db import engine

NS=uuid.UUID("7d5a4e8e-285b-4460-9c1a-89f111d35120")
TAG="engagement_drop_demo"


def cleanup():
    with engine.begin() as conn:
        sessions=conn.execute(text("""SELECT DISTINCT session_id FROM analytics.events
          WHERE properties->>'simulation'=:tag"""),{"tag":TAG}).scalars().all()
        identities=conn.execute(text("""SELECT DISTINCT anonymous_id FROM analytics.events
          WHERE properties->>'simulation'=:tag"""),{"tag":TAG}).scalars().all()
        conn.execute(text("DELETE FROM analytics.events WHERE properties->>'simulation'=:tag"),{"tag":TAG})
        if sessions:
            conn.execute(text("""DELETE FROM analytics.sessions s WHERE s.session_id=ANY(:ids)
              AND NOT EXISTS (SELECT 1 FROM analytics.events e WHERE e.session_id=s.session_id)"""),{"ids":sessions})
        if identities:
            conn.execute(text("""DELETE FROM analytics.identities i WHERE i.anonymous_id=ANY(:ids)
              AND NOT EXISTS (SELECT 1 FROM analytics.sessions s WHERE s.anonymous_id=i.anonymous_id)"""),{"ids":identities})
        conn.execute(text("""DELETE FROM analytics.alerts WHERE left(message,length(:prefix))=:prefix"""),
                     {"prefix":f"[DEMO {TAG}] "})
    print("Đã xóa riêng event/phiên/identity thuộc demo và cảnh báo demo; dữ liệu khác được giữ nguyên.")


def main(remove: bool):
    if remove:
        cleanup();return
    import os
    if os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError("Không cho phép bơm dữ liệu mô phỏng engagement vào production")
    # Repeated demo runs replace only this script's tagged rows instead of accumulating.
    cleanup()
    now=datetime.now(timezone.utc).replace(microsecond=0)
    # The latest simulated day is yesterday UTC so the alert uses a complete day
    # and never writes future-dated activity into the shared analytics history.
    target=now.date()-timedelta(days=1)
    identities=set();sessions=[];events=[]
    event_names=["page_view","view_product","add_to_cart","begin_checkout","purchase"]
    # The previous 14 days have 120 visitors and 5 steps each. Today has only 12 visitors.
    for day_offset in range(14,-1,-1):
        day=target-timedelta(days=day_offset)
        visitors=12 if day_offset==0 else 120
        for i in range(visitors):
            anonymous_id=str(uuid.uuid5(NS,f"{TAG}:visitor:{i}"))
            session_id=str(uuid.uuid5(NS,f"{TAG}:session:{day}:{i}"))
            identities.add((anonymous_id,None))
            start=datetime.combine(day,datetime.min.time(),tzinfo=timezone.utc)+timedelta(hours=9,minutes=i%480)
            sessions.append((session_id,anonymous_id,None,start,start+timedelta(minutes=3),"demo","simulation"))
            path=event_names if day_offset else ["page_view"]
            for j,name in enumerate(path):
                event_id=str(uuid.uuid5(NS,f"{TAG}:event:{day}:{i}:{j}"))
                props={"simulation":TAG,"product_id":"synthetic-demo"}
                events.append((event_id,anonymous_id,None,session_id,name,start+timedelta(seconds=j*20),json.dumps(props)))
    with engine.begin() as conn:
        raw=conn.connection.driver_connection
        with raw.cursor() as cur:
            execute_values(cur,"INSERT INTO analytics.identities(anonymous_id,customer_id) VALUES %s ON CONFLICT(anonymous_id) DO NOTHING",list(identities),page_size=1000)
            execute_values(cur,"""INSERT INTO analytics.sessions(session_id,anonymous_id,customer_id,started_at,ended_at,device,source)
              VALUES %s ON CONFLICT(session_id) DO NOTHING""",sessions,page_size=1000)
            execute_values(cur,"""INSERT INTO analytics.events(event_id,anonymous_id,customer_id,session_id,event_name,ts,properties)
              VALUES %s ON CONFLICT(event_id) DO NOTHING""",events,page_size=5000)
    alerts=check_alerts(simulation_tag=TAG)
    print(f"Đã thêm {len(events)} event mô phỏng đến ngày {target}; cảnh báo chỉ được tính trên dữ liệu có tag riêng.")
    for alert in alerts: print("⚠️",alert["message"])
    if not alerts: print("Không vượt ngưỡng với dữ liệu đang có; xem xét cleanup event mô phỏng cũ hoặc đặt ngày thử nghiệm.")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--cleanup",action="store_true",help="xóa các event mô phỏng do script này tạo")
    main(parser.parse_args().cleanup)
