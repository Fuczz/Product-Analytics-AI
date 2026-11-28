"""Keyword, semantic and reciprocal-rank-fusion product search."""
from __future__ import annotations

import re
import threading
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any
from urllib.parse import quote

from sqlalchemy import text

from .db import engine
from .embeddings import get_embedding_provider

PAGE_LIMIT = 200
RRF_K = 60
MIN_COSINE_SIMILARITY = 0.40
SORT_KEYS = {
    "newest": lambda p: (p.get("created_at"), p["product_id"]),
    "popular": lambda p: (p.get("sold_count", 0), p["product_id"]),
    "rating": lambda p: (p.get("rating_avg", 0), p.get("rating_count", 0), p["product_id"]),
    "price_asc": lambda p: (-float(p.get("price", 0)), p["product_id"]),
    "price_desc": lambda p: (float(p.get("price", 0)), p["product_id"]),
}


@dataclass
class SearchResult:
    products: list[dict[str, Any]]
    total: int
    mode: str
    used_fallback: bool
    page: int


def _plain(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.lower())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


_query_embedding_lock = threading.Lock()


@lru_cache(maxsize=256)
def _compute_query_vector(query: str) -> tuple[float, ...]:
    vector = get_embedding_provider().embed_query(query)
    return tuple(vector)


def _cached_query_vector(query: str) -> tuple[float, ...]:
    # lru_cache permits duplicate computation for concurrent misses. Serialize
    # misses so cold-start requests do not initialize ONNX several times at once.
    with _query_embedding_lock:
        return _compute_query_vector(query)


