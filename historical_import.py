"""ClipIntel historical research discovery. Preview is read-only; run with API stopped."""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing
from video_registry import VideoRegistry, normalize

ROOT = Path(__file__).resolve().parent

def import_research(root=ROOT, apply=False):
    root = Path(root).resolve()
    dbpath = root / 'data' / 'clipintel.db'
    existing = []
    if dbpath.exists():
        with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='videos'").fetchone():
                existing = [dict(r) for r in db.execute('SELECT * FROM videos')]
    candidates = {}
    report = dict(preview=not apply, transcripts=0, analyses=0, registered=0, already_registered=0, pending=0, warnings=[], videos=[])
    for folder in ('transcripts', 'analyses'):
        for path in sorted((root/folder).rglob('*.json')):
            try:
                if not path.resolve().is_relative_to(root/folder):
                    raise ValueError('File outside research folder')
                r = json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(r, dict): raise ValueError('Expected JSON object')
                platform, url, derived = normalize(r['url'])
                vid = r.get('video_id')
                if vid is not None and not isinstance(vid,str): raise ValueError('Invalid video ID')
                if derived and vid and derived != vid: raise ValueError('Video ID mismatch')
                vid = derived or vid
                title = r.get('title')
                if title is not None and not isinstance(title,str): raise ValueError('Invalid title')
                meta = {'title':title, 'status':'registered'}
                if folder == 'transcripts':
                    segments = r['segments']
                    if not isinstance(segments,list) or not segments or not all(isinstance(s,dict) and isinstance(s.get('text'),str) and isinstance(s.get('start'),(int,float)) and isinstance(s.get('end'),(int,float)) for s in segments): raise ValueError('Invalid transcript segments')
                    meta.update(status='transcribed',transcript_path=str(path.resolve()),transcript_source=r.get('source'),duration=r.get('duration'),channel=r.get('channel'))
                    if any(meta.get(k) is not None and not isinstance(meta[k],str) for k in ('channel','transcript_source')) or (meta['duration'] is not None and not isinstance(meta['duration'],(int,float))): raise ValueError('Invalid transcript metadata')
                else:
                    if not isinstance(r.get('summary'),str) or not isinstance(r.get('highlights'),list): raise ValueError('Invalid analysis')
                key = (platform,vid or url)
                c = candidates.get(key)
                if c is None:
                    c = candidates[key] = dict(platform=platform,url=url,vid=vid,meta=meta,analyses=[])
                if folder == 'analyses': c['analyses'].append(str(path.relative_to(root)))
                report[folder] += 1
            except (ValueError,TypeError,KeyError,AttributeError,OSError) as exc:
                report['warnings'].append(f'{path.relative_to(root)}: {exc}')
    registry = VideoRegistry(dbpath) if apply else None
    for c in candidates.values():
        match = next((r for r in existing if r['url']==c['url'] or (c['vid'] and r['platform']==c['platform'] and r['platform_video_id']==c['vid'])),None)
        action = 'existing' if match else 'pending'
        if match: report['already_registered'] += 1
        elif apply:
            try:
                row = registry.register(c['url'],c['vid'],**c['meta'])
                existing.append(row); report['registered'] += 1; action='registered'
            except (ValueError,sqlite3.Error) as exc:
                report['warnings'].append(f"{c['url']}: {exc}"); action='error'
        else: report['pending'] += 1
        report['videos'].append(dict(url=c['url'],title=c['meta']['title'],action=action,analysis_files=len(c['analyses'])))
    return report

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); (root/'transcripts').mkdir(); (root/'analyses'/'cache').mkdir(parents=True)
        def put(path,obj): (root/path).write_text(json.dumps(obj),encoding='utf-8')
        a='https://youtu.be/L58bijT-v1E'; b='https://rumble.com/vtest.html'
        put('transcripts/a.json',dict(url=a,title='Test',segments=[dict(text='hello',start=0,end=1)]))
        put('analyses/cache/a.json',dict(url=a,summary='Test',highlights=[]))
        put('analyses/b.json',dict(url=b,summary='Test',highlights=[]))
        (root/'transcripts/bad.json').write_text('{')
        r=import_research(root); assert r['pending']==2 and not (root/'data').exists(); print('PASS: Read-only preview')
        assert r['transcripts']==1 and r['analyses']==2; print('PASS: Recursive research discovery')
        assert len(r['warnings'])==1; print('PASS: Invalid file reported')
        r=import_research(root,True); assert r['registered']==2; print('PASS: Transcript and analysis-only registration')
        reg=VideoRegistry(root/'data'/'clipintel.db'); rows=reg.search(); row=next(x for x in rows if x['platform']=='youtube'); assert row['status']=='transcribed' and Path(row['transcript_path']).exists(); print('PASS: Transcript metadata')
        reg.update(row['id'],notes='keep',tags=['AI']); r=import_research(root,True); assert r['registered']==0 and r['already_registered']==2; print('PASS: Repeat import is idempotent')
        assert reg.get(row['id'])['notes']=='keep' and reg.get(row['id'])['tags']==['AI']; print('PASS: Existing metadata preserved')
        assert (root/'analyses/cache/a.json').exists(); print('PASS: Original files preserved')
    print('All 8 checks passed.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); g=p.add_mutually_exclusive_group(); g.add_argument('--self-test',action='store_true'); g.add_argument('--apply',action='store_true'); g.add_argument('--preview',action='store_true'); args=p.parse_args()
    if args.self_test: self_test()
    else: print(json.dumps(import_research(apply=args.apply),indent=2,ensure_ascii=False))
