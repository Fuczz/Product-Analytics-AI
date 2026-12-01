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
- Mọi POST storefront dưới `/shop` qua dependency CSRF: cookie `shop_csrf` chứa nonce có chữ ký HMAC, hidden field gửi token và server so sánh constant-time trước khi endpoint chạy. Cookie HttpOnly/SameSite=Lax, Secure khi request dùng HTTPS.
- Buyer login/register ghi thử nghiệm vào `commerce.buyer_auth_attempts`; email/IP được HMAC trước khi lưu. PostgreSQL advisory locks serialize các lần thử cùng email/IP giữa nhiều worker. Login giới hạn 5 lần sai/email/15 phút và 20 lần sai/IP/15 phút; đăng ký giới hạn 5 lần/IP/giờ. Response 429 có `Retry-After`.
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
| `POST` | `/shop/orders/{order_id}/cancel` | Người mua tự hủy đơn COD đang `pending`; hoàn kho cùng transaction | — |

Các API vận hành commerce trong `store.py`: `GET /commerce/categories`, `GET/POST/PUT /commerce/admin/products`, `GET /commerce/admin/embeddings`, `POST /commerce/admin/embeddings/rebuild`, `GET/POST/PUT/DELETE /commerce/admin/categories`, `/commerce/admin/brands`, `/commerce/admin/banners`, `/commerce/admin/coupons`, `GET/PATCH/DELETE /commerce/admin/reviews`, `GET /commerce/admin/orders`, `PATCH /commerce/admin/orders/{id}`, `GET /commerce/admin/customers`. API quản trị kiểm tra bearer JWT, trạng thái user và permission từ `app_roles`.

PostgreSQL dùng image `pgvector/pgvector:pg16`; migration 006 thêm `commerce.products.embedding vector(384)`, model, thời điểm cập nhật và source hash. Module `app.embeddings` tạo text catalog chuẩn hóa, dùng FastEmbed local/ONNX và chuẩn hóa vector đơn vị. Script `python -m scripts.embed_products --missing|--all --batch 32` backfill theo hash/model. Admin tạo/sửa sản phẩm xếp embedding chạy ở background; API status trả số sản phẩm active còn pending và endpoint rebuild có audit record. Provider lỗi khi cập nhật để sản phẩm ở trạng thái pending để có thể chạy lại bằng script/rebuild.

Migration 013 bổ sung `commerce.product_images.image_embedding vector(512)` riêng cho ảnh. `app.multimodal` dùng CLIP vision encoder `Qdrant/clip-ViT-B-32-vision`, lấy ảnh HTTPS từ `res.cloudinary.com`, chuẩn hóa vector và tìm gallery gần nhất bằng pgvector. Script `python -m scripts.embed_product_images` backfill/retry; API quản trị `GET /commerce/admin/image-embeddings` theo dõi và `POST /commerce/admin/image-embeddings/rebuild` xếp tác vụ; ảnh mới từ Cloudinary được embed nền.

Storefront có chatbox `POST /shop/api/assistant`: văn bản dùng hybrid search; ảnh người mua tải lên được xác thực, giới hạn dung lượng, embed tạm thời rồi đối chiếu với vector gallery. File truy vấn không được lưu. Trả lời mặc định được tạo từ kết quả catalog công khai trong PostgreSQL. Có thể bật Ollama local để dùng RAG sinh câu trả lời; context chỉ gồm các kết quả sản phẩm và chatbox không gọi Anthropic. `/ai/insights`/`/ai/ab-brief` là luồng riêng.

## Route FastAPI khác

