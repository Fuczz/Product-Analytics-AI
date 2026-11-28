# Nguồn dữ liệu catalog demo

## DummyJSON

- **Endpoint:** <https://dummyjson.com/products?limit=0>
- **Mục đích:** bộ dữ liệu sản phẩm hư cấu để thử nghiệm/prototyping, không phải feed hàng hóa bán thật.
- **Tài liệu API:** <https://dummyjson.com/docs/products>
- **Kho mã nguồn DummyJSON:** <https://github.com/Ovi/DummyJSON>
- **Giấy phép kho mã nguồn:** MIT (xem tệp LICENSE trong kho). Giấy phép này áp dụng rõ ràng cho phần mềm/kho mã nguồn; không mặc nhiên chứng minh quyền thương mại với nội dung hoặc ảnh sản phẩm.
- **Cách dùng trong dự án:** snapshot chỉ giữ ID, tiêu đề, danh mục, giá/rating/stock và thông số cơ bản; loại bỏ URL ảnh và thông tin định danh người đánh giá. Tên/mô tả được gắn nhãn tiếng Việt cho demo. Không dùng snapshot làm danh mục bán hàng thật.
- **Ảnh:** không sao chép hoặc hotlink ảnh từ DummyJSON. Script tạo minh họa SVG nội bộ theo danh mục tại `backend/app/static/products/`. Ảnh hàng hóa thật cần được cung cấp với quyền sử dụng phù hợp rồi lưu lên Cloudinary qua giao diện admin.
- **Nguồn chạy offline:** `backend/seed_data/catalog.json` được commit để không cần mạng khi seed. Cập nhật snapshot chủ động bằng `python -m scripts.seed_catalog --refresh` trong container API; seed bình thường bằng `python -m scripts.seed_catalog --offline`.
- **Tỷ giá demo:** mặc định cố định `1 USD = 25.000 VND`, cấu hình bằng `CATALOG_USD_TO_VND` hoặc `--rate`; đây là tỷ giá giả lập phục vụ dữ liệu mẫu, không phải tỷ giá giao dịch.

## Giới hạn sử dụng

Không trình bày sản phẩm, thương hiệu, rating, review, giá hay tồn kho trong snapshot như thông tin thương mại đã xác thực. Trước khi mở cửa hàng cho giao dịch thật, cần thay dữ liệu giả lập bằng catalog do đơn vị bán hàng sở hữu và rà soát quyền sử dụng thương hiệu/nội dung/ảnh.
