from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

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

    def test_preview_customer_message_after_partner_change(self):
        ch = self._channel()
        self.customer._receive_message("em lấy 2 cái", "mid.8")
        # creating the order matches an existing contact by phone: the customer's partner changes
        self.customer.partner_id = self.env["res.partner"].create({"name": "Khach cu", "phone": "0900000000"})
        self.assertEqual(ch._livestream_conversation_format()["preview"], "em lấy 2 cái")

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


@tagged("post_install", "-at_install", "livestream")
class TestConversationsConsole(LivestreamCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Console = cls.env["livestream.console"]
        cls.comment = cls.env["livestream.comment"]._ingest(
            cls.session, "c1", "u1", "Nguyen Van A", "69 x2", fields.Datetime.now(),
        )
        cls.commenter = cls.comment.customer_id
        cls.commenter.psid = "psid-a"
        # a customer who only wrote to the Page (never commented)
        cls.dm = cls.env["livestream.customer"].create({
            "account_id": cls.ls_account.id, "external_user_id": "psid:psid-b", "psid": "psid-b", "name": "Tran Thi B",
        })
        cls.other_account = cls.env["livestream.account"].create({
            "name": "Other shop", "platform": "simulator", "external_id": "page-2",
            "payment_provider_id": cls.provider.id,
        })
        cls.other = cls.env["livestream.customer"].create({
            "account_id": cls.other_account.id, "external_user_id": "psid:psid-c", "psid": "psid-c", "name": "Le Van C",
        })
        cls.assistant = new_test_user(
            cls.env, login="ls_conv_assistant", groups="livestream_sale.group_livestream_user",
            company_id=cls.company_data["company"].id,
        )

    def _ids(self, data):
        return [c["customer_id"] for c in data["conversations"]]

    def test_load_returns_conversations_sorted_and_limited(self):
        now = fields.Datetime.now()
        self.commenter._receive_message("alo", "m.a")
        self.dm._receive_message("shop ơi", "m.b")
        self.other._receive_message("hello", "m.c")
        self.commenter.channel_id.livestream_last_message_at = now - timedelta(hours=1)
        self.other.channel_id.livestream_last_message_at = now - timedelta(days=8)  # too old
        self.assertEqual(self._ids(self.Console.load("all")), [self.dm.id, self.commenter.id])

    def test_load_conversations_scoped_to_session_account(self):
        self.commenter._receive_message("alo", "m.a")
        self.other._receive_message("hello", "m.c")
        self.assertEqual(self._ids(self.Console.load(self.session.id)), [self.commenter.id])
        self.assertEqual(
            sorted(self._ids(self.Console.load("all"))), sorted([self.commenter.id, self.other.id]),
        )

    def test_conversation_panel_with_comment_prefills_tag(self):
        panel = self.Console.conversation_panel(self.commenter.id)
        self.assertEqual(panel["comment"]["id"], self.comment.id)
        self.assertEqual(panel["lines"][0]["quantity"], 2)
        self.assertEqual((panel["customer_id"], panel["company_id"]), (self.commenter.id, self.ls_account.company_id.id))

    def test_conversation_panel_dm_only(self):
        self.dm._receive_message("shop ơi", "m.b")
        panel = self.Console.conversation_panel(self.dm.id)
        self.assertIsNone(panel["comment"])
        self.assertEqual((panel["tags"], panel["lines"], panel["order"]), ([], [], None))
        self.assertEqual(panel["channel"]["id"], self.dm.channel_id.id)
        self.assertEqual(panel["channel"]["window_state"], "open")
        self.assertEqual(panel["customer"]["name"], "Tran Thi B")
        self.assertEqual(panel["company_id"], self.ls_account.company_id.id)

    def test_dm_only_customer_order_has_qr(self):
        self.dm._receive_message("shop ơi", "m.b")
        order = self.env["sale.order"].browse(self.dm.action_create_order(
            [{"product_id": self.product_shirt.id, "quantity": 1, "price_unit": 150000}],
            "0987654321", "Tran Thi B", "HCM", 50000,
        ))
        self.assertFalse(order.livestream_session_id)
        self.assertEqual(order.livestream_channel_id, self.dm.channel_id)
        self.assertTrue(order.is_livestream)
        self.assertEqual(order.company_id, self.ls_account.company_id)
        panel = self.Console.conversation_panel(self.dm.id)
        self.assertEqual(panel["order"]["id"], order.id)
        self.assertTrue(panel["order"]["qr_url"].startswith("data:image/png;base64,"))

    def test_comment_order_unchanged(self):
        order = self.env["sale.order"].browse(self.comment.action_create_order(
            [{"product_id": self.product_shirt.id, "quantity": 2, "price_unit": 150000}],
            "0912345678", "Nguyen Van A", "HN", 100000,
        ))
        self.assertEqual(order.livestream_session_id, self.session)
        self.assertEqual((self.comment.state, self.comment.sale_order_id), ("ordered", order))
        with self.assertRaises(UserError):
            self.comment.action_create_order(
                [{"product_id": self.product_shirt.id, "quantity": 1, "price_unit": 150000}],
                "0912345678", "Nguyen Van A", "HN", 100000,
            )

    def test_open_conversation_marks_seen(self):
        self.dm._receive_message("shop ơi", "m.b")
        res = self.dm.action_open_conversation()
        self.assertEqual(res["channel_id"], self.dm.channel_id.id)
        self.assertFalse(res["conversation"]["unread"])
        self.assertIn(self.env.user.partner_id, self.dm.channel_id.channel_member_ids.partner_id)

    def test_mark_seen(self):
        self.dm._receive_message("shop ơi", "m.b")
        self.assertTrue(self.Console.mark_seen(self.dm.channel_id.id))
        self.assertFalse(self.dm.channel_id.livestream_unread)

    def test_operator_user_can_use_conversations(self):
        self.dm._receive_message("shop ơi", "m.b")
        Console = self.Console.with_user(self.assistant)
        self.assertIn(self.dm.id, self._ids(Console.load("all")))
        self.assertTrue(Console.mark_seen(self.dm.channel_id.id))
        self.dm.with_user(self.assistant).action_open_conversation()
        self.assertTrue(Console.conversation_panel(self.dm.id)["channel"])
        order_id = self.dm.with_user(self.assistant).action_create_order(
            [{"product_id": self.product_shirt.id, "quantity": 1, "price_unit": 150000}],
            "0987654321", "Tran Thi B", "HCM", 50000,
        )
        self.assertEqual(Console.conversation_panel(self.dm.id)["order"]["id"], order_id)
