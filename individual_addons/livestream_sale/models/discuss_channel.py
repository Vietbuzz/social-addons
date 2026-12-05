from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

from odoo.addons.mail.tools.discuss import Store

WINDOW = timedelta(hours=24)


def is_livestream_channel(channel):
    return channel.channel_type == "livestream"


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    channel_type = fields.Selection(
        selection_add=[("livestream", "Livestream")], ondelete={"livestream": "cascade"},
    )
    livestream_customer_id = fields.Many2one("livestream.customer", index="btree_not_null", ondelete="cascade")
    livestream_origin_comment_id = fields.Many2one("livestream.comment", ondelete="set null")
    livestream_window_expires_at = fields.Datetime("Messaging Window Ends")
    livestream_window_state = fields.Selection(
        [("waiting", "Waiting for customer"), ("open", "Open"), ("closed", "Closed")],
        compute="_compute_livestream_window_state",
    )
    # conversation list of the console ("Conversations" tab)
    livestream_last_message_at = fields.Datetime("Last Message", index="btree_not_null", copy=False)
    livestream_last_inbound_at = fields.Datetime("Last Customer Message", copy=False)
    # unread is tracked by message id: Datetime fields only keep whole seconds
    livestream_last_inbound_message_id = fields.Integer(copy=False)
    livestream_seen_message_id = fields.Integer(copy=False)
    livestream_seen_at = fields.Datetime("Seen by Team", copy=False)
    livestream_unread = fields.Boolean(compute="_compute_livestream_unread")

    @api.depends("livestream_window_expires_at", "livestream_customer_id.psid")
    def _compute_livestream_window_state(self):
        now = fields.Datetime.now()
        for channel in self:
            if channel.livestream_window_expires_at and channel.livestream_window_expires_at > now:
                channel.livestream_window_state = "open"
            elif not channel.livestream_customer_id.psid:
                channel.livestream_window_state = "waiting"
            else:
                channel.livestream_window_state = "closed"

    @api.depends("livestream_last_inbound_message_id", "livestream_seen_message_id")
    def _compute_livestream_unread(self):
        for channel in self:
            channel.livestream_unread = channel.livestream_last_inbound_message_id > channel.livestream_seen_message_id

    PREVIEW_LENGTH = 80

    def _livestream_preview(self):
        self.ensure_one()
        message = self.env["mail.message"].sudo().search([
            ("model", "=", "discuss.channel"), ("res_id", "=", self.id),
            ("message_type", "=", "comment"), ("subtype_id", "=", self.env.ref("mail.mt_comment").id),
        ], order="id desc", limit=1)
        if not message:
            return ""
        text = " ".join(html2plaintext(message.body or "").split())
        if not message.livestream_external_id:  # only customer messages carry the platform's message id
            text = self.env._("You: %s", text)
        return text[:self.PREVIEW_LENGTH]

    def _livestream_conversation_format(self):
        self.ensure_one()
        customer = self.livestream_customer_id.sudo()
        latest_comment = self.env["livestream.comment"].sudo().search(
            [("customer_id", "=", customer.id)], order="id desc", limit=1,
        )
        return {
            "channel_id": self.id,
            "customer_id": customer.id,
            "customer_name": customer.name,
            "avatar_url": customer.avatar_url or False,
            "platform": customer.account_id.platform,
            "account_id": customer.account_id.id,
            "company_id": customer.company_id.id,
            "last_message_at": fields.Datetime.to_string(self.livestream_last_message_at),
            "preview": self._livestream_preview(),
            "unread": self.livestream_unread,
            "window_state": self.livestream_window_state,
            "window_expires_at": fields.Datetime.to_string(self.livestream_window_expires_at),
            "has_order": bool(self.env["sale.order"].sudo().search_count(
                [("livestream_channel_id", "=", self.id), ("state", "!=", "cancel")], limit=1,
            )),
            "latest_comment_id": latest_comment.id,
        }

    def _livestream_notify_conversation(self):
        for channel in self:
            channel.livestream_customer_id.sudo().account_id._notify_console(
                "livestream/conversation", [channel._livestream_conversation_format()],
            )

    def _livestream_mark_seen(self):
        """Team-wide "read". Silent when nothing was unread (opening a comment must not ping every console)."""
        unread = self.sudo().filtered("livestream_unread")
        for channel in unread:
            channel.write({
                "livestream_seen_at": fields.Datetime.now(),
                "livestream_seen_message_id": channel.livestream_last_inbound_message_id,
            })
        unread._livestream_notify_conversation()
        return True

    @api.model
    def _livestream_backfill_conversation_state(self):
        """Fill the conversation-list fields of channels created before they existed (history counts as read)."""
        self.env.flush_all()  # raw SQL below must see pending ORM writes
        self.env.cr.execute("""
            WITH last_msg AS (
                SELECT m.res_id, MAX(m.date) AS last_at
                  FROM mail_message m
                 WHERE m.model = 'discuss.channel' AND m.message_type = 'comment' AND m.subtype_id = %(comment)s
                 GROUP BY m.res_id
            ), last_in AS (
                SELECT DISTINCT ON (m.res_id) m.res_id, m.id, m.date
                  FROM mail_message m
                 WHERE m.model = 'discuss.channel' AND m.livestream_external_id IS NOT NULL
                 ORDER BY m.res_id, m.id DESC
            )
            UPDATE discuss_channel c
               SET livestream_last_message_at = last_msg.last_at,
                   livestream_last_inbound_at = last_in.date,
                   livestream_last_inbound_message_id = COALESCE(last_in.id, 0),
                   livestream_seen_message_id = COALESCE(last_in.id, 0)
              FROM last_msg
              LEFT JOIN last_in ON last_in.res_id = last_msg.res_id
             WHERE c.id = last_msg.res_id AND c.channel_type = 'livestream' AND c.livestream_last_message_at IS NULL
        """, {"comment": self.env.ref("mail.mt_comment").id})
        self.invalidate_model([
            "livestream_last_message_at", "livestream_last_inbound_at",
            "livestream_last_inbound_message_id", "livestream_seen_message_id",
        ])

    def _store_channel_fields(self, res: Store.FieldList):
        super()._store_channel_fields(res)
        if res.is_for_internal_users():
            res.attr("livestream_window_expires_at", predicate=is_livestream_channel)
            res.attr("livestream_window_state", predicate=is_livestream_channel)
            res.attr("livestream_customer_id", lambda c: c.livestream_customer_id.id, predicate=is_livestream_channel)
            res.attr(
                "livestream_origin_comment_id", lambda c: c.livestream_origin_comment_id.id,
                predicate=is_livestream_channel,
            )

    def _message_post_after_hook(self, message):
        res = super()._message_post_after_hook(message)
        if (
            self.channel_type == "livestream"
            and not self.env.context.get("livestream_inbound")
            and message.message_type == "comment"
            and message.subtype_id == self.env.ref("mail.mt_comment")
            and message.author_id != self.livestream_customer_id.partner_id
        ):
            self._livestream_deliver(message)
            self.sudo().livestream_last_message_at = fields.Datetime.now()
            self._livestream_notify_conversation()
        return res

    def _livestream_deliver(self, message):
        """Send an operator message out to the customer's platform inbox."""
        self.ensure_one()
        customer = self.livestream_customer_id
        account = customer.account_id.sudo()
        comment = self.livestream_origin_comment_id
        body = html2plaintext(message.body or "").strip()
        attachments = message.attachment_ids
        if self.livestream_window_state == "open":
            account._livestream_send_message(customer, body, attachments)
        elif comment and not comment.private_reply_sent:
            psid = account._livestream_private_reply(comment, body, attachments)
            comment.private_reply_sent = True
            if attachments:
                self.message_post(
                    body=self.env._(
                        "Attachments (QR image) were not delivered: a private reply can only carry text. "
                        "Send them again once the customer replies.",
                    ),
                    message_type="comment", subtype_xmlid="mail.mt_note",
                )
            if psid and not customer.psid:
                customer.psid = psid
        elif customer.psid:
            account._livestream_send_message(customer, body, attachments)
        else:
            raise UserError(self.env._(
                "Waiting for the customer to reply on Messenger: only one private reply is allowed per comment.",
            ))
