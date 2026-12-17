# Testing

The automated checks cover the timestamped playback and correction workflow from
[Issue #2](https://github.com/leilong611-ai/audio-review/issues/2). Everything runs
against a synthetic recording and a mock transcription engine: no real speech
assets are required, no microphone is used, and nothing is uploaded to an external
service.

## Install the browser test tools

The browser tests drive a local Chromium shell through Playwright. The version is
pinned to match CI.

```sh
python -m pip install playwright==1.56.0
python -m playwright install --only-shell chromium
```

Playwright is only a test-time dependency: it launches the headless browser that
opens the workbench and clicks through the flow. `--only-shell chromium` downloads
just the lightweight Chromium headless shell, not a full browser distribution.
Nothing here is needed to run the workbench itself.

## Run the tests

From the checkout root:

```sh
python -m unittest discover -s tests -v
```

To run only the Issue #2 playback-and-correction test:

```sh
python -m unittest tests.test_review_browser -v
```

The `test_jump_correct_and_reopen` test asserts that:

- The synthetic WAV has three timestamped transcript segments (at least two).
- Clicking the second segment's timestamp seeks playback to its start (4.5 s) and
  stays within that segment.
- A corrected draft for the second segment is saved, and a fresh page reopening the
  recording reads the corrected text back.
- The archived `original.wav` and `machine.json` are byte-for-byte unchanged, and a
  numbered correction file is written.

The synthetic WAV is generated in the test with the standard library `wave` module.
Transcription is stubbed by a small executable script (the mock engine) that writes
the fictional segments as JSON. The test server and browser run on loopback only, so
no recording data ever leaves the machine.
