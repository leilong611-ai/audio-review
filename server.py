#!/usr/bin/env python3
"""Loopback-only recording library, local transcription, and versioned corrections."""
import argparse
import http.client
import providers
from datetime import datetime, timezone
import fcntl
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import mimetypes
import os
from pathlib import Path
import platform
import re
import secrets
import subprocess
import tempfile
import threading
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
WEB = ROOT / 'web'
LOOPBACK_HOST = '127.0.0.1'
DEFAULT_DATA = Path.home() / 'Library' / 'Application Support' / 'Local Audio Workbench' / 'Recordings'
AUDIO_TYPES = {
    '.wav': 'audio/wav', '.mp3': 'audio/mpeg', '.m4a': 'audio/mp4',
    '.aac': 'audio/aac', '.aiff': 'audio/aiff', '.caf': 'audio/x-caf',
    '.flac': 'audio/flac',
}
MAX_AUDIO = 64 * 1024 * 1024
RECORDING_ROUTE = re.compile(r'/api/recordings/([0-9a-f]{64})(?:/(audio|transcribe|corrections|review|analysis))?')

# De-identified, actionable guidance for `server.py --check`. These strings never
# include raw subprocess output, filesystem paths, tokens or error details.
CHECK_RERUN = '/bin/zsh ./Start.command --check'
MSG_MACOS_OLD = (
    '需要 macOS 26 或更高版本。请在「系统设置 → 通用 → 关于本机」确认 macOS 版本；'
    '若低于 26，请升级系统或换用 macOS 26 及更新的 Mac，然后重新运行 ' + CHECK_RERUN + '。\n'
)
MSG_BUILD_FAILED = (
    '无法编译转写工具，属于系统或工具链问题。请确认已安装 Xcode 命令行工具'
    '（xcode-select --install）、Xcode 与 macOS SDK 为 26 或更新版本，然后重新运行 '
    + CHECK_RERUN + '。\n'
)
MSG_INSPECT_FAILED = (
    '无法检查 Apple 语音资产，属于系统或工具链问题。请确认 macOS 26 与 Xcode 命令行工具可用，'
    '然后重新运行 ' + CHECK_RERUN + '。\n'
)
MSG_ASSET_MISSING = (
    '系统支持 Apple Speech，但没有安装简体中文（zh-CN）语音资产。'
    '请到「系统设置 → 通用 → 语言与地区」添加简体中文，或在「辅助功能 → 朗读内容 → 声音」'
    '下载简体中文语音（首次可能需要联网），安装后重新运行 ' + CHECK_RERUN + '。\n'
)
MSG_SPEECH_UNAVAILABLE = (
    '这台 Mac 当前不支持 Apple Speech，属于系统能力问题。'
    '请确认系统为 macOS 26 或更新版本且设备支持 Apple Speech，然后重新运行 ' + CHECK_RERUN + '。\n'
)
MSG_LOCALE_UNSUPPORTED = (
    '系统 Apple Speech 无法识别简体中文（zh-CN），属于系统语言支持问题。'
    '请在「系统设置 → 通用 → 语言与地区」添加简体中文并确认 Apple Speech 支持该语言，'
    '然后重新运行 ' + CHECK_RERUN + '。\n'
)
MSG_CHECK_UNKNOWN = (
    '中文 Apple 语音资产不可用。请先确认 macOS 26 与 Xcode 命令行工具正常，'
    '再确认系统支持 Apple Speech 且已安装简体中文（zh-CN）语音资产，然后重新运行 '
    + CHECK_RERUN + '。\n'
)


