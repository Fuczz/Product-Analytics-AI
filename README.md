# Mộc Market — Commerce Product Analytics

Website bán hàng mẫu và hệ thống phân tích hành vi thương mại điện tử. FastAPI phục vụ REST API, tracking và cửa hàng server-rendered bằng Jinja2; PostgreSQL lưu dữ liệu giao dịch và sự kiện; Dash + Plotly hiển thị phân tích hành vi; Streamlit admin là cổng quản trị chính (phân tích, AI insight, brief A/B, tài khoản và phân quyền); React admin cũ vẫn chạy song song cho quản lý sản phẩm và đơn hàng.

Storefront có trợ lý catalog: tìm bằng văn bản, tìm sản phẩm tương tự từ ảnh, và kết hợp cả chữ lẫn ảnh qua CLIP/pgvector. Kết quả văn bản catalog và CLIP được hợp nhất theo thứ hạng; Ollama local tùy chọn diễn đạt câu trả lời dựa trên catalog đã truy xuất. Nếu Ollama tắt, chatbox trả câu mẫu gắn với dữ liệu tìm được, không gọi API AI bên ngoài. Xem `docs/VECTOR_SEARCH.md` để backfill image embeddings và cấu hình Ollama.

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

Các bước trong một phiên có timestamp tăng dần, nên funnel không bị đảo thứ tự. Nếu dữ liệu được sinh từ bản cũ (bước sau có thể sớm hơn bước trước), chạy `--reset`: lệnh này chỉ xoá phiên/event do script tạo (nhận diện bằng ID uuid5 riêng của script) rồi sinh lại. Dùng `--cleanup` nếu chỉ muốn xoá.

```powershell
docker compose exec api python -m scripts.generate_events --reset
```

Tạo 500 tài khoản người mua giả lập có phiên truy cập, xem/tìm/giỏ hàng và các mức mua hàng khác nhau để kiểm tra phân khúc:

```powershell
docker compose exec api python -m scripts.seed_demo_customers --count 500
```

Lệnh này có thể chạy lặp mà không nhân đôi bản ghi. Tài khoản dùng email thuộc miền dành riêng `.invalid` và không đăng nhập được; đơn hàng, phiên và event đều được đánh dấu `demo_simulated`. Không dùng dữ liệu này như khách hàng thật. Các chế độ RFM/vòng đời đọc orders/events và tính lại khi được gọi; phân khúc sở thích rebuild embedding snapshot từ hành vi đã ghi nhận. Khách mới, event mới hoặc đơn mới sẽ được đưa vào phân tích theo cơ chế tương ứng.

Mở các trang:

- Cửa hàng: http://localhost:8000/shop
- Admin React cũ (sản phẩm, đơn hàng): http://localhost:8501
- Product Analytics (Dash + Plotly): http://localhost:8051
- Tài liệu API FastAPI: http://localhost:8000/docs
- Đăng nhập Dash demo: `admin / dashboard123` (đổi `DASH_PASSWORD` trước khi mở ra Internet)
- Tài khoản admin demo: `admin@moc.com / admin@123`
- Tài khoản product demo: `product` hoặc `product@moc.com` / `product123`
- Tài khoản marketing demo: `marketing` hoặc `marketing@moc.com` / `marketing123`
- **Admin Streamlit (cổng quản trị chính):** http://localhost:8502 — nhân viên đăng nhập bằng tên đăng nhập hoặc email; quản trị viên gán email ở trang Tài khoản
- Tài khoản người mua demo sau khi nạp dữ liệu: `demo.customer0000@example.test / DemoPass123!`

Người mua đăng nhập ở `/shop/login` bằng email. Nhân viên dùng `admin@moc.com` tại cùng form hoặc cổng admin; cookie staff HttpOnly cho phép chuyển site không cần đăng nhập lại. Với Quick Tunnel preview, cửa hàng nằm tại `/shop`, admin tại `/login`, API qua `/api`; cả hai site dùng cùng origin để phiên đăng nhập hoạt động. Local admin là `http://localhost:8501/login`. Quick Tunnel URL tạm thời; production dùng HTTPS và thông tin bootstrap riêng, không dùng mật khẩu demo. Menu ẩn theo quyền và API kiểm tra permission phía máy chủ.

