from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.livestream_facebook.models import graph_api

from .common import FacebookCommon


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S+0000")


@tagged("post_install", "-at_install", "livestream")
class TestMetaPoll(FacebookCommon):
    def setUp(self):
        super().setUp()
        now = fields.Datetime.now()
        self.recent, self.old = iso(now - timedelta(minutes=2)), iso(now - timedelta(days=3))
        self.fail_paths = set()
        self.live_status = {"LIVE1": "LIVE"}

    def fake(self, method, path, token, params=None, **kw):
        if path in self.fail_paths:
            raise graph_api.MetaApiError("Facebook: boom", code=1)
        if path == "PAGE1/live_videos":
            return {"data": [{"id": lid, "status": "LIVE"} for lid, st in self.live_status.items() if st == "LIVE"]}
        if path in self.live_status:
            return {"id": path, "status": self.live_status[path]}
        if path == "PAGE1/feed":
            return {"data": [{
                "id": "PAGE1_POST9", "status_type": "added_photos", "updated_time": self.recent,
                "comments": {"data": [
                    {"id": "POST9_C2", "message": "69 x2", "created_time": self.recent,
                     "from": {"id": "FBU2", "name": "Lan"}},
                    {"id": "POST9_C3", "message": "cảm ơn bạn", "created_time": self.recent,
                     "from": {"id": "PAGE1", "name": "Shop"}},
                    {"id": "POST9_C1", "message": "cũ", "created_time": self.old,
                     "from": {"id": "FBU1", "name": "Old"}},
                ]},
            }]}
        if path == "PAGE1_POST9":
            return {"message": "Váy hoa mới về", "permalink_url": "https://facebook.com/PAGE1/posts/POST9"}
        if path == "PAGE1/conversations":
            return {"data": [{
                "id": "t_1", "updated_time": self.recent,
                "messages": {"data": [  # newest first, like the Graph API
                    {"id": "m_shop", "message": "dạ", "created_time": self.recent, "from": {"id": "PAGE1"}},
                    {"id": "m_cust", "message": "shop ơi còn size M?", "created_time": self.recent,
                     "from": {"id": "PSID9", "name": "Hoa"},
                     "attachments": {"data": [{"image_data": {"url": "https://cdn.example/x.jpg"}}]}},
                    {"id": "m_old", "message": "cũ", "created_time": self.old, "from": {"id": "PSID9"}},
                ]},
            }]}
        if path == "PSID9":
            return {"name": "Hoa"}
        return {}

    def _poll(self):
        with patch.object(graph_api, "_request", side_effect=self.fake) as req, \
                patch("requests.get") as download:
            download.return_value.content = b"img"
            self.env["livestream.account"]._meta_cron_poll()
        return req

    def _post_session(self):
        return self.env["livestream.session"].search([("account_id", "=", self.fb.id), ("source_type", "=", "post")])

    def test_poll_ingests_recent_post_comments_once(self):
        self._poll()
        self._poll()  # second run: no duplicates
        post = self._post_session()
        self.assertEqual((post.name, post.external_post_id, post.state), ("Váy hoa mới về", "PAGE1_POST9", "live"))
        comments = self.Comment.search([("session_id", "=", post.id)])
        self.assertEqual(comments.mapped("external_id"), ["POST9_C2"])  # page's own and old ones skipped
        self.assertEqual((comments.customer_id.name, comments.quantity), ("Lan", 2))
        self.assertTrue(self.fb.meta_polled_at)

    def test_poll_ingests_messenger_messages(self):
        self._poll()
        self._poll()
        Message = self.env["mail.message"]
        self.assertEqual(len(Message.search([("livestream_external_id", "=", "m_cust")])), 1)
        self.assertFalse(Message.search([("livestream_external_id", "in", ["m_shop", "m_old"])]))
        customer = self.env["livestream.customer"].search([("account_id", "=", self.fb.id), ("psid", "=", "PSID9")])
        self.assertEqual(customer.name, "Hoa")
        msg = Message.search([("livestream_external_id", "=", "m_cust")])
        self.assertEqual(len(msg.attachment_ids), 1)

    def test_poll_discovers_and_ends_lives(self):
        self.live_status = {"LIVE1": "VOD", "LIVE2": "LIVE"}
        self._poll()
        sessions = self.env["livestream.session"].search([("account_id", "=", self.fb.id), ("source_type", "=", "live")])
        state = {s.external_video_id: s.state for s in sessions}
        self.assertEqual(state, {"LIVE1": "ended", "LIVE2": "live"})

    def test_poll_section_failure_keeps_others(self):
        self.fail_paths = {"PAGE1/feed"}
        with mute_logger("odoo.addons.livestream_facebook.models.meta_poll"):
            self._poll()
        self.assertFalse(self._post_session())
        self.assertTrue(self.env["mail.message"].search([("livestream_external_id", "=", "m_cust")]))

    def test_poll_skips_invalid_token_and_uses_watermark(self):
        self.fb.token_state = "invalid"
        self.assertFalse(self._poll().called)
        self.fb.token_state = "valid"
        self.fb.meta_polled_at = fields.Datetime.now() - timedelta(days=5)
        self.old = iso(fields.Datetime.now() - timedelta(days=4))  # after the watermark: now picked up
        self._poll()
        self.assertEqual(
            sorted(self.Comment.search([("session_id", "=", self._post_session().id)]).mapped("external_id")),
            ["POST9_C1", "POST9_C2"],
        )
