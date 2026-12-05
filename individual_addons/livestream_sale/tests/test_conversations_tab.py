from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from .common import LivestreamCommon

CONV = "livestream/conversation"


@tagged("post_install", "-at_install", "livestream")
class TestConversationState(LivestreamCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Comment = cls.env["livestream.comment"]
        cls.comment = cls.Comment._ingest(cls.session, "c1", "u1", "Nguyen Van A", "69 x2", fields.Datetime.now())
        cls.customer = cls.comment.customer_id
        cls.customer.psid = "psid-1"
        cls.Account = cls.registry["livestream.account"]

    def _channel(self):
        return self.env["discuss.channel"].browse(self.comment.action_open_conversation()["channel_id"])

    def _notifications(self, fn):
        with patch.object(self.Account, "_notify_console", autospec=True) as notify:
            fn()
        return [c.args[2] for c in notify.call_args_list if c.args[1] == CONV]

    def test_inbound_marks_unread_and_notifies(self):
        ch = self._channel()
        sent = self._notifications(lambda: self.customer._receive_message("còn size M không", "mid.1"))
        self.assertTrue(ch.livestream_unread)
        self.assertTrue(ch.livestream_last_inbound_at)
        self.assertEqual(ch.livestream_last_message_at, ch.livestream_last_inbound_at)
        self.assertEqual(len(sent), 1)
        item = sent[0][0]
        self.assertEqual((item["channel_id"], item["customer_id"], item["unread"]), (ch.id, self.customer.id, True))
        self.assertEqual(item["preview"], "còn size M không")
        self.assertEqual(item["latest_comment_id"], self.comment.id)
        self.assertFalse(item["has_order"])

    def test_operator_message_not_unread(self):
        ch = self._channel()
        self.customer._receive_message("alo shop", "mid.2")
        ch._livestream_mark_seen()
        before = ch.livestream_last_inbound_at  # the inbound message opened the 24h window
        sent = self._notifications(
            lambda: ch.message_post(body="Dạ còn ạ", message_type="comment", subtype_xmlid="mail.mt_comment"),
        )
        self.assertFalse(ch.livestream_unread)
        self.assertEqual(ch.livestream_last_inbound_at, before)
        self.assertGreaterEqual(ch.livestream_last_message_at, before)
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0][0]["preview"], "You: Dạ còn ạ")

    def test_internal_note_does_not_change_preview(self):
        ch = self._channel()
        self.customer._receive_message("alo shop", "mid.5")
        ch.message_post(body="ghi chú nội bộ", message_type="comment", subtype_xmlid="mail.mt_note")
        self.assertEqual(ch._livestream_conversation_format()["preview"], "alo shop")

    def test_duplicate_inbound_no_second_notify(self):
        ch = self._channel()
        self.customer._receive_message("alo", "mid.3")
        ch._livestream_mark_seen()
        sent = self._notifications(lambda: self.customer._receive_message("alo", "mid.3"))
        self.assertEqual(sent, [])
        self.assertFalse(ch.livestream_unread)

    def test_mark_seen_clears_unread(self):
        ch = self._channel()
        self.customer._receive_message("alo", "mid.4")
        sent = self._notifications(ch._livestream_mark_seen)
        self.assertFalse(ch.livestream_unread)
        self.assertTrue(ch.livestream_seen_at)
        self.assertEqual(len(sent), 1)
        self.assertFalse(sent[0][0]["unread"])

    def test_preview_truncated_to_80(self):
        ch = self._channel()
        self.customer._receive_message("x" * 120, "mid.6")
        self.assertEqual(len(ch._livestream_conversation_format()["preview"]), 80)

    def test_comment_format_customer_unread(self):
        ch = self._channel()
        self.assertFalse(self.comment._console_format()["customer_unread"])
        self.customer._receive_message("alo", "mid.7")
        self.assertTrue(self.comment._console_format()["customer_unread"])
        ch._livestream_mark_seen()
        self.assertFalse(self.comment._console_format()["customer_unread"])

    def test_has_order_ignores_cancelled(self):
        ch = self._channel()
        order_id = self.comment.action_create_order(
            [{"product_id": self.product_shirt.id, "quantity": 1, "price_unit": 150000}],
            "0901234567", "Nguyen Van A", "", 50000,
        )
        self.assertTrue(ch._livestream_conversation_format()["has_order"])
        self.env["sale.order"].browse(order_id)._action_cancel()
        self.assertFalse(ch._livestream_conversation_format()["has_order"])
