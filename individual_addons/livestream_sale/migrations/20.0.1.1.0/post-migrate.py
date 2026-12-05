from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Conversations tab: existing channels get their last-message/unread state (history counts as read)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["discuss.channel"]._livestream_backfill_conversation_state()
