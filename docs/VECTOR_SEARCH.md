# Hạ tầng embedding và vector

## Tìm sản phẩm bằng văn bản và ảnh

- Tìm văn bản tiếp tục dùng embedding multilingual 384 chiều và hybrid keyword/semantic.
- Tìm bằng ảnh dùng CLIP local 512 chiều trên mỗi ảnh gallery. Hai vector được lưu ở các cột khác nhau, không so cosine giữa hai mô hình.
- Gallery lấy từ Cloudinary; chỉ tải URL HTTPS thuộc `res.cloudinary.com` khi lập chỉ mục. Ảnh người mua gửi được kiểm tra và xử lý tạm thời; giới hạn 5 MB, không lưu vào DB hay gửi sang Anthropic.
- Mỗi ảnh gallery được lưu kích thước và điểm chất lượng ảnh 0–100 dựa trên độ phân giải, tỉ lệ khung hình và khả năng decode. Đây là proxy kỹ thuật, không đánh giá thẩm mỹ/độ nét thực tế; điểm chỉ là boost nhỏ sau relevance.
- Backfill: `docker compose --env-file .env exec -T api python -m scripts.embed_product_images`; có `--all` để tính lại toàn bộ hoặc `--product-id <uuid>` để chạy một sản phẩm. Model CLIP tải lần đầu vào volume cache và cần mạng.
- API quản trị: `GET /commerce/admin/image-embeddings` (catalog:view) và `POST /commerce/admin/image-embeddings/rebuild` (catalog:manage).
- Chatbox kết hợp truy vấn catalog PostgreSQL với truy vấn CLIP văn bản-vào-gallery ảnh; tìm ảnh dùng cùng không gian vector CLIP ảnh. Các danh sách được hợp nhất bằng Reciprocal Rank Fusion, không so trực tiếp cosine giữa các mô hình khác nhau. Khi người mua gửi cả ảnh lẫn chữ, catalog text, CLIP text-to-image và image-to-image cùng tham gia xếp hạng. CLIP chỉ truy xuất, không sinh câu trả lời.
- Chatbox ghi event `search` có loại luồng, số kết quả và nguồn retrieval; click từ thẻ chatbox được nối vào `view_product` để tính chỉ số tìm → xem. Không lưu nội dung ảnh tải lên; tìm bằng ảnh không kèm chữ được ghi thành truy vấn tổng quát “Tìm bằng ảnh”.
- Ollama local có thể diễn đạt câu trả lời và AI insight/brief từ dữ liệu đã truy xuất, nhưng là tùy chọn. Đặt `OLLAMA_BASE_URL=http://ollama:11434`, bật profile `local-ai` và tải `qwen2.5:3b`; nếu Ollama tắt, chatbox dùng câu trả lời dựng từ catalog và analytics dùng rule-based fallback.
- Đánh giá hỗ trợ `image`, `text`, và `multimodal`; báo Recall@K, MRR@K, nDCG@K, zero-result rate cùng p50/p95/max latency. Mỗi case phải có `relevant_slugs` do người đánh giá xác nhận. Không dùng truy vấn ảnh trùng ảnh catalog làm bằng chứng chất lượng tìm kiếm ngữ nghĩa. Hướng dẫn lập bộ test ở [SEARCH_EVALUATION.md](SEARCH_EVALUATION.md).

## Phân nhóm hành vi khách hàng

- `/analytics/segments?mode=behavior` và tab **Vòng đời mua sắm** trong Dash cho nhóm hành vi có luật tường minh, tiêu chí, danh mục quan tâm, doanh thu/khách và hành động gợi ý. Quy tắc dùng half-life 30 ngày cho điểm ý định; embedding sở thích dùng half-life 60 ngày. Điểm rủi ro/ý định là heuristic 0–100, không phải xác suất đã hiệu chỉnh.
- `segment-scheduler` tạo snapshot một lần mỗi ngày, gồm nhóm, điểm số và tín hiệu giải thích; `/analytics/segments/history` trả xu hướng quy mô và chuyển nhóm. Lịch sử chỉ bắt đầu từ ngày migration được cài, không thể dựng ngược dữ liệu trước đó.
- `/analytics/segments?mode=rfm` tiếp tục cung cấp KMeans RFM; `mode=preference` cung cấp cụm sở thích embedding. Xem [SEGMENTATION.md](SEGMENTATION.md) để biết giới hạn và cách diễn giải.
- Kiểm tra hợp đồng dữ liệu/độ phủ nhóm bằng `docker compose exec -T api python -m scripts.check_behavior_segments`.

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
