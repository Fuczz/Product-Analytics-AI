CREATE TABLE IF NOT EXISTS analytics.customer_embeddings (
  identity_key TEXT PRIMARY KEY,
  customer_id UUID,
  anonymous_id UUID,
  embedding vector(384) NOT NULL,
  source_event_count INTEGER NOT NULL DEFAULT 0,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CHECK (customer_id IS NOT NULL OR anonymous_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS ix_customer_embeddings_customer ON analytics.customer_embeddings(customer_id);
