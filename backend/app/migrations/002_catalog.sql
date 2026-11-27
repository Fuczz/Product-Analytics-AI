-- Additive catalog model for richer demo storefront data. Safe to reapply.
ALTER TABLE commerce.categories
  ADD COLUMN IF NOT EXISTS parent_id BIGINT REFERENCES commerce.categories(category_id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS icon TEXT,
  ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS commerce.brands (
  brand_id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  slug TEXT NOT NULL UNIQUE,
  logo_url TEXT
);

ALTER TABLE commerce.products
  ADD COLUMN IF NOT EXISTS brand_id BIGINT REFERENCES commerce.brands(brand_id) ON DELETE SET NULL,
  ADD COLUMN IF NOT EXISTS original_price NUMERIC(12,2),
  ADD COLUMN IF NOT EXISTS short_description TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS specs JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS tags TEXT[] NOT NULL DEFAULT '{}',
  ADD COLUMN IF NOT EXISTS sold_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS rating_avg NUMERIC(2,1) NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS rating_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS is_featured BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS sale_ends_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS commerce.product_images (
  image_id BIGSERIAL PRIMARY KEY,
  product_id UUID NOT NULL REFERENCES commerce.products(product_id) ON DELETE CASCADE,
  url TEXT NOT NULL,
  alt TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0,
  UNIQUE(product_id, url)
);

CREATE TABLE IF NOT EXISTS commerce.reviews (
  review_id BIGSERIAL PRIMARY KEY,
  product_id UUID NOT NULL REFERENCES commerce.products(product_id) ON DELETE CASCADE,
  customer_id UUID REFERENCES commerce.customers(customer_id) ON DELETE SET NULL,
  rating SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 5),
  title TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  seed_key TEXT UNIQUE
);
ALTER TABLE commerce.reviews ADD COLUMN IF NOT EXISTS seed_key TEXT UNIQUE;
CREATE UNIQUE INDEX IF NOT EXISTS ux_reviews_customer_product
  ON commerce.reviews(customer_id, product_id) WHERE customer_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS commerce.banners (
  banner_id BIGSERIAL PRIMARY KEY,
  title TEXT NOT NULL,
  subtitle TEXT NOT NULL DEFAULT '',
  image_url TEXT,
  link_url TEXT NOT NULL DEFAULT '/shop',
  position TEXT NOT NULL DEFAULT 'home_hero',
  sort_order INTEGER NOT NULL DEFAULT 0,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  starts_at TIMESTAMPTZ,
  ends_at TIMESTAMPTZ
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_banners_position_title ON commerce.banners(position,title);

CREATE INDEX IF NOT EXISTS ix_products_brand ON commerce.products(brand_id);
CREATE INDEX IF NOT EXISTS ix_products_category_price ON commerce.products(category_id, price);
CREATE INDEX IF NOT EXISTS ix_products_created_at ON commerce.products(created_at DESC);
CREATE INDEX IF NOT EXISTS ix_products_featured ON commerce.products(is_featured) WHERE is_featured = TRUE;
CREATE INDEX IF NOT EXISTS ix_product_images_product_sort ON commerce.product_images(product_id, sort_order);
CREATE INDEX IF NOT EXISTS ix_reviews_product_created ON commerce.reviews(product_id, created_at DESC);
