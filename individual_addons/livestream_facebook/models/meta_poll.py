"""Polling of the Graph API: picks up lives, post comments and messages without webhooks.

Webhooks only deliver real events once the Meta app is published; until then this cron
(every minute) keeps the console fed. Everything goes through the webhook handlers, so
items already received by a webhook are skipped (idempotent by external id).
"""
import logging
from datetime import timedelta

from odoo import api, fields, models

from . import graph_api

_logger = logging.getLogger(__name__)

FIRST_LOOKBACK = timedelta(hours=24)  # first poll of an account
OVERLAP = timedelta(minutes=5)  # re-read a little before the last poll: Graph timestamps lag
POSTS_LIMIT = 15
CONVERSATIONS_LIMIT = 15
COMMENT_FIELDS = "id,message,created_time,from{id,name}"
MESSAGE_FIELDS = "id,message,created_time,from,attachments"


def conversation_attachments(row):
    """Conversation API attachments -> the webhook `message.attachments` shape."""
    out = []
    for att in (row.get("attachments") or {}).get("data", []):
        url = (att.get("image_data") or {}).get("url")
        if url:
            out.append({"type": "image", "payload": {"url": url}})
    return out


class LivestreamAccount(models.Model):
    _inherit = "livestream.account"

    meta_polled_at = fields.Datetime(
        "Last Graph API poll", copy=False, readonly=True,
        help="Comments and messages newer than this (minus a small overlap) are fetched on the next poll.",
    )

    @api.model
    def _meta_cron_poll(self):
        accounts = self.sudo().search([
            ("platform", "in", ("facebook", "instagram")),
            ("external_id", "!=", False),
            ("token_state", "!=", "invalid"),
        ]).filtered("access_token")
        for account in accounts:
            started = fields.Datetime.now()
            since = account.meta_polled_at - OVERLAP if account.meta_polled_at else started - FIRST_LOOKBACK
            try:
                with self.env.cr.savepoint():
                    account._meta_poll(since)
                    account.meta_polled_at = started
            except Exception as e:  # noqa: BLE001 - one account must not stop the others
                _logger.warning("Graph API poll failed for account %s: %s", account.id, e)

    def _meta_poll(self, since):
        """Fetch what happened on this account since `since` (naive UTC). Extended per platform."""
        self.ensure_one()
        if self.platform == "facebook":
            self._meta_poll_section("lives", self._fb_poll_lives)
            self._meta_poll_section("post comments", self._fb_poll_posts, since)
            self._meta_poll_section("messages", self._fb_poll_conversations, since)

    def _meta_poll_section(self, label, method, *args):
        try:
            with self.env.cr.savepoint():
                method(*args)
        except Exception as e:  # noqa: BLE001 - e.g. a permission missing for one edge only
            # (#10)/(#200): feature not approved for this app yet -> expected every minute, keep logs quiet
            level = logging.INFO if getattr(e, "code", None) in (10, 200) else logging.WARNING
            _logger.log(level, "Graph API poll of %s failed for account %s: %s", label, self.id, e)

    @staticmethod
    def _meta_is_new(value, since):
        return graph_api.parse_time(value) >= since

    def _meta_each(self, rows, handler):
        """Run `handler(row)` per row in its own savepoint: a webhook may store the same item meanwhile."""
        for row in rows:
            try:
                with self.env.cr.savepoint():
                    handler(row)
            except Exception as e:  # noqa: BLE001
                _logger.info("Skipped polled item %s: %s", row.get("id"), e)

    # ------------------------------------------------------------------
    # Facebook
    # ------------------------------------------------------------------
    def _fb_poll_lives(self):
        Session = self.env["livestream.session"].sudo()
        token = self._fb_token()
        res = graph_api._request("GET", f"{self.external_id}/live_videos", token, params={
            "broadcast_status": '["LIVE"]', "fields": "id,status,title,video{id},creation_time", "limit": 10,
        })
        live_ids = []
        for live in res.get("data", []):
            live_ids.append(live["id"])
            Session._fb_upsert_live(self, live)
        # lives that stopped while no webhook could tell us
        running = Session.search([
            ("account_id", "=", self.id), ("source_type", "=", "live"), ("state", "=", "live"),
            ("external_video_id", "!=", False), ("external_video_id", "not in", live_ids),
        ])
        for session in running:
            info = graph_api._request("GET", session.external_video_id, token, params={"fields": "id,status"})
            if info.get("status"):
                Session._fb_upsert_live(self, {**info, "id": session.external_video_id})

    def _fb_poll_posts(self, since):
        res = graph_api._request("GET", f"{self.external_id}/feed", self._fb_token(), params={
            "fields": "id,status_type,updated_time,"
                      f"comments.filter(stream).order(reverse_chronological).limit(50){{{COMMENT_FIELDS}}}",
            "limit": POSTS_LIMIT,
        })
        Event = self.env["livestream.webhook.event"].sudo()
        for post in res.get("data", []):
            if post.get("updated_time") and not self._meta_is_new(post["updated_time"], since):
                continue
            rows = [
                c for c in reversed((post.get("comments") or {}).get("data", []))
                if self._meta_is_new(c.get("created_time"), since)
            ]
            self._meta_each(rows, lambda c, post=post: Event._fb_feed(self, {
                "item": "comment", "verb": "add",
                "comment_id": c["id"], "post_id": post["id"],
                "from": c.get("from") or {}, "message": c.get("message", ""),
                "created_time": c.get("created_time"),
                "post": {"status_type": post.get("status_type")},
            }))

    def _meta_conversations(self, page_id, since, platform=None):
        params = {
            "fields": f"id,updated_time,messages.limit(20){{{MESSAGE_FIELDS}}}",
            "limit": CONVERSATIONS_LIMIT,
        }
        if platform:
            params["platform"] = platform
        res = graph_api._request("GET", f"{page_id}/conversations", self._fb_token(), params=params)
        for conv in res.get("data", []):
            if conv.get("updated_time") and not self._meta_is_new(conv["updated_time"], since):
                continue
            for row in reversed((conv.get("messages") or {}).get("data", [])):  # oldest first
                sender = (row.get("from") or {}).get("id")
                if sender and sender != self.external_id and self._meta_is_new(row.get("created_time"), since):
                    yield sender, row

    def _fb_poll_conversations(self, since):
        Event = self.env["livestream.webhook.event"].sudo()
        rows = [{**row, "_sender": sender} for sender, row in self._meta_conversations(self.external_id, since)]
        self._meta_each(rows, lambda row: Event._fb_message(self, row["_sender"], {
            "mid": row["id"], "text": row.get("message") or "", "attachments": conversation_attachments(row),
        }))
