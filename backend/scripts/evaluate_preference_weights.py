"""Read-only sensitivity analysis for RFM + customer-interest clustering."""
import numpy as np
import pandas as pd
from sqlalchemy import text
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from app.db import engine


def best_k_score(features: np.ndarray) -> tuple[int, float]:
    best_k, best_score = 2, -1.0
    for k in range(2, min(6, len(features) - 1) + 1):
        labels = KMeans(n_clusters=k, n_init=10, random_state=42).fit_predict(features)
        if 1 < len(set(labels)) < len(features):
            score = float(silhouette_score(features, labels))
            if score > best_score:
                best_k, best_score = k, score
    return best_k, best_score


def main() -> None:
    query = text("""WITH orders AS (
      SELECT customer_id,count(*) FILTER(WHERE status<>'cancelled') AS frequency,
             coalesce(sum(total) FILTER(WHERE payment_status='paid'),0) AS monetary,max(created_at) AS last_order
      FROM commerce.orders GROUP BY customer_id), events AS (
      SELECT customer_id,max(ts) AS last_event FROM analytics.events WHERE customer_id IS NOT NULL GROUP BY customer_id)
      SELECT c.customer_id::text,EXTRACT(EPOCH FROM (now()-coalesce(o.last_order,e.last_event,c.created_at)))/86400 AS recency,
        coalesce(o.frequency,0) AS frequency,coalesce(o.monetary,0) AS monetary,ce.embedding::text AS embedding
      FROM commerce.customers c LEFT JOIN orders o USING(customer_id) LEFT JOIN events e USING(customer_id)
      LEFT JOIN analytics.customer_embeddings ce ON ce.customer_id=c.customer_id ORDER BY c.customer_id""")
    with engine.connect() as conn:
        rows = conn.execute(query).mappings().all()
    if len(rows) < 3:
        raise SystemExit("Need at least 3 customers")
    frame = pd.DataFrame([dict(row) for row in rows])
    rfm = StandardScaler().fit_transform(np.log1p(frame[["recency", "frequency", "monetary"]].astype(float).clip(lower=0)))
    interest = np.asarray([
        np.fromstring(value.strip("[]"), sep=",", dtype=np.float32) if value else np.zeros(384, dtype=np.float32)
        for value in frame.embedding
    ], dtype=np.float32)
    components = StandardScaler().fit_transform(PCA(n_components=3, random_state=42).fit_transform(interest))
    baseline_k, baseline = best_k_score(rfm)
    baseline_labels = KMeans(n_clusters=baseline_k, n_init=10, random_state=42).fit_predict(rfm)
    print(f"customers={len(frame)} baseline_rfm k={baseline_k} silhouette={baseline:.4f}")
    for weight in (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0):
        features = np.concatenate([rfm, components * weight], axis=1)
        k, score = best_k_score(features)
        labels = KMeans(n_clusters=k, n_init=10, random_state=42).fit_predict(features)
        counts = sorted(np.bincount(labels).tolist(), reverse=True)
        ari = adjusted_rand_score(baseline_labels, labels) if k == baseline_k else float("nan")
        print(f"interest_weight={weight:.2f} k={k} silhouette={score:.4f} rfm_ARI={ari:.4f} sizes={counts}")


if __name__ == "__main__":
    main()
