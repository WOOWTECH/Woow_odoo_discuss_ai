# -*- coding: utf-8 -*-
"""18.0.2.1.0: the upgrade stops while the removed Live Chat bridge is installed.

woow_ai_contact_livechat (Live Chat channels answered by an AI assistant of this
module) is no longer in the repository. An installed copy would keep its views,
access rule and data without code: Odoo only logs that the module cannot be
loaded, and the AI assistant and Live Chat channel forms then fail to open. So
the upgrade is refused with a message until the bridge is uninstalled with the
previous image. No site has it installed.
"""

from odoo.exceptions import UserError

BRIDGE = 'woow_ai_contact_livechat'
BLOCKING_STATES = ('installed', 'to upgrade', 'to remove')


def bridge_state(cr):
    """State of the bridge in ir_module_module, or None when it is unknown to the database."""
    cr.execute("SELECT state FROM ir_module_module WHERE name = %s", (BRIDGE,))
    row = cr.fetchone()
    return row[0] if row else None


def migrate(cr, version):
    if not version:
        return
    state = bridge_state(cr)
    if state in BLOCKING_STATES:
        raise UserError(
            "woow_ai_contact 18.0.2.1.0: the module %(bridge)s is installed on this database (state: %(state)s), "
            "but it is no longer shipped: its views and data would stay without code. Uninstall %(bridge)s with "
            "the previous image first, then run this upgrade again." % {'bridge': BRIDGE, 'state': state})
