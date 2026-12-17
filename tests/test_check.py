"""Tests for `server.py --check` guidance; no real speech assets or network needed."""
import contextlib
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from server import main


class CheckTest(unittest.TestCase):
    """Drive main() with mocked platform/toolchain/helper and capture its output."""

    def invoke(self, *, mac_version='26.1', report=None, returncode=0,
               run_side_effect=None, build_side_effect=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(sys, 'argv', ['server.py', '--check']))
            stack.enter_context(patch('server.platform.mac_ver',
                                      return_value=(mac_version, ('', '', ''), '')))
            build = stack.enter_context(
                patch('server.build_engine', return_value=Path('/fixture/transcribe')))
            if build_side_effect is not None:
                build.side_effect = build_side_effect
            if run_side_effect is not None:
                stack.enter_context(patch('server.subprocess.run', side_effect=run_side_effect))
            else:
                result = MagicMock()
                result.returncode = returncode
                result.stdout = json.dumps(report or {}).encode('utf-8')
                stack.enter_context(patch('server.subprocess.run', return_value=result))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            try:
                main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_available(self):
        code, out, err = self.invoke(
            report={'available': True, 'reason': 'available', 'locale': 'zh-CN'})
        self.assertEqual(code, 0)
        self.assertIn('已就绪', out)
        self.assertIn('中文 Apple 语音资产可用', out)
        self.assertEqual(err, '')

    def test_asset_missing_is_actionable(self):
        code, out, err = self.invoke(
            report={'available': False, 'reason': 'asset_missing', 'locale': 'zh-CN'},
            returncode=4)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('简体中文', 'zh-CN', '语音资产', '安装', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_speech_unavailable_is_actionable(self):
        code, out, err = self.invoke(
            report={'available': False, 'reason': 'speech_unavailable'}, returncode=4)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('Apple Speech', '系统', 'macOS 26', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_unsupported_locale_is_actionable(self):
        code, out, err = self.invoke(
            report={'available': False, 'reason': 'unsupported_locale', 'locale': 'zh-CN'},
            returncode=4)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('zh-CN', '语言', 'Apple Speech', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_toolchain_build_failure_is_actionable(self):
        code, out, err = self.invoke(
            build_side_effect=subprocess.CalledProcessError(1, 'swiftc'))
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('工具链', 'Xcode', 'SDK', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_old_macos_is_actionable(self):
        code, out, err = self.invoke(mac_version='25.3')
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('macOS 26', '关于本机', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_inspection_failure_is_de_identified(self):
        # Raw exception text may contain a path or token; none of it may leak.
        secret = '/Users/fixture/secret-token-abc123'
        code, out, err = self.invoke(run_side_effect=OSError(secret))
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        self.assertNotIn(secret, err)
        for keyword in ('系统或工具链', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)

    def test_legacy_report_without_reason(self):
        code, out, err = self.invoke(report={'available': False}, returncode=4)
        self.assertEqual(code, 1)
        self.assertEqual(out, '')
        for keyword in ('简体中文', 'zh-CN', 'Apple Speech', '/bin/zsh ./Start.command --check'):
            self.assertIn(keyword, err)


if __name__ == '__main__':
    unittest.main()
