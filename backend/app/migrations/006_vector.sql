-- Requires the pgvector/pgvector:pg16 image. Safe to re-run.
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE commerce.products
    ADD COLUMN IF NOT EXISTS embedding vector(384),
    ADD COLUMN IF NOT EXISTS embedding_model TEXT,
    ADD COLUMN IF NOT EXISTS embedding_updated_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS embedding_source_hash TEXT;

CREATE INDEX IF NOT EXISTS ix_products_embedding_hnsw
    ON commerce.products USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;
