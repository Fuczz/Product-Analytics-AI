-- Keep Cloudinary identifiers for safe asset lifecycle management.
ALTER TABLE commerce.product_images
  ADD COLUMN IF NOT EXISTS storage_provider TEXT,
  ADD COLUMN IF NOT EXISTS storage_key TEXT;

CREATE INDEX IF NOT EXISTS ix_product_images_storage
  ON commerce.product_images(storage_provider, storage_key)
  WHERE storage_provider IS NOT NULL;