def _filter_sql(filters: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    category = filters.get("category")
    brand = filters.get("brand")
    minimum = filters.get("min_price")
    maximum = filters.get("max_price")
    in_stock = filters.get("in_stock")
    clause = """p.active
      AND (:category IS NULL OR EXISTS (
        SELECT 1 FROM commerce.categories selected
        WHERE selected.slug=:category AND selected.active
          AND (selected.category_id=c.category_id OR selected.category_id=c.parent_id)))
      AND (:brand IS NULL OR b.slug=:brand)
      AND (:min_price IS NULL OR p.price>=:min_price)
      AND (:max_price IS NULL OR p.price<=:max_price)
      AND (NOT :in_stock OR p.stock>0)"""
    return clause, {"category": category, "brand": brand, "min_price": minimum,
                    "max_price": maximum, "in_stock": bool(in_stock)}


def _keyword(query: str, filters: dict[str, Any]) -> list[dict[str, Any]]:
    terms = list(dict.fromkeys(re.findall(r"[\w]+", _plain(query))))[:12]
    if not terms:
        return []
    clause, params = _filter_sql(filters)
    params.update({"query": _plain(query), "terms": terms, "limit": PAGE_LIMIT})
    with engine.connect() as conn:
        rows = conn.execute(text(f"""WITH docs AS (
        SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
          p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,
          p.created_at,b.name AS brand,c.name AS category,
          unaccent(lower(concat_ws(' ',p.name,p.short_description,p.description,b.name,c.name,
            array_to_string(p.tags,' '),p.specs::text))) AS doc
        FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
        LEFT JOIN commerce.brands b USING(brand_id) WHERE {clause}
      ) SELECT *, (SELECT count(*) FROM unnest(CAST(:terms AS text[])) token WHERE doc LIKE '%'||token||'%') AS term_hits
        FROM docs WHERE doc LIKE '%'||:query||'%'
          OR EXISTS (SELECT 1 FROM unnest(CAST(:terms AS text[])) token WHERE doc LIKE '%'||token||'%')
        ORDER BY (unaccent(lower(name))=:query) DESC,
          (unaccent(lower(name)) LIKE :query||'%') DESC, term_hits DESC, created_at DESC
        LIMIT :limit"""), params).mappings().all()
    return [dict(row) for row in rows]


def _semantic(query: str, filters: dict[str, Any]) -> list[dict[str, Any]]:
    vector = _cached_query_vector(query)
    literal = "[" + ",".join(format(value, ".9g") for value in vector) + "]"
    clause, params = _filter_sql(filters)
    params.update({"query_vector": literal, "model": __import__("os").getenv(
        "EMBEDDING_MODEL", "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"),
        "min_similarity": MIN_COSINE_SIMILARITY, "limit": PAGE_LIMIT})
    with engine.connect() as conn:
        rows = conn.execute(text(f"""SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,
          p.price::float AS price,p.original_price::float AS original_price,p.short_description,p.stock,
          p.image_url,p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,
          p.created_at,b.name AS brand,c.name AS category,
          1-(p.embedding <=> CAST(:query_vector AS vector)) AS similarity
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id)
          WHERE {clause} AND p.embedding IS NOT NULL AND p.embedding_model=:model
            AND 1-(p.embedding <=> CAST(:query_vector AS vector)) >= :min_similarity
          ORDER BY p.embedding <=> CAST(:query_vector AS vector),p.product_id LIMIT :limit"""),params).mappings().all()
    return [dict(row) for row in rows]


def _rank(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {str(row["product_id"]): index for index, row in enumerate(rows, start=1)}


def _sorted_results(rows: list[dict[str, Any]], query: str, mode: str, sort: str) -> list[dict[str, Any]]:
    exact = _plain(query)
    if mode == "hybrid":
        # `_rrf_score` is assigned by caller. Exact or prefix title matches stay dominant.
        rows.sort(key=lambda row: (
            -int(_plain(str(row["name"])) == exact),
            -int(_plain(str(row["name"])).startswith(exact)),
            -float(row.get("_rrf_score", 0)),
            str(row["product_id"]),
        ))
    elif mode == "semantic":
        rows.sort(key=lambda row: (-float(row.get("similarity", 0)), str(row["product_id"])))
    else:
        rows.sort(key=lambda row: (-int(_plain(str(row["name"])) == exact),
                                   -int(_plain(str(row["name"])).startswith(exact)),
                                   -int(row.get("term_hits", 0)), str(row["product_id"])))
    if sort in SORT_KEYS:
        # An explicit buyer sort selection takes precedence over relevance.
        rows.sort(key=SORT_KEYS[sort], reverse=sort not in {"price_asc"})
    return rows


def search_products(query: str, filters: dict[str, Any] | None = None, sort: str = "relevance",
                    page: int = 1, page_size: int = 24, mode: str = "hybrid") -> SearchResult:
    query = " ".join(query.split())[:120]
    filters = filters or {}
    if mode not in {"keyword", "semantic", "hybrid"}:
        mode = "hybrid"
    keyword_rows = _keyword(query, filters)
    chosen_mode = mode
    used_fallback = False
    semantic_rows: list[dict[str, Any]] = []
    if mode in {"semantic", "hybrid"}:
        try:
            semantic_rows = _semantic(query, filters)
            if not semantic_rows:
                used_fallback = True
        except Exception:
            used_fallback = True
        if used_fallback and mode == "semantic":
            chosen_mode = "keyword"
        if used_fallback and mode == "hybrid" and not semantic_rows:
            chosen_mode = "keyword"

    if chosen_mode == "semantic":
        rows = semantic_rows
    elif chosen_mode == "hybrid" and semantic_rows:
        by_id = {str(row["product_id"]): row for row in keyword_rows}
        by_id.update({str(row["product_id"]): row for row in semantic_rows})
        keyword_ranks, semantic_ranks = _rank(keyword_rows), _rank(semantic_rows)
        for product_id, row in by_id.items():
            row["_rrf_score"] = (1/(RRF_K+keyword_ranks[product_id]) if product_id in keyword_ranks else 0) + \
                                (1/(RRF_K+semantic_ranks[product_id]) if product_id in semantic_ranks else 0)
        rows = list(by_id.values())
    else:
        rows = keyword_rows

    rows = _sorted_results(rows, query, chosen_mode, sort)
    total = len(rows)
    page = min(max(1, page), max(1, (total + page_size - 1) // page_size))
    start = (page-1)*page_size
    results = rows[start:start+page_size]
    for position, row in enumerate(results, start=start+1):
        row["search_url"] = (f"/shop/products/{quote(str(row['slug']))}?ref=search&q={quote(query)}"
                             f"&pos={position}&mode={chosen_mode}")
    return SearchResult(results, total, chosen_mode, used_fallback, page)


def related_products(product_id: str, category_slug: str | None = None, limit: int = 4) -> list[dict[str, Any]]:
    with engine.connect() as conn:
        source = conn.execute(text("SELECT embedding::text FROM commerce.products WHERE product_id=:id"),
                              {"id": product_id}).scalar()
        if source:
            try:
                rows = conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.price::float AS price,
                  p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
                  p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,c.name AS category
                  FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
                  WHERE p.active AND p.product_id<>:id AND p.embedding IS NOT NULL
                    AND (:category IS NULL OR c.slug=:category)
                  ORDER BY p.embedding <=> CAST(:source AS vector),p.product_id LIMIT :limit"""),
                  {"id":product_id,"category":category_slug,"source":source,"limit":limit}).mappings().all()
                if rows:
                    selected=[dict(row) for row in rows]
                    if len(selected)<limit:
                        extra=conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.price::float AS price,
                          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
                          p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,c.name AS category
                          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
                          WHERE p.active AND p.product_id::text<>:id AND p.embedding IS NOT NULL
                            AND p.product_id::text<>ALL(CAST(:selected_ids AS text[]))
                          ORDER BY p.embedding <=> CAST(:source AS vector),p.product_id LIMIT :limit"""),
                          {"id":product_id,"source":source,"selected_ids":[r["product_id"] for r in selected],
                           "limit":limit-len(selected)}).mappings().all()
                        selected.extend(dict(row) for row in extra)
                    return selected[:limit]
            except Exception:
                conn.rollback()
        rows = conn.execute(text("""SELECT p.product_id::text,p.name,p.slug,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
          p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,c.name AS category
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          WHERE p.active AND p.product_id<>:id AND (:category IS NULL OR c.slug=:category)
          ORDER BY p.sold_count DESC,p.product_id LIMIT :limit"""),
          {"id":product_id,"category":category_slug,"limit":limit}).mappings().all()
        return [dict(row) for row in rows]
