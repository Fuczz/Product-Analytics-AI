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
from sqlalchemy import text

from .db import engine

logger = logging.getLogger(__name__)
IMAGE_MODEL = "Qdrant/clip-ViT-B-32-vision"
IMAGE_DIMENSION = 512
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
    return ImageEmbedding(model_name=IMAGE_MODEL)


@lru_cache(maxsize=1)
def _text_model():
    from fastembed import TextEmbedding
    return TextEmbedding(model_name="Qdrant/clip-ViT-B-32-text")


def embed_image_file(path: str | Path) -> list[float]:
    return _unit(next(iter(_image_model().embed([str(path)]))))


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
                    literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
                    source_hash = hashlib.sha256(row["url"].encode()).hexdigest()
                    with engine.begin() as conn:
                        result = conn.execute(text("""UPDATE commerce.product_images
                          SET image_embedding=CAST(:vector AS vector),image_embedding_model=:model,
                              image_embedding_source_hash=:hash,image_embedding_updated_at=now()
                          WHERE image_id=:id AND url=:url"""),
                          {"vector":literal,"model":IMAGE_MODEL,"hash":source_hash,"id":row["image_id"],"url":row["url"]})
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
    literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
    with engine.connect() as conn:
        rows = conn.execute(text("""WITH best AS (
          SELECT DISTINCT ON(p.product_id) p.product_id::text AS product_id,p.name,p.slug,p.price::float AS price,
            p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
            p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,c.name AS category,
            pi.url AS matched_image,1-(pi.image_embedding <=> CAST(:vector AS vector)) AS similarity
          FROM commerce.product_images pi JOIN commerce.products p USING(product_id)
          LEFT JOIN commerce.categories c USING(category_id)
          WHERE p.active AND p.stock>=0 AND pi.image_embedding IS NOT NULL AND pi.image_embedding_model=:model
          ORDER BY p.product_id,pi.image_embedding <=> CAST(:vector AS vector),pi.image_id
        ) SELECT * FROM best ORDER BY similarity DESC,product_id LIMIT :limit"""),
          {"vector":literal,"model":IMAGE_MODEL,"limit":limit}).mappings().all()
    return [dict(row) for row in rows]

