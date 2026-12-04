"""Commerce analytics: conversion funnel, cohorts, customer RFM, journeys and alerts."""
import numpy as np
import pandas as pd
from sqlalchemy import text
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from .db import engine

FUNNEL_STEPS = ["page_view", "view_product", "add_to_cart", "begin_checkout", "purchase"]
STEP_LABELS = {
    "page_view": "Vào cửa hàng", "view_product": "Xem sản phẩm",
    "add_to_cart": "Thêm vào giỏ", "begin_checkout": "Bắt đầu thanh toán",
    "purchase": "Đặt hàng thành công",
}


def q(sql: str, **params) -> pd.DataFrame:
    return pd.read_sql(text(sql), engine, params=params)


def _wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float] | None:
    """Return a 95% Wilson interval for a binomial rate; None for no denominator."""
    if total <= 0:
        return None
    p = successes / total
    scale = 1 + z * z / total
    center = (p + z * z / (2 * total)) / scale
    margin = z * np.sqrt((p * (1 - p) + z * z / (4 * total)) / total) / scale
    return round(max(0.0, center - margin), 4), round(min(1.0, center + margin), 4)


def overview(days: int = 30) -> dict:
    days = min(max(int(days), 1), 365)
    totals = q("""SELECT
      (SELECT count(*) FROM analytics.events WHERE ts >= now() - make_interval(days => :d)) AS events,
      (SELECT count(DISTINCT anonymous_id) FROM analytics.events WHERE ts >= now() - make_interval(days => :d)) AS active_users,
      (SELECT count(DISTINCT session_id) FROM analytics.events WHERE ts >= now() - make_interval(days => :d)) AS sessions,
      (SELECT count(*) FROM commerce.orders WHERE created_at >= now() - make_interval(days => :d) AND status <> 'cancelled') AS orders,
      (SELECT coalesce(sum(total),0) FROM commerce.orders WHERE created_at >= now() - make_interval(days => :d) AND payment_status = 'paid') AS revenue""", d=days).iloc[0]
    daily = q("""SELECT date_trunc('day', ts)::date::text AS day,
      count(DISTINCT anonymous_id) AS dau, count(*) AS events,
      count(*) FILTER (WHERE event_name='view_product') AS product_views,
      count(*) FILTER (WHERE event_name='add_to_cart') AS add_to_cart,
      count(*) FILTER (WHERE event_name='purchase' AND EXISTS (
        SELECT 1 FROM commerce.orders o
        WHERE o.order_id::text=events.properties->>'order_id' AND o.status<>'cancelled')) AS purchases
      FROM analytics.events WHERE ts >= now() - make_interval(days => :d)
      GROUP BY 1 ORDER BY 1""", d=days)
    return {"totals": {"events": int(totals.events), "active_users": int(totals.active_users),
                       "sessions": int(totals.sessions), "orders": int(totals.orders),
                       "revenue": float(totals.revenue)},
            "daily": daily.to_dict("records")}


DEMO_SOURCE = "demo_simulated"
# Excludes sessions written by scripts/seed_demo_customers.py (scripted 100% checkout→purchase).
_NOT_DEMO = """(NOT :exclude_demo OR NOT EXISTS (SELECT 1 FROM analytics.sessions ds
      WHERE ds.session_id=e.session_id AND ds.source='demo_simulated'))"""


def _funnel_pivot(days: int, exclude_demo: bool) -> pd.DataFrame:
    """First timestamp of each funnel step per session (columns in FUNNEL_STEPS order)."""
    days = min(max(int(days), 1), 365)
    # Purchase steps only count when linked to a non-cancelled order (local data-quality rule);
    # scripted demo sessions are excluded on request (PR #1).
    df = q(f"""SELECT session_id, event_name, min(ts) AS ts FROM analytics.events e
      WHERE event_name = ANY(:steps) AND ts >= now() - make_interval(days => :d) AND {_NOT_DEMO}
        AND (event_name<>'purchase' OR EXISTS (
          SELECT 1 FROM commerce.orders o
          WHERE o.order_id::text=e.properties->>'order_id' AND o.status<>'cancelled'))
      GROUP BY session_id,event_name""", steps=FUNNEL_STEPS, d=days, exclude_demo=bool(exclude_demo))
    if df.empty:
        return pd.DataFrame(columns=FUNNEL_STEPS)
    return df.pivot(index="session_id", columns="event_name", values="ts").reindex(columns=FUNNEL_STEPS)


def funnel_from_pivot(pivot: pd.DataFrame) -> list[dict]:
    """Strict, time-ordered funnel: a step counts only if it happens after the previous one."""
    if pivot.empty:
        return []
    alive = pivot[FUNNEL_STEPS[0]].notna()
    out, first = [], None
    for i, step in enumerate(FUNNEL_STEPS):
        if i:
            alive &= pivot[step].notna() & (pivot[step] >= pivot[FUNNEL_STEPS[i - 1]])
        n = int(alive.sum())
        first = first or n
        previous = out[-1]["sessions"] if out else n
        prev_ci = _wilson_interval(n, previous)
        start_ci = _wilson_interval(n, first)
        median_minutes=None
        if i:
            elapsed=(pivot.loc[alive,step]-pivot.loc[alive,FUNNEL_STEPS[i-1]]).dt.total_seconds()/60
            if not elapsed.empty:
                median_minutes=round(float(elapsed.median()),1)
        out.append({"step": step, "label": STEP_LABELS[step], "sessions": n,
                    "users": n, "conv_from_prev": round(n / previous, 4) if previous else 0,
                    "conv_from_start": round(n / first, 4) if first else 0,
                    "conv_ci95_from_prev": list(prev_ci) if prev_ci else None,
                    "conv_ci95_from_start": list(start_ci) if start_ci else None,
                    "sample_reliability": "low" if previous < 30 or n < 10 or previous - n < 10 else "descriptive",
                    "median_minutes_from_prev":median_minutes})
    return out


def funnel_order_issues(pivot: pd.DataFrame) -> dict:
    """Sessions where a later funnel step has an earlier timestamp than a previous step.

    The strict funnel drops those sessions, so a high share skews conversion rates.
    """
    if pivot.empty:
        return {"sessions_checked": 0, "out_of_order": 0, "rate": 0.0}
    num = pivot.apply(lambda col: pd.to_datetime(col, utc=True).astype("int64").where(col.notna()))
    checked = num.notna().sum(axis=1) >= 2
    prev_max = num.cummax(axis=1).ffill(axis=1).shift(1, axis=1)
    bad = (num < prev_max).any(axis=1) & checked
    total = int(checked.sum())
    return {"sessions_checked": total, "out_of_order": int(bad.sum()),
            "rate": round(int(bad.sum()) / total, 4) if total else 0.0}


