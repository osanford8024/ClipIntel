import json
import subprocess
import tempfile
import sys
import re
import time
import html
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode
from faster_whisper import WhisperModel

VERSION = '0.2.1'
BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / 'transcripts'
OUTPUT_DIR.mkdir(exist_ok=True)
MODEL_SIZE = 'base'
DEVICE = 'cpu'
COMPUTE_TYPE = 'int8'
MAX_RETRIES = 3
RUMBLE_PROFILE = 'chrome-152:windows-10'
model = None


def detect_platform(url):
    p = urlparse(url)
    host = (p.hostname or '').lower()
    if p.scheme not in ('http', 'https'):
        raise ValueError('Invalid video URL.')
    if host == 'youtube.com' or host.endswith('.youtube.com') or host == 'youtu.be':
        return 'youtube'
    if host == 'rumble.com' or host.endswith('.rumble.com'):
        return 'rumble'
    raise ValueError('Unsupported video platform.')


def normalize_url(url):
    url = url.strip()
    platform = detect_platform(url)
    p = urlparse(url)
    if platform == 'youtube':
        if p.hostname == 'youtu.be':
            video_id = p.path.strip('/')
        elif p.path.startswith(('/shorts/', '/live/', '/embed/')):
            video_id = p.path.split('/')[2]
        else:
            video_id = parse_qs(p.query).get('v', [''])[0]
        if not re.fullmatch(r'[a-zA-Z0-9_-]{11}', video_id):
            raise ValueError('Invalid YouTube video ID.')
        return 'https://www.youtube.com/watch?' + urlencode({'v': video_id})
    return 'https://rumble.com' + p.path


def format_timestamp(seconds):
    seconds = max(0, int(seconds))
    return f'{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}'


def parse_timestamp(timestamp):
    total = 0.0
    for part in timestamp.replace(',', '.').split(':'):
        total = total * 60 + float(part)
    return total


def create_segment(start, end, text):
    return {'start': round(start, 3), 'end': round(end, 3),
            'start_timestamp': format_timestamp(start),
            'end_timestamp': format_timestamp(end), 'text': text.strip()}


def report_progress(callback, stage, message):
    print(f'[{stage.upper()}] {message}')
    if callback:
        callback(stage, message)


def get_yt_dlp_options(platform):
    options = [sys.executable, '-m', 'yt_dlp', '--no-playlist',
               '--retries', '3', '--fragment-retries', '3', '--socket-timeout', '30']
    if platform == 'youtube':
        options += ['--js-runtimes', 'node']
    elif platform == 'rumble':
        options += ['--impersonate', RUMBLE_PROFILE]
    return options


def rate_limited(message):
    return bool(re.search(r'\b429\b|too many requests', message, re.I))


def run_command(command, retries=MAX_RETRIES):
    for attempt in range(1, retries + 1):
        result = subprocess.run(command, capture_output=True, text=True,
                                encoding='utf-8', errors='replace')
        if result.returncode == 0:
            return result.stdout
        error = result.stderr.strip() or result.stdout.strip() or 'Unknown command error.'
        if rate_limited(error) or attempt == retries:
            raise RuntimeError(error)
        print(f'Attempt {attempt}/{retries} failed.')
        time.sleep(attempt * 2)


def get_metadata(url, platform):
    return json.loads(run_command(get_yt_dlp_options(platform) + [
        '--dump-single-json', '--skip-download', '--', url]))


def get_cache_paths(platform, video_id):
    safe_id = re.sub(r'[^a-zA-Z0-9_-]', '_', str(video_id))
    name = f'{platform}_{safe_id}'
    return OUTPUT_DIR / f'{name}.json', OUTPUT_DIR / f'{name}.txt'


def read_cache(file):
    try:
        result = json.loads(file.read_text(encoding='utf-8'))
        if isinstance(result, dict) and result.get('segments'):
            result['cached'] = True
            return result
    except (OSError, ValueError, TypeError):
        pass
    return None


def load_cached_transcript(platform, video_id):
    return read_cache(get_cache_paths(platform, video_id)[0])


def find_cached_by_url(url):
    for file in OUTPUT_DIR.glob('*.json'):
        result = read_cache(file)
        if result:
            try:
                if normalize_url(result.get('url', '')) == url:
                    return result
            except (ValueError, TypeError, AttributeError):
                continue
    return None


def parse_vtt(file_path):
    content = Path(file_path).read_text(encoding='utf-8-sig', errors='replace')
    blocks = re.split(r'\n\s*\n', content.replace('\r\n', '\n'))
    segments = []
    for block in blocks:
        lines = block.strip().splitlines()
        i = next((i for i, line in enumerate(lines) if '-->' in line), None)
        if i is None:
            continue
        try:
            a, b = lines[i].split('-->', 1)
            start = parse_timestamp(a.strip())
            end = parse_timestamp(b.strip().split()[0])
        except (ValueError, IndexError):
            continue
        text = html.unescape(re.sub(r'<[^>]+>', '', ' '.join(lines[i+1:])))
        text = re.sub(r'\s+', ' ', text).strip()
        if not text or end <= start:
            continue
        if segments:
            previous = segments[-1]
            if start <= previous['end'] + 1:
                if text == previous['text']:
                    continue
                a, b = previous['text'].split(), text.split()
                for size in range(min(len(a), len(b)), 0, -1):
                    if a[-size:] == b[:size]:
                        text = ' '.join(b[size:])
                        start = max(start, previous['end'])
                        break
        if text and end > start:
            segments.append(create_segment(start, end, text))
    return segments


def caption_languages(captions):
    preferred = ['en-orig', 'en', 'en-US', 'en-GB']
    return [x for x in preferred if x in captions] + [
        x for x in captions if x.startswith('en-') and x not in preferred]


