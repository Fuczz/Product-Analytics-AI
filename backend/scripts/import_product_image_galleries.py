"""Import four product images per commerce product to Cloudinary.

Reads the DummyJSON catalog and seed_data/product_image_supplements.json.
Uploads remote images to Cloudinary and stores each source URL in
commerce.product_images so rerunning the script is safe.

Run in the API container with:
    docker compose exec api python -m scripts.import_product_image_galleries
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
from sqlalchemy import text

from app.db import engine
from app.store import _cloudinary_config, _cloudinary_upload_url, _slug

BACKEND = Path(__file__).resolve().parents[1]
SUPPLEMENTS = BACKEND / "seed_data" / "product_image_supplements.json"
CATALOG_URL = "https://dummyjson.com/products?limit=0"
CUSTOM_IDS = {
    "tai-nghe-khong-day": "10000000-0000-0000-0000-000000000001",
    "binh-giu-nhiet": "10000000-0000-0000-0000-000000000002",
    "so-ke-hoach-tuan": "10000000-0000-0000-0000-000000000003",
}
TARGET_IMAGES = 4
CONCURRENCY = 4


def unique_urls(urls: list[str]) -> list[str]:
    return list(dict.fromkeys(url for url in urls if isinstance(url, str) and url.startswith("https://")))


def load_jobs() -> list[dict]:
    supplement = json.loads(SUPPLEMENTS.read_text(encoding="utf-8"))
    catalog = httpx.get(CATALOG_URL, timeout=45).raise_for_status().json()["products"]
    jobs: list[dict] = []
    for raw in catalog:
        product_id = str(uuid5(NAMESPACE_URL, f"dummyjson-product:{raw['id']}"))
        base = unique_urls((raw.get("images") or []) + [raw.get("thumbnail")])
        candidates = unique_urls(base + supplement.get("dummyjson", {}).get(str(raw["id"]), []))
        jobs.append({"id": product_id, "slug": f"demo-{_slug(raw['title'])}-{raw['id']}",
                     "name": raw["title"], "sources": candidates})
    for slug, sources in supplement.get("custom", {}).items():
        if slug in CUSTOM_IDS:
            jobs.append({"id": CUSTOM_IDS[slug], "slug": slug, "name": slug.replace("-", " ").title(),
                         "sources": unique_urls(sources)})
    if len(jobs) != 197:
        raise RuntimeError(f"Expected 197 catalog products, received {len(jobs)}")
    return jobs


async def import_one(job: dict, cloud: str, api_key: str, api_secret: str,
                     semaphore: asyncio.Semaphore) -> dict:
    product_id = job["id"]
    with engine.connect() as conn:
        product = conn.execute(text(
            "SELECT product_id,slug,name FROM commerce.products WHERE product_id=:id"
        ), {"id": product_id}).mappings().first()
        if not product:
            return {"slug": job["slug"], "error": "product not found in database"}
        existing_rows = conn.execute(text(
            "SELECT url,source_url,storage_provider FROM commerce.product_images "
            "WHERE product_id=:id ORDER BY sort_order,image_id"
        ), {"id": product_id}).mappings().all()
    gallery = [row for row in existing_rows if not (row["url"] or "").startswith("/static/products/")]
    if len(gallery) >= TARGET_IMAGES:
        return {"slug": job["slug"], "status": "already_complete", "images": len(gallery)}

    existing_sources = {row["source_url"] for row in existing_rows if row["source_url"]}
    available = [url for url in job["sources"] if url not in existing_sources]
    needed = TARGET_IMAGES - len(gallery)
    uploaded: list[dict] = []
    failures: list[dict] = []
    folder = f"moc-market/products/{_slug(product['slug'])}"
    async with semaphore:
        for source_url in available:
            if len(uploaded) >= needed:
                break
            public_id = f"source-{hashlib.sha256(source_url.encode()).hexdigest()[:20]}"
            try:
                result = await _cloudinary_upload_url(
                    cloud, api_key, api_secret, folder, public_id, source_url
                )
                uploaded.append({"url": result["secure_url"], "key": result["public_id"],
                                 "source": source_url})
            except Exception as exc:
                failures.append({"url": source_url, "error": str(getattr(exc, "detail", exc))})
                logging.warning("Image import failed for %s: %s", job["slug"], failures[-1]["error"])

    if uploaded:
        with engine.begin() as conn:
            conn.execute(text(
                "DELETE FROM commerce.product_images "
                "WHERE product_id=:id AND url LIKE '/static/products/%'"
            ), {"id": product_id})
            current = conn.execute(text(
                "SELECT count(*) FROM commerce.product_images "
                "WHERE product_id=:id AND url NOT LIKE '/static/products/%'"
            ), {"id": product_id}).scalar_one()
            for offset, image in enumerate(uploaded):
                conn.execute(text("""
                    INSERT INTO commerce.product_images
                      (product_id,url,alt,sort_order,storage_provider,storage_key,source_url)
                    VALUES (:id,:url,:alt,:sort,'cloudinary',:key,:source)
                    ON CONFLICT(product_id,source_url) WHERE source_url IS NOT NULL
                    DO UPDATE SET url=EXCLUDED.url,alt=EXCLUDED.alt,
                      storage_provider=EXCLUDED.storage_provider,storage_key=EXCLUDED.storage_key
                """), {"id": product_id, "url": image["url"], "alt": product["name"],
                       "sort": current + offset, "key": image["key"], "source": image["source"]})
            if current == 0:
                conn.execute(text(
                    "UPDATE commerce.products SET image_url=:url,updated_at=now() WHERE product_id=:id"
                ), {"id": product_id, "url": uploaded[0]["url"]})

    total = len(gallery) + len(uploaded)
    return {"slug": job["slug"], "status": "complete" if total >= TARGET_IMAGES else "incomplete",
            "images": total, "uploaded": len(uploaded), "failures": failures}


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    config = _cloudinary_config()
    if not config:
        raise RuntimeError("CLOUDINARY_* environment variables are not configured")
    cloud, api_key, api_secret = config
    jobs = load_jobs()
    semaphore = asyncio.Semaphore(CONCURRENCY)
    results = await asyncio.gather(*(import_one(job, cloud, api_key, api_secret, semaphore)
                                    for job in jobs))
    with engine.connect() as conn:
        counts = conn.execute(text("""
            SELECT count(*) AS products,
                   count(*) FILTER (WHERE image_count>=4) AS complete,
                   count(*) FILTER (WHERE image_count<4) AS incomplete
            FROM (
              SELECT p.product_id,
                (SELECT count(DISTINCT media.url) FROM (
                  SELECT pi.url FROM commerce.product_images pi
                    WHERE pi.product_id=p.product_id AND pi.url NOT LIKE '/static/products/%'
                  UNION ALL SELECT p.image_url WHERE p.image_url IS NOT NULL
                    AND p.image_url NOT LIKE '/static/products/%'
                ) media) AS image_count
              FROM commerce.products p
            ) product_counts
        """)).mappings().one()
    failed = [r for r in results if r.get("status") == "incomplete" or r.get("error")]
    print(json.dumps({"products": counts["products"], "with_four_images": counts["complete"],
                      "below_four_images": counts["incomplete"], "products_with_import_failures": failed},
                     ensure_ascii=False, indent=2))
    if counts["products"] != 197 or counts["complete"] != 197:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
