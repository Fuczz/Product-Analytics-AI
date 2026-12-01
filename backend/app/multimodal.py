"""Local CLIP image embeddings and database-backed product retrieval."""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
from PIL import Image
from sqlalchemy import text

from .db import engine

logger = logging.getLogger(__name__)
IMAGE_MODEL = "Qdrant/clip-ViT-B-32-vision"
IMAGE_DIMENSION = 512
MODEL_CACHE_DIR = os.getenv("FASTEMBED_CACHE_PATH", os.getenv("EMBEDDING_CACHE_DIR", "/root/.cache/fastembed"))
# CLIP's paired text model is English-oriented and can return weak, noisy matches
# for Vietnamese text. Keep low-confidence cross-modal candidates out of fusion;
# multilingual catalog retrieval remains the fallback/primary text signal.
MIN_TEXT_IMAGE_SIMILARITY = 0.28
MAX_CDN_IMAGE_BYTES = 8 * 1024 * 1024


def _unit(vector: Any) -> list[float]:
    values = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(values))
    if values.size != IMAGE_DIMENSION or not np.isfinite(values).all() or not norm:
        raise ValueError("CLIP returned an invalid image vector")
    return (values / norm).astype(float).tolist()


@lru_cache(maxsize=1)
def _image_model():
    from fastembed import ImageEmbedding
    return ImageEmbedding(model_name=IMAGE_MODEL, cache_dir=MODEL_CACHE_DIR)


@lru_cache(maxsize=1)
def _text_model():
    from fastembed import TextEmbedding
    return TextEmbedding(model_name="Qdrant/clip-ViT-B-32-text", cache_dir=MODEL_CACHE_DIR)


def embed_image_file(path: str | Path) -> list[float]:
    return _unit(next(iter(_image_model().embed([str(path)]))))


def warm_image_embedding_model() -> None:
    """Load and exercise the cached vision model before the first buyer upload."""
    with tempfile.TemporaryDirectory(prefix="moc-image-warmup-") as temp_dir:
        path = Path(temp_dir) / "warmup.png"
        Image.new("RGB", (32, 32), (127, 127, 127)).save(path, format="PNG")
        vector = embed_image_file(path)
        if len(vector) != IMAGE_DIMENSION:
            raise ValueError("CLIP vision warm-up returned an invalid vector")


def embed_image_bytes(content: bytes, extension: str) -> list[float]:
    suffix = extension if extension in {".jpg", ".jpeg", ".png", ".webp"} else ".img"
    path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="moc-image-query-", suffix=suffix, delete=False) as temp:
            temp.write(content)
            path = temp.name
        return embed_image_file(path)
    finally:
        if path:
            Path(path).unlink(missing_ok=True)


def embed_text_clip(query: str) -> list[float]:
    model = _text_model()
    vector = next(iter(model.query_embed(query[:500])))
    return _unit(vector)


def _cdn_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme == "https" and parsed.hostname == "res.cloudinary.com" and not parsed.username


def _download_image(client: httpx.Client, url: str, path: Path) -> bool:
    if not _cdn_url(url):
        return False
    try:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";",1)[0].lower()
            if not content_type.startswith("image/"):
                return False
            total = 0
            with path.open("wb") as output:
                for chunk in response.iter_bytes(65536):
                    total += len(chunk)
                    if total > MAX_CDN_IMAGE_BYTES:
                        return False
                    output.write(chunk)
            return total > 0
    except (httpx.HTTPError, OSError):
        logger.info("Unable to download product image for embedding", exc_info=True)
        return False


def _image_quality(path: Path) -> tuple[int,int,int]:
    """Resolution/aspect heuristic; it does not judge composition or visual fidelity."""
    with Image.open(path) as image:
        width,height=image.size
        pixels=width*height
        resolution=min(pixels/1_000_000,1.0)
        aspect=max(0.0,1.0-abs(float(np.log(max(width/height,height/width)))/1.7))
        score=round((.8*resolution+.2*aspect)*100)
        return width,height,max(0,min(100,score))


