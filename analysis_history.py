"""Read-only ClipIntel historical analysis catalog; no AI calls."""
import argparse
import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from video_registry import normalize

ROOT = Path(__file__).resolve().parent
FIELDS = ('provider','model','mode','instructions','summary','key_takeaways','highlights')

def scan(root=ROOT, url=None):
    folder = Path(root).resolve() / 'analyses'
    target = normalize(url)[1] if url else None
    records, warnings = {}, []
    for path in sorted(folder.rglob('*.json')):
        try:
            if not path.resolve().is_relative_to(folder.resolve()):
                raise ValueError('File outside analysis directory')
            data = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(data, dict): raise ValueError('Expected object')
            canonical = normalize(data['url'])[1]
            if not isinstance(data.get('summary'), str) or not isinstance(data.get('highlights'), list) or not isinstance(data.get('key_takeaways', []), list):
                raise ValueError('Invalid analysis structure')
            if not all(isinstance(h,dict) for h in data['highlights']): raise ValueError('Invalid highlights')
            if target and canonical != target: continue
            identity = {'url':canonical, **{k:data.get(k) for k in FIELDS}}
            key = hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            modified = path.stat().st_mtime
            meta = dict(id=key,url=canonical,title=data.get('title'),mode=data.get('mode'),model=data.get('model'),provider=data.get('provider'),usage=data.get('usage'),highlight_count=len(data['highlights']),created_at=data.get('created_at') or datetime.fromtimestamp(modified,timezone.utc).isoformat(),date_source='record' if data.get('created_at') else 'file_modified',source_file=str(path.relative_to(folder)))
            old = records.get(key)
            if old is None or modified < old[0]: records[key]=(modified,meta,data)
        except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
            warnings.append(f'{path.relative_to(folder)}: {exc}')
    return sorted(records.values(),key=lambda r:(r[0],r[1]['id']),reverse=True),warnings

def list_analyses(root=ROOT,url=None):
    rows,warnings=scan(root,url)
    return {'analyses':[r[1] for r in rows],'warnings':warnings}

def get_analysis(analysis_id,root=ROOT):
    rows,_=scan(root)
    for _,meta,data in rows:
        if meta['id']==analysis_id:
            return {**data,'url':meta['url'],'history_id':analysis_id,'historical':True,'request_usage':{'input_tokens':0,'output_tokens':0,'total_tokens':0}}
    raise KeyError('Analysis not found')

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); folder=root/'analyses'; (folder/'cache').mkdir(parents=True)
        a=dict(url='https://youtu.be/L58bijT-v1E',title='Test',mode='review',model='test',provider='gemini',summary='Summary',key_takeaways=['Point'],highlights=[dict(start=1,end=2,title='Clip')],usage={'total_tokens':100})
        def put(name,data): (folder/name).write_text(json.dumps(data),encoding='utf-8')
        put('a.json',a); put('cache/a.json',{**a,'cached':True,'processing_time':0}); put('b.json',{**a,'mode':'clips'}); put('c.json',{**a,'url':'https://rumble.com/vtest.html'}); (folder/'bad.json').write_text('{')
        before={p:p.read_bytes() for p in folder.rglob('*.json')}
        r=list_analyses(root); assert len(r['analyses'])==3; print('PASS: Recursive discovery and duplicate elimination')
        assert len(r['warnings'])==1; print('PASS: Invalid file reporting')
        r=list_analyses(root,'https://www.youtube.com/watch?v=L58bijT-v1E'); assert len(r['analyses'])==2; print('PASS: Video URL filtering')
        assert {x['mode'] for x in r['analyses']}=={'review','clips'}; print('PASS: Distinct analyses preserved')
        m=r['analyses'][0]; assert m['usage']['total_tokens']==100 and m['date_source']=='file_modified'; print('PASS: Metadata and date provenance')
        d=get_analysis(m['id'],root); assert d['highlights']==a['highlights'] and d['key_takeaways']==a['key_takeaways'] and d['summary']==a['summary']; print('PASS: Full analysis retrieval')
        assert d['request_usage']['total_tokens']==0 and d['usage']['total_tokens']==100; print('PASS: Historical token accounting')
        try: get_analysis('../a.json',root); raise AssertionError('Unexpected result')
        except KeyError: pass
        print('PASS: Unknown ID rejected')
        assert before=={p:p.read_bytes() for p in folder.rglob('*.json')}; print('PASS: Original files unchanged')
    print('All 9 checks passed.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--self-test',action='store_true'); p.add_argument('--url'); p.add_argument('--get'); args=p.parse_args()
    if args.self_test: self_test()
    else: print(json.dumps(get_analysis(args.get) if args.get else list_analyses(url=args.url),indent=2,ensure_ascii=True))
