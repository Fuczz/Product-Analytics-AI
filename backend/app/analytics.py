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
      count(*) FILTER (WHERE event_name='purchase') AS purchases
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
    df = q(f"""SELECT session_id, event_name, min(ts) AS ts FROM analytics.events e
      WHERE event_name = ANY(:steps) AND ts >= now() - make_interval(days => :d) AND {_NOT_DEMO}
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
        out.append({"step": step, "label": STEP_LABELS[step], "sessions": n,
                    "users": n, "conv_from_prev": round(n / previous, 4) if previous else 0,
                    "conv_from_start": round(n / first, 4) if first else 0})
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


def segments(k: int = 4, mode: str = "rfm") -> list[dict]:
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
        nullif(properties->>'result_count','')::int AS result_count
      FROM analytics.events WHERE event_name='search' AND ts>=now()-make_interval(days=>:days)
        AND coalesce(properties->>'query','')<>''), enriched AS (
      SELECT s.*,
        EXISTS(SELECT 1 FROM analytics.events v WHERE v.session_id=s.session_id AND v.event_name='view_product'
          AND v.ts>=s.ts AND v.properties->>'ref'='search' AND v.properties->>'query'=s.query) AS clicked,
        EXISTS(SELECT 1 FROM analytics.events p WHERE p.session_id=s.session_id AND p.event_name='purchase'
          AND p.ts>=s.ts) AS purchased
      FROM searches s)
      SELECT * FROM enriched""",days=days)
    if rows.empty:
        return {"total_searches":0,"no_result_rate":0.0,"click_rate":0.0,"purchase_rate":0.0,
                "top_queries":[],"by_mode":[],"rising_queries":[]}
    total=len(rows)
    def summarize(frame:pd.DataFrame)->dict:
        known=frame["result_count"].notna()
        no_result=float(frame.loc[known,"result_count"].eq(0).mean()) if known.any() else 0.0
        return {"searches":int(len(frame)),"no_result_rate":round(no_result,3),
                "click_rate":round(float(frame["clicked"].mean()),3),"purchase_rate":round(float(frame["purchased"].mean()),3)}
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


def check_alerts(z_thr: float = -2.0, drop_thr: float = 0.3) -> list[dict]:
    df = q("""WITH bounds AS (SELECT min(ts)::date AS first_day,max(ts)::date AS last_day FROM analytics.events),
      days AS (SELECT generate_series(first_day,last_day,interval '1 day')::date AS d FROM bounds),
      daily AS (SELECT ts::date AS d,count(DISTINCT anonymous_id) AS active_visitors,
        count(*) FILTER (WHERE event_name='view_product') AS product_views,
        count(*) FILTER (WHERE event_name='add_to_cart') AS add_to_cart,
        count(*) FILTER (WHERE event_name='purchase') AS purchases
        FROM analytics.events GROUP BY ts::date)
      SELECT days.d,coalesce(active_visitors,0) AS active_visitors,coalesce(product_views,0) AS product_views,
       coalesce(add_to_cart,0) AS add_to_cart,coalesce(purchases,0) AS purchases
       FROM days LEFT JOIN daily USING(d) ORDER BY d""")
    if len(df) < 8:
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
            item = {"metric": metric,"day":str(last["d"]),"value":value,"baseline":round(mean,1),"zscore":round(z,2),
              "message":f"{metric.replace('_',' ').upper()} ngày {last['d']} giảm {drop:.0%} so với trung bình tối đa 14 ngày (z={z:.1f})"}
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
