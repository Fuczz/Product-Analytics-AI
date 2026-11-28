"""Evaluate keyword/vector/hybrid retrieval on a small, explicit Vietnamese set.

Gold labels are either seeded product slugs or active catalog categories. This
keeps the report tied to real demo inventory; category labels are coarse.
"""
from __future__ import annotations

import statistics
import time
import os
from pathlib import Path
import platform

import httpx

from sqlalchemy import text

from app.db import engine
from app.search import search_products

BASE_URL = os.getenv("SEARCH_EVAL_BASE_URL", "http://127.0.0.1:8000")

CASES = [
    ("tai nghe không dây", "tai-nghe-khong-day", None),
    ("đồ nghe nhạc không dây", "tai-nghe-khong-day", None),
    ("headphone bluetooth", "tai-nghe-khong-day", None),
    ("tai nghe wireless", "tai-nghe-khong-day", None),
    ("bình giữ nhiệt", "binh-giu-nhiet", None),
    ("bình giữ lạnh đi học", "binh-giu-nhiet", None),
    ("binh nuoc inox", "binh-giu-nhiet", None),
    ("sổ kế hoạch tuần", "so-ke-hoach-tuan", None),
    ("ghi chú lịch học", "so-ke-hoach-tuan", None),
    ("planner tuần", "so-ke-hoach-tuan", None),
    ("áo sơ mi nam", None, "mens-shirts"),
    ("áo sơ mi kẻ caro cho nam", None, "mens-shirts"),
    ("váy mùa hè", None, "tops"),
    ("đầm dự tiệc nữ", None, "womens-dresses"),
    ("giày chạy bộ nam", None, "mens-shoes"),
    ("giày thể thao nữ", None, "womens-shoes"),
    ("đồng hồ đeo tay nam", None, "mens-watches"),
    ("đồng hồ nữ màu vàng", None, "womens-watches"),
    ("kính râm chống nắng", None, "sunglasses"),
    ("điện thoại android", None, "smartphones"),
    ("máy tính xách tay", None, "laptops"),
    ("máy tính bảng học online", None, "tablets"),
    ("ốp lưng điện thoại", None, "mobile-accessories"),
    ("phụ kiện công nghệ", None, "phu-kien-cong-nghe"),
    ("nồi chảo nhà bếp", None, "kitchen-accessories"),
    ("đồ trang trí phòng khách", None, "home-decoration"),
    ("nội thất gia đình", None, "furniture"),
    ("nước hoa nữ", None, "fragrances"),
    ("kem dưỡng da", None, "skin-care"),
    ("balo túi xách nữ", None, "womens-bags"),
]


def relevant_ids(slug: str | None, category: str | None) -> set[str]:
    with engine.connect() as conn:
        if slug:
            ids = conn.execute(text("SELECT product_id::text FROM commerce.products WHERE active AND slug=:slug"),
                               {"slug": slug}).scalars().all()
        else:
            ids = conn.execute(text("""SELECT p.product_id::text FROM commerce.products p
              JOIN commerce.categories c USING(category_id) WHERE p.active AND c.slug=:slug"""),
              {"slug": category}).scalars().all()
    return set(ids)


def metrics(rankings: list[list[str]], labels: list[set[str]]) -> tuple[float, float]:
    recalls, reciprocal_ranks = [], []
    for ranking, relevant in zip(rankings, labels, strict=True):
        top = ranking[:5]
        recalls.append(len(set(top) & relevant) / max(len(relevant), 1))
        reciprocal_ranks.append(next((1/(i+1) for i, item in enumerate(top) if item in relevant), 0.0))
    return statistics.mean(recalls), statistics.mean(reciprocal_ranks)


