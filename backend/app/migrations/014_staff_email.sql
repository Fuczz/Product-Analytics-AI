-- Staff accounts can sign in with their username or an email address.
-- Email is optional and unique case-insensitively, while the username stays the
-- canonical identity (JWT subject, audit actor).
-- Note: the migration runner splits on semicolons, so comments must not contain one.
ALTER TABLE app_users ADD COLUMN IF NOT EXISTS email TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS ux_app_users_email_lower
  ON app_users (lower(email)) WHERE email IS NOT NULL;
