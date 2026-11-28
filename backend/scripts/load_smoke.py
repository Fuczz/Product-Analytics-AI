"""Small concurrent HTTP smoke benchmark; run only against a disposable/staging DB.

Example: python -m scripts.load_smoke --base-url http://localhost:8000 --requests 60 --workers 6
GET pages emit analytics events, so use the cleanup-isolated staging database.
"""
from __future__ import annotations

import argparse
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
from sqlalchemy import text

from app.db import engine


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--requests", type=int, default=60)
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    with engine.connect() as conn:
        slug = conn.execute(text("SELECT slug FROM commerce.products WHERE active ORDER BY product_id LIMIT 1")).scalar_one()
    base = args.base_url.rstrip("/")
    urls = [f"{base}/shop", f"{base}/shop/search?q=binh+nuoc", f"{base}/shop/products/{slug}"]

    def request(index: int) -> tuple[str, float, int, str]:
        url = urls[index % len(urls)]
        start = time.perf_counter()
        try:
            response = httpx.get(url, timeout=20, follow_redirects=True)
            return url.split(base, 1)[1], (time.perf_counter() - start) * 1000, response.status_code, ""
        except Exception as exc:
            return url.split(base, 1)[1], (time.perf_counter() - start) * 1000, 0, type(exc).__name__

    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(request, i) for i in range(args.requests)]
        for future in as_completed(futures):
            results.append(future.result())
    times = sorted(result[1] for result in results)
    errors = [result for result in results if result[2] != 200]
    percentile = lambda p: round(times[min(len(times) - 1, int((len(times) - 1) * p))], 1)
    print(f"requests={len(results)} workers={args.workers} errors={len(errors)} p50_ms={percentile(.50)} p95_ms={percentile(.95)}")
    if errors:
        print("failed:", [(r[0], r[2], r[3]) for r in errors])
    for path in urls:
        suffix = path.split(base, 1)[1]
        samples = [r[1] for r in results if r[0] == suffix]
        bad = sum(r[2] != 200 for r in results if r[0] == suffix)
        print(f"{suffix}: count={len(samples)} errors={bad} p95_ms={round(sorted(samples)[min(len(samples)-1,int((len(samples)-1)*.95))],1)}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