Từ cửa hàng, khách có thể xem/tìm sản phẩm, thêm/cập nhật/xóa giỏ hàng, đăng ký/đăng nhập, đặt hàng COD hoặc thanh toán qua VNPay/MoMo sandbox khi cổng tương ứng được cấu hình, theo dõi trạng thái và tự hủy đơn đang chờ xác nhận. Storefront có layout co giãn cho điện thoại/máy tính, danh mục/tìm kiếm và carousel 4 banner giới thiệu sản phẩm. Chatbox hỗ trợ chào hỏi, hỏi nhu cầu, gợi ý/so sánh từ catalog và giữ vài lượt trò chuyện trong tab hiện tại; Ollama local có thể bổ sung RAG, còn fallback catalog vẫn hoạt động khi model tắt. Catalog demo hiện có 197 sản phẩm, mỗi sản phẩm có 4 ảnh trên Cloudinary. Dashboard React tại `http://localhost:8501` có trang Cửa hàng theo RBAC để quản lý metadata sản phẩm/gallery, danh mục cha-con, thương hiệu, banner, coupon và kiểm duyệt review; quản trị viên cũng có thể xử lý đơn/khách hàng. Coupon được kiểm tra và áp dụng lại phía máy chủ ở checkout.

### Lưu ảnh sản phẩm lên Cloudinary

Kiểm tra luồng chữ ký, tạo URL sandbox (mock), callback MoMo, tính lặp an toàn và ghi đúng một purchase event mà không gọi cổng MoMo thật:

```powershell
docker compose exec api python -m scripts.check_momo
```

Các biến sandbox và yêu cầu callback công khai được mô tả tại [docs/PAYMENTS.md](docs/PAYMENTS.md). Không đưa access key/secret vào chat hoặc commit file `.env`.

1. Tạo tài khoản Cloudinary, mở **Settings → Access Keys** và điền `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET` vào file `.env` (không commit file này).
2. Khởi động lại API: `docker compose up -d --build api`.
3. Trong Admin → Cửa hàng → Sản phẩm, mở **Sửa**, chọn ảnh JPEG/PNG/WebP/AVIF (tối đa 8 MB mỗi ảnh). Nên tải ít nhất 4 ảnh khác nhau. Tài khoản cần quyền `catalog:manage`.
4. Trang quản trị hiển thị số sản phẩm đã đủ 4 ảnh. Sản phẩm mới chỉ được bật bán khi có tối thiểu 4 URL ảnh khác nhau; sản phẩm mẫu đã tồn tại được giữ nguyên và hiện cảnh báo nếu thiếu ảnh.

Catalog snapshot chỉ chứa metadata demo; gallery hiện được đồng bộ riêng lên Cloudinary từ các ảnh sản phẩm tìm theo tên mặt hàng để trình diễn nội bộ. Khi chuyển cửa hàng sang public hoặc dùng cho hoạt động thương mại, cần rà soát quyền sử dụng ảnh và thay ảnh nếu cần. Xem thêm [nguồn dữ liệu](docs/DATA_SOURCES.md).

## Phân chia công nghệ

- **FastAPI:** API tracking, authentication/RBAC, CRUD quản trị và tích hợp trang mua hàng.
- **PostgreSQL:** nguồn dữ liệu giao dịch và analytics chính. TimescaleDB/ClickHouse không được bật vì đề cho phép tùy chọn, chưa cần tách kho phân tích ở quy mô demo.
- **Dash + Plotly:** dashboard analytics riêng ở cổng `8051`, hiển thị KPI, chuỗi hoạt động, funnel, cohort retention và phân khúc. Đăng nhập HTTP Basic qua `DASH_USERNAME`/`DASH_PASSWORD`.
- **React:** admin cũ cho catalog và đơn hàng, chạy song song trong lúc chuyển sang Streamlit.
- **Pydantic, SQLAlchemy, pandas, NumPy, scikit-learn:** validate request theo hợp đồng event có `schema_version`, truy vấn DB, tổng hợp dữ liệu và phân cụm KMeans.
- **AI/RAG:** tìm sản phẩm dựa trên catalog PostgreSQL và embedding local; Ollama local tùy chọn viết câu trả lời trợ lý. AI Insight và Brief A/B dùng Google Gemini để viết câu chữ khi có `GEMINI_API_KEY`; mọi số liệu vẫn tính bằng SQL, và khi Gemini lỗi hoặc tắt thì dùng rule-based.
- **Streamlit:** cổng quản trị chính ở `8502`: dashboard phân tích, AI insight, brief A/B, tài khoản, vai trò và nhật ký.
- **Jinja2:** render trang cửa hàng và tài khoản người mua từ FastAPI.
- **Cloudinary:** lưu và phân phối gallery ảnh sản phẩm; local image metadata nằm trong PostgreSQL.

### AI Insight và Brief A/B bằng Gemini

Đặt trong `.env` (không commit file này):

