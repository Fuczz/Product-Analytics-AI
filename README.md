# Mộc Market — Commerce Product Analytics

Website bán hàng mẫu và hệ thống phân tích hành vi thương mại điện tử. FastAPI phục vụ REST API, tracking và cửa hàng server-rendered bằng Jinja2; PostgreSQL lưu dữ liệu giao dịch và sự kiện; Dash + Plotly hiển thị phân tích hành vi; React admin phục vụ quản lý tài khoản, phân quyền, sản phẩm và đơn hàng. Mỗi phần có một vai trò riêng, không dùng React thay cho dashboard phân tích trong yêu cầu.

## Chạy bằng Docker Desktop

```powershell
docker compose up --build -d
docker compose ps
```

API khi khởi động áp dụng migration có tính lặp an toàn và tạo một số sản phẩm mẫu. Dữ liệu học tập cũ ở schema `public` không bị xóa; ứng dụng mới dùng schema `commerce` và `analytics`.

Nạp catalog sản phẩm demo đa danh mục (194 sản phẩm mẫu, dữ liệu offline trong repo):

```powershell
docker compose exec api python -m scripts.seed_catalog --offline
```

Làm mới snapshot từ DummyJSON rồi seed vào PostgreSQL (chỉ cần mạng khi chạy lệnh này):

```powershell
docker compose exec api python -m scripts.seed_catalog --refresh
```

Lệnh seed có thể chạy lặp; sản phẩm cũ giữ nguyên và sản phẩm demo được cập nhật theo slug ổn định. Tỷ giá giả lập mặc định là 1 USD = 25.000 VND, có thể đặt `CATALOG_USD_TO_VND`. Catalog, thương hiệu, giá, rating, tồn kho và review đều là dữ liệu hư cấu để trình diễn, không dùng làm thông tin bán hàng thật; xem [nguồn và giới hạn dữ liệu](docs/DATA_SOURCES.md).

Tạo bộ dữ liệu demo để xem funnel, cohort, RFM/KMeans và doanh thu:

```powershell
docker compose exec api python -m scripts.generate_events --events 100000 --days 60
```

Mở các trang:

- Cửa hàng: http://localhost:8000/shop
- Admin (RBAC, sản phẩm, đơn hàng): http://localhost:8501
- Product Analytics (Dash + Plotly): http://localhost:8051
- Tài liệu API FastAPI: http://localhost:8000/docs
- Đăng nhập Dash demo: `admin / dashboard123` (đổi `DASH_PASSWORD` trước khi mở ra Internet)
- Tài khoản admin demo: `admin / admin123`
- Tài khoản product demo: `product / product123`
- Tài khoản marketing demo: `marketing / marketing123`
- Tài khoản người mua demo sau khi nạp dữ liệu: `demo.customer0000@example.test / DemoPass123!`

Từ cửa hàng, khách có thể xem/tìm sản phẩm, thêm/cập nhật/xóa giỏ hàng, đăng ký/đăng nhập, đặt hàng COD và xem lại đơn. Storefront có layout co giãn cho điện thoại/máy tính, danh mục/tìm kiếm, ảnh minh họa nội bộ cho bộ sản phẩm demo. Trang Cửa hàng trong admin cho phép thêm sản phẩm; admin có thể xem khách hàng, cập nhật trạng thái đơn và trạng thái thanh toán.

## Phân chia công nghệ

- **FastAPI:** API tracking, authentication/RBAC, CRUD quản trị và tích hợp trang mua hàng.
- **PostgreSQL:** nguồn dữ liệu giao dịch và analytics chính. TimescaleDB/ClickHouse không được bật vì đề cho phép tùy chọn, chưa cần tách kho phân tích ở quy mô demo.
- **Dash + Plotly:** dashboard analytics riêng ở cổng `8051`, hiển thị KPI, chuỗi hoạt động, funnel, cohort retention và phân khúc. Đăng nhập HTTP Basic qua `DASH_USERNAME`/`DASH_PASSWORD`.
- **React:** giao diện vận hành admin (đăng nhập, role/permission, catalog, orders), không thay dashboard Plotly.
- **Claude:** sinh insight/brief khi `ANTHROPIC_API_KEY` được cấu hình; rule-based fallback cho phép chạy demo không cần API key.
- **Jinja2:** render trang cửa hàng và tài khoản người mua từ FastAPI.

