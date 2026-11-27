# Tiến độ nâng cấp Mộc Market

## Giai đoạn 0 — Kiểm kê & đường cơ sở — 2026-11-26

- **Đã làm:** Kiểm kê FastAPI, store, schema, analytics/AI, React admin, Dash/Plotly, Jinja templates, migration và Docker Compose; mô tả luồng request → route → PostgreSQL → tracking cùng schema/event trong `docs/ARCHITECTURE.md`. Thêm script smoke HTTP end-to-end có dọn khách, cart, order, tồn kho và tracking event thử nghiệm.
- **File thay đổi:** `docs/ARCHITECTURE.md`, `docs/PROGRESS.md`, `backend/scripts/smoke.py`.
- **Lệnh đã chạy & kết quả:**
  - `git switch -c stage-0-baseline` — thành công.
  - `docker compose up --build -d` — thành công; PostgreSQL healthy, API/admin/Dash đều Up.
  - `docker compose exec -T api python -m scripts.smoke` — pass toàn bộ: `/health`, `/shop`, tìm kiếm, chi tiết sản phẩm, thêm giỏ guest, đăng ký, merge cart, đăng xuất/đăng nhập, checkout COD, đơn hàng, staff login, analytics overview và xác nhận event trong `analytics.events`.
  - HTTP: API health true; storefront `200`; React admin `200`; Dash không xác thực `401` như dự kiến. Dash callback tính được 5 KPI, activity 3 trace, funnel, retention và segment.
  - DB sau cleanup: 3 sản phẩm, 400 khách hàng, 1.316 đơn, 100.020 events, 3 tài khoản staff; không còn khách `smoke-*`. Bảng prototype cũ `public.users` và `public.events` còn nguyên.
- **Checklist nghiệm thu:** [x] Inventory/architecture; [x] Compose stack chạy; [x] Bộ dữ liệu demo hiện hữu đủ dùng (100.020 events, không nạp trùng); [x] Smoke test; [x] URLs trong README; [x] Ghi nhận nợ kỹ thuật; [x] Không đổi hành vi ứng dụng trong giai đoạn này.
- **Vấn đề còn tồn đọng / đánh đổi:** Smoke test giữ lại audit record của lần đăng nhập admin (theo chủ đích) nhưng xóa toàn bộ buyer/order/cart/event test và hoàn kho. Nợ kỹ thuật chi tiết xem phần cuối `docs/ARCHITECTURE.md`: thiếu CSRF/rate limit, phân trang/tìm kiếm nâng cao, catalog lớn, nhiều bước checkout, a11y/viewport nghiệm thu và production deployment. Chưa có URL hosting công khai.

**Trạng thái:** Giai đoạn 0 hoàn tất. Người dùng duyệt Giai đoạn 1.

## Giai đoạn 1 — Design system và khung storefront dùng chung — 2026-11-27

- **Đã làm:** Tách CSS thành tokens/base/components/layout và JS tương tác vào static assets có version query; dựng header ba tầng, menu danh mục dạng dialog có Escape/focus trap, footer chính sách/thanh toán, mobile bottom nav; thêm 4 trang chính sách; thêm macro Jinja tái sử dụng (thẻ sản phẩm, giá, badge, breadcrumb, phân trang, rating, empty state, flash, skeleton, ảnh); dùng macro trong home/product/cart/account; thêm trang 404/500 thân thiện. Giữ nguyên nội dung hero/feature và luồng tracking sẵn có; trang chính sách mới phát sinh `page_view` riêng.
- **File thay đổi:** `backend/app/main.py`, `backend/app/store.py`, `backend/app/static/css/{tokens,base,components,layout}.css`, `backend/app/static/js/storefront.js`, `backend/app/templates/{base,home,product,cart,account,policy}.html`, `backend/app/templates/components/ui.html`, `backend/app/templates/errors/{404,500}.html`.
- **Lệnh đã chạy & kết quả:** `python -m compileall -q backend/app` pass; `git diff --check` pass; `docker compose up --build -d` thành công; `docker compose exec -T api python -m scripts.smoke` pass toàn bộ luồng bán hàng và analytics; HTTP `/shop`, `/shop/cart`, chi tiết sản phẩm, 4 trang chính sách trả 200; trang policy/product không tồn tại trả 404 và HTML có nội dung thân thiện; 4 CSS + JS có version query trả 200.
- **Kiểm tra trình duyệt:** Đã quan sát trang home và cart tại 360px, home tại 768px và 1280px; số đo document/body không vượt viewport tại các kích thước đã quan sát. Trang 404 nhìn được ở 360px. Menu danh mục hiển thị, mở/đóng bằng nút và không có lỗi console được ghi nhận. Sau khi có tin nhắn xen vào, phiên browser bị ngắt nên chưa chụp/kiểm tra đầy đủ mọi tổ hợp 3 trang × 3 kích thước; Lighthouse chưa chạy.
- **Checklist nghiệm thu:** [x] CSS/JS static versioned; [x] menu/category dialog; [x] footer và trang chính sách; [x] macros chính được dùng lại; [x] lỗi 404; [x] build Compose; [x] smoke không hồi quy; [x] responsive được quan sát ở 360/768/1280 cho home; [ ] screenshots lưu vào repo; [ ] đủ tổ hợp viewport cho cart/404; [ ] Lighthouse.
- **Giới hạn:** Chính sách là nội dung demo, cần rà pháp lý/nghiệp vụ trước khi bán thật. Lỗi 500 được dựng nhưng không cố ý gây lỗi database/server để kích hoạt trang đó trong live stack. Kiểm tra a11y hiện là rà thủ công (skip link, labels, focus-visible, Escape/focus trap, reduced motion), chưa chạy Lighthouse/axe.

