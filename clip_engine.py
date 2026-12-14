"""ClipIntel clip extraction CLI. Use only for authorized media."""
import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse


def parse_time(value):
    parts = str(value).split(':')
    if len(parts) > 3:
        raise ValueError('Invalid timestamp')
    nums = [float(p) for p in parts]
    if any(not math.isfinite(n) or n < 0 for n in nums) or any(n >= 60 for n in nums[1:]):
        raise ValueError('Invalid timestamp')
    return sum(n * 60 ** i for i, n in enumerate(reversed(nums)))


def run(args):
    subprocess.run(args, check=True)


def export_clip(url, start, end, resolution='1080', filename='clip', output_dir=None, progress_callback=None):
    start, end = parse_time(start), parse_time(end)
    if end <= start:
        raise ValueError('End must be greater than start')
    host = (urlparse(url).hostname or '').lower()
    if urlparse(url).scheme not in ('http', 'https') or not any(host == h or host.endswith('.'+h) for h in ('youtube.com','youtu.be','rumble.com')):
        raise ValueError('Only YouTube and Rumble URLs are supported')
    if resolution not in ('best','1080','720','480'):
        raise ValueError('Invalid resolution')
    for tool in ('ffmpeg','ffprobe'):
        if not shutil.which(tool):
            raise RuntimeError(f'{tool} is not on PATH')
    folder = Path(output_dir or Path.home() / 'Videos' / 'ClipIntel').expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', filename).strip(' .')
    name = re.sub(r'\.mp4$', '', name, flags=re.I)[:120].strip(' .') or 'clip'
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', name, re.I):
        name = '_' + name
    def progress(stage, message):
        print(f'{stage}: {message}', flush=True)
        if progress_callback:
            progress_callback(stage, message)
    began = time.monotonic()
    cap = '' if resolution == 'best' else f'[height<={resolution}]'
    fmt = f'bv*{cap}+ba/b{cap}'
    with tempfile.TemporaryDirectory(prefix='.clipintel-', dir=folder) as tmp:
        tmp = Path(tmp)
        progress('downloading', 'Retrieving requested section')
        cmd = [sys.executable, '-m', 'yt_dlp', '--no-playlist', '--no-mtime', '--retries', '3', '--format', fmt, '--download-sections', f'*{start:.3f}-{end:.3f}', '--force-keyframes-at-cuts', '--merge-output-format', 'mkv', '-o', str(tmp / 'source.%(ext)s')]
        if host == 'rumble.com' or host.endswith('.rumble.com'):
            cmd += ['--impersonate', 'chrome-152:windows-10']
        else:
            cmd += ['--js-runtimes', 'node']
        run(cmd + ['--', url])
        sources = [p for p in tmp.glob('source.*') if p.suffix.lower() in ('.mp4','.mkv','.webm','.mov','.ts')]
        if len(sources) != 1:
            raise RuntimeError('Expected one downloaded video file')
        progress('encoding', 'Encoding H.264 / AAC MP4')
        encoded = tmp / 'encoded.mp4'
        run(['ffmpeg','-nostdin','-hide_banner','-loglevel','warning','-i',str(sources[0]),'-t',str(end-start),'-map','0:v:0','-map','0:a:0?','-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(encoded)])
        probe = json.loads(subprocess.check_output(['ffprobe','-v','error','-show_format','-show_streams','-of','json',str(encoded)], text=True))
        duration = float(probe['format']['duration'])
        if duration <= 0 or not any(s.get('codec_type') == 'video' for s in probe['streams']):
            raise RuntimeError('Output video validation failed')
        if abs(duration-(end-start)) > 2:
            raise RuntimeError(f'Unexpected clip duration: {duration:.2f}s')
        index = 0
        while True:
            dest = folder / (name + (f'_{index}' if index else '') + '.mp4')
            try:
                with dest.open('xb') as out:
                    try:
                        with encoded.open('rb') as src:
                            shutil.copyfileobj(src,out)
                    except BaseException:
                        out.close(); dest.unlink(missing_ok=True); raise
                break
            except FileExistsError:
                index += 1
    progress('completed', 'Clip ready')
    return {'path':str(dest),'duration':duration,'requested_duration':end-start,'elapsed_seconds':round(time.monotonic()-began,2),'size_bytes':dest.stat().st_size}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('url'); p.add_argument('--start',required=True); p.add_argument('--end',required=True)
    p.add_argument('--resolution',choices=['best','1080','720','480'],default='1080')
    p.add_argument('--filename',default='clip'); p.add_argument('--output-dir')
    a = p.parse_args()
    try:
        print(json.dumps(export_clip(a.url,a.start,a.end,a.resolution,a.filename,a.output_dir),indent=2))
    except Exception as exc:
        print(f'Export failed: {exc}',file=sys.stderr); sys.exit(1)
