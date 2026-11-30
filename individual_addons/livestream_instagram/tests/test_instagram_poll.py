from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged

from odoo.addons.livestream_facebook.models import graph_api

from .common import InstagramCommon


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S+0000")


@tagged("post_install", "-at_install", "livestream")
class TestInstagramPoll(InstagramCommon):
    def fake(self, method, path, token, params=None, **kw):
        recent = iso(fields.Datetime.now() - timedelta(minutes=1))
        old = iso(fields.Datetime.now() - timedelta(days=3))
        if path == "IG1/media":
            return {"data": [
                {"id": "M1", "media_product_type": "FEED", "comments": {"data": [
                    {"id": "IGC1", "text": "69", "timestamp": recent, "from": {"id": "U1", "username": "mai"}},
                    {"id": "IGC2", "text": "cảm ơn", "timestamp": recent, "from": {"id": "IG1", "username": "shop"}},
                    {"id": "IGC0", "text": "cũ", "timestamp": old, "from": {"id": "U0", "username": "old"}},
                ]}},
                {"id": "M2", "media_product_type": "LIVE", "comments": {"data": [
                    {"id": "IGC9", "text": "live", "timestamp": recent, "from": {"id": "U9", "username": "z"}},
                ]}},
            ]}
        if path == "M1":
            return {"caption": "Nước hoa mới", "permalink": "https://instagram.com/p/M1"}
        if path == "PAGE1/conversations":
            self.assertEqual((params or {}).get("platform"), "instagram")
            return {"data": [{"id": "t", "updated_time": recent, "messages": {"data": [
                {"id": "igm_shop", "message": "dạ", "created_time": recent, "from": {"id": "IG1", "username": "shop"}},
                {"id": "igm_1", "message": "còn hàng không", "created_time": recent,
                 "from": {"id": "U1", "username": "mai"}},
            ]}}]}
        return {}

    def _poll(self):
        with patch.object(graph_api, "_request", side_effect=self.fake):
            self.env["livestream.account"]._meta_cron_poll()

    def test_poll_post_comments_and_direct(self):
        self._poll()
        self._poll()
        sessions = self.env["livestream.session"].search([("account_id", "=", self.ig.id)])
        self.assertEqual(sessions.mapped("external_post_id"), ["M1"])  # live media left to the live cron
        self.assertEqual((sessions.name, sessions.source_type), ("Nước hoa mới", "post"))
        comments = self.Comment.search([("session_id", "=", sessions.id)])
        self.assertEqual(comments.mapped("external_id"), ["IGC1"])
        Message = self.env["mail.message"]
        self.assertEqual(len(Message.search([("livestream_external_id", "=", "igm_1")])), 1)
        self.assertFalse(Message.search([("livestream_external_id", "=", "igm_shop")]))
        # the commenter and the Direct sender (same IGSID) are one customer
        self.assertEqual(len(self.Customer.search([("account_id", "=", self.ig.id), ("external_user_id", "=", "U1")])), 1)
