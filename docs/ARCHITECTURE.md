# Kiến trúc hiện tại — Mộc Market

Tài liệu kiểm kê theo code trong repo tại Giai đoạn 0. Phạm vi là ứng dụng đang có, không phải các hạng mục tương lai trong prompt nâng cấp.

## Thành phần và cổng chạy local

| Thành phần | Công nghệ / entry point | Vai trò | Cổng host |
|---|---|---|---:|
| `db` | PostgreSQL 16, volume `pgdata` | Lưu giao dịch, khách mua, tracking và tài khoản admin | 5432 |
| `api` | FastAPI + Uvicorn, `backend/app/main.py` | REST API, RBAC, tracking, cửa hàng Jinja2 và endpoint vận hành | 8000 |
| `dashboard` | React + Vite, static build qua Nginx | Admin đăng nhập, quản trị người dùng/role/catalog/đơn và một số trang phân tích | 8501 |
| `analytics-dashboard` | Dash + Plotly + Gunicorn, `backend/app/dash_dashboard.py` | Biểu đồ KPI, activity, funnel, cohort, phân khúc; đọc từ PostgreSQL | 8051 |

`backend/app/db.py` tạo SQLAlchemy engine đồng bộ, đọc `DATABASE_URL`. Khi FastAPI startup, `main.seed_users()` chạy migration `001_commerce.sql`, bổ sung một số cấu trúc RBAC tương thích, seed ba tài khoản demo và đồng bộ quyền role. Script migration hiện được chạy bằng cách tách text tại dấu `;`; migration đang có không chứa function/procedure có dấu `;` bên trong.

## Luồng request và tracking

```mermaid
sequenceDiagram
    actor Buyer as Người mua
    participant Browser as Trình duyệt
    participant FastAPI as FastAPI + Jinja2
    participant DB as PostgreSQL
    Buyer->>Browser: Mở cửa hàng / thao tác giỏ / đặt hàng
    Browser->>FastAPI: GET hoặc POST /shop/*
    FastAPI->>DB: SELECT/INSERT/UPDATE qua SQLAlchemy text bind params
    FastAPI->>DB: Ghi identity/session/event tương ứng
    FastAPI-->>Browser: HTML Jinja2 hoặc redirect
    Browser-->>Buyer: Trang cửa hàng / giỏ / đơn hàng
```

- `_visitor()` lấy hoặc tạo `shop_visitor` và `shop_session` cookie UUID.
- `_track()` upsert `analytics.identities`, upsert `analytics.sessions`, rồi insert event UUID trong một transaction. Cửa hàng không cần gửi write key ra JavaScript.
- SDK/API gửi dữ liệu từ service hoặc script qua `POST /track` và `POST /track/batch`; hai endpoint này yêu cầu header `X-Write-Key`. Pydantic kiểm tra UUID, timestamp và tên event.
- Đặt hàng khóa các product rows bằng `FOR UPDATE`, kiểm tra tồn, tạo order/items/payment, trừ kho và xóa cart items trong transaction. Sau commit, app ghi event `purchase`.

## Route cửa hàng

| Method | Route | Tác dụng | Event ghi ở server |
|---|---|---|---|
| `GET` | `/` | Redirect đến `/shop` | — |
| `GET` | `/shop?category=&q=` | Danh sách hiện tại, lọc theo slug danh mục hoặc tìm tên sản phẩm | `page_view`; thêm `view_category` nếu có category, `search` nếu có query |
| `GET` | `/shop/products/{slug}` | Chi tiết sản phẩm | `view_product` |
| `GET` | `/shop/cart` | Hiển thị giỏ | `page_view` |
| `POST` | `/shop/cart/add/{product_id}` | Thêm hàng, khóa và kiểm tra tồn | `add_to_cart` |
| `POST` | `/shop/cart/update` | Đổi số lượng hoặc xóa khỏi giỏ | `add_to_cart` hoặc `remove_from_cart` |
| `GET`, `POST` | `/shop/register` | Đăng ký khách mua, hash mật khẩu PBKDF2, merge giỏ guest | `sign_up` |
| `GET`, `POST` | `/shop/login` | Đăng nhập người mua; chỉ chấp nhận `next` nội bộ `/shop…` | `login` |
| `POST` | `/shop/logout` | Xóa buyer cookie | — |
| `GET`, `POST` | `/shop/checkout` | Xem checkout và tạo đơn COD | `begin_checkout`, `purchase` |
| `GET` | `/shop/orders` | Đơn của khách đang đăng nhập | — |
| `GET` | `/shop/orders/{order_id}` | Chi tiết đơn, chỉ chủ đơn | — |