class Problem(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def read_json(file):
    return json.loads(file.read_text(encoding='utf-8'))


def write_json(file, value):
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=file.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
            temporary.replace(file)
        finally:
            temporary.unlink(missing_ok=True)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def build_engine():
    binary = ROOT / '.build' / 'transcribe'
    source = ROOT / 'native' / 'NativeArchiveSpeech.swift'
    binary.parent.mkdir(exist_ok=True)
    with (binary.parent / 'build.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not binary.exists() or binary.stat().st_mtime_ns < source.stat().st_mtime_ns:
            with tempfile.TemporaryDirectory(dir=binary.parent) as temporary:
                candidate = Path(temporary) / 'transcribe'
                subprocess.run(
                    ['/usr/bin/xcrun', 'swiftc', '-parse-as-library', '-O', str(source), '-o', str(candidate)],
                    check=True, timeout=120,
                )
                candidate.replace(binary)
    return binary


class Library:
    def __init__(self, path, engine):
        self.path = path
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.stat().st_uid != os.getuid() or self.path.stat().st_mode & 0o077:
            raise PermissionError('录音库须由当前用户拥有，且只允许当前用户访问。')
        self.engine = engine
        self.lock = threading.Lock()
        self.provider_lock = threading.Lock()
        self.engine_lock = threading.Lock()
        self.active = set()

    def record(self, key):
        item = self.path / key
        if not (item / 'recording.json').is_file():
            raise Problem(404, '这条录音不存在。')
        return item

    def summary(self, item):
        value = read_json(item / 'recording.json')
        transcript = item / 'machine.json'
        if transcript.is_file():
            machine = read_json(transcript)
            value['segment_count'] = len(machine['segments'])
            value['duration'] = machine['end_time']
            value['state'] = 'complete'
        else:
            value['state'] = 'transcribing' if item.name in self.active else 'imported'
        return value

    def summaries(self):
        with self.lock:
            return sorted(
                (self.summary(item) for item in self.path.iterdir()
                 if re.fullmatch(r'[0-9a-f]{64}', item.name) and (item / 'recording.json').is_file()),
                key=lambda item: item['imported_at'], reverse=True,
            )

    def detail(self, item):
        with self.lock:
            return self._detail(item)

    def _detail(self, item):
        data = self.summary(item)
        data['machine'] = read_json(item / 'machine.json') if data['state'] == 'complete' else None
        versions = sorted((item / 'corrections').glob('[0-9]*.json'), reverse=True)
        data['versions'] = [int(path.stem) for path in versions]
        data['correction'] = read_json(versions[0]) if versions else None
        review = item / 'review.json'
        data['review'] = read_json(review) if review.exists() else {}
        analysis = item / 'analysis.json'
        data['analysis'] = read_json(analysis) if analysis.exists() else {}
        return data

    def search(self, query):
        hits = []
        for item in self.path.iterdir():
            if not re.fullmatch(r'[0-9a-f]{64}', item.name) or not (item / 'recording.json').is_file():
                continue
            record = self.detail(item)
            if query in record['name'].lower():
                hits.append({'id': item.name, 'name': record['name']})
            for index, segment in enumerate((record['machine'] or {}).get('segments', [])):
                correction = record['correction']
                text = correction['texts'][index] if correction else segment['text']
                speaker = record['review'].get(str(index), {}).get('speaker', '')
                if not speaker and record['analysis'].get('speakers'):
                    speaker = record['analysis']['speakers'][index]
                line = (speaker + ' ' + text).strip()
                position = line.lower().find(query)
                if position >= 0:
                    hits.append({'id': item.name, 'name': record['name'], 'index': index,
                                 'start': segment['start'], 'excerpt': line[max(0, position - 35):position + 90]})
        return hits

    def analyze(self, item, options):
        if not isinstance(options, dict) or options.get('action') not in ('summary', 'import', 'speakers'):
            raise Problem(400, '分析请求无效。')
        if not self.provider_lock.acquire(blocking=False):
            raise Problem(409, '已有分析进行中。')
        try:
            record = self.detail(item)
            revision = (record['correction'] or {}).get('revision', 0)
            if not record['machine'] or options.get('revision') != revision:
                raise Problem(409, '稿件已更新，请重新打开。')
            action = options['action']
            analysis = record['analysis']
            if action == 'speakers':
                analysis['speakers'] = providers.diarize(item, record, options['key'])
            else:
                raw = options['reply'] if action == 'import' else providers.summarize(options)
                raw = re.sub(r'^`{3}(?:json)?\s*|`{3}$', '', raw.strip()).strip()
                entries = json.loads(raw)
                indices = options['indices']
                count = len(record['machine']['segments'])
                if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
                    raise Problem(422, '未得到有效要点列表。')
                clean = []
                for entry in entries:
                    number = entry['段号']
                    text = entry['内容']
                    kind = entry['类型']
                    if (type(number) is not int or not 1 <= number <= count or number not in indices
                            or kind not in ('摘要', '决定', '行动', '疑问')
                            or not isinstance(text, str) or not 0 < len(text.strip()) <= 2000):
                        raise Problem(422, '要点类型、内容或来源段号不符合要求。')
                    clean.append({'index': number - 1, 'text': text.strip(), 'kind': kind})
                analysis['summary'] = {'revision': revision, 'entries': clean}
            with self.lock:
                latest = self._detail(item)
                if action != 'speakers' and (latest['correction'] or {}).get('revision', 0) != revision:
                    raise Problem(409, '分析期间稿件发生变化，结果已过期。')
                write_json(item / 'analysis.json', analysis)
            return analysis
        except providers.ProviderError as error:
            raise Problem(422, str(error)) from None
        except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, AttributeError, TypeError):
            raise Problem(502, '连接、保存或解析失败，请先核对服务商调用记录和返回格式。') from None
        finally:
            self.provider_lock.release()

    def update_review(self, item, request):
        if not isinstance(request, dict):
            raise Problem(400, '复核信息无效。')
        with self.lock:
            current = self._detail(item)
            segments = (current['machine'] or {}).get('segments', [])
            index = request.get('index')
            if type(index) is not int or not 0 <= index < len(segments):
                raise Problem(400, '段落无效。')
            review = current['review']
            key = str(index)
            row = review.get(key, {})
            revision = (current['correction'] or {}).get('revision', 0)
            if request.get('previous') != row or request.get('revision') != revision:
                raise Problem(409, '复核内容已变化，请重新打开录音。')
            field = request.get('field')
            value = request.get('value')
            if field == 'speaker' and isinstance(value, str) and len(value) <= 60:
                row[field] = value.strip()
            elif field == 'star' and isinstance(value, bool):
                row[field] = value
            elif field == 'confirmed' and isinstance(value, bool):
                correction = current['correction']
                text = correction['texts'][index] if correction else segments[index]['text']
                row[field] = text if value else None
            else:
                raise Problem(400, '复核信息无效。')
            review[key] = row
            write_json(item / 'review.json', review)
            return row

    def import_audio(self, stream, length, name):
        extension = Path(name).suffix.lower()
        if extension not in AUDIO_TYPES:
            raise Problem(415, '请选择 WAV、M4A、MP3、AAC、AIFF、CAF 或 FLAC 文件。')
        if not 0 < length <= MAX_AUDIO:
            raise Problem(413, '请选择非空录音，大小不超过 64 MB。')
        if len(name) > 180 or name in {'.', '..'} or re.search(r'[\\/\x00-\x1f\x7f]', name):
            raise Problem(400, '录音文件名无效。')
        with tempfile.TemporaryDirectory(prefix='.import-', dir=self.path) as staging:
            stage = Path(staging) / 'recording'
            stage.mkdir()
            original = stage / ('original' + extension)
            digest = hashlib.sha256()
            with original.open('wb') as audio:
                remaining = length
                while remaining:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise Problem(400, '音频上传中断，请重新导入。')
                    audio.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            key = digest.hexdigest()
            item = self.path / key
            with self.lock:
                if not item.exists():
                    original.chmod(0o400)
                    (stage / 'corrections').mkdir()
                    write_json(stage / 'recording.json', {
                        'id': key, 'name': name, 'extension': extension, 'bytes': length,
                        'imported_at': utc_now(),
                    })
                    stage.rename(item)
        return self.detail(item)

    def transcribe(self, item):
        if not self.engine_lock.acquire(blocking=False):
            raise Problem(409, '另一条录音正在转写，请稍后重试。')
        try:
            with self.lock:
                transcript = item / 'machine.json'
                if transcript.exists() and read_json(transcript)['segments'] != []:
                    return self._detail(item)
                self.active.add(item.name)
            data = read_json(item / 'recording.json')
            source = item / ('original' + data['extension'])
            digest = hashlib.sha256()
            with source.open('rb') as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(chunk)
            if digest.hexdigest() != item.name:
                raise Problem(409, '归档音频校验失败，已停止转写。')
            with tempfile.TemporaryDirectory(prefix='audio-asr-') as temporary:
                output = Path(temporary) / 'result.json'
                try:
                    result = subprocess.run(
                        [str(self.engine), '--transcribe', 'zh-CN', str(source), str(output)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180,
                    )
                except subprocess.TimeoutExpired:
                    raise Problem(422, '转写超时。原音已保留，建议先用较短的录音重试。') from None
                if result.returncode == 4:
                    raise Problem(422, '未检测到已安装的中文语音资产。原音已保留。')
                if result.returncode != 0 or not output.is_file():
                    raise Problem(422, 'Apple 听写无法读取这条音频。原音已保留，请检查格式。')
                raw = read_json(output)
            segments = []
            for segment in raw['segments']:
                start, end = float(segment['start']), float(segment['end'])
                content = segment['text'].strip()
                if math.isfinite(start) and math.isfinite(end) and 0 <= start < end and content:
                    entry = {'start': start, 'end': end, 'text': content}
                    confidence = segment.get('confidence')
                    if type(confidence) in (int, float) and 0 <= confidence <= 1:
                        entry['confidence'] = confidence
                    segments.append(entry)
            if not segments:
                raise Problem(422, '未识别到有效语音。原音已保留，可点击「本机转写」重试。')
            segments.sort(key=lambda segment: segment['start'])
            with self.lock:
                write_json(item / 'machine.json', {
                    'engine': 'Apple Speech', 'locale': 'zh-CN', 'source_sha256': item.name,
                    'created_at': utc_now(), 'segments': segments,
                    'end_time': max(segment['end'] for segment in segments),
                })
                return self._detail(item)
        finally:
            with self.lock:
                self.active.discard(item.name)
            self.engine_lock.release()

    def correct(self, item, request):
        if not isinstance(request, dict) or type(request.get('base_revision')) is not int:
            raise Problem(400, '校对版本无效，请重新打开录音。')
        with self.lock:
            current = self._detail(item)
            machine = current['machine']
            if not machine:
                raise Problem(409, '转写完成后才能校对。')
            previous = current['correction']
            version = previous['revision'] if previous else 0
            if request['base_revision'] != version:
                raise Problem(409, '另一窗口已保存新版本。请先保留本页草稿，再重新打开录音。')
            changes = request.get('texts')
            original = [seg['text'] for seg in machine['segments']]
            if (not isinstance(changes, list) or len(changes) != len(original)
                    or any(not isinstance(text, str) or not text.strip() or len(text) > 12000 for text in changes)):
                raise Problem(400, '每一段都需要填写文字，并保持原有段落数。')
            changes = [text.strip() for text in changes]
            if changes != (previous['texts'] if previous else original):
                next_version = version + 1
                write_json(item / 'corrections' / f'{next_version:08}.json', {
                    'revision': next_version, 'saved_at': utc_now(), 'texts': changes,
                    'source_sha256': item.name,
                })
            return self._detail(item)


class Handler(BaseHTTPRequestHandler):
    server_version = 'LocalAudioWorkbench'
    protocol_version = 'HTTP/1.0'

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.handle_request()

    def do_HEAD(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def handle_request(self):
        try:
            self.route()
        except Problem as error:
            self.json(error.status, {'error': str(error)})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.json(500, {'error': '本机处理失败。请检查交付目录是否可读写，再重试。'})

    def headers_for(self, status, mime, length, extra=None):
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(length))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Content-Security-Policy', "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()

    def json(self, status, value):
        payload = json.dumps(value, ensure_ascii=False).encode()
        self.headers_for(status, 'application/json; charset=utf-8', len(payload))
        if self.command != 'HEAD':
            self.wfile.write(payload)

    def route(self):
        if self.headers.get('Host') != self.server.host:
            raise Problem(403, '请从本机工作台地址打开。')
        path = urlsplit(self.path).path
        library = self.server.library
        if self.command in {'GET', 'HEAD'}:
            static = {'/': 'index.html', '/app.js': 'app.js', '/style.css': 'style.css'}
            if path in static:
                file = WEB / static[path]
                mime = mimetypes.guess_type(file)[0]
                return self.file(file, mime + '; charset=utf-8')
            if path == '/api/session':
                terms = library.path / 'terms.json'
                return self.json(200, {'token': self.server.token, 'providers': providers.CHAT, 'terms': read_json(terms) if terms.exists() else ''})
            if path == '/api/recordings':
                return self.json(200, library.summaries())
            match = RECORDING_ROUTE.fullmatch(path)
            if match:
                item = library.record(match[1])
                if match[2] is None:
                    return self.json(200, library.detail(item))
                if match[2] == 'audio':
                    extension = read_json(item / 'recording.json')['extension']
                    return self.file(item / ('original' + extension), AUDIO_TYPES[extension], seekable=True)
        elif self.command == 'POST':
            if (self.headers.get('Origin') != 'http://' + self.server.host
                    or not secrets.compare_digest(self.headers.get('X-Workbench-Token', ''), self.server.token)):
                raise Problem(403, '操作只接受当前工作台页面发起的请求。')
            if path == '/api/recordings':
                name = unquote(self.headers.get('X-Recording-Name', ''))
                return self.json(201, library.import_audio(self.rfile, self.length(), name))
            if path == '/api/search':
                length = self.length()
                if not 0 < length <= 4096:
                    raise Problem(400, '请输入较短的关键词。')
                query = self.rfile.read(length).decode().strip().lower()
                return self.json(200, library.search(query) if query else [])
            if path == '/api/terms':
                length = self.length()
                if not 0 < length <= 65536:
                    raise Problem(400, '词典大小无效。')
                try:
                    terms = self.rfile.read(length).decode('utf-8')
                except UnicodeError:
                    raise Problem(400, '词典格式无效。') from None
                with library.lock:
                    write_json(library.path / 'terms.json', terms.strip())
                return self.json(200, {})
            match = RECORDING_ROUTE.fullmatch(path)
            if match and match[2] in {'transcribe', 'corrections', 'review', 'analysis'}:
                item = library.record(match[1])
                if match[2] == 'transcribe':
                    return self.json(200, library.transcribe(item))
                length = self.length()
                if not 0 < length <= 4 * 1024 * 1024:
                    raise Problem(413, '校对内容大小无效。')
                try:
                    request = json.loads(self.rfile.read(length))
                except (ValueError, UnicodeError):
                    raise Problem(400, '校对内容格式错误。') from None
                if match[2] == 'analysis':
                    return self.json(200, library.analyze(item, request))
                if match[2] == 'review':
                    return self.json(200, library.update_review(item, request))
                return self.json(200, library.correct(item, request))
        raise Problem(404, '找不到这个入口。')

    def length(self):
        try:
            return int(self.headers.get('Content-Length', '0'))
        except ValueError:
            raise Problem(400, '内容长度无效。') from None

    def file(self, path, mime, seekable=False):
        with path.open('rb') as file:
            size = os.fstat(file.fileno()).st_size
            start, end, status = 0, size - 1, 200
            extra = {'Accept-Ranges': 'bytes'} if seekable else {}
            request = self.headers.get('Range') if seekable else None
            if request:
                interval = re.fullmatch(r'bytes=(\d*)-(\d*)', request)
                if not interval or not any(interval.groups()):
                    return self.headers_for(416, mime, 0, {'Content-Range': f'bytes */{size}'})
                a, b = interval.groups()
                start = int(a) if a else max(0, size - int(b))
                end = min(int(b), size - 1) if a and b else size - 1
                if start > end:
                    return self.headers_for(416, mime, 0, {'Content-Range': f'bytes */{size}'})
                status = 206
                extra['Content-Range'] = f'bytes {start}-{end}/{size}'
            remaining = end - start + 1
            self.headers_for(status, mime, remaining, extra)
            if self.command != 'HEAD':
                file.seek(start)
                while remaining:
                    chunk = file.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=0, help='本机端口，默认由系统自动分配')
    parser.add_argument('--data-dir', type=Path, default=DEFAULT_DATA, help='仓库以外的本机录音库')
    parser.add_argument('--check', action='store_true', help='检查环境和中文语音资产，不启动工作台')
    args = parser.parse_args()
    if args.port != 0 and not 1024 <= args.port <= 65535:
        parser.error('请选择 1024–65535 之间的端口，或使用 0 让系统分配。')
    data_dir = args.data_dir.resolve()
    if data_dir == ROOT or ROOT in data_dir.parents:
        parser.error('请把录音库放在源码目录之外。')
    mac_version = platform.mac_ver()[0]
    if not mac_version or int(mac_version.split('.')[0]) < 26:
        parser.exit(1, MSG_MACOS_OLD)
    try:
        engine = build_engine()
    except (OSError, subprocess.SubprocessError):
        parser.exit(1, MSG_BUILD_FAILED)
    if args.check:
        try:
            result = subprocess.run(
                [str(engine), '--check', 'zh-CN'], capture_output=True, check=False, timeout=20,
            )
            report = json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            parser.exit(1, MSG_INSPECT_FAILED)
        # The helper reports a de-identified `reason` so the user can tell a
        # missing installed asset from a system/toolchain problem.
        if result.returncode == 0 and report.get('available'):
            print('已就绪。中文 Apple 语音资产可用。')
            return
        if report.get('reason') == 'asset_missing':
            parser.exit(1, MSG_ASSET_MISSING)
        if report.get('reason') == 'speech_unavailable':
            parser.exit(1, MSG_SPEECH_UNAVAILABLE)
        if report.get('reason') == 'unsupported_locale':
            parser.exit(1, MSG_LOCALE_UNSUPPORTED)
        # Backward compatibility: an older helper may only report available=false.
        parser.exit(1, MSG_CHECK_UNKNOWN)
    try:
        library = Library(data_dir, engine)
    except PermissionError:
        parser.exit(1, '无法使用录音库。请使用当前用户独占且可读写的目录。\n')
    with (library.path / '.server.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, '此数据目录已有工作台在运行。\n')
        try:
            server = ThreadingHTTPServer((LOOPBACK_HOST, args.port), Handler)
        except OSError:
            parser.exit(1, '无法启动本机工作台。请省略 --port，让系统分配可用端口。\n')
        with server:
            server.host = f'{LOOPBACK_HOST}:{server.server_port}'
            server.token = secrets.token_hex(32)
            server.library = library
            print('http://' + server.host, flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == '__main__':
    main()
