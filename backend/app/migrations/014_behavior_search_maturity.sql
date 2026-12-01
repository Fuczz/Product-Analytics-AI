CREATE EXTENSION IF NOT EXISTS pg_trgm;

ALTER TABLE commerce.product_images
  ADD COLUMN IF NOT EXISTS width_px INTEGER,
  ADD COLUMN IF NOT EXISTS height_px INTEGER,
  ADD COLUMN IF NOT EXISTS image_quality_score SMALLINT;

CREATE TABLE IF NOT EXISTS analytics.customer_segment_snapshots (
  snapshot_date DATE NOT NULL,
  customer_id UUID NOT NULL REFERENCES commerce.customers(customer_id) ON DELETE CASCADE,
  segment_key TEXT NOT NULL,
  churn_risk_score SMALLINT NOT NULL CHECK (churn_risk_score BETWEEN 0 AND 100),
  purchase_intent_score SMALLINT NOT NULL CHECK (purchase_intent_score BETWEEN 0 AND 100),
  evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY(snapshot_date, customer_id)
);
CREATE INDEX IF NOT EXISTS ix_segment_snapshots_customer_date
  ON analytics.customer_segment_snapshots(customer_id, snapshot_date DESC);
CREATE INDEX IF NOT EXISTS ix_segment_snapshots_date_key
  ON analytics.customer_segment_snapshots(snapshot_date, segment_key);

CREATE TABLE IF NOT EXISTS analytics.segment_campaigns (
  campaign_id UUID PRIMARY KEY,
  name TEXT NOT NULL,
  segment_key TEXT NOT NULL,
  control_share NUMERIC(4,3) NOT NULL CHECK (control_share>=0.1 AND control_share<=0.5),
  status TEXT NOT NULL DEFAULT 'assigned' CHECK (status IN ('assigned','exposed','complete')),
  created_by TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS analytics.segment_campaign_assignments (
  campaign_id UUID NOT NULL REFERENCES analytics.segment_campaigns(campaign_id) ON DELETE CASCADE,
  customer_id UUID NOT NULL REFERENCES commerce.customers(customer_id) ON DELETE CASCADE,
  segment_key TEXT NOT NULL,
  variant TEXT NOT NULL CHECK (variant IN ('control','treatment')),
  assigned_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  exposed_at TIMESTAMPTZ,
  PRIMARY KEY(campaign_id,customer_id)
);
CREATE INDEX IF NOT EXISTS ix_campaign_assignments_variant_date
  ON analytics.segment_campaign_assignments(campaign_id,variant,assigned_at);