def funnel(days: int = 30, role: str | None = None, exclude_demo: bool = False) -> list[dict]:
    del role  # customer funnels are session-based, so no user-role filter applies.
    return funnel_from_pivot(_funnel_pivot(days, exclude_demo))


def funnel_with_quality(days: int = 30, exclude_demo: bool = False) -> tuple[list[dict], dict]:
    pivot = _funnel_pivot(days, exclude_demo)
    return funnel_from_pivot(pivot), funnel_order_issues(pivot)


def device_breakdown(days: int = 30, exclude_demo: bool = False) -> list[dict]:
    days = min(max(int(days), 1), 365)
    df = q(f"""SELECT coalesce(nullif(s.device,''),'unknown') AS device,
        count(DISTINCT e.session_id) AS sessions,
        count(DISTINCT e.session_id) FILTER (WHERE e.event_name='purchase') AS purchase_sessions
      FROM analytics.events e LEFT JOIN analytics.sessions s USING(session_id)
      WHERE e.ts >= now() - make_interval(days => :d) AND {_NOT_DEMO}
      GROUP BY 1 ORDER BY 2 DESC""", d=days, exclude_demo=bool(exclude_demo))
    total = int(df["sessions"].sum()) if not df.empty else 0
    return [{"device": str(r.device), "sessions": int(r.sessions), "share": round(r.sessions / total, 4) if total else 0,
             "purchase_rate": round(r.purchase_sessions / r.sessions, 4) if r.sessions else 0}
            for r in df.itertuples()]


def demo_session_count(days: int = 30) -> int:
    days = min(max(int(days), 1), 365)
    return int(q("""SELECT count(DISTINCT e.session_id) AS n FROM analytics.events e
      JOIN analytics.sessions s USING(session_id)
      WHERE s.source='demo_simulated' AND e.ts >= now() - make_interval(days => :d)""", d=days).iloc[0]["n"])


