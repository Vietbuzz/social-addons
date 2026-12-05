from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

WINDOW = timedelta(hours=24)


class LivestreamCustomer(models.Model):
    _name = "livestream.customer"
    _description = "Livestream Customer Identity"
    _order = "name"

    account_id = fields.Many2one("livestream.account", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True, index=True)
    external_user_id = fields.Char("Platform User ID", required=True)
    psid = fields.Char("Messenger ID", index=True, copy=False)
    name = fields.Char(required=True)
    avatar_url = fields.Char()
    partner_id = fields.Many2one("res.partner", index=True)
    channel_id = fields.Many2one("discuss.channel", copy=False)

    _account_user_uniq = models.Constraint(
        "UNIQUE(account_id, external_user_id)", "Customer identity already exists.",
    )

    @api.model
    def _get_or_create(self, account, external_user_id, name, avatar_url=None):
        customer = self.search([
            ("account_id", "=", account.id), ("external_user_id", "=", external_user_id),
        ], limit=1)
        if customer:
            updates = {}
            if name and customer.name != name:
                updates["name"] = name
            if avatar_url and customer.avatar_url != avatar_url:
                updates["avatar_url"] = avatar_url
            if updates:
                customer.write(updates)
            return customer
        return self.create({
            "account_id": account.id,
            "external_user_id": external_user_id,
            "name": name or external_user_id,
            "avatar_url": avatar_url,
        })

    def _ensure_partner(self):
        self.ensure_one()
        if not self.partner_id:
            self.partner_id = self.env["res.partner"].sudo().create({
                "name": self.name,
                "company_id": self.company_id.id,
            })
        return self.partner_id

    def _get_or_create_channel(self):
        """One conversation per customer, reused across lives; the current
        user is added as member so the console can post in it."""
        self.ensure_one()
        partner = self._ensure_partner()
        channel = self.channel_id.sudo()
        if not channel:
            channel = self.env["discuss.channel"].sudo().create({
                "name": self.name,
                "channel_type": "livestream",
                "livestream_customer_id": self.id,
            })
            channel._add_members(partners=partner, post_joined_message=False)
            self.channel_id = channel
        if not self.env.user._is_public() and self.env.user.partner_id not in channel.channel_member_ids.partner_id:
            channel._add_members(users=self.env.user, post_joined_message=False)
        return channel.sudo(False)

    def _receive_message(self, text, external_message_id, attachments=None):
        """Store a customer message coming from the platform (idempotent)."""
        self.ensure_one()
        Message = self.env["mail.message"].sudo()
        existing = Message.search([("livestream_external_id", "=", external_message_id)], limit=1)
        if existing:
            return existing
        channel = self._get_or_create_channel().sudo()
        attachment_vals = [(name, content) for name, content in (attachments or [])]
        message = channel.with_context(livestream_inbound=True).message_post(
            body=text,
            author_id=self.partner_id.id,
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
            attachments=attachment_vals,
        )
        message.livestream_external_id = external_message_id
        now = fields.Datetime.now()
        channel.write({
            "livestream_window_expires_at": now + WINDOW,
            "livestream_last_message_at": now,
            "livestream_last_inbound_at": now,
            "livestream_last_inbound_message_id": message.id,
        })
        channel._livestream_notify_conversation()
        return message

    def action_open_conversation(self):
        """Console "Conversations" tab: open (or create) this customer's channel and mark it seen."""
        self.ensure_one()
        latest = self.env["livestream.comment"].search([("customer_id", "=", self.id)], order="id desc", limit=1)
        if latest:  # same as clicking the latest comment: private replies target that comment
            channel = self.env["discuss.channel"].browse(latest.action_open_conversation()["channel_id"])
        else:
            channel = self._get_or_create_channel()
            channel._livestream_mark_seen()
        return {"channel_id": channel.id, "conversation": channel.sudo()._livestream_conversation_format()}

    def action_create_order(self, lines, phone, name, street, deposit_amount, comment_id=False):
        """Create the quotation for this customer, from a comment or from a message-only conversation."""
        self.ensure_one()
        if not lines:
            raise UserError(self.env._("Add at least one product."))
        if (deposit_amount or 0) <= 0 and not self.env.user.has_group("livestream_sale.group_livestream_manager"):
            raise UserError(self.env._("A deposit is required; only a manager can create an order without deposit."))
        comment = self.env["livestream.comment"].browse(comment_id)
        if comment and comment.customer_id != self:
            raise UserError(self.env._("This comment belongs to another customer."))
        channel = (comment.channel_id or self.channel_id) or self._get_or_create_channel()
        partner = self.env["res.partner"]._livestream_find_or_create(name or self.name, phone, street)
        if self.partner_id != partner:
            old_partner = self.partner_id
            self.partner_id = partner
            if self.channel_id:
                self.channel_id.sudo()._add_members(partners=partner, post_joined_message=False)
                if old_partner and old_partner != partner:
                    self.channel_id.sudo().channel_member_ids.filtered(lambda m: m.partner_id == old_partner).unlink()
        order = self.env["sale.order"].create({
            "partner_id": partner.id,
            "livestream_session_id": comment.session_id.id,
            "livestream_channel_id": channel.id,
            "livestream_payment_ref": self.env["ir.sequence"].sudo().next_by_code("livestream.payment.ref"),
            "require_signature": False,
            "company_id": (comment.company_id or self.company_id).id,
            "order_line": [
                fields.Command.create({
                    "product_id": line["product_id"],
                    "product_uom_qty": line.get("quantity", 1),
                    "price_unit": line["price_unit"],
                }) for line in lines
            ],
        })
        # prepayment_amount inverts into prepayment_percent: set it once lines exist
        order.with_context(livestream_set_deposit=True).prepayment_amount = deposit_amount or 0.0
        return order.id