def main() -> None:
    labels = [relevant_ids(product_slug, category_slug) for _, product_slug, category_slug in CASES]
    if any(not label for label in labels):
        missing = [CASES[i][0] for i, label in enumerate(labels) if not label]
        raise SystemExit(f"No active gold labels for evaluation cases: {missing}")
    results: dict[str, list[list[str]]] = {mode: [] for mode in ("keyword", "semantic", "hybrid")}
    direct_times: list[float] = []
    fallbacks = 0
    for query, _, _ in CASES:
        for mode in results:
            start = time.perf_counter()
            response = search_products(query, sort="relevance", page=1, page_size=5, mode=mode)
            elapsed = (time.perf_counter()-start)*1000
            if mode == "hybrid":
                direct_times.append(elapsed)
                fallbacks += int(response.used_fallback)
            results[mode].append([str(row["product_id"]) for row in response.products])

    http_times: list[float] = []
    anonymous_id = session_id = None
    try:
        with httpx.Client(base_url=BASE_URL, timeout=20, follow_redirects=True) as client:
            for query, _, _ in CASES:
                start = time.perf_counter()
                response = client.get("/shop", params={"q": query})
                http_times.append((time.perf_counter()-start)*1000)
                if response.status_code != 200:
                    raise RuntimeError(f"GET /shop?q=… returned {response.status_code}")
            anonymous_id = client.cookies.get("shop_visitor")
            session_id = client.cookies.get("shop_session")
    finally:
        if anonymous_id or session_id:
            with engine.begin() as conn:
                conn.execute(text("DELETE FROM analytics.events WHERE anonymous_id=:a OR session_id=:s"),
                             {"a": anonymous_id, "s": session_id})
                conn.execute(text("DELETE FROM commerce.carts WHERE owner_key=:owner"),
                             {"owner": f"anon:{anonymous_id}" if anonymous_id else ""})
                conn.execute(text("DELETE FROM analytics.sessions WHERE session_id=:s"), {"s": session_id})
                conn.execute(text("DELETE FROM analytics.identities WHERE anonymous_id=:a"), {"a": anonymous_id})

    lines = ["# Search evaluation", "", "Run `python -m scripts.eval_search` against the seeded local catalog.",
             "Gold relevance is the exact seeded product for the first 10 cases and its seeded category for the remaining 20.",
             "This is a small, coarse-label smoke benchmark rather than a user study.", "", "| Mode | Recall@5 | MRR@5 |",
             "|---|---:|---:|"]
    scored = {}
    for mode, rankings in results.items():
        recall, mrr = metrics(rankings, labels)
        scored[mode] = (recall, mrr)
        lines.append(f"| {mode} | {recall:.3f} | {mrr:.3f} |")
    lines += ["", f"HTTP GET `/shop?q=…` p50/p95: {statistics.median(http_times):.1f}/{sorted(http_times)[int(.95*(len(http_times)-1))]:.1f} ms (30 real requests; CPU cores: {os.cpu_count()}, platform: {platform.platform()}).",
              f"Direct hybrid function p50/p95: {statistics.median(direct_times):.1f}/{sorted(direct_times)[int(.95*(len(direct_times)-1))]:.1f} ms (warm query-vector cache).",
              f"Hybrid fallbacks: {fallbacks}/{len(CASES)}.", "", "| Query | Expected label | Keyword top 1 | Semantic top 1 | Hybrid top 1 |", "|---|---|---|---|---|"]
    for i, (query, slug, category) in enumerate(CASES):
        expected = slug or category or "?"
        top_names = []
        for mode in results:
            answer = search_products(query, sort="relevance", page=1, page_size=1, mode=mode)
            top_names.append(answer.products[0]["name"] if answer.products else "—")
        lines.append(f"| {query} | {expected} | {top_names[0]} | {top_names[1]} | {top_names[2]} |")
    report = "\n".join(lines) + "\n"
    print(report)
    report_path = Path(os.getenv("SEARCH_EVAL_REPORT", "docs/SEARCH_EVAL.md"))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as file:
        file.write(report)
    for mode, (recall, mrr) in scored.items():
        print(f"METRIC {mode} recall@5={recall:.3f} mrr@5={mrr:.3f}")


if __name__ == "__main__":
    main()
