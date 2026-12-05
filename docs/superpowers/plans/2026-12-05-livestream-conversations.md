# Conversations Tab Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tab "Hội thoại" trong màn hình điều hành: danh sách hội thoại theo khách với chưa đọc/bộ lọc/realtime, mở được cả khách chỉ nhắn tin và tạo đơn cho họ.

**Architecture:** Trạng thái hội thoại lưu trên `discuss.channel` (thời điểm tin cuối, tin khách cuối, lần xem cuối của nhóm). `livestream.customer` có API mở hội thoại và tạo đơn theo khách (bình luận ủy quyền sang). Console trả danh sách hội thoại trong `load()`, có `conversation_panel` và `mark_seen`, và bus `livestream/conversation`.

**Tech Stack:** Odoo 20, OWL 3, bus.

**Spec:** `docs/superpowers/specs/2026-12-05-livestream-conversations-design.md`

## Global Constraints
- Chỉ sửa `individual_addons/livestream_sale` (Facebook/Instagram không đổi: chúng đã gọi `customer._receive_message`).
- Danh sách: tối đa 100 kênh, `livestream_last_message_at` trong 7 ngày, sắp giảm dần. "Sắp hết 24h" = cửa sổ mở và hết hạn ≤ 6 giờ. Trích tin ≤ 80 ký tự, tin shop tiền tố `"You: "` (dịch vi: `"Bạn: "`).
- Chưa đọc = `livestream_last_inbound_at` > `livestream_seen_at` (hoặc chưa từng xem); chung cho cả nhóm.
- Chuỗi giao diện viết tiếng Anh + dịch trong `i18n/vi.po` (gộp, không mất bản dịch cũ).
- Lệnh test: `docker compose run --rm odoo odoo -d odoo20_lstest -u livestream_sale --db-filter='^odoo20_lstest$' --test-enable --test-tags /livestream_sale --stop-after-init --no-http --log-level=test` (dừng cron local trước nếu gặp lỗi serialize trên `ir_cron`).

## Review Focus
1. Tin nhắn của chính nhân viên không được làm hội thoại "chưa đọc". → `test_operator_message_not_unread` (Task 1).
2. Cùng một tin đến hai lần (webhook + cron) không cập nhật/không bắn bus lần hai. → `test_duplicate_inbound_no_second_notify` (Task 1).
3. Khách chỉ nhắn tin: tạo đơn được, QR cọc dùng tài khoản ngân hàng theo tài khoản kết nối của khách. → `test_dm_only_customer_order_has_qr` (Task 2).
4. Nhân viên (nhóm user, không phải manager) dùng được mọi API mới. → `test_operator_user_can_use_conversations` (Task 2).
5. Chế độ một phiên không lẫn hội thoại của tài khoản khác. → `test_load_conversations_scoped_to_session_account` (Task 2).

---

### Task 1: Trạng thái hội thoại trên kênh + bus

**Files:**
- Modify: `livestream_sale/models/discuss_channel.py`, `livestream_sale/models/livestream_customer.py`, `livestream_sale/models/livestream_comment.py` (`_console_format`)
- Test: `livestream_sale/tests/test_conversations_tab.py`

**Interfaces — Produces:**
- `discuss.channel` fields: `livestream_last_message_at` (Datetime, index), `livestream_last_inbound_at` (Datetime), `livestream_seen_at` (Datetime); compute `livestream_unread` (Boolean, không lưu).
- `discuss.channel._livestream_conversation_format() -> dict` keys: `channel_id, customer_id, customer_name, avatar_url, platform, account_id, company_id, last_message_at, preview, unread, window_state, window_expires_at, has_order, latest_comment_id` (datetime dạng chuỗi Odoo; `latest_comment_id` False nếu không có).
- `discuss.channel._livestream_mark_seen()` → set `livestream_seen_at = now`, gửi bus.
- `discuss.channel._livestream_notify_conversation()` → `account._notify_console("livestream/conversation", [format])`.
- `_receive_message` (chỉ khi tin mới): set `last_message_at`, `last_inbound_at`, rồi notify. Tin nhân viên (nhánh `_livestream_deliver` của `_message_post_after_hook`): set `last_message_at`, notify, không đổi `last_inbound_at`.
- `livestream.comment._console_format()` thêm `customer_unread` (bool).

- [ ] **Step 1: Tests (FAIL)** — `test_inbound_marks_unread_and_notifies` (unread True, `last_inbound_at` set, một `_notify_console` với type `livestream/conversation`), `test_operator_message_not_unread` (sau `_livestream_mark_seen`, nhân viên `message_post` → unread False, `last_message_at` mới, preview bắt đầu `"You: "`), `test_duplicate_inbound_no_second_notify`, `test_mark_seen_clears_unread`, `test_comment_format_customer_unread`, `test_has_order_ignores_cancelled`.
- [ ] **Step 2: Chạy → FAIL.**
- [ ] **Step 3: Cài đặt.** `preview` từ `message_ids` mới nhất loại comment (bỏ note), `html2plaintext`, cắt 80.
- [ ] **Step 4: Chạy suite livestream_sale → PASS.**
- [ ] **Step 5: Commit** `feat(livestream_sale): conversation state on livestream channels`.

