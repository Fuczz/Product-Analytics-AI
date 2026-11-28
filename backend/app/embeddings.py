"""Embedding providers and canonical product text for catalog search.

The default multilingual MiniLM model returns 384-dimensional vectors. Changing
to a model with another dimension requires a database migration and full rebuild.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Any, Iterable, Mapping

import numpy as np
from sqlalchemy import text

from .db import engine

logger = logging.getLogger(__name__)


def embedding_dimension() -> int:
    value = int(os.getenv("EMBEDDING_DIM", "384"))
    if value != 384:
        raise ValueError(
            "EMBEDDING_DIM must remain 384 for migration 006. Changing dimensions "
            "requires a vector column migration and a full re-embedding."
        )
    return value


def _normalized_text(value: Any, max_chars: int = 6000) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:max_chars]


def build_product_text(product: Mapping[str, Any]) -> str:
    """Create stable, readable text from product and joined catalog metadata."""
    def nested_name(key: str) -> str:
        value = product.get(key)
        if isinstance(value, Mapping):
            return str(value.get("name") or "")
        return str(product.get(f"{key}_name") or value or "")

    tags = product.get("tags") or []
    if isinstance(tags, str):
        tags_text = tags
    else:
        tags_text = ", ".join(str(x) for x in tags)
    specs = product.get("specifications") or product.get("specs") or {}
    if isinstance(specs, Mapping):
        specs_text = ", ".join(f"{k}: {v}" for k, v in list(specs.items())[:8])
    else:
        specs_text = str(specs)
    fields = [
        f"Sản phẩm: {product.get('name', '')}",
        f"Thương hiệu: {nested_name('brand')}",
        f"Danh mục: {nested_name('category')}",
        f"Mô tả: {product.get('short_description') or product.get('description') or ''}",
        f"Từ khóa: {tags_text}",
        f"Thông số: {specs_text}",
    ]
    return _normalized_text(". ".join(fields))


def product_source_hash(product: Mapping[str, Any]) -> str:
    return hashlib.sha256(build_product_text(product).encode("utf-8")).hexdigest()


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed_documents(self, texts: Iterable[str]) -> list[list[float]]:
        """Embed product/document passages in input order."""

    @abstractmethod
    def embed_query(self, text: str) -> list[float]:
        """Embed one search query."""


def _unit(vector: Any) -> list[float]:
    values = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(values))
    if not np.isfinite(values).all() or not norm:
        raise ValueError("Embedding provider returned an invalid zero/non-finite vector")
    values = values / norm
    if values.size != embedding_dimension():
        raise ValueError(f"Embedding dimension {values.size} does not match 384")
    return values.astype(float).tolist()


class LocalE5Provider(EmbeddingProvider):
    """CPU/local FastEmbed implementation; model downloads on its first use."""

    def __init__(self) -> None:
        self.model_name = os.getenv(
            "EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
        )
        self.cache_dir = os.getenv("EMBEDDING_CACHE_DIR", "/root/.cache/fastembed")
        if self.model_name != "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2":
            raise ValueError(
                "This provider currently supports sentence-transformers/"
                "paraphrase-multilingual-MiniLM-L12-v2 (384d)"
            )
        self._model = None

    def _get_model(self):
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self.model_name, cache_dir=self.cache_dir)
        return self._model

    def _embed(self, texts: list[str], *, query: bool) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        operation = model.query_embed if query else model.passage_embed
        last_error = None
        for attempt in range(3):
            try:
                return [_unit(vector) for vector in operation(texts)]
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(0.4 * (2 ** attempt))
        raise RuntimeError(f"Local embedding failed after retries: {last_error}") from last_error

    def embed_documents(self, texts: Iterable[str]) -> list[list[float]]:
        return self._embed([_normalized_text(t) for t in texts], query=False)

    def embed_query(self, text: str) -> list[float]:
        return self._embed([_normalized_text(text)], query=True)[0]


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    provider = os.getenv("EMBEDDING_PROVIDER", "local").strip().lower()
    if provider == "local":
        embedding_dimension()
        return LocalE5Provider()
    if provider in {"gemini", "voyage", "openai"}:
        raise RuntimeError(f"EMBEDDING_PROVIDER={provider} is not configured yet")
    raise ValueError(f"Unsupported EMBEDDING_PROVIDER: {provider}")


def try_embed_query(text: str) -> list[float] | None:
    """Best-effort query embedding; callers must fall back to keyword search."""
    try:
        return get_embedding_provider().embed_query(text)
    except Exception:
        return None


def _product_rows(product_ids: list[str] | None = None) -> list[dict[str, Any]]:
    sql = """SELECT p.product_id::text AS product_id,p.name,p.description,p.short_description,p.specs,p.tags,
                     b.name AS brand_name,c.name AS category_name,p.updated_at,p.embedding_source_hash,
                     p.embedding_model,(p.embedding IS NOT NULL) AS has_embedding
              FROM commerce.products p
              LEFT JOIN commerce.brands b USING(brand_id)
              LEFT JOIN commerce.categories c USING(category_id)
              WHERE p.active AND (NOT :has_ids OR p.product_id::text = ANY(:ids))
              ORDER BY p.product_id"""
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(
            text(sql), {"ids": product_ids or [], "has_ids": product_ids is not None}
        ).mappings().all()]


def rebuild_product_embeddings(batch_size: int = 32, force: bool = False) -> dict[str, int]:
    """Embed active products missing/stale by source hash, with optimistic updates."""
    if not 1 <= batch_size <= 256:
        raise ValueError("batch_size must be between 1 and 256")
    rows = _product_rows()
    pending = []
    model_name = os.getenv("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    for row in rows:
        source_hash = product_source_hash(row)
        if (force or not row["has_embedding"] or not row["embedding_source_hash"]
                or row["embedding_source_hash"] != source_hash or row["embedding_model"] != model_name):
            pending.append((row, source_hash))

    provider = get_embedding_provider()
    completed = 0
    skipped_race = 0
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        vectors = provider.embed_documents([build_product_text(row) for row, _ in batch])
        for (row, source_hash), vector in zip(batch, vectors, strict=True):
            vector_literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
            with engine.begin() as conn:
                result = conn.execute(text("""UPDATE commerce.products SET embedding=CAST(:vector AS vector),
                      embedding_model=:model,embedding_updated_at=now(),embedding_source_hash=:hash
                      WHERE product_id=:id AND active AND updated_at=:updated_at"""), {
                    "vector": vector_literal,
                    "model": model_name,
                    "hash": source_hash,
                    "id": row["product_id"],
                    "updated_at": row["updated_at"],
                })
            if result.rowcount:
                completed += 1
            else:
                skipped_race += 1
        print(f"Embedding progress: {min(start + len(batch), len(pending))}/{len(pending)} pending")
    return {"active": len(rows), "pending": len(pending), "embedded": completed, "skipped_race": skipped_race}


def embed_product_id(product_id: str) -> bool:
    """Best-effort single product refresh used by admin background tasks."""
    rows = _product_rows([product_id])
    if not rows:
        return False
    row = rows[0]
    source_hash = product_source_hash(row)
    model_name = os.getenv("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
    if row["has_embedding"] and row["embedding_source_hash"] == source_hash and row["embedding_model"] == model_name:
        return True
    try:
        vector = get_embedding_provider().embed_documents([build_product_text(row)])[0]
        literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
        with engine.begin() as conn:
            result = conn.execute(text("""UPDATE commerce.products SET embedding=CAST(:vector AS vector),
                  embedding_model=:model,embedding_updated_at=now(),embedding_source_hash=:hash
                  WHERE product_id=:id AND active AND updated_at=:updated_at"""), {
                "vector": literal,
                "model": model_name,
                "hash": source_hash,
                "id": product_id,
                "updated_at": row["updated_at"],
            })
        return result.rowcount > 0
    except Exception:
        logger.exception("Embedding failed for product %s; it remains pending for retry", product_id)
        return False


def embedding_status() -> dict[str, int]:
    rows = _product_rows()
    embedded = sum(
        bool(row["has_embedding"] and row["embedding_source_hash"])
        and row["embedding_source_hash"] == product_source_hash(row)
        and row["embedding_model"] == os.getenv("EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2")
        for row in rows
    )
    return {"active_products": len(rows), "embedded_products": embedded, "pending_products": len(rows) - embedded}
