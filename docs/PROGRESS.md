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

**Trạng thái:** Giai đoạn 0 hoàn tất. Chờ người dùng duyệt trước khi bắt đầu Giai đoạn 1.
