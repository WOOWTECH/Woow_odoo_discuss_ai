"""Legacy recovery cleanup must include cron records disabled by administrators,
and must leave the same-code recovery cron of another module (im_livechat_ai) alone."""
from copy import deepcopy
from io import BytesIO

from lxml import etree

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open
from odoo.tools.convert import convert_xml_import


def exercise_legacy_cleanup(env):
    cron = env['ir.cron'].with_context(active_test=False)
    model = env['ir.model']._get_id('woow.ai.job')
    retired = cron.create([
        {'name': 'Upgrade cleanup active', 'model_id': model, 'state': 'code',
         'code': 'model._cron_recover_jobs()', 'active': True},
        {'name': 'Upgrade cleanup inactive', 'model_id': model, 'state': 'code',
         'code': 'model._cron_recover_jobs()', 'active': False},
    ])
    actions = retired.ir_actions_server_id
    # A legacy server action left without its cron is removed as well.
    orphan_legacy = env['ir.actions.server'].create({
        'name': 'Upgrade cleanup orphan legacy', 'model_id': model, 'state': 'code',
        'usage': 'ir_cron', 'code': 'model._cron_recover_jobs()'})
    # Same code, another model (stand-in for im_livechat_ai's job model): must survive.
    other_model = env['ir.model']._get_id('res.partner')
    other_crons = cron.create([
        {'name': 'Upgrade cleanup other active', 'model_id': other_model, 'state': 'code',
         'code': 'model._cron_recover_jobs()', 'active': True},
        {'name': 'Upgrade cleanup other inactive', 'model_id': other_model, 'state': 'code',
         'code': 'model._cron_recover_jobs()', 'active': False},
    ])
    other_actions = other_crons.ir_actions_server_id
    other_orphan = env['ir.actions.server'].create({
        'name': 'Upgrade cleanup orphan other', 'model_id': other_model, 'state': 'code',
        'usage': 'ir_cron', 'code': 'model._cron_recover_jobs()'})
    retained = cron.create({'name': 'Upgrade cleanup retained', 'model_id': model,
                           'state': 'code', 'code': 'model._cron_run_jobs()', 'active': False})
    with file_open('woow_ai_contact/data/data.xml', 'rb') as source:
        document = etree.parse(source)
    root = etree.Element('odoo')
    for node in document.xpath('/odoo/delete'):
        root.append(deepcopy(node))
    assert len(root) == 2, 'Expected both legacy cleanup operations'
    for _ in range(2):  # A second module update must also be safe.
        source = BytesIO(etree.tostring(root))
        source.name = 'legacy-cron-cleanup.xml'
        convert_xml_import(env, 'woow_ai_contact', source, {}, mode='update')
        assert not retired.exists(), 'Legacy active and inactive crons must be removed'
        assert not actions.exists(), 'Legacy server actions must be removed'
        assert not orphan_legacy.exists(), 'Legacy orphan server action must be removed'
        assert len(other_crons.exists()) == 2, 'Active and archived crons of another model must be retained'
        assert len(other_actions.exists()) == 2, 'Server actions of another model must be retained'
        assert other_orphan.exists(), 'Orphan server action of another model must be retained'
        assert retained.exists(), 'Unrelated dispatcher must be retained'


@tagged('post_install', '-at_install')
class TestUpgradeCleanup(TransactionCase):
    def test_active_and_inactive_legacy_recovery(self):
        exercise_legacy_cleanup(self.env)

    def test_same_code_other_model_is_not_deleted(self):
        """The cleanup is scoped to woow.ai.job; other modules' crons keep working."""
        exercise_legacy_cleanup(self.env)
        other = self.env['ir.cron'].with_context(active_test=False).search([
            ('code', '=', 'model._cron_recover_jobs()'),
            ('model_id.model', '=', 'res.partner')])
        self.assertEqual(len(other), 2)
        self.assertEqual(set(other.mapped('active')), {True, False})