```
LLM_PROVIDER=gemini
GEMINI_API_KEY=<key từ Google AI Studio>
GEMINI_MODEL=gemini-3.5-flash-lite
```

Rồi `docker compose up -d api`. Kiểm tra offline (không gọi mạng) và một lệnh gọi Gemini thật:

```powershell
docker compose exec api python -m scripts.check_ai_rag
```

```powershell
docker compose exec api python -m scripts.test_llm
```

Gemini chỉ nhận số liệu tổng hợp (không email, tên, số điện thoại hay từ khoá tìm kiếm thô) và chỉ viết câu chữ. Điểm nghẽn, tỷ lệ, cỡ mẫu và thời gian luôn lấy từ SQL. Số nào trong câu chữ không khớp dữ liệu thì câu đó bị bỏ. Kết quả được cache 10 phút. `LLM_PROVIDER=none` hoặc key sai vẫn trả về bản rule-based. Cách tính chi tiết: [docs/INSIGHT_AB_BRIEF.md](docs/INSIGHT_AB_BRIEF.md).

### Bật sinh ngôn ngữ bằng RAG nội bộ (tuỳ chọn)

Mặc định hệ thống vẫn chạy tìm kiếm/đối chiếu dữ liệu trong PostgreSQL và tạo insight theo luật. Để bật model local cho diễn đạt câu trả lời catalog và insight, đặt `OLLAMA_BASE_URL=http://ollama:11434` trong `.env`, rồi chạy:

```powershell
docker compose --profile local-ai up -d ollama
docker compose exec ollama ollama pull qwen2.5:3b
docker compose up -d api analytics-dashboard
docker compose exec api python -m scripts.check_ai_rag
```

Lần đầu cần tải model vào volume Ollama; sau đó suy luận chạy trong container local. Câu hỏi chỉ được ghép với sản phẩm/số liệu đã truy xuất từ PostgreSQL. Nếu Ollama chưa bật, ứng dụng dùng nội dung DB và fallback theo luật, không gọi API AI ngoài.

## Mô hình dữ liệu

- `commerce`: customers, categories, products, carts/cart_items, orders/order_items, payments.
- `analytics`: identities, sessions, events, alerts.
- `public`: tài khoản nhân viên, role, permission, audit log và settings của admin.

Các event được chấp nhận gồm `page_view`, `view_category`, `view_product`, `search`, `sign_up`, `login`, `add_to_cart`, `remove_from_cart`, `begin_checkout`, `purchase`, `refund`, `assistant_message`. Mỗi event có `schema_version` (mặc định v1) và `received_at` do server ghi. Event xem/thêm/xóa sản phẩm, tìm kiếm và mua hàng phải có thuộc tính định danh tương ứng; hệ thống có tab **Chất lượng tracking** để rà purchase không khớp order và thuộc tính còn thiếu. Trang cửa hàng ghi event trực tiếp phía server. API `/track` và `/track/batch` yêu cầu `X-Write-Key`; không nhúng write key thật vào JavaScript chạy ở trình duyệt.

## Tracking SDK

`POST /track` (một event) và `POST /track/batch` (tối đa 500) yêu cầu header `X-Write-Key` bằng `WRITE_KEY`. Pydantic kiểm tra tên event, `ts` không ở tương lai, `product_id`/`query`/`order_id` bắt buộc theo loại event; purchase phải tham chiếu đơn hàng có thật. Sai hợp đồng trả về 422.

Gửi một phiên mẫu bằng SDK Python rồi xem event trong PostgreSQL (script in sẵn câu lệnh SQL):

```powershell
cd sdk/python; $env:ANALYTICS_HOST="http://localhost:8000"; $env:ANALYTICS_WRITE_KEY="<WRITE_KEY trong .env>"; python demo_send.py
```

SDK JavaScript (`sdk/js/commerce-sdk.js`) nhận `host` và `writeKey` khi khởi tạo. Write key cho phép ghi event, nên chỉ dùng SDK JS trên server (Node) hoặc qua một endpoint trung gian; không nhúng write key vào mã chạy trên trình duyệt.

## Analytics