### Task 2: API console — danh sách, mở hội thoại, đơn theo khách

**Files:**
- Modify: `livestream_sale/models/livestream_console.py`, `livestream_customer.py`, `livestream_comment.py` (`action_create_order` ủy quyền), `sale_order.py` (`_compute_is_livestream` theo phiên **hoặc** kênh; `_livestream_bank_account` fallback `livestream_channel_id.livestream_customer_id.account_id`)
- Test: `livestream_sale/tests/test_conversations_tab.py`

**Interfaces — Consumes:** Task 1 format/mark_seen. **Produces:**
- `livestream.console.load()` thêm `conversations: [format]` (theo Global Constraints; chế độ một phiên lọc `livestream_customer_id.account_id = session.account_id`).
- `livestream.console.conversation_panel(customer_id: int) -> dict`: có bình luận → `order_panel(latest_comment)` + `"customer_id"`; không → cùng shape với `comment: None, tags: [], lines: [], permalink_url: False`, `order` = đơn mới nhất của kênh khác `cancel` (hoặc None), `company_id` = công ty của tài khoản. Mọi panel có thêm `customer_id`, `company_id`.
- `livestream.console.mark_seen(channel_id: int) -> bool`.
- `livestream.customer.action_open_conversation() -> {"channel_id", "conversation"}` (tạo kênh nếu chưa có, thêm user hiện tại, mark seen).
- `livestream.customer.action_create_order(lines, phone, name, street, deposit_amount, comment_id=False) -> order_id`; `livestream.comment.action_create_order` gọi nó với `comment_id=self.id` (giữ nguyên hành vi và thông báo lỗi cũ).
- [ ] **Step 1: Tests (FAIL)** — `test_load_returns_conversations_sorted_and_limited` (kênh cũ > 7 ngày bị loại), `test_load_conversations_scoped_to_session_account`, `test_conversation_panel_with_comment_prefills_tag`, `test_conversation_panel_dm_only`, `test_dm_only_customer_order_has_qr` (đơn `is_livestream`, không có phiên, `_order_format(...)["qr_url"]` có giá trị), `test_comment_order_unchanged` (đơn từ bình luận vẫn có phiên, bình luận `ordered`), `test_operator_user_can_use_conversations` (user chỉ có `group_livestream_user`: load, open, panel, create order, mark_seen).
- [ ] **Step 2–4:** FAIL → cài đặt → PASS (cả suite livestream_sale + livestream_facebook + livestream_instagram vì chung `_receive_message`).
- [ ] **Step 5: Commit** `feat(livestream_sale): conversations API and orders for message-only customers`.

### Task 3: Giao diện

**Files:**
- Create: `livestream_sale/static/src/console/conversation_list.js`
- Modify: `console_model.js`, `console_action.js`, `comment_feed.js`, `order_panel.js`, `console.xml`, `console.scss`

**Interfaces — Consumes:** Task 2 APIs, bus `livestream/conversation`.
- Model state: `leftTab` (`"comments"|"conversations"`), `conversations`, `convFilter` (`"all"|"unread"|"no_order"|"expiring"`), `activeCustomerId`. Getters `filteredConversations`, `unreadCount`. Methods `openConversation(customerId)`, `onConversationNotification(payload)` (upsert + sắp lại; nếu là hội thoại đang mở và unread → gọi `mark_seen`; cập nhật `customer_unread` của bình luận cùng khách), `createOrder` dùng `livestream.customer.action_create_order` khi panel không có comment, `searchProducts` dùng `panel.company_id`.
- Cột trái: 2 nút tab "Comments" / "Conversations (n)"; `ConversationList` có 4 bộ lọc như spec; bình luận có `customer_unread` hiện `fa-commenting` màu nổi. Thẻ hội thoại khác thẻ bình luận (nền nhạt khi chưa đọc, chữ đậm).
- [ ] **Step 1:** Cài đặt; kiểm tra bundle `web.assets_backend` biên dịch (load trang console không lỗi JS, xem log) và `node --check` từng file JS.
- [ ] **Step 2:** Thử tay trên local bằng simulator: tạo bình luận → mở → giả lập khách trả lời khi đang xem khách khác → thấy chấm + số đếm; tab Hội thoại → bộ lọc; khách chỉ nhắn → tạo đơn + gửi yêu cầu cọc.
- [ ] **Step 3: Commit** `feat(livestream_sale): conversations tab in operator console`.

### Task 4: Dịch, README, triển khai
- [ ] vi.po (gộp), README mục "Tab Hội thoại". Toàn bộ test 5 module → PASS. Commit, push, `update.sh` trên tino2, kiểm tra cron/console không lỗi trong log.