- Authentication nhân viên: `POST /auth/login`, `GET /auth/me`, `POST /auth/logout`, `POST /auth/refresh`.
- RBAC: `/admin/users`, `/admin/permissions`, `/admin/roles`, `/admin/audit-logs`, `/admin/settings` với các method GET/POST/PATCH/DELETE/PUT phù hợp.
- Event ingestion: `POST /track`, `POST /track/batch`.
- Analytics: `GET /analytics/overview`, `/analytics/funnel`, `/analytics/retention`, `/analytics/segments`, `/analytics/journey`.
- Cảnh báo: `GET /alerts`, `POST /alerts/check`.
- AI: `GET /ai/insights`, `POST /ai/ab-brief`; số liệu được tính từ PostgreSQL, Ollama local/RAG là tùy chọn để diễn giải; fallback rule-based không gọi dịch vụ AI bên ngoài.
- Chất lượng tracking: `GET /analytics/data-quality` trả số liệu tổng hợp về hợp đồng event, schema version và purchase/order linkage; quyền `tracking:view`.
- `GET /health` là liveness check; `GET /health/ready` kiểm tra kết nối PostgreSQL và được dùng trong healthcheck Compose.

## Sơ đồ dữ liệu hiện có

### Schema `commerce`

- `customers(customer_id, email, password_hash, full_name, phone, created_at, active)`.
- `categories(category_id, name, slug, description, active)`.
- `products(product_id, category_id, name, slug, description, price, stock, image_url, active, created_at, updated_at)`.
- Catalog metadata thêm `brands`, `product_images`, `reviews`, `banners`; `products` có brand, giá gốc, short description, specs/tags, rating, featured và sale end. Migration 005 thêm trạng thái active cho brand/review.
- `coupons(coupon_id, code, discount_type, discount_value, minimum_subtotal, max_discount, usage_limit, used_count, starts_at, ends_at, active)`; hiện dashboard quản lý chiến dịch, checkout chưa redeem coupon.
- `carts(cart_id, owner_key, customer_id, updated_at)`; `owner_key` phân biệt `anon:<visitor UUID>` và `customer:<customer UUID>`.
- `cart_items(cart_id, product_id, quantity)`; PK ghép `(cart_id, product_id)`.
- `orders(order_id, customer_id, status, payment_method, payment_status, subtotal, shipping_fee, total, shipping_name, shipping_phone, shipping_address, note, created_at, updated_at)`.
- `order_status_history(history_id, order_id, from_status, to_status, actor_type, actor_id, note, created_at)` ghi các chuyển trạng thái từ migration 003; không dựng lịch sử suy đoán cho đơn cũ.
- `order_items(order_item_id, order_id, product_id, product_name, unit_price, quantity, line_total)`.
- `payments(payment_id, order_id, provider, provider_reference, amount, status, created_at)`.
- `buyer_auth_attempts(attempt_id, action, email_key, ip_key, succeeded, occurred_at)` chỉ lưu HMAC của email/IP, không lưu thông tin thô.

Quan hệ chính: `categories 1—N products`; `customers 1—N orders` và `customers 1—N carts`; `carts N—N products` qua `cart_items`; `orders 1—N order_items`, `orders 1—N payments` và `orders 1—N order_status_history`. Khi đơn pending bị hủy bởi người mua hoặc nhân viên, số lượng theo `order_items` được cộng lại vào `products.stock` trong cùng transaction; khóa đơn ngăn hoàn kho lặp.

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

Ba role mặc định là `admin`, `product`, `marketing`; quyền được nạp trong `DEFAULT_ROLE_PERMISSIONS`. Quản lý catalog dùng `catalog:view/manage`, khuyến mại dùng `promotions:view/manage`, review dùng `reviews:view/manage`; backend kiểm tra lại từng endpoint. Một số bảng public cũ từ prototype học tập có thể vẫn còn trên volume và không bị migration mới xóa.

## Mapping event của storefront

