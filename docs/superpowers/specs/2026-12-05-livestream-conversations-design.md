# Tab "Hội thoại" cho màn hình điều hành — Thiết kế (đợt 1)

Ngày: 2026-12-05 · Đã duyệt trong hội thoại (shop ~2 nhân viên trực cùng lúc → chưa cần gán người phụ trách).

## Vấn đề
Màn hình điều hành lấy bình luận làm trung tâm. Hội thoại (`discuss.channel` loại `livestream`, một kênh cho mỗi khách) chỉ mở được bằng cách bấm vào bình luận. Hệ quả:
1. Khách nhắn thẳng vào Page/Instagram mà chưa bình luận → tin nằm trong Odoo nhưng không ai thấy.
2. Nhân viên đang xử lý khách B, khách A trả lời → không có dấu hiệu nào, dễ sót đơn khi live đông.

## Giải pháp
Cột trái có 2 tab: **Bình luận** (như cũ, là màn hình chính khi live) và **Hội thoại (n)** (n = số hội thoại chưa đọc).

### Tab Hội thoại
- Danh sách khách có hội thoại, sắp theo tin nhắn mới nhất (cả hai chiều), tối đa 100, trong 7 ngày gần nhất.
- Mỗi dòng: avatar/chữ cái, tên, badge FB/IG, trích tin cuối (≤ 80 ký tự; tin của shop có tiền tố "Bạn: "), giờ, chấm chưa đọc, trạng thái cửa sổ 24 giờ.
- Bộ lọc: **Tất cả / Chưa đọc / Chưa có đơn / Sắp hết 24h**.
  - Chưa đọc: có tin khách đến sau lần cuối *bất kỳ* nhân viên nào xem (chung cho cả nhóm).
  - Chưa có đơn: kênh không có `sale.order` nào (trạng thái khác `cancel`).
  - Sắp hết 24h: cửa sổ đang mở và hết hạn trong vòng **6 giờ**.
- Chế độ "Tất cả nguồn": mọi tài khoản. Chế độ một phiên: chỉ tài khoản của phiên đó.
- Bấm vào → khung chat giữa mở kênh của khách; khung đơn bên phải:
  - khách có bình luận → như bấm bình luận mới nhất của khách (điền sẵn dòng từ mã tag);
  - khách chỉ nhắn tin → khung đơn theo khách (không có tag, tìm sản phẩm thủ công), tạo đơn và yêu cầu cọc như thường.
- Mở hội thoại = đánh dấu đã xem (cho cả nhóm). Tin khách mới đến trong lúc hội thoại đang mở cũng được đánh dấu đã xem.

### Tab Bình luận
- Bình luận của khách đang có hội thoại chưa đọc hiện biểu tượng 💬 "khách vừa nhắn".

### Realtime
- Bus `livestream/conversation` mỗi khi: khách nhắn đến, nhân viên gửi tin, hội thoại được đánh dấu đã xem. Hai nhân viên thấy cùng trạng thái chưa đọc.

### Đơn từ khách chỉ nhắn tin
- Đơn không có phiên (`livestream_session_id` trống) nhưng có `livestream_channel_id`; vẫn là đơn livestream (`is_livestream`), tài khoản ngân hàng/QR lấy theo tài khoản kết nối của khách.

## Ngoài phạm vi (đợt 2)
Bộ lọc "Chờ cọc", gán người phụ trách, "Của tôi", phân trang danh sách hội thoại, hiển thị tin shop trả lời từ Pancake/hộp thư Meta.
