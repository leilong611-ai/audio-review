"""Run with python -m unittest discover -s tests (requires Playwright and Chromium)."""

import hashlib
import json
import secrets
import shutil
import struct
import tempfile
import threading
import unittest
import wave
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

from server import Handler, Library, ThreadingHTTPServer


@contextmanager
def workbench(directory, engine):
    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        server.host = f'127.0.0.1:{server.server_port}'
        server.token = secrets.token_hex(32)
        server.library = Library(directory, engine)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield 'http://' + server.host
        finally:
            server.shutdown()
            worker.join()


class ReviewBrowserTest(unittest.TestCase):
    def test_jump_correct_and_reopen(self):
        """Issue #2: synthetic playback and correction review.

        Uses a generated WAV with three timed segments and a mock engine, so no
        real speech assets are needed. Covers the four acceptance points: seek to
        the second segment's start, save a correction, read it back on reopen,
        and keep the original WAV and machine transcript byte-for-byte intact.
        """
        with tempfile.TemporaryDirectory() as temp, sync_playwright() as playwright:
            root = Path(temp)
            wav = root / 'fixture.wav'
            with wave.open(str(wav), 'wb') as audio:
                audio.setparams((2, 2, 8000, 0, 'NONE', ''))
                tone = struct.pack('<hhhh', 3000, 0, -3000, 0)
                audio.writeframes(tone * 16000 + struct.pack('<hhhh', 0, 3000, 0, -3000) * 16000
                                  + bytes(8000 * 4 * 4))
            library = root / 'library'
            item = library / hashlib.sha256(wav.read_bytes()).hexdigest()
            segments = [
                dict(start=0, end=2, text='纸船出发'),
                dict(start=4.5, end=7, text='纸船靠岸'),
                dict(start=10, end=11, text='登上石阶', confidence=0.4),
            ]
            engine = root / 'fixture-engine'
            engine.write_text('#!/usr/bin/env python3\nimport sys\nfrom pathlib import Path\n'
                              'Path(sys.argv[-1]).write_text(' + repr(json.dumps({'segments': segments})) + ')\n')
            engine.chmod(0o700)
            browser = playwright.chromium.launch(executable_path=shutil.which('chromium'))
            page = browser.new_page()
            with workbench(library, engine) as url:
                page.goto(url)
                page.locator('#audio-input').set_input_files(wav)
                page.get_by_role('button', name='本机转写').click()
                row = page.locator('.segment').nth(1)
                expect(row).to_contain_text('纸船靠岸')
                machine = (item / 'machine.json').read_bytes()
                row.get_by_role('button', name='从 00:04 回听第 2 段').click()
                expect(row).to_have_class('segment active')
                page.get_by_role('button', name='暂停原音').click()
                # Issue #2: playback sits near the second segment's start (4.5 s),
                # not just anywhere in the recording.
                current = page.locator('audio').evaluate('(a) => a.currentTime')
                self.assertAlmostEqual(current, 4.5, delta=1.0)
                self.assertTrue(4.5 <= current < 7)
                page.get_by_role('button', name='开始校对').click()
                field = row.get_by_role('textbox')
                expect(field).to_be_focused()
                page.get_by_role('button', name='取消').click()
                page.get_by_role('slider', name='播放进度').fill('9.5')
                expect(page.locator('.segment.active')).to_have_count(0)
                page.get_by_role('button', name='开始校对').click()
                expect(field).to_be_focused()
                field.fill('纸船在东岸靠岸')
                page.get_by_role('button', name='保存校对').click()
                expect(page.locator('#status')).to_contain_text('V1 已保存')
                page.locator('#channels').click()
                expect(page.locator('.segment').first).to_contain_text('左声道')
                expect(row).to_contain_text('右声道')
                page.locator('#query').fill('纸船')
                expect(page.locator('.segment:visible')).to_have_count(2)
                page.locator('#prev').click()
                expect(row).to_have_class('segment found active')
                page.locator('#next').click()
                page.locator('#play').click()
                page.locator('#query').clear()
                page.locator('#filter').select_option('low')
                last = page.locator('.segment').last
                expect(last).to_be_visible()
                expect(page.locator('.segment:visible')).to_have_count(1)
                page.locator('#speed').select_option('2')
                last.get_by_text('只听本段').click()
                expect(page.locator('audio')).to_have_js_property('currentTime', 11)
                expect(page.locator('audio')).to_have_js_property('paused', True)
                self.assertAlmostEqual(page.locator('audio').evaluate('a => a.currentTime'), 11, places=2)
                page.locator('#record-title').click()
                page.keyboard.press('j')
                expect(page.locator('audio')).to_have_js_property('currentTime', 8)
                page.keyboard.press('[')
                expect(page.locator('audio')).to_have_js_property('playbackRate', 1.5)
                page.keyboard.press('Space')
                expect(page.locator('audio')).to_have_js_property('paused', False)
                page.keyboard.press('Space')
                expect(page.locator('audio')).to_have_js_property('paused', True)
                page.locator('#filter').select_option('all')
                row.locator('p').dblclick()
                expect(field).to_be_focused()
                field.fill('决定周三由小林负责交付15万元，是否确认？')
                page.locator('#save').click()
                expect(page.locator('#version')).to_contain_text('V2')
                expect(row).to_contain_text('数字 / 日期')
                page.get_by_text('人名与术语词典').click()
                page.locator('#terms').fill('小林')
                page.locator('#save-terms').click()
                expect(row).to_contain_text('词典命中')
                page.once('dialog', lambda dialog: dialog.accept('甲'))
                row.get_by_text('右声道').click()
                expect(row).to_contain_text('甲')
                row.get_by_text('☆ 标星').click()
                expect(row).to_contain_text('已标星')
                page.locator('#filter').select_option('pending')
                expect(row).to_be_visible()
                row.get_by_text('确认', exact=True).click()
                expect(row).to_be_hidden()
                page.close()

            with workbench(library, engine) as url:
                page = browser.new_page()
                page.goto(url + '/#' + item.name)
                expect(page.locator('.segment p')).to_have_text(['纸船出发', '决定周三由小林负责交付15万元，是否确认？', '登上石阶'])
                expect(page.locator('#progress')).to_contain_text('已确认 1 / 3')
                expect(page.locator('.segment').nth(1)).to_contain_text('已标星')
                expect(page.locator('.segment').nth(1)).to_contain_text('词典命中')
                page.get_by_text('决定、行动与疑问', exact=False).click()
                expect(page.locator('#highlights')).to_contain_text('决定 · 行动 · 疑问')
                page.locator('#highlights button').click()
                page.get_by_role('button', name='查看机器稿').click()
                expect(page.locator('.segment p')).to_have_text(['纸船出发', '纸船靠岸', '登上石阶'])
                page.locator('#audio-input').set_input_files(
                    dict(name='second.wav', mimeType='audio/wav', buffer=wav.read_bytes() + bytes(2)))
                expect(page.locator('#record-title')).to_have_text('second')
                page.locator('#global-query').fill('小林')
                page.locator('#global-query').press('Enter')
                page.locator('#results button').click()
                expect(page.locator('.segment.active')).to_contain_text('小林')
                page.locator('.segment').nth(1).locator('p').dblclick()
                page.locator('textarea[aria-label="第 2 段校对"]').fill('重新核对金额')
                page.locator('#save').click()
                expect(page.locator('#progress')).to_contain_text('已确认 0 / 3')
                self.assertEqual((item / 'machine.json').read_bytes(), machine)
                self.assertEqual((item / 'original.wav').read_bytes(), wav.read_bytes())
                self.assertTrue((item / 'corrections/00000001.json').is_file())
            browser.close()
