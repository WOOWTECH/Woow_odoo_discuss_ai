# -*- coding: utf-8 -*-
"""Contract v1 "Secrets", 18.0.2.2.0: the server log keeps an unexpected exception's type and code lines,
never its text, on every handler of the module (``tools/logs.log_unexpected``). The backend call is also
covered by test_contract (check 08). Here: a scan of the module's sources, and the handlers a test can
reach, with an exception whose text must not appear. The records are read with assertLogs, not muted."""

import ast
import logging
from pathlib import Path
from unittest.mock import patch

from odoo.tests.common import tagged
from odoo.tools.misc import file_path

from odoo.addons.woow_ai_contact.models import ai_contact_reply as reply_module
from odoo.addons.woow_ai_contact.tools.dispatcher import Dispatcher

from .common import BACKEND_POST, AiContactCase, openai_ok

SECRET = 'exception-text-must-stay-out-7f3a'  # a marker, not a real value
MODULES = ('woow_ai_contact', 'woow_ai_contact_portal_discuss')
# exceptions whose texts the module composes itself (a host name, a fixed sentence): they may be logged
OWN_EXCEPTIONS = {'DownloadRefused', 'BackendError'}
LOG_METHODS = {'debug', 'info', 'warning', 'error', 'critical', 'exception', 'log'}


def _caught(node):
    """Names of the exception types of an except clause (a bare except catches everything)."""
    if node is None:
        return {'BaseException'}
    if isinstance(node, ast.Tuple):
        return set().union(*(_caught(element) for element in node.elts))
    if isinstance(node, ast.Attribute):
        return {node.attr}
    if isinstance(node, ast.Name):
        return {node.id}
    return {'?'}


class ExceptionTextFinder(ast.NodeVisitor):
    """Logging calls that pass a caught exception (or anything made from it: its str, repr, args, an f-string)
    to a logger, unless the exception is one of the module's own (also after ``isinstance(e, Own)``)."""

    def __init__(self):
        self.handlers, self.narrowed, self.found = [], [], []

    def visit_ExceptHandler(self, node):
        self.handlers.append((node.name, _caught(node.type)))
        self.generic_visit(node)
        self.handlers.pop()

    def visit_If(self, node):
        test = node.test
        own = test.args[0].id if (isinstance(test, ast.Call) and getattr(test.func, 'id', None) == 'isinstance'
                                  and len(test.args) == 2 and isinstance(test.args[0], ast.Name)
                                  and _caught(test.args[1]) <= OWN_EXCEPTIONS) else None
        self.visit(test)
        self.narrowed.append(own)
        for child in node.body:
            self.visit(child)
        self.narrowed.pop()
        for child in node.orelse:
            self.visit(child)

    def visit_Call(self, node):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in LOG_METHODS and 'log' in ast.unparse(func.value).lower():
            values = list(node.args) + [keyword.value for keyword in node.keywords]
            used = {name.id for value in values for name in ast.walk(value) if isinstance(name, ast.Name)}
            for name, caught in self.handlers:
                if name and name in used and not caught <= OWN_EXCEPTIONS and name not in self.narrowed:
                    self.found.append(node.lineno)
        self.generic_visit(node)


def formatted(logs):
    """Every record as the server log prints it (message, exc_info, stack)."""
    formatter = logging.Formatter('%(levelname)s %(name)s: %(message)s')
    return '\n'.join(formatter.format(record) for record in logs.records)