| Event | Nơi phát sinh | Một số thuộc tính hiện tại |
|---|---|---|
| `page_view` | Render trang chủ; trang cart | `page=storefront` hoặc `page=cart` |
| `view_category` | `/shop` có category | `category` slug |
| `search` | `/shop?q=…` có query | `query`, `mode`, `result_count`, `used_fallback` |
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
- Phân khúc sở thích gom embedding tương tác (xem/giỏ/mua) giảm trọng số PCA còn 0.1 so với RFM. API báo silhouette delta và adjusted Rand index so với baseline RFM; Dash cảnh báo khi membership gần như trùng nhau để không diễn giải quá dữ liệu.
- Journey tính cặp event nối tiếp bằng pandas.
- Cảnh báo so sánh ngày cuối với tối đa 14 ngày trước; ngưỡng mặc định `z ≤ -2` và giảm ít nhất 30%.
- Dash hiển thị KPI, event/visitor time series, funnel, retention heatmap, RFM segment. HTTP Basic demo đang mặc định `admin/dashboard123`; cần đổi trước khi public.

## Nợ kỹ thuật ghi nhận ở đường cơ sở

- Tìm kiếm dùng `ILIKE` theo tên, mô tả ngắn và thương hiệu, đã có phân trang 24 sản phẩm; chưa chuẩn hóa dấu/full-text. Bộ lọc và sắp xếp được giữ trong URL.
- Event search hiện lưu query, mode, result count và cờ fallback; chưa lưu toàn bộ filter/sort/page.
- Catalog mẫu đã có thương hiệu, gallery, giá sale, specs, rating/review và banner; chưa có coupon/yêu thích, dữ liệu vẫn là demo.
- Checkout hiện chỉ COD, phí giao hàng 0; chưa có tỉnh/huyện/xã, chuyển khoản; người mua chỉ được hủy đơn COD đang chờ xác nhận. Lịch sử trạng thái chỉ được ghi từ migration 003 trở đi; không có dữ liệu đáng tin cậy để dựng lại cho đơn cũ. Cart và checkout kiểm tra lại giới hạn 99 chiếc/tồn kho; checkout khóa sản phẩm trong transaction, lỗi giữ lại giỏ và giá trị form.
- Chưa có rate-limit đăng nhập/đăng ký, xác minh email hoặc khôi phục mật khẩu. CSRF đã được thêm cho các form POST storefront; đây không thay thế HTTPS, CSP hay biện pháp chống bot.
- Giá hiện hiển thị dấu chấm hàng nghìn; ngày đơn hàng dùng timezone `Asia/Ho_Chi_Minh`. Cần tiếp tục kiểm thử định dạng trên các dữ liệu/locale khác.
- UI đã được quan sát ở một số viewport nhưng chưa chạy đầy đủ keyboard/contrast/WCAG/Lighthouse; một số form ngoài checkout còn cần rà lại labels, ảnh và `prefers-reduced-motion`.
- Buyer templates dùng macro Jinja cho giá, ảnh, empty state và lỗi; vẫn cần rà độ nhất quán, keyboard và khả năng truy cập trên mọi luồng.
- Development Compose vẫn có default credential phục vụ demo; tuyệt đối không expose profile đó ra Internet. `docker-compose.prod.yml` bắt buộc secrets/origins riêng, production tắt tài khoản demo, bật Secure cookies và ẩn API docs.
- Dash dùng cùng chuỗi kết nối DB quyền ứng dụng, chưa có tài khoản chỉ đọc riêng; Basic Auth là bảo vệ tối thiểu, production cần HTTPS/secret mạnh.
- `/health` hiện là liveness check; chưa phân biệt readiness DB hay dependency checks. Migration startup được serialize bằng PostgreSQL advisory lock, nhưng chưa có migration framework/version history hoặc zero-downtime rollout.
- Journey đọc toàn bộ events; RFM tính trên toàn bộ customers; các truy vấn sẽ cần đánh giá hiệu năng khi catalog/event tăng.
- Ảnh minh họa nội bộ hiện chỉ map ba slug demo; sản phẩm thêm mới cần ảnh URL hợp lệ hoặc fallback art tổng quát.
- Production profile có Caddy HTTPS, backup script và JSON logs; vẫn chưa được chạy trên VPS/domain, chưa có monitoring, HA/failover, WAF, secret manager hay kiểm thử restore định kỳ.
