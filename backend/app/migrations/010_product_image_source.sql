-- Store the original source URL so bulk imports can be retried safely.
ALTER TABLE commerce.product_images
  ADD COLUMN IF NOT EXISTS source_url TEXT;

CREATE UNIQUE INDEX IF NOT EXISTS ux_product_images_product_source
  ON commerce.product_images(product_id, source_url)
  WHERE source_url IS NOT NULL;