@tagged('woow_ai_contact')
class TestLogs(AiContactCase):

    def assert_type_only(self, logs, type_name='RuntimeError'):
        text = formatted(logs)
        self.assertIn(type_name, text)
        self.assertNotIn(SECRET, text)
        self.assertNotIn('Traceback (most recent call last)', text, 'no exc_info: frames only, from log_unexpected')

    def test_sources_never_log_exception_text(self):
        offenders = []
        for module in MODULES:
            try:
                root = Path(file_path(module))
            except FileNotFoundError:
                continue
            for path in sorted(root.rglob('*.py')):
                if 'tests' in path.relative_to(root).parts:
                    continue
                tree = ast.parse(path.read_text(encoding='utf-8'))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                        continue
                    where = '%s:%s' % (path.relative_to(root.parent), node.lineno)
                    if node.func.attr in ('exception', 'format_exc', 'print_exc', 'format_exception',
                                          'print_exception'):
                        offenders.append('%s %s()' % (where, node.func.attr))
                    if any(keyword.arg in ('exc_info', 'stack_info') for keyword in node.keywords):
                        offenders.append('%s exc_info/stack_info' % where)
                finder = ExceptionTextFinder()
                finder.visit(tree)
                offenders += ['%s:%s an exception passed to a logger' % (path.relative_to(root.parent), line)
                              for line in finder.found]
        self.assertFalse(offenders, 'log unexpected exceptions with tools/logs.log_unexpected')

    def test_scan_finds_exception_text(self):
        finder = ExceptionTextFinder()
        finder.visit(ast.parse('''
try:
    pass
except ValueError as e:
    _logger.warning("failed: %s", e)
    _logger.info("failed: %s" % str(e))
except media.DownloadRefused as e:
    _logger.info("kept as a link (%s)", e)
except Exception as e:
    if isinstance(e, media.DownloadRefused):
        _logger.info("kept as a link (%s)", e)
    else:
        _logger.error(f"failed {e!r}")
'''))
        self.assertEqual(finder.found, [5, 6, 13], 'the two ValueError lines and the f-string; not the own types')

    def test_message_trigger(self):
        chat = self.chat(self.internal)
        Channel = type(self.env['discuss.channel'])
        with patch.object(Channel, '_woow_ai_handle_new_message', side_effect=RuntimeError(SECRET)), \
                self.assertLogs('odoo.addons.woow_ai_contact', logging.ERROR) as logs:
            message = self.post(chat, self.internal, 'hello')
        self.assertTrue(message.exists(), 'the message is kept')
        self.assert_type_only(logs)

    def test_reply_files_and_renderer(self):
        reply = {'text': '![chart](https://files.example.com/chart.png)',
                 'attachments': [{'url': 'https://files.example.com/report.pdf', 'name': 'report.pdf'}]}
        Contact = type(self.contact)
        with patch.object(Contact, '_fetch_file', side_effect=RuntimeError(SECRET)), \
                self.assertLogs('odoo.addons.woow_ai_contact', logging.WARNING) as logs:
            prepared = self.contact._prepare_reply(reply, budget=self.contact._reply_budget())
        self.assertEqual(len(logs.records), 2, 'the inline file and the attachment')
        self.assert_type_only(logs)
        self.assertFalse(prepared['files'])
        with patch.object(reply_module, 'markdown_to_html', side_effect=RuntimeError(SECRET)), \
                self.assertLogs('odoo.addons.woow_ai_contact', logging.WARNING) as logs:
            prepared = self.contact._prepare_reply({'text': 'plain', 'attachments': []})
        self.assert_type_only(logs)
        self.assertIn('plain', str(prepared['html']))

    def test_usage_of_a_reply(self):
        chat = self.chat(self.internal)
        self.post(chat, self.internal, 'hello')
        job = self.jobs(chat)
        Usage = type(self.env['woow.ai.usage.month'])
        with patch(BACKEND_POST, return_value=openai_ok('hi')), \
                patch.object(Usage, '_add', side_effect=RuntimeError(SECRET)), \
                self.assertLogs('odoo.addons.woow_ai_contact', logging.ERROR) as logs:
            job._run_job(commit=False)
        self.assertEqual(job.state, 'done', 'usage never undoes a reply')
        self.assert_type_only(logs)

    def test_dispatcher_unit_and_fetch(self):
        def failing_unit(key, may_continue):
            raise RuntimeError(SECRET)

        def failing_fetch(exclude, limit):
            raise RuntimeError(SECRET)

        dispatcher = Dispatcher(lambda exclude, limit: ([], None), failing_unit, name='test.dispatch')
        with self.assertLogs('odoo.addons.woow_ai_contact', logging.ERROR) as logs:
            dispatcher._target('unit-1')
            Dispatcher(failing_fetch, failing_unit, name='test.dispatch')._fetch((), 1)
        self.assertEqual(len(logs.records), 2)
        self.assert_type_only(logs)
