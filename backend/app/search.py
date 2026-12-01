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
SYNONYMS = {
    "smartphone": ("dien", "thoai"), "mobile": ("dien", "thoai"),
    "dien": ("thoai", "smartphone"), "thoai": ("dien", "smartphone"),
    "sneaker": ("giay", "the", "thao"), "giay": ("sneaker",),
    "binh": ("nuoc", "giu", "nhiet"), "nuoc": ("binh", "giu", "nhiet"),
    "giu": ("nhiet",), "nhiet": ("giu",),
    "backpack": ("balo",), "balo": ("backpack",),
    "earbuds": ("tai", "nghe"), "tai": ("nghe", "earbuds"), "nghe": ("tai", "earbuds"),
}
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
    return "".join(char for char in decomposed if not unicodedata.combining(char)).replace("đ", "d")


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
    color = filters.get("color")
    clause = """p.active
      AND (:category IS NULL OR EXISTS (
        SELECT 1 FROM commerce.categories selected
        WHERE selected.slug=:category AND selected.active
          AND (selected.category_id=c.category_id OR selected.category_id=c.parent_id)))
      AND (:brand IS NULL OR b.slug=:brand)
      AND (:min_price IS NULL OR p.price>=:min_price)
      AND (:max_price IS NULL OR p.price<=:max_price)
      AND (NOT :in_stock OR p.stock>0)
      AND (:color IS NULL OR unaccent(lower(concat_ws(' ',p.name,p.short_description,p.description,p.specs::text,array_to_string(p.tags,' ')))) LIKE '%'||:color||'%')"""
    return clause, {"category": category, "brand": brand, "min_price": minimum,
                    "max_price": maximum, "in_stock": bool(in_stock), "color": color}


