"""Customer interest vectors and deterministic RFM + preference clustering."""
from __future__ import annotations

import math
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from sqlalchemy import text
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from .db import engine

PREFERENCE_FEATURE_WEIGHT = 0.1

PREFERENCE_EVENT_SQL = """WITH interactions AS (
  SELECT coalesce(e.customer_id,i.customer_id) AS customer_id,e.anonymous_id,
         e.properties->>'product_id' AS product_id,e.ts,
         CASE e.event_name WHEN 'view_product' THEN 0.2 ELSE 1.0 END AS weight
  FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
  WHERE e.event_name IN ('view_product','add_to_cart') AND e.properties ? 'product_id'
  UNION ALL
  SELECT coalesce(e.customer_id,o.customer_id),e.anonymous_id,oi.product_id::text,e.ts,3.0
  FROM analytics.events e JOIN commerce.orders o ON o.order_id::text=e.properties->>'order_id'
  JOIN commerce.order_items oi USING(order_id)
  WHERE e.event_name='purchase' AND oi.product_id IS NOT NULL
  UNION ALL
  SELECT coalesce(e.customer_id,i.customer_id),e.anonymous_id,e.properties->>'product_id',e.ts,3.0
  FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
  WHERE e.event_name='purchase' AND e.properties ? 'product_id'
)
SELECT i.customer_id::text AS customer_id,i.anonymous_id::text AS anonymous_id,i.ts,i.weight,
       p.embedding::text AS embedding
FROM interactions i JOIN commerce.products p ON p.product_id::text=i.product_id
WHERE p.embedding IS NOT NULL AND p.embedding_source_hash IS NOT NULL
"""


def refresh_customer_embeddings() -> dict[str, int]:
    with engine.connect() as conn:
        rows = conn.execute(text(PREFERENCE_EVENT_SQL)).mappings().all()
    now = datetime.now(timezone.utc)
    accum: dict[str, dict] = {}
    for row in rows:
        key = f"customer:{row['customer_id']}" if row["customer_id"] else f"anonymous:{row['anonymous_id']}"
        vector = np.fromstring(row["embedding"].strip("[]"), sep=",", dtype=np.float32)
        if vector.size != 384 or not np.isfinite(vector).all():
            continue
        age_days = max((now - row["ts"].replace(tzinfo=timezone.utc) if row["ts"].tzinfo is None
                        else now - row["ts"]).total_seconds() / 86400, 0)
        weight = float(row["weight"]) * math.exp(-math.log(2) * age_days / 60)
        item = accum.setdefault(key, {"customer_id":row["customer_id"],"anonymous_id":row["anonymous_id"],
                                      "sum":np.zeros(384,dtype=np.float64),"weight":0.0,"events":0})
        item["sum"] += vector * weight
        item["weight"] += weight
        item["events"] += 1

    with engine.begin() as conn:
        # This is a derived snapshot; rebuild atomically so deleted/merged identities disappear.
        conn.execute(text("DELETE FROM analytics.customer_embeddings"))
        for key, item in accum.items():
            vector = item["sum"] / max(item["weight"], 1e-12)
            norm = float(np.linalg.norm(vector))
            if norm <= 0:
                continue
            literal="["+",".join(format(float(value/norm),".9g") for value in vector)+"]"
            conn.execute(text("""INSERT INTO analytics.customer_embeddings
              (identity_key,customer_id,anonymous_id,embedding,source_event_count,updated_at)
              VALUES (:key,:customer,:anonymous,CAST(:embedding AS vector),:events,now())
              ON CONFLICT(identity_key) DO UPDATE SET customer_id=EXCLUDED.customer_id,
                anonymous_id=EXCLUDED.anonymous_id,embedding=EXCLUDED.embedding,
                source_event_count=EXCLUDED.source_event_count,updated_at=now()"""), {
                "key":key,"customer":item["customer_id"],"anonymous":item["anonymous_id"],
                "embedding":literal,"events":item["events"]})
    return {"interaction_rows":len(rows),"identities":len(accum)}


def _category_preferences() -> dict[str, str]:
    query="""WITH interactions AS (
      SELECT coalesce(e.customer_id,i.customer_id)::text AS customer_id,
             e.properties->>'product_id' AS product_id,
             CASE e.event_name WHEN 'view_product' THEN 0.2 ELSE 1.0 END AS weight
      FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
      WHERE e.event_name IN ('view_product','add_to_cart') AND e.properties ? 'product_id'
      UNION ALL
      SELECT coalesce(e.customer_id,o.customer_id)::text,oi.product_id::text,3.0
      FROM analytics.events e JOIN commerce.orders o ON o.order_id::text=e.properties->>'order_id'
      JOIN commerce.order_items oi USING(order_id)
      WHERE e.event_name='purchase' AND oi.product_id IS NOT NULL
      UNION ALL
      SELECT coalesce(e.customer_id,i.customer_id)::text,e.properties->>'product_id',3.0
      FROM analytics.events e LEFT JOIN analytics.identities i USING(anonymous_id)
      WHERE e.event_name='purchase' AND e.properties ? 'product_id'
    ), grouped AS (
      SELECT i.customer_id,c.name AS category,sum(i.weight) AS weight
      FROM interactions i JOIN commerce.products p ON p.product_id::text=i.product_id
      JOIN commerce.categories c USING(category_id)
      WHERE i.customer_id IS NOT NULL GROUP BY i.customer_id,c.name
    ) SELECT DISTINCT ON(customer_id) customer_id,category FROM grouped
      ORDER BY customer_id,weight DESC,category"""
    with engine.connect() as conn:
        return {str(row[0]):str(row[1]) for row in conn.execute(text(query)).all()}


