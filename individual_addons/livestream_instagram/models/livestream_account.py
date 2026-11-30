from odoo import fields, models
from odoo.exceptions import UserError

from odoo.addons.livestream_facebook.models import graph_api
from odoo.addons.livestream_facebook.models.meta_poll import conversation_attachments

from . import ig_api


class LivestreamAccount(models.Model):
    _inherit = "livestream.account"

    platform = fields.Selection(selection_add=[("instagram", "Instagram")], ondelete={"instagram": "cascade"})
    fb_page_id = fields.Char(
        "Linked Facebook Page ID",
        help="Instagram via Facebook Login: messages and private replies go through the linked Page.",
    )
    ig_webhook_url = fields.Char(compute="_compute_ig_webhook_url")

    def _compute_ig_webhook_url(self):
        url = f"{self.get_base_url()}/livestream/instagram/webhook"
        for account in self:
            account.ig_webhook_url = url if account.platform == "instagram" else False

    def _livestream_private_reply(self, comment, body, attachments):
        if self.platform != "instagram":
            return super()._livestream_private_reply(comment, body, attachments)
        if comment.session_id.source_type == "live" and comment.session_id.state != "live":
            raise UserError(self.env._(
                "Instagram only allows private replies during the live broadcast; this live has ended.",
            ))
        parts = ig_api.split_utf8(body)
        if len(parts) > 1:
            raise UserError(self.env._(
                "An Instagram private reply is limited to %s bytes: shorten this first message.", ig_api.TEXT_LIMIT,
            ))
        if not parts:
            raise UserError(self.env._("An Instagram private reply can only carry text."))
        res = ig_api.send_text(self._fb_token(), self.fb_page_id, {"comment_id": comment.external_id}, parts[0])
        return res.get("recipient_id")

    def _livestream_send_message(self, customer, body, attachments):
        if self.platform != "instagram":
            return super()._livestream_send_message(customer, body, attachments)
        if not customer.psid or customer.channel_id.livestream_window_state != "open":
            raise UserError(self.env._(
                "The 24h Instagram window is closed: wait for %s to write to the shop.", customer.name,
            ))
        token = self._fb_token()
        for part in ig_api.split_utf8(body):
            ig_api.send_text(token, self.fb_page_id, {"id": customer.psid}, part, "RESPONSE")
        for att in attachments:
            if not (att.mimetype or "").startswith("image/"):
                continue
            try:
                ig_api.send_image(token, self.fb_page_id, customer.psid, att.name, att.raw, att.mimetype)
            except Exception as e:  # noqa: BLE001 - the text already reached the customer: never roll it back
                customer.channel_id.sudo().message_post(
                    body=self.env._("Image %(name)s was not delivered to Instagram: %(error)s", name=att.name, error=e),
                    message_type="comment", subtype_xmlid="mail.mt_note",
                )

    def action_fb_subscribe(self):
        instagram = self.filtered(lambda a: a.platform == "instagram")
        for account in instagram:
            graph_api._request("POST", f"{account.fb_page_id}/subscribed_apps", account._fb_token(), params={
                "subscribed_fields": "messages",
            })
        return super(LivestreamAccount, self - instagram).action_fb_subscribe()


class LivestreamAccountPoll(models.Model):
    _inherit = "livestream.account"

    def _meta_poll(self, since):
        super()._meta_poll(since)
        if self.platform == "instagram":
            # lives are discovered by the Instagram live cron (live_media)
            self._meta_poll_section("post comments", self._ig_poll_media, since)
            if self.fb_page_id:
                self._meta_poll_section("Direct messages", self._ig_poll_conversations, since)

    def _ig_poll_media(self, since):
        res = graph_api._request("GET", f"{self.external_id}/media", self._fb_token(), params={
            "fields": "id,media_product_type,comments.limit(50){id,text,timestamp,from{id,username}}",
            "limit": 15,
        })
        Event = self.env["livestream.webhook.event"].sudo()
        for media in res.get("data", []):
            if (media.get("media_product_type") or "").upper() == "LIVE":
                continue
            rows = sorted(
                (c for c in (media.get("comments") or {}).get("data", [])
                 if self._meta_is_new(c.get("timestamp"), since)),
                key=lambda c: c.get("timestamp") or "",
            )
            self._meta_each(rows, lambda c, media=media: Event._ig_post_comment(self, {
                "id": c["id"], "from": c.get("from") or {}, "text": c.get("text", ""),
                "media": {"id": media["id"], "media_product_type": media.get("media_product_type")},
            }, c.get("timestamp")))

    def _ig_poll_conversations(self, since):
        Event = self.env["livestream.webhook.event"].sudo()
        rows = [
            {**row, "_sender": sender}
            for sender, row in self._meta_conversations(self.fb_page_id, since, platform="instagram")
        ]
        self._meta_each(rows, lambda row: Event._ig_event(self, {
            "sender": {"id": row["_sender"]},
            "message": {"mid": row["id"], "text": row.get("message") or "",
                        "attachments": conversation_attachments(row)},
        }))
