# AI Insight và Brief A/B

Tài liệu này mô tả cách `backend/app/ai.py` tạo insight và brief thử nghiệm A/B, và vai trò của Gemini.

## Nguyên tắc

- **Số liệu luôn đến từ SQL.** Điểm nghẽn, tỷ lệ chuyển tiếp, số phiên mất, cỡ mẫu và thời gian chạy được tính bằng code. Model không bao giờ quyết định các con số này.
- **Gemini chỉ viết câu chữ:** tóm tắt, giả thuyết, gợi ý tìm kiếm, tiêu đề, vấn đề, giả thuyết và mô tả biến thể B của brief.
- **Chỉ gửi số liệu tổng hợp:** không gửi email, tên, số điện thoại hay từ khoá tìm kiếm thô. Phần tìm kiếm chỉ gồm tổng lượt và các tỷ lệ.
- **Không bao giờ lỗi 500 vì LLM.** Thiếu key, key sai, model quá tải (503) hay output sai định dạng đều quay về bản rule-based.

## Endpoint

| Endpoint | Quyền | Tham số |
|---|---|---|
| `GET /ai/insights` | `ai:generate` | `days` (1–365, mặc định 30), `step`, `mde` |
| `POST /ai/ab-brief` | `ab_brief:generate` | `days`, `step`, `mde` |

- `step` là một trong `view_product`, `add_to_cart`, `begin_checkout`, `purchase`. Bỏ trống thì hệ thống tự chọn bước có tỷ lệ chuyển tiếp thấp nhất.
- `mde` là MDE **tương đối**: `0.10` nghĩa là muốn phát hiện mức tăng 10% so với baseline.

Kết quả có `source`, với giá trị `gemini_rag`, `ollama_rag` hoặc `rule-based`, kèm `model`, `cached` và `data_caveats`. `/ai/ab-brief` trả thêm `markdown` để tải về.

Audit log ghi tham số, backend và tên model, ví dụ `days=30 step=auto mde=0.1 backend=gemini_rag model=gemini-3.5-flash-lite`. Không ghi prompt hay key.

## Ngữ cảnh dữ liệu (`context()`)

- `funnel`: funnel theo phiên, bắt buộc đúng thứ tự thời gian. Mặc định **loại phiên giả lập** (`analytics.sessions.source = 'demo_simulated'`, do `seed_demo_customers` tạo). Các phiên này có tỷ lệ checkout → mua 100% nên làm lệch funnel.
- `devices`: số phiên, tỷ trọng và tỷ lệ mua theo thiết bị, cũng loại phiên giả lập.
- `overview`, `retention_week_1_avg`, `segments`, `search` (không có truy vấn thô), `alerts`.
- `data_quality`:
  - `funnel_order`: số phiên có ít nhất 2 bước funnel và số phiên có bước bị đảo thứ tự thời gian;
  - `demo_sessions_excluded`: số phiên giả lập đã loại.
- `data_caveats` là danh sách lưu ý, hiển thị trên admin:
  - tỷ lệ phiên đảo thứ tự > 1%;
  - đã loại N phiên giả lập;
  - có lượt tìm kiếm nhưng chưa có lượt click kết quả (`view_product` có `ref=search`). Storefront đã ghi click qua link `?ref=search` của trang kết quả; dữ liệu demo sinh bằng script thì chưa có click.

## Cách tính brief

| Mục | Cách tính |
|---|---|
| Điểm nghẽn | Cặp bước liên tiếp có `conv_from_prev` thấp nhất, hoặc bước `step` được chọn |
| Baseline `p` | `conv_from_prev` của bước đích |
| MDE tuyệt đối | `max(p × mde, 0,02)`, tức sàn 2 điểm %; không vượt quá `0,99 − p` |
| Cỡ mẫu mỗi nhóm | `n ≈ 16·p(1−p)/MDE²`: kiểm định hai phía cho hai tỷ lệ, α = 0,05, power = 80%, chia 50/50 |
| Lưu lượng/ngày | Số phiên đến bước nguồn ÷ số ngày của kỳ |
| Số ngày cần | `ceil(2n / lưu lượng)` |
| Thời gian chạy | Làm tròn lên bội số của 7, tối thiểu 14 ngày |
| Tiêu chí thành công | Sinh từ MDE thực tế, ví dụ: B tăng ít nhất 4,9 điểm % (48,5% → ≥ 53,4%), có ý nghĩa thống kê, không chỉ số bảo vệ nào xấu đi |
| Nhóm mục tiêu | "Phiên đã đến bước {from}" kèm thiết bị chiếm đa số |

Chỉ số phụ và chỉ số bảo vệ khác nhau theo bước:

| Bước đích | Chỉ số bảo vệ |
|---|---|
| `view_product` | Tỷ lệ thoát ngay trang đầu, tỷ lệ vào cửa hàng → đặt hàng |
| `add_to_cart` | Tỷ lệ xoá khỏi giỏ (`remove_from_cart`), tỷ lệ vào cửa hàng → đặt hàng, AOV |
| `begin_checkout` | Tỷ lệ huỷ đơn, tỷ lệ lỗi thanh toán |
| `purchase` | Tỷ lệ huỷ đơn, AOV, tỷ lệ hoàn/đổi |

## Gemini (`backend/app/llm.py`)

- Chọn backend theo `LLM_PROVIDER`, rồi `AI_INSIGHT_PROVIDER`, giá trị `gemini | ollama | none`. Nếu không đặt, hệ thống tự chọn Gemini khi có `GEMINI_API_KEY`.
- Gọi `models/{GEMINI_MODEL}:generateContent`, key gửi trong header `x-goog-api-key`.
  - Structured output dùng `generationConfig.responseJsonSchema = OUTPUT_SCHEMA`.
  - Model cũ trả 400 thì thử lại một lần với `responseSchema` dạng OpenAPI.
  - Lỗi 429/500/503 được thử lại (`GEMINI_RETRIES`, mặc định 2).
- **Kiểm tra số liệu:** mọi số trong câu chữ do model viết được đối chiếu với các số trong ngữ cảnh và kết quả đã tính.
  - Chấp nhận dạng % hoặc thập phân, `1.234`, `33,5` và sai số làm tròn.
  - Câu nào chứa số không khớp thì bị bỏ, và log ghi `llm_numeric_mismatch` (chỉ số lượng, không có nội dung).
  - Trường bị bỏ hết thì dùng câu rule-based.
- **Cache 10 phút** theo `(days, step, mde, exclude_demo, provider, model, hash(context))`. Kết quả fallback do LLM lỗi không được cache, để lần sau còn thử lại.

## Kiểm tra

```powershell
docker compose exec api python -m scripts.check_ai_rag
```

Lệnh trên chạy offline, không gọi mạng. Nó kiểm tra:
- MDE, cỡ mẫu, thời gian;
- kiểm tra số liệu;
- structured schema, header key, prompt không chứa dữ liệu cá nhân;
- cache;
- retry 503 và fallback schema 400;
- key sai hoặc output hỏng quay về rule-based;
- phát hiện phiên đảo thứ tự và loại dữ liệu demo.

```powershell
docker compose exec api python -m scripts.test_llm
```

Lệnh này gọi Gemini thật một lần và báo lỗi nếu kết quả rơi về rule-based.

Sinh lại dữ liệu demo có timestamp đúng thứ tự (chỉ xoá bản ghi do script tạo):

```powershell
docker compose exec api python -m scripts.generate_events --reset
```
