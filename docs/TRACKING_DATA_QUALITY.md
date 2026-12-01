# Purchase và search event: chất lượng dữ liệu

## Purchase event cần nối với đơn

Mỗi `purchase` phải có `properties.order_id` tham chiếu một đơn hiện hữu trong `commerce.orders`. Bộ sinh dữ liệu lịch sử đời cũ có lúc tự tạo UUID `simulated-order:*`/ID mô phỏng mà không tạo đơn tương ứng; một phần khác không ghi `order_id` hoặc `customer_id`. `source` có thể cho biết event được sinh từ kênh demo, nhưng không đủ để chứng minh event thuộc đơn nào.

Không thể khôi phục các liên kết cũ nếu thiếu khóa đối chiếu đáng tin cậy. Không suy đoán bằng cách ghép thời gian gần nhau hay số tiền gần nhau, vì có thể nối nhầm khách/đơn và làm sai doanh thu. Funnel, overview và search-conversion chỉ tính purchase event có đơn tồn tại, chưa bị hủy. Báo cáo `/analytics/data-quality` vẫn đếm riêng event thiếu order ID, order ID không tồn tại và event thiếu customer ID để theo dõi phần backlog.

Từ thời điểm áp dụng kiểm tra mới:

- Pydantic từ chối purchase thiếu `order_id` và search thiếu query rỗng.
- `/track` kiểm tra order ID tồn tại trước khi ghi toàn bộ batch; nếu có purchase trỏ đơn không tồn tại, cả batch bị từ chối, không ghi dở.
- Luồng checkout chỉ ghi purchase sau khi đơn được tạo hoặc thanh toán được xác nhận, và bỏ qua đơn không tồn tại/đã hủy.

## Search event thiếu `query`

Các event cũ thiếu `properties.query` chủ yếu do script sinh dữ liệu/contract cũ chỉ ghi event `search` cùng metadata nguồn/kênh (`social`, `direct`, `email`, `search`). Nguồn traffic không chứa cụm từ khách đã nhập. Vì vậy không thể tái tạo truy vấn chính xác; không điền từ khóa giả vào event lịch sử. Luồng cửa hàng và chatbot hiện ghi truy vấn đã chuẩn hóa; endpoint tracking mới từ chối chuỗi trống. Chỉ dùng truy vấn phục vụ analytics theo chính sách lưu trữ/ẩn danh của dự án.

## Provenance của cohort demo đời cũ

Đã đối chiếu chính xác cohort 100.000 event với namespace UUID và `session_id` tất định của bộ sinh lịch sử. Đúng 100.000 event khớp; thao tác chuẩn hóa chỉ thêm `demo_simulated=true` và `demo_seed=generate_events-legacy-v1` vào JSONB `properties`. Không event nào bị thêm/xóa; không thay đổi ID, timestamp hay payload nghiệp vụ. Tổng vẫn là 116.136 event.

Sau khi gắn nhãn: 115.937 event có nhãn demo (gồm cohort cũ và các bộ demo đã đánh dấu trước đó), 199 event chưa gắn nhãn. 6.794/6.797 purchase thuộc event có nhãn demo; 4.805 event purchase chưa ghép được đơn đều nằm trong dữ liệu có nhãn demo. 3 purchase chưa gắn nhãn đều ghép được đơn, nhưng cỡ mẫu 3 quá nhỏ để suy ra chất lượng tracking sản xuất. 9.754 search thiếu query đều nằm trong demo đã gắn nhãn; 12 search chưa gắn nhãn có query. “Chưa gắn nhãn” không đồng nghĩa chắc chắn là traffic production.

Các số tổng historical vẫn được giữ để minh bạch: link rate chung 29,31% và query thiếu 9.754. Khi đánh giá hoạt động mới, hãy dùng dữ liệu có provenance rõ, tích lũy mẫu đủ lớn, và kiểm tra riêng luồng tracking mới. Không sửa ngược purchase ID/query bị thiếu bằng suy đoán.

## Diễn giải funnel khi mẫu nhỏ

Mỗi bước funnel trả về khoảng Wilson 95% cho tỷ lệ so với bước trước và so với bước đầu. UI đánh dấu funnel là mẫu nhỏ nếu mẫu số dưới 30, số chuyển đổi dưới 10 hoặc số không chuyển đổi dưới 10. Khoảng Wilson là ước lượng mô tả theo giả định phiên độc lập; chưa hiệu chỉnh việc một khách có thể tạo nhiều phiên. Khoảng tin cậy không khắc phục thiên lệch do tracking, cohort giả lập, attribution hoặc khác biệt giữa đơn vị phân bổ và đơn vị đo.

## Gemini cho AI insight (tùy chọn)

Ollama local vẫn là mặc định. Có thể đặt `AI_INSIGHT_PROVIDER=gemini`, `GEMINI_MODEL` và `GEMINI_API_KEY` để insight analytics gọi Gemini; API chỉ gửi context tổng hợp về funnel, cohort, phân khúc, search và chất lượng tracking, không gửi event thô hay danh sách khách hàng. Nếu provider/key không sẵn sàng, câu trả lời rơi về rule-based. Chatbot người mua tiếp tục dùng Ollama local và dữ liệu catalog truy vấn trực tiếp từ PostgreSQL.

## A/B brief

Brief dùng ước lượng cỡ mẫu xấp xỉ cho kiểm định hai tỷ lệ, confidence 95%, power 80%, MDE mục tiêu tối đa 5 điểm phần trăm, thời gian tối thiểu 14 ngày, đơn vị gợi ý visitor/customer ổn định và guardrail vận hành. Đây là kế hoạch thử nghiệm; cần phân bổ ngẫu nhiên thật, kiểm tra sample-ratio mismatch, thời gian/đơn vị đo và các guardrail trước khi diễn giải kết quả. Nếu chọn purchase làm KPI mà event-order link rate dưới 90%, brief báo `blocked`; không nên ra quyết định từ purchase event không đối soát.
