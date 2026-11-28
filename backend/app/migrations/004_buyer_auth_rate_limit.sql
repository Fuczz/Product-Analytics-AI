CREATE TABLE IF NOT EXISTS commerce.buyer_auth_attempts (
  attempt_id BIGSERIAL PRIMARY KEY,
  action TEXT NOT NULL CHECK (action IN ('login','register')),
  email_key CHAR(64) NOT NULL,
  ip_key CHAR(64) NOT NULL,
  succeeded BOOLEAN NOT NULL,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_buyer_auth_email_window
  ON commerce.buyer_auth_attempts(action,email_key,occurred_at DESC);
CREATE INDEX IF NOT EXISTS ix_buyer_auth_ip_window
  ON commerce.buyer_auth_attempts(action,ip_key,occurred_at DESC);