def _image_rows(product_id: str | None = None, force: bool = False) -> list[dict[str, Any]]:
    model = IMAGE_MODEL
    with engine.connect() as conn:
        rows = conn.execute(text("""SELECT pi.image_id,pi.product_id::text,pi.url,pi.image_embedding_source_hash,
          pi.image_embedding_model,(pi.image_embedding IS NOT NULL) AS has_embedding
          FROM commerce.product_images pi JOIN commerce.products p USING(product_id)
          WHERE p.active AND pi.url NOT LIKE '/static/%' AND (:product_id IS NULL OR pi.product_id::text=:product_id)
          ORDER BY pi.product_id,pi.sort_order,pi.image_id"""), {"product_id":product_id}).mappings().all()
    return [dict(row) for row in rows if force or not (row["has_embedding"]
      and row["image_embedding_model"] == model
      and row["image_embedding_source_hash"] == hashlib.sha256(row["url"].encode()).hexdigest())]


def embed_product_images(product_id: str | None = None, force: bool = False) -> dict[str, int]:
    """Download public Cloudinary gallery assets and store normalized 512d vectors."""
    pending = _image_rows(product_id, force)
    completed = skipped = failed = 0
    timeout = httpx.Timeout(20.0, connect=8.0)
    with httpx.Client(timeout=timeout, follow_redirects=False, headers={"User-Agent":"MocMarket-image-index/1.0"}) as client:
        with tempfile.TemporaryDirectory(prefix="moc-image-index-") as temp_dir:
            for index, row in enumerate(pending):
                path = Path(temp_dir) / f"{row['image_id']}.image"
                if not _download_image(client, row["url"], path):
                    skipped += 1
                    continue
                try:
                    vector = embed_image_file(path)
                    width,height,quality=_image_quality(path)
                    literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
                    source_hash = hashlib.sha256(row["url"].encode()).hexdigest()
                    with engine.begin() as conn:
                        result = conn.execute(text("""UPDATE commerce.product_images
                          SET image_embedding=CAST(:vector AS vector),image_embedding_model=:model,
                              image_embedding_source_hash=:hash,image_embedding_updated_at=now(),
                              width_px=:width,height_px=:height,image_quality_score=:quality
                          WHERE image_id=:id AND url=:url"""),
                          {"vector":literal,"model":IMAGE_MODEL,"hash":source_hash,"id":row["image_id"],"url":row["url"],
                           "width":width,"height":height,"quality":quality})
                    completed += int(result.rowcount > 0)
                except Exception:
                    failed += 1
                    logger.exception("Image embedding failed for gallery row %s", row["image_id"])
                finally:
                    path.unlink(missing_ok=True)
                if (index + 1) % 25 == 0:
                    print(f"Image embedding progress: {index + 1}/{len(pending)}")
    return {"pending":len(pending),"embedded":completed,"skipped":skipped,"failed":failed}


def image_embedding_status() -> dict[str, int]:
    with engine.connect() as conn:
        row = conn.execute(text("""SELECT count(*) AS total,
          count(*) FILTER(WHERE image_embedding IS NOT NULL AND image_embedding_model=:model) AS embedded,
          count(*) FILTER(WHERE url NOT LIKE 'https://res.cloudinary.com/%') AS other_hosts
          FROM commerce.product_images pi JOIN commerce.products p USING(product_id) WHERE p.active"""),
          {"model":IMAGE_MODEL}).mappings().one()
    return {"total_images":row["total"],"embedded_images":row["embedded"],
            "pending_images":row["total"]-row["embedded"],"non_cloudinary_images":row["other_hosts"]}


def search_by_image_vector(vector: list[float], limit: int = 8) -> list[dict[str, Any]]:
    return _search_gallery_vector(vector, limit)


