CREATE TABLE IF NOT EXISTS commerce.order_status_history (
  history_id BIGSERIAL PRIMARY KEY,
  order_id UUID NOT NULL REFERENCES commerce.orders(order_id) ON DELETE CASCADE,
  from_status TEXT,
  to_status TEXT NOT NULL CHECK (to_status IN ('pending','confirmed','shipped','completed','cancelled')),
  actor_type TEXT NOT NULL CHECK (actor_type IN ('system','buyer','staff')),
  actor_id TEXT,
  note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_order_status_history_order ON commerce.order_status_history(order_id, created_at DESC);