Các API vận hành commerce trong `store.py`: `GET /commerce/categories`, `GET/POST /commerce/admin/products`, `PUT /commerce/admin/products/{id}`, `GET /commerce/admin/orders`, `PATCH /commerce/admin/orders/{id}`, `GET /commerce/admin/customers`. Chúng kiểm tra bearer JWT, trạng thái user và permission từ `app_roles`.

## Route FastAPI khác

- Authentication nhân viên: `POST /auth/login`, `GET /auth/me`, `POST /auth/logout`, `POST /auth/refresh`.
- RBAC: `/admin/users`, `/admin/permissions`, `/admin/roles`, `/admin/audit-logs`, `/admin/settings` với các method GET/POST/PATCH/DELETE/PUT phù hợp.
- Event ingestion: `POST /track`, `POST /track/batch`.
- Analytics: `GET /analytics/overview`, `/analytics/funnel`, `/analytics/retention`, `/analytics/segments`, `/analytics/journey`.
- Cảnh báo: `GET /alerts`, `POST /alerts/check`.
- AI: `GET /ai/insights`, `POST /ai/ab-brief`; gọi Anthropic khi có key, nếu không thì rule-based.
- `GET /health` hiện chỉ trả `{"ok": true}`; route này chưa ping DB.

## Sơ đồ dữ liệu hiện có

### Schema `commerce`

- `customers(customer_id, email, password_hash, full_name, phone, created_at, active)`.
- `categories(category_id, name, slug, description, active)`.
- `products(product_id, category_id, name, slug, description, price, stock, image_url, active, created_at, updated_at)`.
- `carts(cart_id, owner_key, customer_id, updated_at)`; `owner_key` phân biệt `anon:<visitor UUID>` và `customer:<customer UUID>`.
- `cart_items(cart_id, product_id, quantity)`; PK ghép `(cart_id, product_id)`.
- `orders(order_id, customer_id, status, payment_method, payment_status, subtotal, shipping_fee, total, shipping_name, shipping_phone, shipping_address, note, created_at, updated_at)`.
- `order_items(order_item_id, order_id, product_id, product_name, unit_price, quantity, line_total)`.
- `payments(payment_id, order_id, provider, provider_reference, amount, status, created_at)`.

Quan hệ chính: `categories 1—N products`; `customers 1—N orders` và `customers 1—N carts`; `carts N—N products` qua `cart_items`; `orders 1—N order_items` và `orders 1—N payments`. Khi hủy đơn trong admin, số lượng theo `order_items` được cộng lại vào `products.stock`.

### Schema `analytics`

- `identities(anonymous_id, customer_id, first_seen_at, linked_at)`.
- `sessions(session_id, anonymous_id, customer_id, started_at, ended_at, device, source)`.
- `events(id, event_id, anonymous_id, customer_id, session_id, event_name, ts, properties JSONB)`.
- `alerts(id, created_at, metric, day, value, baseline, zscore, message)`; unique `(metric, day)`.

Quan hệ: `identities 1—N sessions`, `sessions 1—N events`; event/session có thể liên kết customer sau khi người mua đăng nhập/đăng ký. Product analytics dùng event session cho funnel, visitor UUID cho retention, đơn/thanh toán cho RFM.

### Schema `public` (tài khoản admin/RBAC)

- `app_users(username, password_hash, role, active)`.
- `app_roles(name, permissions JSONB, system, created_at)`.
- `audit_logs(id, created_at, actor, action, target, result, ip)`.
- `app_settings(key, value JSONB, updated_at)`.

Ba role mặc định là `admin`, `product`, `marketing`; quyền được nạp trong `DEFAULT_ROLE_PERMISSIONS`. Một số bảng public cũ từ prototype học tập có thể vẫn còn trên volume và không bị migration mới xóa.

## Mapping event của storefront

