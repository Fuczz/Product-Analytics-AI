"""Focused, network-backed validation for the local embedding provider."""
import os

from app.embeddings import (
    build_product_text,
    get_embedding_provider,
    product_source_hash,
    try_embed_query,
)


def main() -> None:
    product = {
        "name": "Bình giữ nhiệt inox",
        "brand": {"name": "Mộc Market"},
        "category_name": "Đồ dùng học tập",
        "description": "Giữ nóng lạnh khi đi học",
        "tags": ["bình nước", "inox"],
        "specifications": {"dung tích": "500ml"},
    }
    assert build_product_text(product) == build_product_text(product)
    original_hash = product_source_hash(product)
    product["name"] = "Bình giữ nhiệt inox 500ml"
    assert original_hash != product_source_hash(product)

    provider = get_embedding_provider()
    vectors = provider.embed_documents([build_product_text(product), build_product_text(product)])
    first = provider.embed_query("bình giữ nhiệt đi học")
    second = provider.embed_query("bình giữ nhiệt đi học")
    for vector in [*vectors, first, second]:
        assert len(vector) == 384
        assert abs(sum(value * value for value in vector) - 1.0) < 1e-5
    assert first == second
    assert vectors[0] == vectors[1]

    original_provider = os.environ.get("EMBEDDING_PROVIDER")
    try:
        os.environ["EMBEDDING_PROVIDER"] = "intentionally-invalid"
        get_embedding_provider.cache_clear()
        assert try_embed_query("truy vấn thử") is None
    finally:
        if original_provider is None:
            os.environ.pop("EMBEDDING_PROVIDER", None)
        else:
            os.environ["EMBEDDING_PROVIDER"] = original_provider
        get_embedding_provider.cache_clear()

    print("PASS: 384d normalized deterministic document/query embeddings")
    print("PASS: product source hash changes when indexed text changes")
    print("PASS: provider errors return None for keyword fallback")


if __name__ == "__main__":
    main()
