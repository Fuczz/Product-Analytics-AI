"""Validate stored customer preference vectors and deterministic segmentation."""
import numpy as np
from sqlalchemy import text

from app.analytics import segments
from app.db import engine
from app.preferences import preference_segments, refresh_customer_embeddings


def main() -> None:
    refresh=refresh_customer_embeddings()
    with engine.connect() as conn:
        rows=conn.execute(text("SELECT embedding::text FROM analytics.customer_embeddings ORDER BY identity_key LIMIT 20")).scalars().all()
    assert rows, "No customer or anonymous preference vectors were derived from events"
    for item in rows:
        vector=np.fromstring(item.strip("[]"),sep=",",dtype=np.float32)
        assert vector.size==384 and abs(float(np.linalg.norm(vector))-1)<1e-4

    old=segments()
    first=preference_segments()
    second=preference_segments()
    signature=lambda data:[(row["segment"],row["customers"],row["favorite_category"]) for row in data]
    assert signature(first)==signature(second), "KMeans preference segment labels are not stable"
    assert first and all("points" in row and "silhouette" in row and "rfm_silhouette" in row
                         and "rfm_membership_similarity" in row and "silhouette_delta" in row for row in first)
    assert old and all("customers" in row and "avg_revenue" in row for row in old)
    print("PASS: 384d normalized customer interest vectors:",len(rows),"sampled; refreshed:",refresh)
    print("PASS: old RFM schema remains available:",len(old),"segments")
    print("PASS: preference segments deterministic:",signature(first))
    print("Silhouette RFM → RFM+interest:",first[0]["rfm_silhouette"],"→",first[0]["silhouette"])
    print("RFM membership similarity:",first[0]["rfm_membership_similarity"])


if __name__=="__main__":
    main()