def preference_segments() -> list[dict]:
    refresh_customer_embeddings()
    with engine.connect() as conn:
        customers=conn.execute(text("""WITH orders AS (
          SELECT customer_id,count(*) FILTER(WHERE status<>'cancelled') AS frequency,
                 coalesce(sum(total) FILTER(WHERE payment_status='paid'),0) AS monetary,max(created_at) AS last_order
          FROM commerce.orders GROUP BY customer_id), events AS (
          SELECT customer_id,max(ts) AS last_event FROM analytics.events WHERE customer_id IS NOT NULL GROUP BY customer_id)
          SELECT c.customer_id::text,EXTRACT(EPOCH FROM (now()-coalesce(o.last_order,e.last_event,c.created_at)))/86400 AS recency,
             coalesce(o.frequency,0) AS frequency,coalesce(o.monetary,0) AS monetary,
             ce.embedding::text AS embedding
          FROM commerce.customers c LEFT JOIN orders o USING(customer_id) LEFT JOIN events e USING(customer_id)
          LEFT JOIN analytics.customer_embeddings ce ON ce.customer_id=c.customer_id ORDER BY c.customer_id""")).mappings().all()
    if len(customers)<3:
        return []
    df=pd.DataFrame([dict(row) for row in customers])
    rfm=df[["recency","frequency","monetary"]].astype(float).clip(lower=0)
    rfm_features=StandardScaler().fit_transform(np.log1p(rfm))
    rfm_silhouette=-1.0
    baseline_k=2
    for candidate in range(2,min(6,len(df)-1)+1):
        baseline_labels=KMeans(n_clusters=candidate,n_init=10,random_state=42).fit_predict(rfm_features)
        if 1<len(set(baseline_labels))<len(df):
            score=float(silhouette_score(rfm_features,baseline_labels))
            if score>rfm_silhouette:
                baseline_k,rfm_silhouette=candidate,score
    raw=[]
    for value in df["embedding"]:
        vector=np.fromstring(value.strip("[]"),sep=",",dtype=np.float32) if value else np.zeros(384,dtype=np.float32)
        raw.append(vector if vector.size==384 else np.zeros(384,dtype=np.float32))
    interest=np.asarray(raw,dtype=np.float32)
    components=PCA(n_components=3,random_state=42).fit_transform(interest)
    interest_features=StandardScaler().fit_transform(components)
    features=np.concatenate([rfm_features,interest_features*PREFERENCE_FEATURE_WEIGHT],axis=1)
    best_k,best_score=2,-1.0
    max_k=min(6,len(df)-1)
    for candidate in range(2,max_k+1):
        labels=KMeans(n_clusters=candidate,n_init=10,random_state=42).fit_predict(features)
        if 1<len(set(labels))<len(df):
            score=float(silhouette_score(features,labels))
            if score>best_score:
                best_k,best_score=candidate,score
    labels=KMeans(n_clusters=best_k,n_init=10,random_state=42).fit_predict(features)
    baseline_labels=KMeans(n_clusters=baseline_k,n_init=10,random_state=42).fit_predict(rfm_features)
    membership_similarity=(float(adjusted_rand_score(baseline_labels,labels)) if baseline_k==best_k else 0.0)
    df["cluster"]=labels
    df["x"]=components[:,0]
    df["y"]=components[:,1]
    categories=_category_preferences()
    category_counts:dict[int,dict[str,int]]={}
    for row in df.itertuples():
        category=categories.get(str(row.customer_id))
        if category:
            bucket=category_counts.setdefault(int(row.cluster),{})
            bucket[category]=bucket.get(category,0)+1
    profile=df.groupby("cluster")[["recency","frequency","monetary"]].mean()
    order=sorted(profile.index,key=lambda c:(profile.loc[c,"frequency"]+profile.loc[c,"monetary"]-profile.loc[c,"recency"]),reverse=True)
    named={}
    result=[]
    for rank,cluster in enumerate(order):
        c=category_counts.get(int(cluster),{})
        favorite=max(c,key=c.get) if c else "chưa đủ dữ liệu sở thích"
        avg_recency=float(profile.loc[cluster,"recency"])
        avg_frequency=float(profile.loc[cluster,"frequency"])
        if avg_frequency>=1.5 and avg_recency<45:
            description="Nhóm mua lặp lại, hoạt động gần đây"
        elif avg_frequency>=1:
            description="Nhóm có lịch sử mua và sở thích rõ"
        elif avg_recency>=90:
            description="Nhóm lâu chưa quay lại, cần gợi ý phù hợp"
        else:
            description="Nhóm có tiềm năng khám phá thêm sản phẩm"
        name=f"{description} · {favorite}"
        named[int(cluster)]=name
        members=df[df.cluster==cluster]
        result.append({"segment":name,"description":description,"favorite_category":favorite,
          "customers":int(len(members)),"users":int(len(members)),"pct":round(len(members)/len(df),3),
          "avg_recency_days":round(avg_recency,1),"avg_orders":round(avg_frequency,2),
          "avg_revenue":round(float(profile.loc[cluster,"monetary"]),2),"silhouette":round(best_score,4),
          "rfm_silhouette":round(rfm_silhouette,4),"rfm_membership_similarity":round(membership_similarity,4),
          "silhouette_delta":round(best_score-rfm_silhouette,4),
          "points":[{"x":round(float(row.x),4),"y":round(float(row.y),4),"segment":name}
                    for row in members.itertuples()]})
    return result