def parse_commerce_intent(query: str) -> tuple[str, dict[str, Any]]:
    """Extract safe hard constraints and a cleaner semantic query from Vietnamese text."""
    normalized = _plain(query)
    filters: dict[str, Any] = {"min_price": None, "max_price": None, "in_stock": False,
                               "category": None, "brand": None, "color": None}
    amount = r"(\d+(?:[.,]\d+)*)\s*(triệu|trieu|tr|nghin|ngàn|ngan|k)?"
    between = re.search(r"(?:tu|từ)\s*" + amount + r"\s*(?:den|đến|-|toi)\s*" + amount, normalized)
    def number(value: str, unit: str | None) -> int:
        separators=[index for index,char in enumerate(value) if char in ".,"]
        if len(separators)>1:
            decimal_sep=value[separators[-1]]
            right=value[separators[-1]+1:]
            if len(right)==3 and all(len(group)==3 for group in re.split(r"[.,]",value)[1:]):
                value=value.replace(".","").replace(",","")
            else:
                integer=value[:separators[-1]].replace(".","").replace(",","")
                value=integer+"."+right
        elif separators:
            sep="." if "." in value else ","
            left,right=value.split(sep,1)
            value=(left+right) if len(right)==3 else (left+"."+right)
        base = float(value)
        if unit in {"triệu", "trieu", "tr"}: base *= 1_000_000
        elif unit in {"nghin", "ngàn", "ngan", "k"}: base *= 1_000
        return int(base)
    spans: list[tuple[int, int]] = []
    if between:
        filters["min_price"] = number(between.group(1), between.group(2))
        filters["max_price"] = number(between.group(3), between.group(4))
        spans.append(between.span())
    else:
        bound = re.search(r"(?:duoi|dưới|toi da|tối đa|khong qua|không quá|<=)\s*" + amount, normalized)
        floor = re.search(r"(?:tren|trên|tu|từ|toi thieu|tối thiểu|>=)\s*" + amount, normalized)
        if bound:
            filters["max_price"] = number(bound.group(1), bound.group(2)); spans.append(bound.span())
        if floor:
            filters["min_price"] = number(floor.group(1), floor.group(2)); spans.append(floor.span())
    if re.search(r"\b(con hang|còn hàng|hang co san|hàng có sẵn|in stock)\b", normalized):
        filters["in_stock"] = True
        for match in re.finditer(r"\b(con hang|còn hàng|hang co san|hàng có sẵn|in stock)\b", normalized): spans.append(match.span())
    colors = ("đen", "trắng", "đỏ", "xanh", "vàng", "hồng", "nâu")
    color_match = None
    for candidate in colors:
        token = _plain(candidate)
        # Ambiguous normalized words such as "do" (đỏ/đồ) and "trang" (trắng/trang sức)
        # require an explicit color cue to avoid turning category words into filters.
        prefix = r"(?:mau\s+)" if token in {"do", "trang", "vang"} else r"(?:mau\s+)?"
        # Anchor the start of the phrase: without this, "khong" (no/not)
        # contains the suffix "hong" and is incorrectly read as pink.
        color_match = re.search(r"\b"+prefix+r"("+re.escape(token)+r")\b", normalized)
        if color_match:
            filters["color"] = token
            spans.append(color_match.span())
            break
    # Resolve catalog terms against the same database vocabulary used by filters.
    with engine.connect() as conn:
        terms = conn.execute(text("""SELECT 'category' AS kind,slug,name FROM commerce.categories WHERE active
          UNION ALL SELECT 'brand',slug,name FROM commerce.brands""")).all()
    for kind, slug, name in sorted(terms, key=lambda row: len(_plain(row[2])), reverse=True):
        match = re.search(r"\b" + re.escape(_plain(name)) + r"\b", normalized)
        if not match and kind == "category":
            words=[word for word in _plain(name).split() if word not in {"do","dung","va","cho"}]
            phrases=[" ".join(words[index:index+size]) for size in range(len(words),1,-1)
                     for index in range(len(words)-size+1)]
            match=next((candidate for phrase in phrases if len(phrase)>=7
                        if (candidate:=re.search(r"\b"+re.escape(phrase)+r"\b",normalized))),None)
        if match and filters[kind] is None:
            filters[kind] = slug; spans.append(match.span())
    for match in re.finditer(r"\b(?:mau|duoi|toi da|khong qua|tren|toi thieu|tu|den|con hang|hang co san)\b", normalized):
        spans.append(match.span())
    if filters.get("category"):
        spans += [match.span() for match in re.finditer(r"\bdo\b",normalized)]
    chars = list(normalized)
    for start, end in spans:
        chars[start:end] = " " * (end-start)
    cleaned = " ".join(re.sub(r"[^\w\s]", " ", "".join(chars)).split()).strip()
    extracted={key:value for key,value in filters.items() if value not in (None, False)}
    return (cleaned if extracted else (cleaned or query)), extracted