def retention(max_weeks: int = 8) -> dict:
    max_weeks = min(max(int(max_weeks), 1), 52)
    df = q("""SELECT DISTINCT anonymous_id AS visitor_id,date_trunc('week',ts)::date AS wk
              FROM analytics.events""")
    if df.empty:
        return {"cohorts": [], "weeks": [], "matrix": [], "sizes": []}
    df["wk"] = pd.to_datetime(df["wk"])
    df["cohort"] = df.groupby("visitor_id")["wk"].transform("min")
    df["n"] = ((df["wk"] - df["cohort"]).dt.days // 7).astype(int)
    df = df[df["n"] <= max_weeks]
    matrix = df.pivot_table(index="cohort", columns="n", values="visitor_id", aggfunc="nunique")
    observed = matrix[0]
    last_week = df["wk"].max()
    weeks = list(range(max_weeks + 1))
    rows = []
    for cohort in matrix.index:
        row = []
        for offset in weeks:
            if cohort + pd.Timedelta(weeks=offset) > last_week:
                row.append(None)
            else:
                value = matrix.loc[cohort, offset] if offset in matrix.columns else 0
                value = 0 if pd.isna(value) else float(value)
                row.append(round(value / observed[cohort], 3) if observed[cohort] else 0)
        rows.append(row)
    return {"cohorts": [str(c.date()) for c in matrix.index], "weeks": weeks,
            "matrix": rows, "sizes": [int(n) for n in observed]}


SEG_NAMES = ["Khách hàng giá trị cao", "Khách mua thường xuyên", "Khách có tiềm năng", "Khách cần kích hoạt lại"]


BEHAVIOR_SEGMENTS = {
    "loyal": ("Khách trung thành", "Từ 3 đơn đã thanh toán, lần mua gần nhất trong 45 ngày.",
              "Ưu tiên chăm sóc, gợi ý sản phẩm bổ trợ và chương trình khách hàng thân thiết."),
    "repeat": ("Khách mua lại gần đây", "Từ 2 đơn đã thanh toán, lần mua gần nhất trong 60 ngày.",
               "Gợi ý sản phẩm liên quan và khuyến khích lần mua tiếp theo."),
    "new_buyer": ("Khách vừa mua lần đầu", "Có 1 đơn đã thanh toán trong 45 ngày gần đây.",
                  "Hướng dẫn sử dụng, chăm sóc sau mua và đề xuất sản phẩm phù hợp."),
    "at_risk": ("Khách mua có nguy cơ rời bỏ", "Đã mua trước đây nhưng không mua lại trong 46–120 ngày.",
                "Gửi nội dung tái kích hoạt có liên quan đến danh mục từng mua."),
    "lapsed": ("Khách mua lâu chưa quay lại", "Đã mua nhưng hơn 120 ngày chưa mua lại.",
               "Thử chiến dịch quay lại có giới hạn; theo dõi phản hồi trước khi tăng ưu đãi."),
    "cart_intent": ("Đang cân nhắc, có ý định mua", "Chưa có đơn trả tiền, có thêm giỏ trong 30 ngày.",
                    "Nhắc giỏ hàng và kiểm tra rào cản về giá, phí giao hàng hoặc tồn kho."),
    "active_browser": ("Đang khám phá sản phẩm", "Chưa có đơn trả tiền, có hoạt động trong 30 ngày.",
                       "Cải thiện khám phá sản phẩm và gợi ý theo danh mục đã xem."),
    "inactive": ("Chưa có hoạt động gần đây", "Không có đơn trả tiền hoặc hoạt động ghi nhận trong 30 ngày.",
                 "Kiểm tra khả năng liên hệ và chỉ gửi nội dung phù hợp theo sự đồng ý của khách."),
    "new_lead": ("Khách mới, chưa đủ dữ liệu", "Tài khoản tạo trong 14 ngày, chưa mua và chưa có hành vi đủ rõ.",
                 "Thu thập tín hiệu tự nguyện; chưa gán nhãn rời bỏ hoặc gửi ưu đãi quá sớm."),
}


def behavior_segments(include_customers: bool = False) -> list[dict]:
    """Explainable, mutually exclusive lifecycle groups based on observed commerce behavior."""
    df = q("""WITH paid_orders AS (
        SELECT customer_id,
          count(*) FILTER (WHERE payment_status='paid' AND status<>'cancelled') AS paid_orders,
          coalesce(sum(total) FILTER (WHERE payment_status='paid' AND status<>'cancelled'),0) AS paid_revenue,
          max(created_at) FILTER (WHERE payment_status='paid' AND status<>'cancelled') AS last_purchase
        FROM commerce.orders GROUP BY customer_id
      ), activity AS (
        SELECT coalesce(e.customer_id,i.customer_id) AS customer_id,
          max(e.ts) AS last_activity,
          count(*) FILTER (WHERE e.ts>=now()-interval '30 days' AND e.event_name='add_to_cart') AS carts_30d,
          count(*) FILTER (WHERE e.ts>=now()-interval '30 days' AND e.event_name='view_product') AS views_30d,
          count(*) FILTER (WHERE e.ts>=now()-interval '30 days' AND e.event_name='search') AS searches_30d,
          count(*) FILTER (WHERE e.ts>=now()-interval '30 days' AND e.event_name='begin_checkout') AS checkouts_30d,
          count(*) FILTER (WHERE e.ts>=now()-interval '30 days' AND e.event_name='assistant_message') AS assistant_messages_30d,
          count(DISTINCT e.properties->>'product_id') FILTER
            (WHERE e.ts>=now()-interval '30 days' AND e.event_name='view_product') AS distinct_products_30d,
          sum(CASE e.event_name WHEN 'view_product' THEN .2 WHEN 'search' THEN .35 WHEN 'assistant_message' THEN .1
                WHEN 'add_to_cart' THEN 1.0 WHEN 'begin_checkout' THEN 1.5 ELSE 0 END
              * exp(-ln(2)*greatest(extract(epoch FROM (now()-e.ts))/86400,0)/30))
            FILTER (WHERE e.ts>=now()-interval '120 days') AS decayed_intent,
          count(*) FILTER (WHERE e.ts>=now()-interval '90 days') AS events_90d
        FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
        WHERE e.customer_id IS NOT NULL OR i.customer_id IS NOT NULL GROUP BY 1
      ), category_signals AS (
        SELECT customer_id,category_id,sum(weight*exp(-ln(2)*greatest(extract(epoch FROM (now()-ts))/86400,0)/60)) AS score
        FROM (
          SELECT coalesce(e.customer_id,i.customer_id) AS customer_id,p.category_id,e.ts,
            CASE e.event_name WHEN 'view_product' THEN .2 ELSE 1.0 END AS weight
          FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
          JOIN commerce.products p ON p.product_id::text=e.properties->>'product_id'
          WHERE e.event_name IN ('view_product','add_to_cart') AND e.ts>=now()-interval '180 days'
          UNION ALL
          SELECT coalesce(e.customer_id,o.customer_id),p.category_id,e.ts,3.0
          FROM analytics.events e JOIN commerce.orders o ON o.order_id::text=e.properties->>'order_id'
          JOIN commerce.order_items oi USING(order_id) JOIN commerce.products p USING(product_id)
          WHERE e.event_name='purchase' AND o.payment_status='paid' AND o.status<>'cancelled'
            AND e.ts>=now()-interval '180 days'
        ) signals WHERE customer_id IS NOT NULL GROUP BY customer_id,category_id
      ), favorite_category AS (
        SELECT DISTINCT ON(cs.customer_id) cs.customer_id,c.name AS category
        FROM category_signals cs JOIN commerce.categories c USING(category_id)
        ORDER BY cs.customer_id,cs.score DESC,c.name
      ), open_carts AS (
        SELECT c.customer_id,sum(i.quantity) AS active_cart_items,
          sum(i.quantity) FILTER(WHERE c.updated_at<now()-interval '1 hour') AS abandoned_cart_items,
          max(c.updated_at) AS cart_last_activity
        FROM commerce.carts c JOIN commerce.cart_items i USING(cart_id)
        WHERE c.customer_id IS NOT NULL GROUP BY c.customer_id
      )
      SELECT c.customer_id::text AS customer_id,
        c.created_at,
        coalesce(o.paid_orders,0)::int AS paid_orders,coalesce(o.paid_revenue,0)::float AS paid_revenue,
        o.last_purchase,a.last_activity,fc.category AS favorite_category,coalesce(oc.active_cart_items,0)::int AS active_cart_items,
        coalesce(a.carts_30d,0)::int AS carts_30d,
        coalesce(a.views_30d,0)::int AS views_30d,coalesce(a.searches_30d,0)::int AS searches_30d,
        coalesce(a.checkouts_30d,0)::int AS checkouts_30d,
        coalesce(a.assistant_messages_30d,0)::int AS assistant_messages_30d,
        coalesce(a.distinct_products_30d,0)::int AS distinct_products_30d,
        coalesce(a.decayed_intent,0)::float AS decayed_intent,
        coalesce(oc.abandoned_cart_items,0)::int AS abandoned_cart_items,
        EXTRACT(EPOCH FROM (now()-oc.cart_last_activity))/86400 AS cart_recency_days,
        coalesce(a.events_90d,0)::int AS events_90d,
        EXTRACT(EPOCH FROM (now()-o.last_purchase))/86400 AS purchase_recency_days,
        EXTRACT(EPOCH FROM (now()-a.last_activity))/86400 AS activity_recency_days
      FROM commerce.customers c LEFT JOIN paid_orders o USING(customer_id)
      LEFT JOIN activity a USING(customer_id) LEFT JOIN favorite_category fc USING(customer_id)
      LEFT JOIN open_carts oc USING(customer_id) WHERE c.active""")
    if df.empty:
        return []

    def classify(row) -> str:
        orders = int(row.paid_orders)
        purchase_age = float(row.purchase_recency_days) if pd.notna(row.purchase_recency_days) else None
        activity_age = float(row.activity_recency_days) if pd.notna(row.activity_recency_days) else None
        cart_age=float(row.cart_recency_days) if pd.notna(row.cart_recency_days) else None
        if int(row.active_cart_items)>0 and cart_age is not None and cart_age<=30 and (purchase_age is None or purchase_age>30):
            return "cart_intent"
        if orders >= 3 and purchase_age is not None and purchase_age <= 45:
            return "loyal"
        if orders >= 2 and purchase_age is not None and purchase_age <= 60:
            return "repeat"
        if orders == 1 and purchase_age is not None and purchase_age <= 45:
            return "new_buyer"
        if orders > 0 and purchase_age is not None and purchase_age <= 120:
            return "at_risk"
        if orders > 0:
            return "lapsed"
        account_age = max((pd.Timestamp.now(tz="UTC") - pd.Timestamp(row.created_at)).total_seconds()/86400, 0)
        if activity_age is None and account_age <= 14:
            return "new_lead"
        if int(row.carts_30d) > 0 and activity_age is not None and activity_age <= 30:
            return "cart_intent"
        if activity_age is not None and activity_age <= 30:
            return "active_browser"
        return "inactive"

    df["segment_key"] = df.apply(classify, axis=1)
    # Transparent heuristic scores (0–100), not calibrated probabilities.
    def risk_factors(row) -> dict[str, int]:
        purchase_age = float(row.purchase_recency_days) if pd.notna(row.purchase_recency_days) else 0.0
        activity_age = float(row.activity_recency_days) if pd.notna(row.activity_recency_days) else 0.0
        return {"purchase_staleness": round(min(purchase_age,180)/180*55),
          "purchase_gap_over_60d":25 if row.paid_orders>0 and purchase_age>60 else 0,
          "no_recent_activity":20 if row.paid_orders>0 and (activity_age>30 or pd.isna(row.activity_recency_days)) else 0,
          "active_cart_mitigation":-min((int(row.carts_30d)+int(row.active_cart_items))*3,12)}
    def intent_factors(row) -> dict[str,int]:
        return {"decayed_interactions":round(min(float(row.decayed_intent)*18,45)),
          "recent_cart_events":min(int(row.carts_30d)*8,24),
          "open_cart_items":min(int(row.active_cart_items)*6,18),
          "recent_checkouts":min(int(row.checkouts_30d)*10,20),
          "assistant_conversations":min(int(row.assistant_messages_30d)*2,6),
          "purchase_history":min(int(row.paid_orders)*3,9)}
    df["risk_factors"] = df.apply(risk_factors, axis=1)
    df["intent_factors"] = df.apply(intent_factors, axis=1)
    df["churn_risk_score"] = df.risk_factors.map(lambda factors:min(100,max(0,sum(factors.values()))))
    df["purchase_intent_score"] = df.intent_factors.map(lambda factors:min(100,max(0,sum(factors.values()))))
    total = len(df)
    result = []
    for key, (name, criteria, action) in BEHAVIOR_SEGMENTS.items():
        members = df[df.segment_key == key]
        if members.empty:
            continue
        last_activity = members["activity_recency_days"].dropna()
        categories = members["favorite_category"].dropna().value_counts()
        favorite_category = str(categories.index[0]) if len(categories) else "Chưa đủ dữ liệu"
        result.append({
            "key": key, "segment": name, "description": criteria, "recommended_action": action,
            "customers": int(len(members)), "users": int(len(members)), "pct": round(len(members)/total, 4),
            "avg_paid_orders": round(float(members.paid_orders.mean()), 2),
            "avg_paid_revenue": round(float(members.paid_revenue.mean()), 2),
            "avg_churn_risk_score": round(float(members.churn_risk_score.mean()), 1),
            "avg_purchase_intent_score": round(float(members.purchase_intent_score.mean()), 1),
            "paid_customer_rate": round(float((members.paid_orders > 0).mean()), 4),
            "favorite_category": favorite_category,
            "avg_days_since_activity": round(float(last_activity.mean()), 1) if len(last_activity) else None,
            "evidence": {"paid_order_customers": int((members.paid_orders > 0).sum()),
                         "cart_events_30d": int(members.carts_30d.sum()),
                         "product_views_30d": int(members.views_30d.sum()),
                         "repeat_product_views_30d": int((members.views_30d-members.distinct_products_30d).clip(lower=0).sum()),
                         "searches_30d": int(members.searches_30d.sum()),
                         "assistant_messages_30d": int(members.assistant_messages_30d.sum()),
                         "checkout_events_30d": int(members.checkouts_30d.sum()),
                         "active_cart_items": int(members.active_cart_items.sum()),
                         "abandoned_cart_items": int(members.abandoned_cart_items.sum()),
                         "decayed_intent_30d_half_life": round(float(members.decayed_intent.sum()), 2)},
            **({"customer_details": [{"customer_id": str(row.customer_id), "segment_key": key,
                "churn_risk_score": int(row.churn_risk_score), "purchase_intent_score": int(row.purchase_intent_score),
                "score_factors":{"churn_risk":row.risk_factors,"purchase_intent":row.intent_factors},
                "classification_reason":BEHAVIOR_SEGMENTS[key][1],
                "evidence": {"paid_orders": int(row.paid_orders), "views_30d": int(row.views_30d),
                    "repeat_views_30d": max(int(row.views_30d)-int(row.distinct_products_30d), 0),
                    "searches_30d": int(row.searches_30d), "carts_30d": int(row.carts_30d),
                    "checkouts_30d": int(row.checkouts_30d), "active_cart_items": int(row.active_cart_items),
                    "assistant_messages_30d": int(row.assistant_messages_30d),
                    "abandoned_cart_items": int(row.abandoned_cart_items),
                    "favorite_category": row.favorite_category, "decayed_intent": round(float(row.decayed_intent), 3)}}
                for row in members.itertuples()]} if include_customers else {}),
        })
    return result


def capture_behavior_snapshot(snapshot_date=None) -> dict:
    """Persist one explainable customer assignment per day; safe to rerun."""
    from datetime import date
    day = snapshot_date or date.today()
    groups = behavior_segments(include_customers=True)
    rows = [customer for group in groups for customer in group["customer_details"]]
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO analytics.customer_segment_snapshots
          (snapshot_date,customer_id,segment_key,churn_risk_score,purchase_intent_score,evidence)
          VALUES (:day,:customer,:segment,:risk,:intent,CAST(:evidence AS jsonb))
          ON CONFLICT(snapshot_date,customer_id) DO UPDATE SET segment_key=EXCLUDED.segment_key,
            churn_risk_score=EXCLUDED.churn_risk_score,purchase_intent_score=EXCLUDED.purchase_intent_score,
            evidence=EXCLUDED.evidence"""), [
            {"day": day, "customer": row["customer_id"], "segment": row["segment_key"],
             "risk": row["churn_risk_score"], "intent": row["purchase_intent_score"],
             "evidence": __import__("json").dumps({**row["evidence"],
               "classification_reason":row["classification_reason"],"score_factors":row["score_factors"]})} for row in rows
        ])
    return {"snapshot_date": str(day), "customers": len(rows)}


def behavior_segment_history(days: int = 90) -> dict:
    days = min(max(int(days), 2), 365)
    with engine.connect() as conn:
        counts = conn.execute(text("""SELECT snapshot_date,segment_key,count(*) AS customers,
          round(avg(churn_risk_score)::numeric,1) AS avg_churn_risk,
          round(avg(purchase_intent_score)::numeric,1) AS avg_purchase_intent
          FROM analytics.customer_segment_snapshots WHERE snapshot_date>=current_date-make_interval(days=>:days)
          GROUP BY snapshot_date,segment_key ORDER BY snapshot_date,segment_key"""), {"days": days}).mappings().all()
        transitions = conn.execute(text("""WITH ordered AS (
          SELECT customer_id,snapshot_date,segment_key,lag(segment_key) OVER(PARTITION BY customer_id ORDER BY snapshot_date) AS previous
          FROM analytics.customer_segment_snapshots WHERE snapshot_date>=current_date-make_interval(days=>:days))
          SELECT snapshot_date,previous AS from_segment,segment_key AS to_segment,count(*) AS customers
          FROM ordered WHERE previous IS NOT NULL AND previous<>segment_key
          GROUP BY snapshot_date,previous,segment_key ORDER BY snapshot_date,customers DESC"""), {"days": days}).mappings().all()
        performance = conn.execute(text("""SELECT s.snapshot_date,s.segment_key,count(*) AS cohort_customers,
          count(DISTINCT s.customer_id) FILTER (WHERE o.order_id IS NOT NULL) AS converted_customers,
          round((count(DISTINCT s.customer_id) FILTER (WHERE o.order_id IS NOT NULL)::numeric/
            nullif(count(*),0)),4) AS conversion_7d,
          round((coalesce(sum(o.total),0)::numeric/nullif(count(DISTINCT s.customer_id),0)),2) AS revenue_7d_per_customer
          FROM analytics.customer_segment_snapshots s
          LEFT JOIN commerce.orders o ON o.customer_id=s.customer_id AND o.payment_status='paid'
            AND o.status<>'cancelled' AND o.created_at>=s.created_at
            AND o.created_at<s.created_at+interval '7 days'
          WHERE s.snapshot_date>=current_date-make_interval(days=>:days)
            AND s.snapshot_date<=current_date-7
          GROUP BY s.snapshot_date,s.segment_key ORDER BY s.snapshot_date,s.segment_key"""), {"days":days}).mappings().all()
    return {"daily": [dict(row) for row in counts], "transitions": [dict(row) for row in transitions],
            "cohort_performance":[dict(row) for row in performance]}


def segment_campaign_results(campaign_id: str | None = None) -> list[dict]:
    """Intent-to-treat conversion and revenue after randomized segment assignment."""
    sql="""WITH outcomes AS (
      SELECT a.campaign_id,a.variant,a.customer_id,a.exposed_at,
        count(o.order_id) FILTER(WHERE o.order_id IS NOT NULL) AS orders,
        coalesce(sum(o.total),0) AS revenue
      FROM analytics.segment_campaign_assignments a
      JOIN analytics.segment_campaigns c USING(campaign_id)
      LEFT JOIN commerce.orders o ON o.customer_id=a.customer_id AND o.payment_status='paid'
        AND o.status<>'cancelled' AND o.created_at>=a.assigned_at
        AND o.created_at<a.assigned_at+interval '7 days'
      WHERE c.status='exposed' AND a.assigned_at<=now()-interval '7 days'
        AND (:campaign_id IS NULL OR a.campaign_id::text=:campaign_id)
      GROUP BY a.campaign_id,a.variant,a.customer_id,a.exposed_at
    ), grouped AS (
      SELECT campaign_id,variant,count(*) AS mature_customers,
        count(*) FILTER(WHERE orders>0) AS converted_customers,
        round(count(*) FILTER(WHERE orders>0)::numeric/nullif(count(*),0),4) AS conversion_7d,
        round(sum(revenue)::numeric/nullif(count(*),0),2) AS revenue_per_customer_7d,
        count(*) FILTER(WHERE exposed_at IS NOT NULL) AS actually_exposed
      FROM outcomes GROUP BY campaign_id,variant
    ) SELECT c.campaign_id::text,c.name,c.segment_key,c.status,c.control_share,
      count(a.customer_id) FILTER(WHERE a.variant='control') AS control_assigned,
      count(a.customer_id) FILTER(WHERE a.variant='treatment') AS treatment_assigned,
      coalesce(max(g.mature_customers) FILTER(WHERE g.variant='control'),0) AS control_mature,
      coalesce(max(g.mature_customers) FILTER(WHERE g.variant='treatment'),0) AS treatment_mature,
      coalesce(max(g.converted_customers) FILTER(WHERE g.variant='control'),0) AS control_converted,
      coalesce(max(g.converted_customers) FILTER(WHERE g.variant='treatment'),0) AS treatment_converted,
      max(g.conversion_7d) FILTER(WHERE g.variant='control') AS control_conversion_7d,
      max(g.conversion_7d) FILTER(WHERE g.variant='treatment') AS treatment_conversion_7d,
      max(g.revenue_per_customer_7d) FILTER(WHERE g.variant='control') AS control_revenue_per_customer_7d,
      max(g.revenue_per_customer_7d) FILTER(WHERE g.variant='treatment') AS treatment_revenue_per_customer_7d,
      count(a.customer_id) FILTER(WHERE a.variant='treatment' AND a.exposed_at IS NOT NULL) AS actually_exposed
      FROM analytics.segment_campaigns c JOIN analytics.segment_campaign_assignments a USING(campaign_id)
      LEFT JOIN grouped g USING(campaign_id,variant) WHERE (:campaign_id IS NULL OR c.campaign_id::text=:campaign_id)
      GROUP BY c.campaign_id,c.name,c.segment_key,c.status,c.control_share ORDER BY c.created_at DESC"""
    rows=q(sql,campaign_id=campaign_id)
    result=[]
    for row in rows.to_dict("records"):
        control=row["control_conversion_7d"]
        treatment=row["treatment_conversion_7d"]
        row["absolute_lift"]=(round(float(treatment)-float(control),4) if control is not None and treatment is not None else None)
        row["relative_lift"]=(round((float(treatment)-float(control))/float(control),4)
                               if control is not None and treatment is not None and float(control)>0 else None)
        n0=int(row["control_mature"] or 0); n1=int(row["treatment_mature"] or 0)
        row["mature"]=(n0>0 and n1>0)
        if row["mature"]:
            p0=float(control or 0); p1=float(treatment or 0)
            se=(p0*(1-p0)/n0+p1*(1-p1)/n1)**.5
            row["lift_ci_95"]=[round((p1-p0)-1.96*se,4),round((p1-p0)+1.96*se,4)]
            row["signal_status"]=("small_sample" if min(n0,n1)<30 else
              "positive_signal" if row["lift_ci_95"][0]>0 else
              "negative_signal" if row["lift_ci_95"][1]<0 else "inconclusive")
        else:
            row["lift_ci_95"]=None;row["signal_status"]="awaiting_7d_window"
        result.append(row)
    return result


def segments(k: int = 4, mode: str = "rfm") -> list[dict]:
    if mode in {"behavior", "lifecycle"}:
        return behavior_segments()
    if mode in {"preference", "rfm_preference", "interest"}:
        from .preferences import preference_segments
        return preference_segments()
    df = q("""WITH order_features AS (
       -- RFM is based on completed revenue, not pending COD orders or failed/refunded payments.
       SELECT customer_id,count(*) FILTER(WHERE payment_status='paid' AND status<>'cancelled') AS frequency,
        coalesce(sum(total) FILTER(WHERE payment_status='paid' AND status<>'cancelled'),0) AS monetary,
        max(created_at) FILTER(WHERE payment_status='paid' AND status<>'cancelled') AS last_order
       FROM commerce.orders GROUP BY customer_id),
      event_features AS (SELECT customer_id,max(ts) AS last_event FROM analytics.events
        WHERE customer_id IS NOT NULL GROUP BY customer_id)
       SELECT c.customer_id::text AS customer_id,
        EXTRACT(EPOCH FROM (now()-coalesce(o.last_order,e.last_event,c.created_at)))/86400 AS recency,
        coalesce(o.frequency,0) AS frequency,coalesce(o.monetary,0) AS monetary
       FROM commerce.customers c LEFT JOIN order_features o USING(customer_id)
       LEFT JOIN event_features e USING(customer_id)""")
    if k < 2 or len(df) < k:
        return []
    cols = ["recency", "frequency", "monetary"]
    X = StandardScaler().fit_transform(np.log1p(df[cols].astype(float).clip(lower=0)))
    # Duplicate RFM profiles can produce fewer distinct clusters than requested.
    # Cap k to distinct feature rows so the API never returns empty/unstable segments.
    effective_k = min(k, len(np.unique(X, axis=0)))
    if effective_k < 2:
        return []
    df["cluster"] = KMeans(n_clusters=effective_k, n_init=10, random_state=42).fit_predict(X)
    profile = df.groupby("cluster")[cols].mean()
    score = profile["frequency"].rank() + profile["monetary"].rank() - profile["recency"].rank()
    order = list(score.sort_values(ascending=False).index)
    result = []
    for rank, cluster in enumerate(order):
        sub = df[df.cluster == cluster]
        result.append({"segment": SEG_NAMES[rank] if effective_k == 4 else f"Nhóm {rank + 1}",
          "customers": int(len(sub)), "users": int(len(sub)), "pct": round(len(sub) / len(df), 3),
          "avg_recency_days": round(float(profile.loc[cluster,"recency"]),1),
          "avg_orders": round(float(profile.loc[cluster,"frequency"]),1),
          "avg_revenue": round(float(profile.loc[cluster,"monetary"]),2)})
    return result


def search_insights(days: int = 30) -> dict:
    days=min(max(int(days),1),365)
    rows=q("""WITH searches AS (
      SELECT id,session_id,ts,properties->>'query' AS query,coalesce(properties->>'mode','keyword') AS mode,
        nullif(properties->>'result_count','')::int AS result_count,
        coalesce(properties->'result_product_ids','[]'::jsonb) AS result_product_ids
      FROM analytics.events WHERE event_name='search' AND ts>=now()-make_interval(days=>:days)
        AND coalesce(properties->>'query','')<>''), enriched AS (
      SELECT s.*,
        EXISTS(SELECT 1 FROM analytics.events v WHERE v.session_id=s.session_id AND v.event_name='view_product'
          AND v.ts>=s.ts AND ((jsonb_array_length(s.result_product_ids)>0 AND
            v.properties->>'product_id'=ANY(ARRAY(SELECT jsonb_array_elements_text(s.result_product_ids)))) OR
            (jsonb_array_length(s.result_product_ids)=0 AND v.properties->>'ref' IN ('search','assistant')
             AND v.properties->>'query'=s.query))) AS clicked,
        EXISTS(SELECT 1 FROM analytics.events a WHERE a.session_id=s.session_id AND a.event_name='add_to_cart'
          AND a.ts>=s.ts AND (jsonb_array_length(s.result_product_ids)=0 OR
            a.properties->>'product_id'=ANY(ARRAY(SELECT jsonb_array_elements_text(s.result_product_ids))))) AS added_to_cart,
        EXISTS(SELECT 1 FROM analytics.events p JOIN commerce.order_items oi
          ON oi.order_id::text=p.properties->>'order_id'
          JOIN commerce.orders verified_order ON verified_order.order_id=oi.order_id
          WHERE p.session_id=s.session_id AND p.event_name='purchase' AND p.ts>=s.ts
            AND verified_order.status<>'cancelled'
            AND (jsonb_array_length(s.result_product_ids)=0 OR oi.product_id::text=ANY(ARRAY(SELECT jsonb_array_elements_text(s.result_product_ids))))) AS purchased
      FROM searches s)
      SELECT * FROM enriched""",days=days)
    if rows.empty:
        return {"total_searches":0,"no_result_rate":0.0,"click_rate":0.0,"add_to_cart_rate":0.0,"purchase_rate":0.0,
                "top_queries":[],"by_mode":[],"rising_queries":[]}
    total=len(rows)
    def summarize(frame:pd.DataFrame)->dict:
        known=frame["result_count"].notna()
        no_result=float(frame.loc[known,"result_count"].eq(0).mean()) if known.any() else 0.0
        return {"searches":int(len(frame)),"no_result_rate":round(no_result,3),
                "click_rate":round(float(frame["clicked"].mean()),3),
                "add_to_cart_rate":round(float(frame["added_to_cart"].mean()),3),
                "purchase_rate":round(float(frame["purchased"].mean()),3)}
    summary=summarize(rows)
    grouped=rows.groupby("query",dropna=True).agg(searches=("id","count"),no_result_rate=("result_count",lambda s:float(s[s.notna()].eq(0).mean()) if s.notna().any() else 0.0),
      click_rate=("clicked","mean"),purchase_rate=("purchased","mean")).reset_index().sort_values(["searches","query"],ascending=[False,True])
    top=[{"query":str(row.query),"searches":int(row.searches),"no_result_rate":round(float(row.no_result_rate),3),
          "click_rate":round(float(row.click_rate),3),"purchase_rate":round(float(row.purchase_rate),3)}
         for row in grouped.head(10).itertuples()]
    by_mode=[]
    for name,frame in rows.groupby("mode"):
        by_mode.append({"mode":str(name),**summarize(frame)})
    current_start=pd.Timestamp.now(tz="UTC")-pd.Timedelta(days=7)
    previous_start=current_start-pd.Timedelta(days=7)
    recent=rows[rows.ts>=current_start].groupby("query").size()
    previous=rows[(rows.ts>=previous_start)&(rows.ts<current_start)].groupby("query").size()
    rising=[]
    for query,count in recent.sort_values(ascending=False).items():
        old=int(previous.get(query,0))
        if int(count)>=2 and int(count)>old:
            rising.append({"query":str(query),"last_7_days":int(count),"prior_7_days":old,
                           "growth":round((int(count)-old)/max(old,1),2)})
        if len(rising)>=10: break
    return {"total_searches":total,**summary,"top_queries":top,"by_mode":by_mode,"rising_queries":rising}


def tracking_data_quality() -> dict:
    """Aggregate event-contract and commerce-linkage health without exposing PII."""
    row=q("""SELECT count(*) AS total_events,
      count(*) FILTER(WHERE event_name IN ('view_product','add_to_cart','remove_from_cart')
        AND coalesce(properties->>'product_id','')='') AS missing_product_id_events,
      count(*) FILTER(WHERE event_name='search' AND coalesce(properties->>'query','')='') AS missing_search_query_events,
      count(*) FILTER(WHERE coalesce(properties->>'demo_simulated','false')='true') AS demo_simulated_events,
      count(*) FILTER(WHERE coalesce(properties->>'demo_simulated','false')<>'true') AS unmarked_events,
      count(*) FILTER(WHERE event_name='search' AND coalesce(properties->>'demo_simulated','false')<>'true') AS unmarked_search_events,
      count(*) FILTER(WHERE event_name='search' AND coalesce(properties->>'demo_simulated','false')<>'true'
        AND coalesce(properties->>'query','')='') AS unmarked_missing_search_query_events,
      count(*) FILTER(WHERE schema_version=1) AS version_1_events,
      count(*) FILTER(WHERE schema_version<>1) AS other_version_events,
      max(ts) AS last_event_at,max(received_at) AS last_received_at
      FROM analytics.events""").iloc[0]
    purchase=q("""SELECT count(*) AS purchase_events,
      count(*) FILTER(WHERE coalesce(p.properties->>'order_id','')='') AS purchase_missing_order_id,
      count(*) FILTER(WHERE coalesce(p.properties->>'order_id','')<>'' AND o.order_id IS NULL) AS purchase_unknown_order_id,
      count(*) FILTER(WHERE o.order_id IS NULL) AS unmatched_purchase_events,
      count(*) FILTER(WHERE p.customer_id IS NULL) AS purchase_without_customer_id,
      count(*) FILTER(WHERE coalesce(p.properties->>'demo_simulated','false')='true') AS demo_purchase_events,
      count(*) FILTER(WHERE coalesce(p.properties->>'demo_simulated','false')='true' AND o.order_id IS NULL) AS demo_unmatched_purchase_events,
      count(*) FILTER(WHERE coalesce(p.properties->>'demo_simulated','false')<>'true') AS unmarked_purchase_events,
      count(*) FILTER(WHERE coalesce(p.properties->>'demo_simulated','false')<>'true' AND o.order_id IS NULL) AS unmarked_unmatched_purchase_events
      FROM analytics.events p LEFT JOIN commerce.orders o
        ON o.order_id::text=p.properties->>'order_id'
      WHERE p.event_name='purchase'""").iloc[0]
    missing_search_by_source=q("""SELECT coalesce(properties->>'source','<missing>') AS source,count(*) AS events
      FROM analytics.events WHERE event_name='search' AND coalesce(properties->>'query','')=''
      GROUP BY 1 ORDER BY events DESC,source""")
    missing_search_by_month=q("""SELECT to_char(date_trunc('month',ts),'YYYY-MM') AS month,count(*) AS events
      FROM analytics.events WHERE event_name='search' AND coalesce(properties->>'query','')=''
      GROUP BY 1 ORDER BY 1""")
    total=int(row.total_events);purchases=int(purchase.purchase_events);unmatched=int(purchase.unmatched_purchase_events)
    return {"total_events":total,"purchase_events":purchases,
      "matched_purchase_events":purchases-unmatched,"unmatched_purchase_events":unmatched,
      "purchase_link_rate":round((purchases-unmatched)/purchases,4) if purchases else None,
      "purchase_missing_order_id":int(purchase.purchase_missing_order_id),
      "purchase_unknown_order_id":int(purchase.purchase_unknown_order_id),
      "purchase_without_customer_id":int(purchase.purchase_without_customer_id),
      "demo_simulated_events":int(row.demo_simulated_events),"unmarked_events":int(row.unmarked_events),
      "demo_purchase_events":int(purchase.demo_purchase_events),
      "demo_unmatched_purchase_events":int(purchase.demo_unmatched_purchase_events),
      "unmarked_purchase_events":int(purchase.unmarked_purchase_events),
      "unmarked_unmatched_purchase_events":int(purchase.unmarked_unmatched_purchase_events),
      "unmarked_purchase_link_rate":round((int(purchase.unmarked_purchase_events)-int(purchase.unmarked_unmatched_purchase_events))/int(purchase.unmarked_purchase_events),4) if int(purchase.unmarked_purchase_events) else None,
      "unmarked_purchase_sample_sufficient":int(purchase.unmarked_purchase_events)>=30,
      "provenance_note":"Unmarked means no explicit demo tag; it does not prove production origin.",
      "unmarked_search_events":int(row.unmarked_search_events),
      "unmarked_missing_search_query_events":int(row.unmarked_missing_search_query_events),
      "missing_product_id_events":int(row.missing_product_id_events),
      "missing_search_query_events":int(row.missing_search_query_events),
      "missing_search_query_by_source":missing_search_by_source.to_dict("records"),
      "missing_search_query_by_month":missing_search_by_month.to_dict("records"),
      "version_1_events":int(row.version_1_events),"other_version_events":int(row.other_version_events),
      "last_event_at":str(row.last_event_at) if pd.notna(row.last_event_at) else None,
      "last_received_at":str(row.last_received_at) if pd.notna(row.last_received_at) else None}


JOURNEY_MODES = ("pairs", "steps")


def journey(top: int = 25, mode: str = "pairs", depth: int = 5) -> list[dict]:
    """Transitions between consecutive events in a session.

    ``pairs`` (default, unchanged API): ``source``/``target`` are event names; the
    graph can contain cycles (e.g. add_to_cart -> view_product -> add_to_cart).
    ``steps``: nodes are prefixed with their position in the session
    ("1 · page_view" -> "2 · view_product"), so every link moves forward one step
    and the result is acyclic (a valid Sankey input). Only the first ``depth``
    steps are kept.
    """
    if mode not in JOURNEY_MODES:
        raise ValueError(f"mode must be one of {JOURNEY_MODES}")
    df = q("""SELECT session_id,event_name,ts FROM analytics.events
              ORDER BY session_id,ts,id""")
    return journey_edges(df, top=top, mode=mode, depth=depth)


def journey_edges(df: pd.DataFrame, top: int = 25, mode: str = "pairs", depth: int = 5) -> list[dict]:
    """Pure transition counting over events already ordered by session and time."""
    top = min(max(int(top), 1), 100)
    depth = min(max(int(depth), 2), 10)
    if df.empty:
        return []
    df = df[["session_id", "event_name"]].copy()
    # Repeating the same event (refreshing a product page) is not a new journey step.
    same_as_prev = df["event_name"].eq(df.groupby("session_id")["event_name"].shift())
    df = df[~same_as_prev]
    df["next"] = df.groupby("session_id")["event_name"].shift(-1)
    if mode == "steps":
        df["step"] = df.groupby("session_id").cumcount() + 1
        df = df[df["step"] < depth]
        df = df.assign(source=df["step"].astype(str) + " · " + df["event_name"],
                       target=(df["step"] + 1).astype(str) + " · " + df["next"].fillna(""))
    else:
        df = df.rename(columns={"event_name": "source"}).assign(target=df["next"])
    edges = (df.dropna(subset=["next"]).groupby(["source", "target"]).size()
             .reset_index(name="count").sort_values(["count", "source", "target"], ascending=[False, True, True])
             .head(top))
    return edges[["source", "target", "count"]].to_dict("records")


def check_alerts(z_thr: float = -2.0, drop_thr: float = 0.3,
                 simulation_tag: str | None = None) -> list[dict]:
    """Compare the latest complete UTC day to its 14 preceding calendar days.

    ``simulation_tag`` scopes the alert demo to its own marked events and stores
    demo alerts under separate metric names so a demo cannot overwrite live alerts.
    """
    df = q("""WITH cutoff AS (
        SELECT (now() AT TIME ZONE 'UTC')::date - 1 AS last_day
      ), bounds AS (
        SELECT min((e.ts AT TIME ZONE 'UTC')::date) AS first_day,c.last_day
        FROM analytics.events e CROSS JOIN cutoff c
        WHERE (e.ts AT TIME ZONE 'UTC')::date<=c.last_day
          AND (:simulation_tag IS NULL OR e.properties->>'simulation'=:simulation_tag)
        GROUP BY c.last_day
      ), days AS (
        SELECT generate_series(first_day,last_day,interval '1 day')::date AS d FROM bounds
      ), daily AS (SELECT (ts AT TIME ZONE 'UTC')::date AS d,count(DISTINCT anonymous_id) AS active_visitors,
        count(*) FILTER (WHERE event_name='view_product') AS product_views,
        count(*) FILTER (WHERE event_name='add_to_cart') AS add_to_cart,
        count(*) FILTER (WHERE event_name='purchase') AS purchases
        FROM analytics.events CROSS JOIN cutoff
        WHERE (ts AT TIME ZONE 'UTC')::date<=cutoff.last_day
          AND (:simulation_tag IS NULL OR properties->>'simulation'=:simulation_tag)
        GROUP BY (ts AT TIME ZONE 'UTC')::date)
      SELECT days.d,coalesce(active_visitors,0) AS active_visitors,coalesce(product_views,0) AS product_views,
       coalesce(add_to_cart,0) AS add_to_cart,coalesce(purchases,0) AS purchases
       FROM days LEFT JOIN daily USING(d) ORDER BY d""", simulation_tag=simulation_tag)
    if len(df) < 15:
        return []
    last, base = df.iloc[-1], df.iloc[-15:-1]
    found = []
    for metric in ("active_visitors", "product_views", "add_to_cart", "purchases"):
        mean, value = float(base[metric].mean()), float(last[metric])
        if mean <= 0:
            continue
        std = float(base[metric].std())
        if not np.isfinite(std) or std <= 0:
            std = max(mean * .05, 1.0)
        z, drop = (value - mean) / std, 1 - value / mean
        if z <= z_thr and drop >= drop_thr:
            alert_metric = f"demo_{metric}" if simulation_tag else metric
            prefix = f"[DEMO {simulation_tag}] " if simulation_tag else ""
            item = {"metric": alert_metric,"day":str(last["d"]),"value":value,"baseline":round(mean,1),"zscore":round(z,2),
              "message":f"{prefix}{metric.replace('_',' ').upper()} ngày {last['d']} giảm {drop:.0%} so với trung bình 14 ngày đã hoàn tất (z={z:.1f})"}
            found.append(item)
    with engine.begin() as conn:
        for alert in found:
            conn.execute(text("""INSERT INTO analytics.alerts(metric,day,value,baseline,zscore,message)
              VALUES (:metric,:day,:value,:baseline,:zscore,:message)
              ON CONFLICT(metric,day) DO UPDATE SET value=EXCLUDED.value,baseline=EXCLUDED.baseline,
              zscore=EXCLUDED.zscore,message=EXCLUDED.message,created_at=now()"""),alert)
    return found


def recent_alerts(n: int = 10) -> list[dict]:
    df = q("""SELECT created_at::text AS created_at,metric,day::text AS day,value,baseline,zscore,message
              FROM analytics.alerts ORDER BY id DESC LIMIT :n""",n=min(max(int(n),1),100))
    return df.to_dict("records")