## Mô hình dữ liệu

- `commerce`: customers, categories, products, carts/cart_items, orders/order_items, payments.
- `analytics`: identities, sessions, events, alerts.
- `public`: tài khoản nhân viên, role, permission, audit log và settings của admin.

Các event được chấp nhận gồm `page_view`, `view_category`, `view_product`, `search`, `sign_up`, `login`, `add_to_cart`, `remove_from_cart`, `begin_checkout`, `purchase`, `refund`. Trang cửa hàng ghi event trực tiếp phía server. API `/track` và `/track/batch` yêu cầu `X-Write-Key`; không nhúng write key thật vào JavaScript chạy ở trình duyệt.

## Analytics

- **Tổng quan:** khách hoạt động, phiên, event, đơn và doanh thu thanh toán thành công.
- **Funnel:** `page_view → view_product → add_to_cart → begin_checkout → purchase`, tính theo phiên và đảm bảo thứ tự thời gian.
- **Retention:** khách truy cập quay lại theo cohort tuần.
- **Phân khúc:** RFM của khách đăng ký theo lần mua gần nhất, số đơn không bị hủy và doanh thu đã thanh toán; KMeans tạo cụm, tên cụm dựa theo thứ tự hồ sơ trung bình.
- **Hành trình:** các event liên tiếp trong cùng phiên.
- **Cảnh báo:** so sánh ngày gần nhất với tối đa 14 ngày trước cho khách hoạt động, xem sản phẩm, thêm giỏ và đặt hàng; mặc định cần z-score ≤ -2 và mức giảm ≥ 30%.
- **AI/brief A/B:** chạy rule-based nếu chưa cấu hình LLM; có thể dùng `ANTHROPIC_API_KEY` ở backend.

Mô phỏng cảnh báo engagement mà không xóa event thật:

```powershell
docker compose exec api python -m scripts.inject_drop
```

Trang Cảnh báo trong dashboard → **Kiểm tra ngay**. Xóa riêng dữ liệu mô phỏng do script tạo:

```powershell
docker compose exec api python -m scripts.inject_drop --cleanup
```

Cleanup chỉ xóa event/phiên mô phỏng đã gắn tag; bản ghi cảnh báo được giữ để làm lịch sử kiểm tra.

## Phân quyền mặc định

- **admin:** toàn quyền quản trị analytics, sản phẩm, đơn, khách hàng, role và cài đặt.
- **product:** analytics và quản lý catalog.
- **marketing:** xem analytics phù hợp và xem catalog.

Backend kiểm tra quyền theo từng endpoint. `orders:view` và `customers:view` chỉ cấp mặc định cho admin để tránh lộ dữ liệu định danh khách hàng.

## Lưu ý triển khai

Trong prototype, cửa hàng hỗ trợ COD; chưa kết nối cổng thanh toán điện tử, giao vận, email hoặc khôi phục mật khẩu. `payment_status` được admin cập nhật thủ công. Trước khi triển khai công khai, cần tích hợp webhook thanh toán đã xác minh, HTTPS, rate limiting/anti-bot, CSRF token cho form, email verification, chính sách lưu/xóa dữ liệu khách hàng, backup và quản lý secrets. Đổi `JWT_SECRET`, `WRITE_KEY` và mật khẩu demo; không mở PostgreSQL ra Internet.

Compose chỉ chạy các container và ánh xạ cổng ở máy local; dự án chưa được phát hành lên một hosting công khai nên hiện chưa có URL Internet. Để deploy cần chọn máy chủ/container hosting, cấu hình domain + HTTPS, secrets production, DB riêng và chính sách backup; không dùng mật khẩu demo trên môi trường công khai.

Không xóa Docker volume `pgdata` khi đang cần giữ dữ liệu. Migration mới bổ sung schema thương mại, không tự xóa các bảng học tập cũ.
