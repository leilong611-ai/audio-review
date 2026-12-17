# Audio Review｜本地录音工作台

A small macOS workbench for transcribing audio, jumping to any transcript segment, and saving corrections while keeping the original audio and machine transcript.

[Download v0.2.0-rc.1 source ZIP](https://github.com/leilong611-ai/audio-review/archive/refs/tags/v0.2.0-rc.1.zip) · [简体中文使用说明](README.zh-CN.md)

## Try it on macOS

Download the source ZIP above and extract it before opening Terminal.

This release candidate awaits hands-on macOS verification. See the [release checklist](docs/release.md).

1. Use macOS 26+, Python 3.9+, an Xcode toolchain with the macOS 26 SDK or later, and installed Simplified Chinese Apple Speech assets. The current interface and transcription are in Simplified Chinese.
2. In Terminal, enter the extracted folder and run `/bin/zsh ./Start.command --check`. The first check compiles the speech helper. When it reports readiness, start the workbench with `/bin/zsh ./Start.command --data-dir ~/workbench-demo` to keep trial recordings in a separate library.
3. In a second terminal, enter the same folder and run `/bin/zsh ./samples/make-demo.command` to generate a fictional demo WAV for personal local testing. The script uses the Tingting system voice. Open the local address printed in the launch terminal. The system selects a port when the workbench starts. Import the WAV printed by the demo command, or use audio you have permission to process.
4. Click **本机转写** to transcribe. Click a timestamp to play that section. Use **开始校对** and **保存校对** to edit and save. Reload to check the saved revision. Stop the workbench with Ctrl+C in the launch terminal.

## Troubleshooting the `--check` result

`/bin/zsh ./Start.command --check` now reports *why* it failed, so you know what to check next. Use the message to tell the three cases apart, then rerun the same command:

- **System / toolchain problem** — macOS below 26, or the helper cannot be compiled with Xcode/the macOS SDK. Check **System Settings → General → About** for the macOS version, and confirm the Xcode command-line tools and macOS 26+ SDK are installed (`xcode-select --install`). Upgrade the system or toolchain if needed.
- **Simplified Chinese asset missing** — Apple Speech is available, but the installed `zh-CN` speech asset is not present. This is not a code bug: install/download the Simplified Chinese Apple Speech asset (**System Settings → General → Language & Region** → add Chinese, or **Accessibility → Spoken Content → Voices**), which may need network access the first time. The workbench only uses assets already installed on the Mac.
- **Apple Speech or `zh-CN` unsupported** — this Mac cannot provide Apple Speech or cannot resolve the Chinese locale. Check the system language support and whether this device supports Apple Speech; add Simplified Chinese in Language & Region if needed.

On success the check prints `已就绪。中文 Apple 语音资产可用。` Failure messages are de-identified: they never show raw system paths, tokens or underlying error details. In every case, rerun `/bin/zsh ./Start.command --check` after fixing the cause. The same guidance is available in [简体中文](README.zh-CN.md).

## Where your data stays

The workbench listens only on the local loopback address. The default library is `~/Library/Application Support/Local Audio Workbench/Recordings`. With `--data-dir`, the selected library holds the audio, filenames, machine transcripts and saved corrections. Use the same option when restarting to reopen that library. Other software on the same Mac can potentially access the running workbench. Use synthetic audio on shared Macs and in public reports.

## Help improve it

A useful first contribution can be an installation report, a repeatable test for playback or correction, or clearer instructions for a missing speech asset. [Open an issue](https://github.com/leilong611-ai/audio-review/issues/new/choose) with your OS and browser versions, the steps, and the result. Pull requests are welcome in English and Chinese.

[Contributing guide](CONTRIBUTING.md) · [Architecture and data flow](docs/architecture.md)

## License

Audio Review is licensed under the GNU Affero General Public License, version 3 or any later version (AGPL-3.0-or-later).

[Full license](LICENSE) · [Third-party notices and modification details](THIRD_PARTY_NOTICES.md)


## Review shortcuts and filters

Press Enter to search the library by title, speaker or latest text. Click a result to play it.
Use 导出 Markdown to save the visible transcript rows with timestamps and speaker labels.
Within a recording, use Enter / Shift+Enter to move between matching segments. Double-click
text to edit. With the page focused, Space toggles playback, J rewinds three seconds and
[ / ] change speed. Single-segment playback stops at the segment end.

Pending review includes unconfirmed stars, numbers, dates, dictionary matches (one term
per line), keyword-based decision/action/question excerpts and segments with an Apple
confidence minimum below 0.7 when available. Edits invalidate confirmation of changed text.
Assign speaker names manually. For separate stereo microphones, decoded files up to 8 MiB
and 180 seconds also support temporary dominant-channel labels.

## Optional online review

Open 智能复核 after transcription. The default manual mode lets you copy the prompt to
ChatGPT or WorkBuddy and paste the JSON array back with the same recording and filters.
For direct calls, choose a provider, enter a Chat Completions model ID and API key,
or enter a trusted HTTPS base URL for a compatible provider. WorkBuddy requires its
desktop assistant online and a pre-authorized OAuth access token with local assistant
read and invoke scopes. Use trusted input with tools disabled. ChatGPT and OpenAI API
billing are separate. Confirm the destination before sending selected text or, for
OpenAI speaker analysis, the complete audio (WAV, MP3, M4A or FLAC up to 25 MB).
Requests can incur fees even if a response times out. See [setup details](README.zh-CN.md).