def search_by_text_clip(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Find catalog images in the same CLIP space as a natural-language query."""
    if not query.strip():
        return []
    rows = _search_gallery_vector(embed_text_clip(query), limit)
    return [row for row in rows if float(row["similarity"]) >= MIN_TEXT_IMAGE_SIMILARITY]


def fuse_product_rankings(*rankings: tuple[list[dict[str, Any]], float], limit: int = 8) -> list[dict[str, Any]]:
    """Combine ranked lists without comparing scores from incompatible embedding models."""
    fused: dict[str, dict[str, Any]] = {}
    for rows, weight in rankings:
        for rank, row in enumerate(rows, start=1):
            product_id = str(row.get("product_id") or "")
            if not product_id:
                continue
            current = fused.setdefault(product_id, {**row, "_fusion_score": 0.0, "retrieval_sources": []})
            current["_fusion_score"] += float(weight) / (60 + rank)
            source = str(row.get("_retrieval_source") or "catalog")
            if source not in current["retrieval_sources"]:
                current["retrieval_sources"].append(source)
            # Keep the CLIP gallery match for a useful result thumbnail and score.
            if row.get("matched_image"):
                current["matched_image"] = row["matched_image"]
                current["similarity"] = row.get("similarity")
    ids=list(fused)
    recent_scores={}
    quality_scores={}
    if ids:
        with engine.connect() as conn:
            rows=conn.execute(text("""WITH actions AS (
              SELECT e.properties->>'product_id' AS product_id,e.event_name,e.ts,
                CASE e.event_name WHEN 'view_product' THEN .2 ELSE 1.0 END AS weight
              FROM analytics.events e WHERE e.event_name IN ('view_product','add_to_cart')
                AND e.ts>=now()-interval '90 days' AND e.properties->>'product_id'=ANY(:ids)
              UNION ALL
              SELECT oi.product_id::text,'purchase',e.ts,3.0
              FROM analytics.events e JOIN commerce.orders o ON o.order_id::text=e.properties->>'order_id'
              JOIN commerce.order_items oi USING(order_id)
              WHERE e.event_name='purchase' AND e.ts>=now()-interval '90 days'
                AND o.status<>'cancelled' AND oi.product_id::text=ANY(:ids)
            ) SELECT product_id,sum(weight*exp(-ln(2)*extract(epoch FROM (now()-ts))/86400/30)) AS score
              FROM actions GROUP BY product_id"""),{"ids":ids}).all()
            recent_scores={str(row[0]):float(row[1]) for row in rows}
            quality=conn.execute(text("""SELECT product_id::text,max(image_quality_score) FROM commerce.product_images
              WHERE product_id::text=ANY(:ids) GROUP BY product_id"""),{"ids":ids}).all()
            quality_scores={str(row[0]):int(row[1] or 0)/100 for row in quality}
    max_signal=max(recent_scores.values(),default=0.0)
    for row in fused.values():
        behavior=(recent_scores.get(str(row["product_id"]),0.0)/max_signal) if max_signal else 0.0
        stock_boost=.00035 if int(row.get("stock") or 0)>0 else 0.0
        rating_boost=.00015*(float(row.get("rating_avg") or 0)/5)
        sales_boost=.0001*min(float(row.get("sold_count") or 0)/100,1)
        image_quality_boost=.00035*quality_scores.get(str(row["product_id"]),0.0)
        row["_fusion_score"]+=.00065*behavior+stock_boost+rating_boost+sales_boost+image_quality_boost
    result = sorted(fused.values(), key=lambda row: (-row["_fusion_score"], str(row["product_id"])))[:limit]
    for row in result:
        row.pop("_fusion_score", None)
    return result


def _search_gallery_vector(vector: list[float], limit: int) -> list[dict[str, Any]]:
    if len(vector) != IMAGE_DIMENSION or not np.isfinite(vector).all():
        raise ValueError("Invalid CLIP query vector")
    literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
    with engine.connect() as conn:
        rows = conn.execute(text("""WITH best AS (
          SELECT DISTINCT ON(p.product_id) p.product_id::text AS product_id,p.name,p.slug,p.price::float AS price,
            p.original_price::float AS original_price,p.short_description,p.description,p.stock,p.image_url,
            p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,
            pi.image_quality_score,
            b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
            (SELECT slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug,
            pi.url AS matched_image,1-(pi.image_embedding <=> CAST(:vector AS vector)) AS similarity
          FROM commerce.product_images pi JOIN commerce.products p USING(product_id)
          LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id)
          WHERE p.active AND p.stock>=0 AND pi.image_embedding IS NOT NULL AND pi.image_embedding_model=:model
          ORDER BY p.product_id,pi.image_embedding <=> CAST(:vector AS vector),pi.image_id
        ) SELECT * FROM best ORDER BY similarity DESC,product_id LIMIT :limit"""),
          {"vector":literal,"model":IMAGE_MODEL,"limit":limit}).mappings().all()
    return [dict(row) for row in rows]

