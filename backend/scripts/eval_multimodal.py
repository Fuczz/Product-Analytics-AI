"""Read-only evaluation of CLIP text/image retrieval using manually judged JSONL cases.

Example case: {"type":"image","image_path":"queries/shoe.jpg","relevant_slugs":["shoe-a"]}
Example case: {"type":"text","query":"giày chạy bộ màu trắng","relevant_slugs":["shoe-a","shoe-b"]}
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.multimodal import (embed_image_file, embed_image_bytes, search_by_image_vector, search_by_text_clip,
                            fuse_product_rankings)
from app.search import search_products, parse_commerce_intent, filter_ranked_products


def _reciprocal_rank(ranking: list[str], relevant: set[str]) -> float:
    return next((1.0 / rank for rank, slug in enumerate(ranking, start=1) if slug in relevant), 0.0)


def _ndcg(ranking: list[str], relevant: set[str], k: int) -> float:
    dcg=sum(1.0/__import__("math").log2(index+2) for index,slug in enumerate(ranking[:k]) if slug in relevant)
    ideal=sum(1.0/__import__("math").log2(index+2) for index in range(min(len(relevant),k)))
    return dcg/ideal if ideal else 0.0


def _image_vector(case: dict, manifest: Path) -> list[float]:
    if case.get("image_path"):
        return embed_image_file((manifest.parent/case["image_path"]).resolve())
    url=str(case.get("image_url") or "")
    parsed=urlparse(url)
    if parsed.scheme!="https" or parsed.hostname!="res.cloudinary.com":
        raise ValueError("image_url must be an HTTPS res.cloudinary.com URL")
    response=httpx.get(url,timeout=httpx.Timeout(20,connect=8),follow_redirects=False)
    response.raise_for_status()
    content_type=response.headers.get("content-type","").split(";",1)[0].lower()
    if content_type not in {"image/jpeg","image/png","image/webp"} or len(response.content)>5*1024*1024:
        raise ValueError("Query image must be a JPEG/PNG/WebP no larger than 5 MB")
    suffix={"image/jpeg":".jpg","image/png":".png","image/webp":".webp"}[content_type]
    return embed_image_bytes(response.content,suffix)


def evaluate(manifest: Path, k: int) -> dict:
    cases = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not cases:
        raise ValueError("Evaluation manifest must contain at least one judged case")
    ranks, hits, ndcgs, elapsed, empty, abstention_checks, sanity_checks = [], [], [], [], 0, [], []
    for index, case in enumerate(cases, start=1):
        relevant = {str(slug) for slug in case.get("relevant_slugs", []) if slug}
        expect_no_results=bool(case.get("expect_no_results",False))
        if not relevant and not expect_no_results:
            raise ValueError(f"Case {index} has no relevant_slugs")
        started = time.perf_counter()
        if case.get("type") == "image":
            results = search_by_image_vector(_image_vector(case,manifest), k)
        elif case.get("type") == "text":
            query=str(case["query"])
            clean,filters=parse_commerce_intent(query)
            text_rows=search_products(clean,filters,sort="relevance",page=1,page_size=6,mode="hybrid").products
            clip_rows=search_by_text_clip(clean,8)
            results=filter_ranked_products(fuse_product_rankings((text_rows,1.0),(clip_rows,.85),limit=24),filters)[:6][:k]
        elif case.get("type") == "multimodal":
            query=str(case["query"])
            clean,filters=parse_commerce_intent(query)
            image=search_by_image_vector(_image_vector(case,manifest),12)
            text_result=search_products(clean,filters,sort="relevance",page=1,page_size=12,mode="hybrid").products
            clip=search_by_text_clip(clean,12)
            results=filter_ranked_products(fuse_product_rankings((image,1.2),(text_result,1.0),(clip,.85),limit=8),filters)[:k]
        else:
            raise ValueError(f"Case {index}: type must be 'image', 'text', or 'multimodal'")
        elapsed.append((time.perf_counter() - started) * 1000)
        ranking = [str(row["slug"]) for row in results]
        if case.get("sanity_only"):
            sanity_checks.append(bool(set(ranking[:k]) & relevant))
            continue
        empty += int(not ranking)
        if expect_no_results:
            abstention_checks.append(not ranking)
        else:
            ranks.append(_reciprocal_rank(ranking, relevant))
            hits.append(len(set(ranking[:k]) & relevant) / len(relevant))
            ndcgs.append(_ndcg(ranking,relevant,k))
    evaluated=len(hits)+len(abstention_checks)
    return {"cases": len(cases), "evaluated_cases":evaluated,"relevance_cases":len(hits),
            "no_answer_cases":len(abstention_checks),"sanity_cases":len(sanity_checks),
            "sanity_pass_rate":statistics.mean(sanity_checks) if sanity_checks else None,"k": k,
            "recall_at_k": statistics.mean(hits) if hits else None,
            "mrr_at_k": statistics.mean(ranks) if ranks else None,
            "ndcg_at_k": statistics.mean(ndcgs) if ndcgs else None,
            "zero_result_rate": empty/evaluated if evaluated else None,"latency_p50_ms": statistics.median(elapsed),
            "latency_p95_ms": sorted(elapsed)[min(len(elapsed)-1,int(.95*len(elapsed)))],
            "latency_max_ms": max(elapsed),
            "no_answer_accuracy":statistics.mean(abstention_checks) if abstention_checks else None}


def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate image/text-to-image CLIP retrieval against human labels")
    parser.add_argument("manifest", type=Path, help="JSONL file with judged query cases")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    if args.k < 1 or not args.manifest.is_file():
        parser.error("--k must be positive and manifest must exist")
    print(json.dumps(evaluate(args.manifest, args.k), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