def choose_caption_language(captions):
    return next(iter(caption_languages(captions or {})), None)


def download_captions(url, platform, metadata, directory):
    for key, flag, source in [('subtitles', '--write-subs', 'manual_captions'),
                              ('automatic_captions', '--write-auto-subs', 'automatic_captions')]:
        for language in caption_languages(metadata.get(key) or {}):
            print(f'Attempting {source}: {language}')
            with tempfile.TemporaryDirectory(dir=directory) as track_dir:
                command = get_yt_dlp_options(platform) + [
                    '--retries', '0', '--extractor-retries', '0',
                    '--skip-download', flag, '--sub-langs', '^' + re.escape(language) + '$',
                    '--sub-format', 'vtt/best', '--convert-subs', 'vtt',
                    '-o', str(Path(track_dir) / 'caption.%(ext)s'), '--', url]
                try:
                    run_command(command, retries=1)
                    for file in Path(track_dir).glob('*.vtt'):
                        segments = parse_vtt(file)
                        if segments:
                            return segments, language, source
                except (RuntimeError, OSError, ValueError) as error:
                    print(f'Caption retrieval failed: {error}')
                    if rate_limited(str(error)):
                        print('Caption rate limit reached; stopping caption requests.')
                        return None, None, None
    return None, None, None


def download_audio(url, platform, directory):
    run_command(get_yt_dlp_options(platform) + [
        '-f', 'bestaudio/best', '-x', '--audio-format', 'mp3',
        '--audio-quality', '5', '-o', str(Path(directory) / 'audio.%(ext)s'), '--', url])
    file = Path(directory) / 'audio.mp3'
    if not file.exists() or not file.stat().st_size:
        raise FileNotFoundError('Audio extraction failed.')
    return file


def get_model():
    global model
    if model is None:
        print('Loading Whisper model...')
        model = WhisperModel(MODEL_SIZE, device=DEVICE, compute_type=COMPUTE_TYPE)
    return model


def transcribe_audio(audio_file):
    whisper = get_model()
    for vad in (True, False):
        segments, info = whisper.transcribe(str(audio_file), beam_size=5, vad_filter=vad)
        transcript = []
        for segment in segments:
            if segment.text.strip():
                item = create_segment(segment.start, segment.end, segment.text)
                transcript.append(item)
                print(f"[{item['start_timestamp']} - {item['end_timestamp']}] {item['text']}")
        if transcript:
            return transcript, info.language
        if vad:
            print('No speech detected. Retrying without voice filtering.')
    raise RuntimeError('No usable speech was detected in the audio.')


def save_transcript(result):
    json_file, txt_file = get_cache_paths(result['platform'], result['video_id'])
    lines = [result['title'], result['url'], '']
    for s in result['segments']:
        lines.append(f"[{s['start_timestamp']} - {s['end_timestamp']}] {s['text']}")
    for file, content in [(txt_file, '\n'.join(lines)),
                          (json_file, json.dumps(result, indent=2, ensure_ascii=False))]:
        temporary = file.with_suffix(file.suffix + '.tmp')
        temporary.write_text(content, encoding='utf-8')
        temporary.replace(file)
    print(f'TXT: {txt_file}\nJSON: {json_file}')


def generate_transcript(url, force=False, progress_callback=None):
    started = time.time()
    url = normalize_url(url)
    platform = detect_platform(url)
    def progress(stage, message):
        report_progress(progress_callback, stage, message)
    def cached_result(result):
        result['processing_seconds'] = round(time.time() - started, 2)
        progress('completed', 'Loaded cached transcript.')
        return result
    progress('initializing', f'Detected platform: {platform}')
    if not force:
        progress('checking_cache', 'Checking saved transcripts...')
        cached = find_cached_by_url(url)
        if cached:
            return cached_result(cached)
    progress('metadata', 'Retrieving video information...')
    metadata = get_metadata(url, platform)
    title = metadata.get('title') or 'Unknown'
    video_id = str(metadata.get('id') or '')
    if not video_id:
        raise RuntimeError('Unable to identify the video.')
    if metadata.get('is_live'):
        raise ValueError('Live streams are not supported yet.')
    print(f'Title: {title}')
    if not force:
        cached = load_cached_transcript(platform, video_id)
        if cached:
            return cached_result(cached)
    with tempfile.TemporaryDirectory() as directory:
        progress('captions', 'Checking available captions...')
        segments, language, source = download_captions(url, platform, metadata, directory)
        if not segments:
            progress('downloading', 'Downloading video audio...')
            audio = download_audio(url, platform, directory)
            progress('transcribing', 'Generating AI transcript...')
            segments, language = transcribe_audio(audio)
            source = 'whisper'
    if not segments:
        raise RuntimeError('Transcript generation returned no segments.')
    result = {'engine_version': VERSION, 'video_id': video_id, 'platform': platform,
              'title': title, 'url': url, 'duration': metadata.get('duration'),
              'language': language, 'source': source, 'cached': False,
              'segment_count': len(segments), 'processing_seconds': round(time.time()-started, 2),
              'segments': segments}
    progress('saving', 'Saving transcript...')
    save_transcript(result)
    progress('completed', 'Transcript ready.')
    return result


if __name__ == '__main__':
    url = input('Enter video URL: ').strip()
    force = input('Force regeneration? (y/N): ').strip().lower() == 'y'
    try:
        result = generate_transcript(url, force=force)
        print('\nTranscription complete!')
        for label, key in [('Title', 'title'), ('Source', 'source'), ('Cached', 'cached'),
                           ('Segments', 'segment_count'), ('Processing time', 'processing_seconds')]:
            print(f'{label}: {result.get(key, "legacy")}')
    except Exception as error:
        print(f'\nError: {error}')
        sys.exit(1)
