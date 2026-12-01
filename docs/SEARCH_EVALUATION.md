# Search relevance evaluation

## What the implementation measures

`backend/scripts/eval_multimodal.py` reads a JSONL manifest whose cases have human-reviewed `relevant_slugs`. Supported case types are:

```json
{"type":"text","query":"bình giữ nhiệt inox dưới 300 nghìn","relevant_slugs":["binh-giu-nhiet"]}
{"type":"image","image_path":"queries/bag-black.jpg","relevant_slugs":["tui-da-den"]}
{"type":"multimodal","image_path":"queries/bag.jpg","query":"túi như ảnh, màu đen, dưới 1 triệu","relevant_slugs":["tui-da-den"]}
```

Only keep a case after a reviewer checks the relevant products. Include ambiguous queries and queries with no relevant in-stock item by setting `"expect_no_results":true` and `"relevant_slugs":[]`; those cases contribute to zero-result and no-answer accuracy, while Recall/MRR/nDCG are computed over relevance-labeled cases. An HTTPS Cloudinary `image_url` is also accepted. Cases with `"sanity_only":true` verify plumbing and expected product inclusion but are excluded from relevance metrics; the checked-in gallery self-match cases are explicitly this kind of smoke check, not independent image relevance labels.

Copy the manifest and its image files into the API container, then run:

```powershell
docker compose cp .\multimodal-eval api:/tmp/multimodal-eval
docker compose exec -T api python -m scripts.eval_multimodal /tmp/multimodal-eval/cases.jsonl --k 5
```

Metrics: Recall@K, MRR@K, binary nDCG@K, zero-result rate, p50/p95/max request latency. Run the same fixed manifest before and after ranking changes. Keep text-only, image-only, and mixed cases in separate slices when comparing them.

## Query handling and behavioral reranking

- Catalog query parser extracts minimum/maximum price, explicit in-stock request, color, brand and category. These are hard filters applied to text and vector candidates.
- Vietnamese unaccented matching and a pg_trgm word-similarity fallback help with missing diacritics and small typos. A small synonym map is intentionally conservative; grow it from reviewed zero-result queries.
- Search result impressions store product IDs and positions in the event payload. Subsequent product views, cart additions and purchases for those products are reported in analytics. Query text is used in operational search analytics; uploaded image bytes are not stored.
- Relevance remains the primary signal. Recent view/cart/paid-order outcomes have a bounded, 30-day half-life boost; availability, rating, sales and image match provide small tie-break boosts. This is a heuristic, not an online-learning model.

## Limitation

The repository does not contain a human-reviewed multimodal relevance set. The evaluator is ready, but meaningful image and mixed-modality quality claims require reviewers to label real query images and relevant product slugs. Catalog exact-match examples alone are only pipeline checks, not a relevance benchmark.
