"""Idempotently backfill current product embeddings.

Usage: python -m scripts.embed_products [--all|--missing] [--batch 32]
"""
import argparse

from app.embeddings import rebuild_product_embeddings


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill multilingual product embeddings")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--all", action="store_true", help="re-embed every active product")
    mode.add_argument("--missing", action="store_true", help="embed missing/stale products (default)")
    parser.add_argument("--batch", type=int, default=32, help="provider batch size (1-256)")
    args = parser.parse_args()
    try:
        result = rebuild_product_embeddings(batch_size=args.batch, force=args.all)
    except Exception as exc:
        parser.error(str(exc))
    print("Embedding result:", result)


if __name__ == "__main__":
    main()