- **Tổng quan:** khách hoạt động, phiên, event, đơn và doanh thu thanh toán thành công.
- **Funnel:** `page_view → view_product → add_to_cart → begin_checkout → purchase`, tính theo phiên, đảm bảo thứ tự thời gian và cho biết trung vị số phút giữa các bước. Bộ sinh dữ liệu demo tạo order/item/payment liên kết bằng cùng `order_id` với purchase event.
- **Retention:** khách truy cập quay lại theo cohort tuần.
- **Phân khúc:** RFM của khách đăng ký theo lần mua gần nhất, số đơn không bị hủy và doanh thu đã thanh toán; KMeans tạo cụm, tên cụm dựa theo thứ tự hồ sơ trung bình.
- **Vòng đời mua sắm:** nhóm luật giải thích được theo đơn đã trả và hoạt động gần đây, có tiêu chí cùng gợi ý hành động; đây là phân loại mô tả, không phải dự đoán churn. Xem [docs/SEGMENTATION.md](docs/SEGMENTATION.md).
- **Cảnh báo engagement:** so sánh ngày UTC đã hoàn tất với 14 ngày lịch trước đó; ngày hiện tại chưa hoàn tất sẽ không bị coi là sụt giảm. Bộ demo cảnh báo chỉ đọc dữ liệu có tag mô phỏng, ghi cảnh báo tách biệt và cleanup theo đúng session/identity của demo.
- **Phân khúc sở thích:** vector hành vi mua sắm được giảm trọng số theo thời gian, kết hợp RFM và sở thích danh mục; cần lưu ý độ tương đồng với RFM và chất lượng dữ liệu demo.
- **Hành trình:** các event liên tiếp trong cùng phiên.
- **Cảnh báo:** so sánh ngày UTC đã hoàn tất gần nhất với 14 ngày lịch trước cho khách hoạt động, xem sản phẩm, thêm giỏ và đặt hàng; mặc định cần z-score ≤ -2 và mức giảm ≥ 30%.
- **AI/brief A/B:** truy xuất aggregate funnel, thiết bị, retention, search, segment và alert từ PostgreSQL, mặc định loại phiên giả lập `demo_simulated`. Gemini (hoặc Ollama local) diễn đạt insight/brief; rule-based dùng khi không có LLM. `GET /ai/insights` và `POST /ai/ab-brief` nhận `days`, `step`, `mde` (MDE tương đối, mặc định 0.10). Xem [docs/INSIGHT_AB_BRIEF.md](docs/INSIGHT_AB_BRIEF.md).

Mô phỏng cảnh báo engagement mà không xóa event thật:

```powershell
docker compose exec api python -m scripts.inject_drop
```

Trang Cảnh báo trong dashboard → **Kiểm tra ngay**. Xóa riêng dữ liệu mô phỏng do script tạo:

```powershell
docker compose exec api python -m scripts.inject_drop --cleanup
```

Cleanup chỉ xóa event/phiên/identity mô phỏng đã gắn tag và các cảnh báo `[DEMO engagement_drop_demo]`; dữ liệu và cảnh báo khác được giữ nguyên. Luôn chạy cleanup sau khi demo để số liệu các trang khác không bị lệch.

## Phân quyền mặc định

- **admin:** toàn quyền quản trị analytics, sản phẩm, đơn, khách hàng, role và cài đặt.
- **product:** analytics và quản lý catalog.
- **marketing:** xem analytics phù hợp và xem catalog.

Backend kiểm tra quyền theo từng endpoint. `orders:view` và `customers:view` chỉ cấp mặc định cho admin để tránh lộ dữ liệu định danh khách hàng.

## Lưu ý triển khai

Trong prototype, cửa hàng hỗ trợ COD; chưa kết nối cổng thanh toán điện tử, giao vận, email hoặc khôi phục mật khẩu. `payment_status` được admin cập nhật thủ công. Trước khi triển khai công khai, cần tích hợp webhook thanh toán đã xác minh, HTTPS, rate limiting/anti-bot, CSRF token cho form, email verification, chính sách lưu/xóa dữ liệu khách hàng, backup và quản lý secrets. Đổi `JWT_SECRET`, `WRITE_KEY` và mật khẩu demo; không mở PostgreSQL ra Internet.

Compose chỉ chạy các container và ánh xạ cổng ở máy local; dự án chưa được phát hành lên một hosting công khai nên hiện chưa có URL Internet. Để deploy cần chọn máy chủ/container hosting, cấu hình domain + HTTPS, secrets production, DB riêng và chính sách backup; không dùng mật khẩu demo trên môi trường công khai.

Đã bổ sung bộ cấu hình chuẩn bị production tại `docker-compose.prod.yml` và hướng dẫn VPS ở [`docs/DEPLOY.md`](docs/DEPLOY.md). Cần copy `.env.prod.example` thành `.env.prod`, thay toàn bộ giá trị placeholder bằng secret/domain thật rồi mới chạy profile này. Chưa có VPS/domain thật nên cấu hình HTTPS và vận hành Internet chưa được nghiệm thu.

Không xóa Docker volume `pgdata` khi đang cần giữ dữ liệu. Migration mới bổ sung schema thương mại, không tự xóa các bảng học tập cũ.
