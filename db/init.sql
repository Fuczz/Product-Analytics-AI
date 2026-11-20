-- Commerce domain. Existing public tables from the learning prototype are left untouched.
CREATE SCHEMA IF NOT EXISTS commerce;
CREATE SCHEMA IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS commerce.customers (
  customer_id UUID PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  full_name TEXT NOT NULL,
  phone TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS commerce.categories (
  category_id BIGSERIAL PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  slug TEXT NOT NULL UNIQUE,
  description TEXT,
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS commerce.products (
  product_id UUID PRIMARY KEY,
  category_id BIGINT REFERENCES commerce.categories(category_id) ON DELETE SET NULL,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  price NUMERIC(12,2) NOT NULL CHECK (price >= 0),
  stock INTEGER NOT NULL DEFAULT 0 CHECK (stock >= 0),
  image_url TEXT,
  active BOOLEAN NOT NULL DEFAULT TRUE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS commerce.carts (
  cart_id UUID PRIMARY KEY,
  owner_key TEXT NOT NULL UNIQUE,
  customer_id UUID REFERENCES commerce.customers(customer_id) ON DELETE CASCADE,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS commerce.cart_items (
  cart_id UUID NOT NULL REFERENCES commerce.carts(cart_id) ON DELETE CASCADE,
  product_id UUID NOT NULL REFERENCES commerce.products(product_id),
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  PRIMARY KEY (cart_id, product_id)
);
CREATE TABLE IF NOT EXISTS commerce.orders (
  order_id UUID PRIMARY KEY,
  customer_id UUID NOT NULL REFERENCES commerce.customers(customer_id),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','confirmed','shipped','completed','cancelled')),
  payment_method TEXT NOT NULL DEFAULT 'cod',
  payment_status TEXT NOT NULL DEFAULT 'pending' CHECK (payment_status IN ('pending','paid','failed','refunded')),
  subtotal NUMERIC(12,2) NOT NULL CHECK (subtotal >= 0),
  shipping_fee NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (shipping_fee >= 0),
  total NUMERIC(12,2) NOT NULL CHECK (total >= 0),
  shipping_name TEXT NOT NULL,
  shipping_phone TEXT NOT NULL,
  shipping_address TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS commerce.order_items (
  order_item_id BIGSERIAL PRIMARY KEY,
  order_id UUID NOT NULL REFERENCES commerce.orders(order_id) ON DELETE CASCADE,
  product_id UUID REFERENCES commerce.products(product_id) ON DELETE SET NULL,
  product_name TEXT NOT NULL,
  unit_price NUMERIC(12,2) NOT NULL CHECK (unit_price >= 0),
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  line_total NUMERIC(12,2) NOT NULL CHECK (line_total >= 0),
  UNIQUE(order_id,product_id)
);
CREATE TABLE IF NOT EXISTS commerce.payments (
  payment_id UUID PRIMARY KEY,
  order_id UUID NOT NULL REFERENCES commerce.orders(order_id) ON DELETE CASCADE,
  provider TEXT NOT NULL DEFAULT 'cod',
  provider_reference TEXT UNIQUE,
  amount NUMERIC(12,2) NOT NULL CHECK (amount >= 0),
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','paid','failed','refunded')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_products_category_active ON commerce.products(category_id, active);
CREATE INDEX IF NOT EXISTS ix_orders_customer_created ON commerce.orders(customer_id, created_at DESC);
CREATE INDEX IF NOT EXISTS ix_orders_status_created ON commerce.orders(status, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS ux_commerce_order_product ON commerce.order_items(order_id,product_id);

CREATE TABLE IF NOT EXISTS analytics.identities (
  anonymous_id UUID PRIMARY KEY,
  customer_id UUID REFERENCES commerce.customers(customer_id) ON DELETE SET NULL,
  first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  linked_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS analytics.sessions (
  session_id UUID PRIMARY KEY,
  anonymous_id UUID NOT NULL REFERENCES analytics.identities(anonymous_id) ON DELETE CASCADE,
  customer_id UUID REFERENCES commerce.customers(customer_id) ON DELETE SET NULL,
  started_at TIMESTAMPTZ NOT NULL,
  ended_at TIMESTAMPTZ NOT NULL,
  device TEXT,
  source TEXT
);
CREATE TABLE IF NOT EXISTS analytics.events (
  id BIGSERIAL PRIMARY KEY,
  event_id UUID UNIQUE NOT NULL,
  anonymous_id UUID NOT NULL REFERENCES analytics.identities(anonymous_id) ON DELETE CASCADE,
  customer_id UUID REFERENCES commerce.customers(customer_id) ON DELETE SET NULL,
  session_id UUID NOT NULL REFERENCES analytics.sessions(session_id) ON DELETE CASCADE,
  event_name TEXT NOT NULL,
  ts TIMESTAMPTZ NOT NULL,
  properties JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ix_commerce_events_ts ON analytics.events(ts);
CREATE INDEX IF NOT EXISTS ix_commerce_events_customer_ts ON analytics.events(customer_id, ts);
CREATE INDEX IF NOT EXISTS ix_commerce_events_name_ts ON analytics.events(event_name, ts);
CREATE INDEX IF NOT EXISTS ix_commerce_events_session_ts ON analytics.events(session_id, ts);
CREATE TABLE IF NOT EXISTS analytics.alerts (
  id BIGSERIAL PRIMARY KEY,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  metric TEXT NOT NULL,
  day DATE NOT NULL,
  value DOUBLE PRECISION,
  baseline DOUBLE PRECISION,
  zscore DOUBLE PRECISION,
  message TEXT,
  UNIQUE(metric, day)
);

INSERT INTO commerce.categories(name,slug,description) VALUES
 ('Phụ kiện công nghệ','phu-kien-cong-nghe','Phụ kiện thiết yếu cho thiết bị công nghệ'),
 ('Đồ dùng văn phòng','do-dung-van-phong','Vật dụng văn phòng và làm việc')
ON CONFLICT (slug) DO NOTHING;
INSERT INTO commerce.products(product_id,category_id,name,slug,description,price,stock,image_url)
SELECT '10000000-0000-0000-0000-000000000001',category_id,'Tai nghe không dây','tai-nghe-khong-day','Tai nghe Bluetooth cho làm việc và giải trí.',690000,35,NULL
FROM commerce.categories WHERE slug='phu-kien-cong-nghe'
ON CONFLICT (slug) DO NOTHING;
INSERT INTO commerce.products(product_id,category_id,name,slug,description,price,stock)
SELECT '10000000-0000-0000-0000-000000000002',category_id,'Bình giữ nhiệt','binh-giu-nhiet','Bình giữ nhiệt inox dung tích 500 ml.',245000,60
FROM commerce.categories WHERE slug='do-dung-van-phong'
ON CONFLICT (slug) DO NOTHING;
INSERT INTO commerce.products(product_id,category_id,name,slug,description,price,stock)
SELECT '10000000-0000-0000-0000-000000000003',category_id,'Sổ kế hoạch tuần','so-ke-hoach-tuan','Sổ lập kế hoạch tuần và công việc.',89000,120
FROM commerce.categories WHERE slug='do-dung-van-phong'
ON CONFLICT (slug) DO NOTHING;

-- Staff authentication/RBAC tables shared with the admin dashboard.
CREATE TABLE IF NOT EXISTS app_users (
  username TEXT PRIMARY KEY, password_hash TEXT NOT NULL, role TEXT NOT NULL,
  active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE IF NOT EXISTS app_roles (
  name TEXT PRIMARY KEY, permissions JSONB NOT NULL DEFAULT '[]',
  system BOOLEAN NOT NULL DEFAULT FALSE, created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS audit_logs (
  id BIGSERIAL PRIMARY KEY, created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor TEXT, action TEXT NOT NULL, target TEXT, result TEXT NOT NULL DEFAULT 'success', ip TEXT
);
CREATE TABLE IF NOT EXISTS app_settings (
  key TEXT PRIMARY KEY, value JSONB NOT NULL DEFAULT '{}'::jsonb, updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
