-- Version event payloads and record server ingestion time for data-quality checks.
ALTER TABLE analytics.events
  ADD COLUMN IF NOT EXISTS schema_version SMALLINT NOT NULL DEFAULT 1,
  ADD COLUMN IF NOT EXISTS received_at TIMESTAMPTZ NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS ix_commerce_events_received_at
  ON analytics.events(received_at DESC);