**Trạng thái:** Giai đoạn 1 hoàn tất theo phạm vi code và smoke; các checklist chụp ảnh/lighthouse còn thiếu được ghi rõ. Chờ người dùng duyệt trước Giai đoạn 2.

## Giai đoạn 2 — Mô hình catalog và dữ liệu mẫu — 2026-11-27

- **Đã làm:** Thêm migration additive/idempotent `002_catalog.sql` cho cây danh mục, 15 thương hiệu demo, metadata giá/spec/tag/rating, ảnh nhiều tấm, review, banner và index. Startup tự áp dụng migration theo thứ tự tên file. Thêm lớp nguồn dữ liệu DummyJSON/snapshot, script seed offline mặc định và `--refresh`, slug/UUID ổn định, giá VND theo tỷ giá cấu hình, dữ liệu mô phỏng tiếng Việt, 194 sản phẩm, 388 review, banner và minh họa SVG nội bộ. Mở rộng `ProductWrite`/API catalog tương thích payload cũ; endpoint chi tiết/listing trả metadata; lọc theo danh mục cha lấy sản phẩm con. Bổ sung README và nguồn/giới hạn dữ liệu.
- **File thay đổi:** `.env.example`, `README.md`, `docker-compose.yml`, `backend/app/main.py`, `backend/app/schemas.py`, `backend/app/store.py`, `backend/app/migrations/002_catalog.sql`, `backend/app/static/products/*.svg`, `backend/scripts/seed_catalog.py`, `backend/seed_data/catalog.json`, `docs/DATA_SOURCES.md`.
- **Đã kiểm tra tĩnh:** Nguồn Python compile bằng `compile()` trong bộ thông dịch 3.14; snapshot JSON có 194 ID duy nhất và 24/24 category được map; có 8 parent; 8 file SVG parse đúng XML; `git diff --check` pass. API nguồn được xác nhận HTTP 200, tổng 194 sản phẩm. Tài liệu DummyJSON mô tả sản phẩm là dữ liệu mẫu cho testing/prototyping; MIT trong repo áp dụng code, không coi là giấy phép cho nội dung/ảnh; vì vậy ảnh seed tự tạo.
- **Chưa kiểm tra tích hợp:** Docker Desktop trên máy báo đã chạy nhưng không có engine pipe (`dockerDesktopLinuxEngine`/`docker_engine` không tồn tại). Thử `docker desktop start`, `docker desktop restart` và mở app; sau restart không có cửa sổ targetable/daemon. Do đó chưa thể chạy migration lên DB hiện có, chạy seed 2 lần, đếm bản ghi DB, query danh mục cha hoặc chạy smoke suite.
- **Số lượng kỳ vọng sau seed trên baseline GĐ0:** 34 danh mục tổng (2 cũ + 8 cha + 24 con), 15 thương hiệu, 197 sản phẩm (3 cũ + 194 demo), 194 ảnh, 388 review, 3 banner. Cần xác nhận bằng truy vấn DB sau khi Docker engine hoạt động.
- **Checklist nghiệm thu:** [x] Migration additive/idempotent được rà cú pháp; [x] snapshot offline 194 sản phẩm; [x] bản đồ 8 cha/24 con; [x] data source/offline mode/tỷ giá/ảnh nội bộ; [x] schema và admin payload fields tương thích; [ ] áp migration không mất dữ liệu trên DB đang chạy; [ ] seed 2 lần không tăng số hàng; [ ] số lượng DB khớp; [ ] truy vấn sản phẩm theo danh mục cha; [ ] smoke test Docker.
- **Trở ngại/giới hạn:** Giai đoạn 2 chưa thể xác nhận hoàn tất vì Docker daemon đang không khả dụng trong phiên này; mã và snapshot đã sẵn sàng để kiểm tra ngay khi engine mở lại. Danh mục/rating/giá/brand/review đều là dữ liệu hư cấu, không phải feed để bán thật.

**Trạng thái:** Đang chờ hoàn tất kiểm tra tích hợp Giai đoạn 2; chưa chuyển Giai đoạn 3.
