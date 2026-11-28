# Deploy Mộc Market lên OCI Always Free + DuckDNS

Production profile có thể chạy trên OCI Ampere A1 Always Free và dùng các hostname DuckDNS. Đây là cấu hình demo/đồ án; Always Free không có SLA, OCI có thể thu hồi máy nhàn rỗi và dung lượng chạy model Ollama giới hạn bởi CPU/RAM.

## Khuyến nghị cấu hình

- OCI Always Free A1 có thể cấp tối đa tổng 2 OCPU và 12 GB RAM. Cấu hình này đủ để demo stack với Ollama 3B chạy CPU, nhưng inference và tính embedding sẽ chậm; không backfill vector đồng thời với tác vụ tải cao.
- Nếu có máy Linux ARM64 khác, nên dùng ít nhất 2 vCPU, 8 GB RAM; 4 vCPU sẽ phù hợp hơn khi vừa chạy FastEmbed, Dash, API và Ollama.
- Dùng PostgreSQL volume riêng, ổ đĩa có backup ngoài VPS. Không mở port 5432 công khai.
- Mở inbound TCP 80/443 và UDP 443 (HTTP/3 tùy chọn); DNS A/AAAA cho `DOMAIN`, `ADMIN_DOMAIN`, `ANALYTICS_DOMAIN` trỏ về IP VPS.

## Cài đặt và secrets

1. Tạo Ubuntu ARM64 VM trên OCI, gán public IPv4 tĩnh, cài Docker Engine + Compose plugin, clone repository và vào thư mục dự án. Giới hạn tài nguyên trong Always Free: tối đa 2 OCPU/12 GB RAM.
2. Tạo ba hostname DuckDNS, cùng trỏ về IPv4 VM: một hostname cho buyer/API, một cho admin, một cho analytics. Mở TCP 80/443 trong OCI Security List/NSG và firewall của VM; không mở PostgreSQL 5432 hoặc Ollama 11434 ra Internet.
3. Copy `.env.prod.example` thành `.env.prod`; thay ba domain DuckDNS và tạo secrets riêng. Không commit file `.env.prod`.
4. `POSTGRES_PASSWORD` phải là chuỗi URL-safe chỉ gồm chữ/số để connection string không bị sai. Tạo `JWT_SECRET`, `WRITE_KEY`, `DASH_SECRET_KEY` bằng bộ sinh mật khẩu ngẫu nhiên, mỗi giá trị tối thiểu 32 ký tự và khác nhau. Đặt password Dash/admin tối thiểu 12 ký tự. Không dùng lại tài khoản demo.
5. Ollama dùng private network trong Compose, không mở port công khai. File mẫu trỏ `OLLAMA_BASE_URL` tới `http://ollama:11434`; bật profile `local-ai` khi kiểm tra cấu hình, khởi động và tải model.
6. MoMo/VNPay có thể để trống khi chưa nghiệm thu thanh toán; cửa hàng vẫn hỗ trợ COD. Không đưa thông tin sandbox hoặc production vào source control.
7. Chạy kiểm tra cấu hình: `docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml config --quiet`.
8. Khởi động: `docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml up -d --build`.
9. Chờ API/DB healthy, sau đó tải model và xác nhận một lượt RAG thật:

```sh
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec ollama ollama pull qwen2.5:3b
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.test_llm
```

Caddy lấy chứng chỉ TLS tự động sau khi DNS trỏ đúng và port 80/443 có thể truy cập. Site buyer/API ở `https://DOMAIN`, dashboard ở `https://ADMIN_DOMAIN`, Dash ở `https://ANALYTICS_DOMAIN`. Chờ `docker compose ... ps` báo DB/API healthy trước bước tiếp.

## Dữ liệu lần đầu

API tự chạy migration dưới PostgreSQL advisory lock để các worker không chạy migration cùng lúc. Database production được tạo mới và nạp dữ liệu demo tổng hợp từ script; không dump khách hàng/đơn hàng từ database máy cá nhân lên cloud. Sau khi API healthy, nạp catalog, gallery Cloudinary và embeddings:

```sh
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.seed_catalog --offline
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.import_product_image_galleries
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.embed_products --missing
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.embed_product_images
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.generate_events --events 100000 --days 60
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.generate_search_events --count 160
docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.seed_demo_customers --count 500
```

Việc import gallery cần Cloudinary credentials hợp lệ trong `.env.prod`; embedding 788 ảnh và tải model có thể mất thời gian trên 2 OCPU. Các tài khoản demo dùng email `.invalid`, password hash không thể đăng nhập, và event/order được đánh dấu dữ liệu giả lập.

Production không tạo sẵn tài khoản `admin/admin123`, `product/product123`, `marketing/marketing123`. Chỉ bootstrap admin từ `BOOTSTRAP_ADMIN_USERNAME`/`BOOTSTRAP_ADMIN_PASSWORD`. Tạo tài khoản staff còn lại qua trang quản trị/RBAC sau khi đăng nhập.

## Backup theo lịch

`deploy/backup-db.sh` tạo PostgreSQL custom-format dump vào `BACKUP_DIR`; có thể truyền file Compose env làm đối số đầu. Lịch ví dụ chạy hàng ngày lúc 02:30 UTC bằng cron:

```cron
30 2 * * * cd /opt/moc-market && BACKUP_DIR=/srv/backups/moc BACKUP_KEEP_DAYS=14 sh ./deploy/backup-db.sh .env.prod >> /var/log/moc-market-backup.log 2>&1
```

Đồng bộ bản backup ra storage khác máy chủ và kiểm tra phục hồi định kỳ. Sao lưu cùng VPS không bảo vệ được khi mất VPS/ổ đĩa.

## Vận hành và nghiệm thu sau deploy

```sh
docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml ps
docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml logs --tail=200 api db proxy
curl -fsS https://DOMAIN/health
```

- Xác nhận `/docs` và `/openapi.json` trả 404; DB/API/Dash không có port host được publish, chỉ Caddy lộ 80/443.
- Thử login staff, CRUD theo role, search text/ảnh, thêm giỏ, checkout COD/coupon, analytics, RFM/retention và Dash Basic Auth.
- Xác nhận đường sinh bằng Ollama local: `docker compose --profile local-ai --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.test_llm`. Bài này không dùng API key; cần model tải xong và Ollama chỉ reachable trong mạng riêng.
- Xác nhận cookie phiên đăng nhập có `Secure`, `HttpOnly`, `SameSite=Lax`; cookie visitor không HttpOnly do SDK storefront cần đọc anonymous ID.
- Kiểm tra TLS, domain redirect, CORS chỉ cho admin/analytics origins, backup mới và restore trên DB tạm.
- Trên staging/disposable stack, chạy `docker compose --env-file .env.prod -f docker-compose.yml -f docker-compose.prod.yml exec api python -m scripts.load_smoke --base-url https://DOMAIN --requests 60 --workers 6`: GET buyer pages tạo analytics event.
- Xem JSON logs của API/Dash; theo dõi disk, RAM, DB connections, backup exit code và lỗi embedding.

## Ranh giới triển khai

Profile có thanh toán COD; tích hợp VNPay sandbox có thể để cấu hình trống trong giai đoạn hiện tại. Cấu hình này không bao gồm monitoring/alerting, WAF, HA/failover, secrets manager hoặc migration zero-downtime. Dash dùng cùng DB credential ứng dụng; với môi trường nhiều người dùng nên cấp DB role chỉ đọc riêng. API hiện chạy 2 workers; autocomplete limiter và một số cache còn ở bộ nhớ tiến trình, nên scale ngang cần shared Redis hoặc tương đương. DuckDNS hostname miễn phí phù hợp demo; nếu dùng công khai lâu dài hoặc thanh toán thật, nên chuyển sang domain riêng và hạ tầng có backup/SLA.
