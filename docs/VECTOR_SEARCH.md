# Hạ tầng embedding và vector

## Tìm sản phẩm bằng văn bản và ảnh

- Tìm văn bản tiếp tục dùng embedding multilingual 384 chiều và hybrid keyword/semantic.
- Tìm bằng ảnh dùng CLIP local 512 chiều trên mỗi ảnh gallery. Hai vector được lưu ở các cột khác nhau, không so cosine giữa hai mô hình.
- Gallery lấy từ Cloudinary; chỉ tải URL HTTPS thuộc `res.cloudinary.com` khi lập chỉ mục. Ảnh người mua gửi được kiểm tra và xử lý tạm thời; giới hạn 5 MB, không lưu vào DB hay gửi sang Anthropic.
- Backfill: `docker compose --env-file .env exec -T api python -m scripts.embed_product_images`; có `--all` để tính lại toàn bộ hoặc `--product-id <uuid>` để chạy một sản phẩm. Model CLIP tải lần đầu vào volume cache và cần mạng.
- API quản trị: `GET /commerce/admin/image-embeddings` (catalog:view) và `POST /commerce/admin/image-embeddings/rebuild` (catalog:manage).
- Chatbox truy xuất catalog PostgreSQL (RAG) rồi trả lời theo các bản ghi tìm được. AI insight truy xuất số liệu funnel, retention, search, phân khúc và cảnh báo từ DB, sau đó có thể nhờ Ollama local diễn đạt insight/brief. Không có request tới API AI bên ngoài. Bật Ollama trong Compose profile `local-ai`, đặt `OLLAMA_BASE_URL=http://ollama:11434`, rồi tải model `qwen2.5:3b`; nếu Ollama tắt, tìm kiếm và AI insight dùng DB/rule-based fallback. Profile này tùy chọn, cần RAM và dung lượng cho model.

## Giai đoạn 8

- PostgreSQL vẫn ở major version 16; Compose dùng `pgvector/pgvector:pg16` để bổ sung extension `vector`. Tên volume `pgdata` không đổi, vì vậy dữ liệu hiện tại được giữ nguyên. Sao lưu bằng `pg_dump` trước khi đổi image; không xóa volume khi cập nhật. Nếu quay lui image, cần lưu ý các extension đã cài trong DB cần image có pgvector để tiếp tục hoạt động.
- Migration `006_vector.sql` bật extension và thêm vector cùng trạng thái/hash nguồn vào `commerce.products`. Migration idempotent.
- Kích thước hiện khóa ở 384 chiều, đúng với `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` được FastEmbed hỗ trợ. Không đổi `EMBEDDING_DIM` riêng lẻ: đổi model/kích thước đòi hỏi migration đổi kiểu cột và HNSW index rồi embed lại toàn bộ catalog.
- Mặc định dùng FastEmbed/ONNX trên CPU, miễn phí và không cần khóa. Tải model ở lần embed đầu tiên vào volume Docker `embedding_cache`; lúc đó cần kết nối mạng ra kho model. Dùng `query_embed` cho truy vấn và `passage_embed` cho dữ liệu sản phẩm.
- Provider lỗi không chặn trang storefront: `try_embed_query` trả `None`; lớp tìm kiếm ở giai đoạn 10 phải dùng keyword fallback.
- `gemini`, `voyage` và `openai` chưa được bật ở giai đoạn này; chọn các provider đó hiện báo lỗi cấu hình. `GEMINI_API_KEY` chỉ là biến giữ chỗ, chưa có API call/chi phí phát sinh.

## Chạy/kiểm tra

```powershell
docker compose exec -T api python -c "from app.embeddings import get_embedding_provider; v=get_embedding_provider().embed_query('bình giữ nhiệt đi học'); print(len(v), round(sum(x*x for x in v), 5))"
docker compose exec -T api python -m scripts.check_embeddings
docker compose exec -T db psql -U analytics -d analytics -c "SELECT '[1,2,3]'::vector"
```

Kết quả mong đợi: chiều `384`, tổng bình phương gần `1.0`, và PostgreSQL trả về `[1,2,3]`.