| Event | Nơi phát sinh | Một số thuộc tính hiện tại |
|---|---|---|
| `page_view` | Render trang chủ; trang cart | `page=storefront` hoặc `page=cart` |
| `view_category` | `/shop` có category | `category` slug |
| `search` | `/shop?q=…` có query | `has_query=true`; chưa giữ query/count/filter |
| `view_product` | Trang chi tiết | `product_id`, `slug` |
| `add_to_cart` | Thêm/đổi số lượng giỏ | `product_id`, `quantity` |
| `remove_from_cart` | Đổi số lượng về 0 | `product_id`, `quantity` |
| `sign_up` | Đăng ký xong | — |
| `login` | Đăng nhập xong | — |
| `begin_checkout` | Mở checkout có item | — |
| `purchase` | Tạo đơn thành công | `order_id`, `value`, `currency=VND` |
| `refund` | Được phép bởi schema/API, chưa có luồng storefront phát sinh | — |

## Analytics hiện tại

- Funnel theo phiên, 5 bước `page_view → view_product → add_to_cart → begin_checkout → purchase`, yêu cầu timestamp tăng dần.
- Retention theo tuần dựa trên anonymous visitor UUID.
- RFM/KMeans dựa vào recency, số đơn không hủy và doanh thu đã thanh toán; KMeans cố định `random_state=42`.
- Journey tính cặp event nối tiếp bằng pandas.
- Cảnh báo so sánh ngày cuối với tối đa 14 ngày trước; ngưỡng mặc định `z ≤ -2` và giảm ít nhất 30%.
- Dash hiển thị KPI, event/visitor time series, funnel, retention heatmap, RFM segment. HTTP Basic demo đang mặc định `admin/dashboard123`; cần đổi trước khi public.

## Nợ kỹ thuật ghi nhận ở đường cơ sở

- Tìm kiếm mới `ILIKE` tên sản phẩm, chưa chuẩn hóa dấu/full-text; truy vấn homepage bị giới hạn cố định 100 sản phẩm, chưa phân trang.
- Event search chỉ lưu cờ `has_query`, chưa có query đã chuẩn hóa, số kết quả, filter/sort/page.
- Catalog còn ít trường và ít sản phẩm mẫu; chưa có thương hiệu, gallery, giá sale, specs, rating/review, banner, coupon hay yêu thích.
- Checkout hiện chỉ COD, phí giao hàng 0; chưa có tỉnh/huyện/xã, phương thức chuyển khoản, lịch sử trạng thái/timeline hoặc hủy đơn bởi người mua.
- Form POST storefront chưa có CSRF token; chưa có rate-limit đăng nhập/đăng ký. Đây là nợ bảo mật cần xử lý trước khi public.
- Định dạng giá đang dùng `{:,.0f}` nên phân tách hàng nghìn bằng dấu phẩy; yêu cầu giao diện cần `1.234.000 ₫`. Ngày đơn hàng hiện cắt chuỗi thời gian DB, chưa chuyển timezone Việt Nam.
- UI chưa được nghiệm thu theo viewport 360/768/1280px, chưa kiểm tra keyboard/contrast/WCAG; input labels chưa liên kết `for/id` đồng bộ; chưa có `prefers-reduced-motion`, và ảnh chưa khai báo kích thước cố định.
- Home, cart, checkout, tài khoản và trang policy chưa có các component/partial Jinja dùng chung; footer hiện còn tối giản, chưa có trang policy, menu danh mục/mega-menu hay bottom navigation cho mobile.
- `allow_origins=["*"]`; secret/mật khẩu demo có mặc định trong Compose; cookie buyer hiện chưa `Secure`; `docs` API đang bật.
- Dash dùng cùng chuỗi kết nối DB quyền ứng dụng, chưa có tài khoản chỉ đọc riêng; Basic Auth là bảo vệ tối thiểu, production cần HTTPS/secret mạnh.
- `/health` chưa kiểm tra DB; migration startup không dùng migration framework/lock đa worker.
- Journey đọc toàn bộ events; RFM tính trên toàn bộ customers; các truy vấn sẽ cần đánh giá hiệu năng khi catalog/event tăng.
- Ảnh minh họa nội bộ hiện chỉ map ba slug demo; sản phẩm thêm mới cần ảnh URL hợp lệ hoặc fallback art tổng quát.
- Compose local, chưa có reverse proxy/HTTPS/backup/monitoring và chưa có URL public.
