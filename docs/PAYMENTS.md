# Cấu hình và kiểm tra cổng thanh toán

Store hỗ trợ COD, VNPay và MoMo. Hai cổng online chỉ hiển thị khi các biến cấu hình của cổng đó có đủ giá trị. MoMo đang dùng API v2 `captureWallet` và mặc định gọi endpoint sandbox.

## MoMo sandbox

Điền các biến sau trong `.env` ở máy chạy Docker rồi khởi động lại API:

```dotenv
MOMO_PARTNER_CODE=
MOMO_ACCESS_KEY=
MOMO_SECRET_KEY=
MOMO_API_URL=https://test-payment.momo.vn/v2/gateway/api/create
MOMO_REDIRECT_URL=https://<public-host>/shop/payment/momo/return
MOMO_IPN_URL=https://<public-host>/payments/momo/ipn
```

- Chỉ nhập credential do chủ tài khoản merchant cung cấp; không commit `.env` hoặc gửi secret trong chat.
- `redirectUrl` là địa chỉ người mua được đưa về sau thanh toán. `ipnUrl` là webhook server-to-server; nó phải được MoMo truy cập qua HTTPS công khai. `localhost` không thể nhận IPN từ máy chủ MoMo.
- MoMo yêu cầu `amount` VND nguyên, trong giới hạn sandbox 1.000–10.000.000 ₫; checkout sẽ từ chối đơn nằm ngoài giới hạn.
- Hệ thống xác thực HMAC-SHA256 callback, đối chiếu partner/order/request/amount với DB, cập nhật trạng thái lặp an toàn, chỉ ghi một purchase event khi thanh toán thành công. Callback thất bại sẽ hủy đơn, trả tồn kho và giải phóng lượt coupon.
- Người mua được chuyển tới `payUrl` chỉ khi response của MoMo xác nhận đúng partner, order, request, amount và URL HTTPS thuộc domain MoMo.
- IPN trả HTTP 204 sau callback hợp lệ. URL return cho trình duyệt cũng được xác thực chữ ký và có thể chốt trạng thái khi IPN chưa tới; khi triển khai thật nên cấu hình IPN public để xử lý trường hợp người mua đóng trình duyệt.

Tài liệu tham chiếu chính thức: [MoMo Wallet One-Time Payment](https://developers.momo.vn/v3/docs/payment/api/wallet/onetime/), [MoMo Payment Notification](https://developers.momo.vn/v3/docs/payment/api/result-handling/notification/).

Kiểm tra chữ ký, payload tạo payment đã mock, callback thành công, callback giả mạo, tính idempotency và ghi purchase event mà không liên hệ MoMo:

```powershell
docker compose exec api python -m scripts.check_momo
```

Sau khi đã cấu hình tài khoản sandbox và URL callback public, có thể chọn **Ví MoMo** tại checkout. Không dùng credential sandbox cho hoạt động thanh toán thật.