def filter_ranked_products(rows: list[dict[str, Any]], filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Apply the same hard purchase constraints to vector and catalog candidates."""
    normalized = lambda value: _plain(str(value or ""))
    result=[]
    for row in rows:
        price=float(row.get("price") or 0)
        if filters.get("min_price") is not None and price < filters["min_price"]: continue
        if filters.get("max_price") is not None and price > filters["max_price"]: continue
        if filters.get("in_stock") and int(row.get("stock") or 0) <= 0: continue
        if filters.get("brand") and normalized(row.get("brand_slug") or row.get("brand")) != normalized(filters["brand"]):
            if normalized(row.get("brand")) != normalized(filters["brand"]): continue
        if filters.get("category") and normalized(filters["category"]) not in {
            normalized(row.get("category_slug")), normalized(row.get("category_parent_slug")), normalized(row.get("category"))
        }: continue
        if filters.get("color"):
            searchable=normalized(" ".join(str(row.get(key) or "") for key in ("name","short_description","description","tags","specs")))
            if normalized(filters["color"]) not in searchable: continue
        result.append(row)
    return result


def _keyword(query: str, filters: dict[str, Any]) -> list[dict[str, Any]]:
    terms = list(dict.fromkeys(re.findall(r"[\w]+", _plain(query))))[:12]
    terms = list(dict.fromkeys(terms + [synonym for term in terms for synonym in SYNONYMS.get(term, ())]))[:20]
    if not terms:
        return []
    clause, params = _filter_sql(filters)
    params.update({"query": _plain(query), "terms": terms, "limit": PAGE_LIMIT})
    with engine.connect() as conn:
        rows = conn.execute(text(f"""WITH docs AS (
        SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,p.price::float AS price,
          p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
          p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,
          p.created_at,b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
          (SELECT slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug,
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
          p.created_at,b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
          (SELECT slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug,
          1-(p.embedding <=> CAST(:query_vector AS vector)) AS similarity
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id)
          WHERE {clause} AND p.embedding IS NOT NULL AND p.embedding_model=:model
            AND 1-(p.embedding <=> CAST(:query_vector AS vector)) >= :min_similarity
          ORDER BY p.embedding <=> CAST(:query_vector AS vector),p.product_id LIMIT :limit"""),params).mappings().all()
    return [dict(row) for row in rows]


def _fuzzy(query: str, filters: dict[str, Any]) -> list[dict[str, Any]]:
    """Small-catalog typo fallback backed by pg_trgm; all purchase filters remain hard constraints."""
    clause, params = _filter_sql(filters)
    params.update({"query":query,"limit":PAGE_LIMIT})
    with engine.connect() as conn:
        rows=conn.execute(text(f"""SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,
          p.price::float AS price,p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
          p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,p.created_at,
          b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
          (SELECT slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug,
          word_similarity(unaccent(lower(:query)),unaccent(lower(concat_ws(' ',p.name,p.short_description,p.description,b.name,c.name)))) AS similarity
          FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
          LEFT JOIN commerce.brands b USING(brand_id) WHERE {clause} AND
          word_similarity(unaccent(lower(:query)),unaccent(lower(concat_ws(' ',p.name,p.short_description,p.description,b.name,c.name)))) >= .32
          ORDER BY similarity DESC,p.product_id LIMIT :limit"""),params).mappings().all()
    return [dict(row) for row in rows]


def _behavioral_rank(filters: dict[str, Any]) -> dict[str, float]:
    """Aggregate recent view/cart/paid-order outcomes with time decay; no user-level data."""
    clause, params = _filter_sql(filters)
    with engine.connect() as conn:
        rows = conn.execute(text(f"""WITH actions AS (
          SELECT e.properties->>'product_id' AS product_id,e.event_name,e.ts,
            CASE e.event_name WHEN 'view_product' THEN .2 WHEN 'add_to_cart' THEN 1.0 ELSE 0 END AS weight
          FROM analytics.events e WHERE e.event_name IN ('view_product','add_to_cart')
            AND e.ts>=now()-interval '90 days' AND e.properties ? 'product_id'
          UNION ALL
          SELECT oi.product_id::text,'purchase',e.ts,3.0
          FROM analytics.events e JOIN commerce.orders o ON o.order_id::text=e.properties->>'order_id'
          JOIN commerce.order_items oi USING(order_id)
          WHERE e.event_name='purchase' AND e.ts>=now()-interval '90 days'
            AND o.status<>'cancelled' AND (o.payment_status='paid' OR o.payment_method='cod')
        ), scores AS (
          SELECT product_id,sum(weight*exp(-ln(2)*extract(epoch FROM (now()-ts))/86400/30)) AS score
          FROM actions GROUP BY product_id)
          SELECT p.product_id::text,s.score FROM commerce.products p
          LEFT JOIN commerce.categories c USING(category_id) LEFT JOIN commerce.brands b USING(brand_id)
          JOIN scores s ON s.product_id=p.product_id::text WHERE {clause}
          ORDER BY s.score DESC,p.product_id LIMIT 500"""), params).all()
    return {str(row[0]): float(row[1]) for row in rows}


def _rank(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {str(row["product_id"]): index for index, row in enumerate(rows, start=1)}


def _sorted_results(rows: list[dict[str, Any]], query: str, mode: str, sort: str) -> list[dict[str, Any]]:
    exact = _plain(query)
    if mode == "hybrid":
        query_tokens=set(exact.split())
        def title_coverage(row):
            title=set(_plain(str(row["name"])).split())
            return len(title & query_tokens)/len(title) if title else 0.0
        # RRF remains the main signal; a strong lexical title match breaks cross-model ties.
        rows.sort(key=lambda row: (
            -int(_plain(str(row["name"])) == exact),
            -int(_plain(str(row["name"])).startswith(exact)),
            -title_coverage(row),
            -float(row.get("_rrf_score", 0)),
            str(row["product_id"]),
        ))
    elif mode in {"semantic", "fuzzy"}:
        rows.sort(key=lambda row: (-float(row.get("similarity", 0))-0.015*float(row.get("_behavior_score", 0)),
                                   str(row["product_id"])))
    else:
        rows.sort(key=lambda row: (-int(_plain(str(row["name"])) == exact),
                                   -int(_plain(str(row["name"])).startswith(exact)),
                                   -int(row.get("term_hits", 0)), -float(row.get("_behavior_score", 0)),
                                   str(row["product_id"])))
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
    if not query:
        clause,params=_filter_sql(filters)
        sort_sql={"popular":"p.sold_count DESC,p.rating_avg DESC,p.product_id",
          "rating":"p.rating_avg DESC,p.rating_count DESC,p.product_id",
          "price_asc":"p.price ASC,p.product_id","price_desc":"p.price DESC,p.product_id"}.get(sort,
          "p.sold_count DESC,p.rating_avg DESC,p.product_id")
        with engine.connect() as conn:
            rows=conn.execute(text(f"""SELECT p.product_id::text AS product_id,p.name,p.slug,p.description,
              p.price::float AS price,p.original_price::float AS original_price,p.short_description,p.stock,p.image_url,
              p.rating_avg::float AS rating_avg,p.rating_count,p.sold_count,p.is_featured,p.tags,p.specs,p.created_at,
              b.name AS brand,b.slug AS brand_slug,c.name AS category,c.slug AS category_slug,
              (SELECT slug FROM commerce.categories parent WHERE parent.category_id=c.parent_id) AS category_parent_slug
              FROM commerce.products p LEFT JOIN commerce.categories c USING(category_id)
              LEFT JOIN commerce.brands b USING(brand_id) WHERE {clause} ORDER BY {sort_sql} LIMIT :limit"""),
              {**params,"limit":PAGE_LIMIT}).mappings().all()
        results=[dict(row) for row in rows]
        if sort=="relevance" and results:
            behavior=_behavioral_rank(filters)
            results.sort(key=lambda row:(-behavior.get(str(row["product_id"]),0.0),
              -int(int(row.get("stock") or 0)>0),-int(row.get("sold_count") or 0),str(row["product_id"])))
        total=len(results)
        pages=max(1,(total+page_size-1)//page_size)
        page=min(max(1,page),pages)
        start=(page-1)*page_size
        for position,row in enumerate(results[start:start+page_size],start=start+1):
            row["search_url"]=f"/shop/products/{quote(str(row['slug']))}?ref=search&pos={position}&mode=filters"
        return SearchResult(results[start:start+page_size],total,"filters",False,page)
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

    fuzzy_rows: list[dict[str, Any]] = []
    if not keyword_rows and not semantic_rows and query:
        try:
            fuzzy_rows = _fuzzy(query, filters)
            if fuzzy_rows:
                chosen_mode = "fuzzy"
                used_fallback = True
        except Exception:
            used_fallback = True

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
    elif chosen_mode == "fuzzy":
        rows = fuzzy_rows
    else:
        rows = keyword_rows

    if sort == "relevance" and rows:
        behavior = _behavioral_rank(filters)
        behavior_order = {product_id: rank for rank, (product_id, _) in enumerate(
            sorted(behavior.items(), key=lambda pair: (-pair[1], pair[0])), start=1)}
        max_behavior = max(behavior.values(), default=0.0)
        for row in rows:
            row["_behavior_score"] = (behavior.get(str(row["product_id"]), 0.0)/max_behavior
                                      if max_behavior else 0.0)
            row["_rrf_score"] = float(row.get("_rrf_score", 0)) + (
                .02 / (RRF_K + behavior_order[str(row["product_id"])])
                if str(row["product_id"]) in behavior_order else 0)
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
