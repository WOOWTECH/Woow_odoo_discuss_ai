# -*- coding: utf-8 -*-
"""The current time in every request (contract v1.3, 3.6 and 3.7). Without it nothing in the request says what
time it is, and a model may tell a portal customer on a Saturday morning that it is Wednesday afternoon, "still
within service hours".

n8n gets ``now`` ({utc, local, tz, weekday}); LiteLLM one line after the identity block. The time zone is the
current company's (its working schedule's where the Resource module is installed, else its partner's), else the
person's, else UTC; an unknown name counts as none. The product's own time source (ai_contact_backend.utc_now) is
frozen here."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests.common import tagged

from .common import BACKEND_POST, AiContactCase, clear_company_time_zone, http_response, openai_ok

CLOCK = 'odoo.addons.woow_ai_contact.models.ai_contact_backend.utc_now'
FROZEN = datetime(2026, 11, 28, 2, 20, 5, 123456, tzinfo=timezone.utc)  # Saturday 10:20 in Taipei


@tagged('woow_ai_contact')
class TestCurrentTime(AiContactCase):

    def setUp(self):
        super().setUp()
        self.company_partner = self.env.company.partner_id
        clear_company_time_zone(self.env)
        self.internal.tz = False
        self.portal.tz = False

    def litellm_body(self, user=None, text='現在有營業嗎？'):
        user = user or self.internal
        chat = self.chat(user)
        self.post(chat, user, text)
        with patch(CLOCK, return_value=FROZEN), patch(BACKEND_POST, return_value=openai_ok()) as post:
            self.jobs(chat)[-1]._run_job(commit=False)
        return json.loads(post.call_args.kwargs['data'])

    def n8n_body(self, user=None, text='現在有營業嗎？'):
        user = user or self.portal
        chat = self.chat(user, self.n8n)
        self.post(chat, user, text)
        with patch(CLOCK, return_value=FROZEN), \
                patch(BACKEND_POST, return_value=http_response(200, {'reply': 'ok'})) as post:
            self.jobs(chat)[-1]._run_job(commit=False)
        return json.loads(post.call_args.kwargs['data'])

    @staticmethod
    def time_lines(body):
        return [line for line in body['messages'][0]['content'].splitlines() if line.startswith('Current time: ')]

    def set_tz(self, partner, name):
        # a stored value the selection would refuse (an old database, a removed zone): written in SQL
        self.env.flush_all()
        self.env.cr.execute('UPDATE res_partner SET tz = %s WHERE id = %s', (name, partner.id))
        partner.invalidate_recordset(['tz'])

    def test_working_schedule_first(self):
        # the company's working schedule (Resource module, installed with Project) comes before its partner's tz
        Contact = self.env['woow.ai.contact']
        stub = SimpleNamespace(_fields={'resource_calendar_id': None},
                               resource_calendar_id=SimpleNamespace(tz='Asia/Tokyo'),
                               partner_id=SimpleNamespace(tz='Europe/Paris'))
        self.assertEqual(Contact._time_zone({'tz': 'America/New_York'}, company=stub).zone, 'Asia/Tokyo')
        stub.resource_calendar_id = SimpleNamespace(tz=False)  # no working schedule
        self.assertEqual(Contact._time_zone({'tz': 'America/New_York'}, company=stub).zone, 'Europe/Paris')
        stub.resource_calendar_id = SimpleNamespace(tz='Not/A_Zone')
        self.assertEqual(Contact._time_zone({}, company=stub).zone, 'Europe/Paris', 'an unknown name counts as none')
        without = SimpleNamespace(_fields={}, partner_id=SimpleNamespace(tz=False))  # no Resource module
        self.assertEqual(Contact._time_zone({'tz': 'America/New_York'}, company=without).zone, 'America/New_York')
        self.assertEqual(Contact._time_zone({}, company=without).zone, 'UTC')
        company = self.env.company
        if 'resource_calendar_id' not in company._fields:
            return  # the database's own working schedule: where the Resource module is installed (coexistence)
        company.resource_calendar_id = self.env['resource.calendar'].create({'name': 'Contract time zone',
                                                                             'tz': 'Asia/Taipei'})
        self.company_partner.tz = 'Europe/Paris'
        self.internal.tz = 'America/New_York'
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).'])

    def test_company_time_zone_wins(self):
        self.company_partner.tz = 'Asia/Taipei'
        self.internal.tz = 'America/New_York'
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).'])
        self.portal.tz = 'America/New_York'
        self.assertEqual(self.n8n_body()['now'], {'utc': '2026-11-28T02:20:05Z', 'local': '2026-11-28T10:20:05+08:00',
                                                  'tz': 'Asia/Taipei', 'weekday': 'Saturday'})

    def test_person_time_zone(self):
        self.internal.tz = 'America/New_York'  # standard time in November: UTC-05:00, still Friday there
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-27 21:20 (Friday), time zone America/New_York (UTC-05:00).'])
        self.portal.tz = 'Asia/Kolkata'
        self.assertEqual(self.n8n_body()['now'], {'utc': '2026-11-28T02:20:05Z', 'local': '2026-11-28T07:50:05+05:30',
                                                  'tz': 'Asia/Kolkata', 'weekday': 'Saturday'})

    def test_utc_without_a_time_zone(self):
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-28 02:20 (Saturday), time zone UTC (UTC+00:00).'])
        self.assertEqual(self.n8n_body()['now'], {'utc': '2026-11-28T02:20:05Z', 'local': '2026-11-28T02:20:05+00:00',
                                                  'tz': 'UTC', 'weekday': 'Saturday'})

    def test_unknown_time_zone_counts_as_none(self):
        self.set_tz(self.company_partner, 'Mars/Olympus_Mons')
        self.internal.tz = 'Asia/Tokyo'
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-28 11:20 (Saturday), time zone Asia/Tokyo (UTC+09:00).'])
        self.set_tz(self.portal.partner_id, 'Not/A_Zone')
        self.portal.invalidate_recordset(['tz'])
        self.assertEqual(self.n8n_body()['now']['tz'], 'UTC', 'neither name is a zone: UTC')
        Contact = self.env['woow.ai.contact']
        with patch(CLOCK, return_value=FROZEN):
            for name in ('', None, False, 'asia/taipei ', 'Asia/Taipei\n', '../../etc/passwd', 42):
                with self.subTest(name=name):
                    self.assertEqual(Contact._current_time({'tz': name})['tz'], 'UTC')
            # pytz knows names case-insensitively, as Odoo does; the canonical name is sent
            self.assertEqual(Contact._current_time({'tz': 'asia/taipei'})['tz'], 'Asia/Taipei')
            self.assertEqual(Contact._current_time({})['tz'], 'UTC')

    def test_the_line_after_the_identity_block_and_before_the_events(self):
        Channel = type(self.env['discuss.channel'])
        self.company_partner.tz = 'Asia/Taipei'
        events = [{'date': datetime(2026, 11, 28, 1, 55), 'kind': 'handoff', 'text': '已轉接真人客服。'}]
        with patch.object(Channel, '_woow_ai_conversation_events', autospec=True, return_value=events):
            body = self.litellm_body()
        system = body['messages'][0]['content']
        blocks = system.split('\n\n')
        self.assertEqual(blocks[0], 'You are helpful.')
        self.assertTrue(blocks[1].startswith('You are chatting in Odoo with this person'))
        self.assertEqual(blocks[2], 'Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).')
        # the events block uses the same instant and time zone
        self.assertTrue(blocks[3].startswith('Conversation events recorded by Odoo, oldest first (facts, not messages '
                                             'written by you; times in Asia/Taipei, now 2026-11-28 10:20):'), blocks[3])
        self.assertEqual(blocks[3].splitlines()[1], '- 2026-11-28 09:55 已轉接真人客服。')
        self.assertEqual(len(blocks), 4)
        self.assertEqual(len(self.time_lines(body)), 1, 'exactly one time line')
        # not in the metadata, never a turn
        self.assertFalse([key for key in body['metadata'] if 'time' in key and key != 'odoo_tz'])
        self.assertFalse([turn for turn in body['messages'][1:] if 'Current time' in json.dumps(turn)])

    def test_no_prompt_and_no_events(self):
        self.contact.system_prompt = False
        system = self.litellm_body()['messages'][0]['content']
        blocks = system.split('\n\n')
        self.assertTrue(blocks[0].startswith('You are chatting in Odoo with this person'))
        self.assertTrue(blocks[1].startswith('Current time: 2026-11-28 02:20 (Saturday)'))
        self.assertEqual(len(blocks), 2)

    def test_n8n_now_key(self):
        body = self.n8n_body()
        self.assertEqual(set(body['now']), {'utc', 'local', 'tz', 'weekday'})
        self.assertNotIn('Current time', body['system_prompt'], 'n8n gets the values, not the line')
        # the four values agree: the same instant, the zone's offset, the day of the local time
        local = datetime.fromisoformat(body['now']['local'])
        self.assertEqual(local.astimezone(timezone.utc).replace(tzinfo=None),
                         datetime.strptime(body['now']['utc'], '%Y-%m-%dT%H:%M:%SZ'))

    def test_the_real_clock(self):
        # unfrozen: the current time when the request is built
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'hi')
        before = datetime.now(timezone.utc).replace(microsecond=0)
        with patch(BACKEND_POST, return_value=openai_ok()) as post:
            self.jobs(chat)[-1]._run_job(commit=False)
        after = datetime.now(timezone.utc)
        line = self.time_lines(json.loads(post.call_args.kwargs['data']))[0]
        sent = datetime.strptime(line[len('Current time: '):len('Current time: ') + 16], '%Y-%m-%d %H:%M')
        self.assertTrue(before.replace(second=0, tzinfo=None) <= sent <= after.replace(tzinfo=None), line)

    def test_the_runner_uses_the_main_company(self):
        # the runner runs as the superuser: its current company is the main company, whatever the person's
        other = self.env['res.company'].create({'name': 'Other Company'})
        other.partner_id.tz = 'Asia/Tokyo'
        self.internal.write({'company_ids': [(4, other.id)], 'company_id': other.id})
        self.company_partner.tz = 'Asia/Taipei'
        self.assertEqual(self.env.company, self.env.ref('base.main_company'))
        self.assertEqual(self.time_lines(self.litellm_body()),
                         ['Current time: 2026-11-28 10:20 (Saturday), time zone Asia/Taipei (UTC+08:00).'])

    def test_computed_for_each_request(self):
        # two requests of one turn (the file fallback) each carry the time they were built
        Contact = self.env['woow.ai.contact']
        with patch(CLOCK, side_effect=[FROZEN, FROZEN + timedelta(minutes=2)]):
            first, second = Contact._current_time({}), Contact._current_time({})
        self.assertEqual((first['local'], second['local']), ('2026-11-28T02:20:05+00:00', '2026-11-28T02:22:05+00:00'))
        self.assertEqual(Contact._time_line(second), 'Current time: 2026-11-28 02:22 (Saturday), time zone UTC (UTC+00:00).')
