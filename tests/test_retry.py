import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server import Library, Problem, write_json


class RetryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.library = Library(Path(directory.name), 'fixture-engine')
        self.audio = b'synthetic audio'
        record = self.library.import_audio(io.BytesIO(self.audio), len(self.audio), 'sample.wav')
        self.item = self.library.record(record['id'])
        self.machine = self.item / 'machine.json'
        self.valid = [{'start': 0, 'end': 1, 'text': '纸船'}]

    def transcribe(self, segments):
        with patch('server.subprocess.run') as run:
            def respond(args, **kwargs):
                write_json(Path(args[-1]), {'segments': segments})
                return run.return_value

            run.return_value.returncode = 0
            run.side_effect = respond
            return self.library.transcribe(self.item)

    def test_empty_then_success(self):
        with self.assertRaisesRegex(Problem, '重试'):
            self.transcribe([])
        self.assertFalse(self.machine.exists())
        self.assertEqual(self.transcribe(self.valid)['machine']['segments'], self.valid)
        self.assertEqual((self.item / 'original.wav').read_bytes(), self.audio)

    def test_filtered(self):
        with self.assertRaisesRegex(Problem, '重试'):
            self.transcribe([{'start': 1, 'end': 1, 'text': '纸船'},
                             {'start': 0, 'end': 1, 'text': ' '}])
        self.assertFalse(self.machine.exists())

    def test_legacy_empty(self):
        write_json(self.machine, {'segments': [], 'end_time': 0})
        before = self.machine.read_bytes()
        with self.assertRaisesRegex(Problem, '重试'):
            self.transcribe([])
        self.assertEqual(self.machine.read_bytes(), before)
        self.assertEqual(self.transcribe(self.valid)['machine']['segments'], self.valid)

    def test_existing_transcript_and_correction(self):
        self.transcribe(self.valid)
        self.library.correct(self.item, {'base_revision': 0, 'texts': ['小纸船']})
        paths = [self.machine, self.item / 'original.wav', self.item / 'corrections/00000001.json']
        before = [path.read_bytes() for path in paths]
        with patch('server.subprocess.run') as run:
            self.library.transcribe(self.item)
            run.assert_not_called()
        self.assertEqual([path.read_bytes() for path in paths], before)
