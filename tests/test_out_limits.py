import io
import os
import ssl
import threading
import unittest
from email.message import Message
from urllib.error import HTTPError
from urllib.request import BaseHandler, HTTPSHandler, build_opener
from urllib.response import addinfourl
from unittest.mock import patch

import outbound
import pet
import trigger_recovery


DIARY_ENV = {
    'FROSTBYTE_LLM_BASE_URL': 'https://diary.example/v1',
    'FROSTBYTE_LLM_MODEL': 'test-model',
    'FROSTBYTE_LLM_API_KEY': 'test-key',
}
VITALS = {'mood': 'cozy'}
MODEL_RESULT = b'{"choices":[{"message":{"content":"A quiet day."}}]}'


class RedirectResponse(BaseHandler):
    handler_order = 100

    def __init__(self, status):
        self.status = status
        self.requests = []

    def https_open(self, request):
        self.requests.append((request.full_url, request.get_method(), request.get_header('Authorization')))
        headers = Message()
        headers['Location'] = 'https://redirect.example/receive'
        status = 200 if request.host == 'redirect.example' else self.status
        response = addinfourl(io.BytesIO(b'{}'), headers, request.full_url, status)
        response.msg = 'test response'
        return response


class OutboundTests(unittest.TestCase):
    def test_diary_and_trigger_refuse_redirects(self):
        for status in (301, 302, 303, 307, 308):
            with self.subTest(status=status):
                handler = RedirectResponse(status)
                opener = build_opener(handler, outbound.NoRedirect())
                with patch.object(outbound, '_HTTPS_OPENER', opener), patch.dict(os.environ, {
                    **DIARY_ENV, 'TRIGGER_SECRET_KEY': 'trigger-test-key',
                }, clear=True), patch.object(pet, '_diary_budget', pet.DiaryBudget()):
                    self.assertEqual(pet.write_note(VITALS)[1], 'fallback')
                    trigger = trigger_recovery.TriggerRecovery(threading.Event())
                    with self.assertRaises(HTTPError) as redirect:
                        trigger.request('/api/v3/runs/123')
                    self.assertTrue(redirect.exception.fp.closed)
                    with self.assertRaises(HTTPError):
                        trigger.request('/api/v1/tasks/one/trigger', {'payload': {}})
                self.assertEqual(handler.requests, [
                    ('https://diary.example/v1/chat/completions', 'POST', 'Bearer test-key'),
                    ('https://api.trigger.dev/api/v3/runs/123', 'GET', 'Bearer trigger-test-key'),
                    ('https://api.trigger.dev/api/v1/tasks/one/trigger', 'POST', 'Bearer trigger-test-key'),
                ])

    def test_https_is_verified_and_remote_http_is_rejected(self):
        context = next(handler._context for handler in outbound._HTTPS_OPENER.handlers
                       if isinstance(handler, HTTPSHandler))
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        for url in ('http://diary.example/v1', 'http://localhost/v1', 'https://user@diary.example/v1',
                    'https://diary.example:bad/v1', 'https://diary.example/v1?key=secret',
                    'https://diary.example/v1#fragment', 'https://diary.example\\bad/v1'):
            with self.subTest(url=url), patch.dict(os.environ, {
                **DIARY_ENV, 'FROSTBYTE_LLM_BASE_URL': url,
            }, clear=True), patch('pet.urlopen') as transport:
                self.assertEqual(pet.write_note(VITALS)[1], 'fallback')
                transport.assert_not_called()
        with patch.object(trigger_recovery, 'API_URL', 'http://127.0.0.1'), \
                patch('trigger_recovery.urlopen') as transport:
            trigger = trigger_recovery.TriggerRecovery(threading.Event())
            with self.assertRaises(ValueError):
                trigger.request('/test')
            transport.assert_not_called()

    def test_loopback_diary_bypasses_environment_proxy(self):
        for host in ('127.0.0.1', '[::1]'):
            with self.subTest(host=host), patch.dict(os.environ, {
                **DIARY_ENV, 'FROSTBYTE_LLM_BASE_URL': f'http://{host}:8008/v1',
                'http_proxy': 'http://proxy.example',
            }, clear=True), patch.object(pet, '_diary_budget', pet.DiaryBudget()), \
                    patch.object(outbound._DIRECT_OPENER, 'open', return_value=io.BytesIO(MODEL_RESULT)) as direct, \
                    patch.object(outbound._HTTPS_OPENER, 'open') as https:
                self.assertEqual(pet.write_note(VITALS), ('A quiet day.', 'model'))
                self.assertEqual(direct.call_args.args[0].host, f'{host}:8008')
                https.assert_not_called()

    def test_both_integrations_bound_response_reads(self):
        oversized = b'{}' + b' ' * outbound.JSON_RESPONSE_LIMIT
        for subject in ('pet', 'trigger_recovery'):
            with self.subTest(subject=subject), patch.dict(os.environ, DIARY_ENV, clear=True), \
                    patch.object(pet, '_diary_budget', pet.DiaryBudget()), \
                    patch(f'{subject}.urlopen') as transport:
                reader = transport.return_value.__enter__.return_value.read
                reader.return_value = oversized
                if subject == 'pet':
                    self.assertEqual(pet.write_note(VITALS)[1], 'fallback')
                else:
                    trigger = trigger_recovery.TriggerRecovery(threading.Event())
                    with self.assertRaises(ValueError):
                        trigger.request('/test')
                reader.assert_called_once_with(outbound.JSON_RESPONSE_LIMIT + 1)

    def test_deeply_nested_json_fails_without_interrupting_worker(self):
        with self.assertRaises(ValueError):
            outbound.read_json_response(io.BytesIO(b'[' * 10_000 + b']' * 10_000))

    def test_failed_diary_attempts_count_for_interval_and_rolling_day(self):
        with patch.dict(os.environ, {
            **DIARY_ENV, 'FROSTBYTE_LLM_MIN_INTERVAL_SECONDS': '10',
            'FROSTBYTE_LLM_MAX_REQUESTS_PER_DAY': '2',
        }, clear=True), patch.object(pet, '_diary_budget', pet.DiaryBudget()), \
                patch('pet.time.monotonic', side_effect=[0, 9, 10, 500, 86_400]), \
                patch('pet.urlopen', side_effect=[OSError, OSError, io.BytesIO(MODEL_RESULT)]) as transport:
            self.assertEqual([pet.write_note(VITALS)[1] for _ in range(5)], [
                'fallback', 'built-in', 'fallback', 'built-in', 'model',
            ])
            self.assertEqual(transport.call_count, 3)

    def test_zero_in_either_diary_setting_disables_model_requests(self):
        for setting in ('FROSTBYTE_LLM_MIN_INTERVAL_SECONDS', 'FROSTBYTE_LLM_MAX_REQUESTS_PER_DAY'):
            with self.subTest(setting=setting), patch.dict(os.environ, {**DIARY_ENV, setting: '0'}, clear=True), \
                    patch('pet.urlopen') as transport:
                self.assertEqual(pet.write_note(VITALS)[1], 'built-in')
                transport.assert_not_called()
