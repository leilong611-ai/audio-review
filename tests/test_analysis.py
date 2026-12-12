import io
import json
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import providers
from server import Library, Problem, write_json
from test_review_browser import expect, sync_playwright, workbench

REPLY = '[{"类型":"行动","段号":2,"内容":"送出纸船"}]'
CHAT_REPLY = {'choices': [{'message': {'content': REPLY}}]}


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.library = Library(self.root, None)
        sample = io.BytesIO()
        with wave.open(sample, 'wb') as wav:
            wav.setparams((1, 2, 8000, 0, 'NONE', ''))
            wav.writeframes(bytes(80000))
        self.audio = sample.getvalue()
        record = self.library.import_audio(io.BytesIO(self.audio), len(self.audio), 'demo.wav')
        self.item = self.root / record['id']
        write_json(self.item / 'machine.json', {'end_time': 5, 'segments': [
            {'start': 0, 'end': 2, 'text': '折纸'},
            {'start': 2, 'end': 5, 'text': '明天送出纸船'},
        ]})
        self.options = dict(action='summary', provider='OpenAI', key='fixture-secret',
                            prompt='sample', model='test', revision=0, indices=[2])

    @patch('providers.request', return_value=CHAT_REPLY)
    def test_chat_presets(self, request):
        for name, base in providers.CHAT.items():
            custom = 'https://example.org/v1'
            self.library.analyze(self.item, dict(self.options, provider=name, base=custom))
            self.assertEqual(request.call_args.args[0], (base or custom) + '/chat/completions')
        self.assertEqual(request.call_count, len(providers.CHAT))

    @patch('providers.time.sleep')
    @patch('providers.request')
    def test_workbuddy(self, request, sleep):
        with patch('providers.secrets.token_hex', return_value='tag'):
            request.side_effect = [
                {'code': 0, 'data': {'message_id': 'abc'}},
                {'code': 0, 'data': {'messages': [
                    dict(role='assistant', msg_type='text', content=['unrelated']),
                    dict(role='assistant', msg_type='text', content=['tag\n', REPLY])]}}]
            result = self.library.analyze(self.item, dict(self.options, provider='WorkBuddy'))
            self.assertEqual(result['summary']['entries'][0]['index'], 1)
            self.assertEqual(request.call_args.args[0], providers.WORKBUDDY + '?message_id=abc')

    def test_validation_and_errors(self):
        options = dict(self.options, action='import', reply=REPLY)
        self.library.analyze(self.item, options)
        saved = self.item / 'analysis.json'
        before = saved.read_bytes()
        for change in [dict(indices=[1]), dict(revision=1), dict(reply='invalid')]:
            with self.assertRaises(Problem):
                self.library.analyze(self.item, dict(options, **change))
        with patch('providers.http.client.HTTPSConnection') as connection:
            response = connection.return_value.getresponse.return_value
            for status in [302, 401, 429, 500]:
                response.status = status
                with self.assertRaisesRegex(Problem, str(status)):
                    self.library.analyze(self.item, self.options)
            self.assertEqual(connection.call_count, 4)
        self.assertEqual(saved.read_bytes(), before)

    @patch('providers.request')
    def test_audio(self, request):
        request.return_value = {'segments': [dict(start=0, end=1, speaker='A'),
                                             dict(start=1, end=5, speaker='B')]}
        result = self.library.analyze(self.item, dict(self.options, action='speakers'))
        self.assertEqual(result['speakers'], ['', '说话人 B'])
        url, key, data, mime = request.call_args.args
        self.assertEqual(url, providers.OPENAI + '/audio/transcriptions')
        self.assertIn(self.audio, data)
        self.assertIn(b'diarized_json', data)
        self.assertNotIn(b'demo.wav', data)

    @patch('providers.request', return_value=CHAT_REPLY)
    def test_browser(self, request):
        with workbench(self.root, None) as url, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which('chromium'))
            page = browser.new_page()
            page.set_default_timeout(5000)
            page.goto(url)
            page.locator('#ai summary').click()
            page.locator('#query').fill('纸船')
            with page.expect_download() as download:
                page.locator('#export-md').click()
            exported = download.value.path().read_text(encoding='utf-8')
            self.assertIn('00:02', exported)
            self.assertIn('明天送出纸船', exported)
            self.assertNotIn('折纸', exported)
            page.locator('#preview').click()
            self.assertNotIn('折纸', page.locator('#prompt').input_value())
            page.locator('#reply').fill(REPLY)
            page.locator('#import-ai').click()
            expect(page.locator('#analysis-output')).to_contain_text('送出纸船')
            page.locator('#provider').select_option('OpenAI')
            page.locator('#model').fill('test')
            page.locator('#credential').fill('fixture-secret')
            page.once('dialog', lambda dialog: dialog.dismiss())
            page.locator('#generate').click()
            request.assert_not_called()
            page.once('dialog', lambda dialog: dialog.accept())
            with page.expect_response('**/analysis'):
                page.locator('#generate').click()
            request.assert_called_once()
            self.assertNotIn('折纸', str(request.call_args.args[2]))
            expect(page.locator('#credential')).to_have_value('')
            page.reload()
            page.locator('#ai summary').click()
            page.locator('#analysis-output button').click()
            expect(page.locator('.segment.active')).to_contain_text('纸船')
            browser.close()
        for path in self.item.rglob('*.json'):
            self.assertNotIn('fixture-secret', path.read_text())
