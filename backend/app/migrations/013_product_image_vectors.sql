-- Keep image vectors separate from multilingual text product vectors.
ALTER TABLE commerce.product_images
  ADD COLUMN IF NOT EXISTS image_embedding vector(512),
  ADD COLUMN IF NOT EXISTS image_embedding_model TEXT,
  ADD COLUMN IF NOT EXISTS image_embedding_source_hash TEXT,
  ADD COLUMN IF NOT EXISTS image_embedding_updated_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_product_images_embedding_hnsw
  ON commerce.product_images USING hnsw (image_embedding vector_cosine_ops)
  WHERE image_embedding IS NOT NULL;
