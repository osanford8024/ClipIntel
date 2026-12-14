"""ClipIntel v0.7.0 persistent video registry; standard library only."""
import json
import sqlite3
import tempfile
from pathlib import Path
from contextlib import contextmanager, closing
from urllib.parse import urlparse, parse_qs
import re

VERSION = '0.7.0.1'
DB_PATH = Path(__file__).resolve().parent / 'data' / 'clipintel.db'

def normalize(url):
    p = urlparse(url.strip()); host = (p.hostname or '').lower()
    if p.scheme not in ('http','https'): raise ValueError('Invalid URL')
    if host == 'youtu.be' or host == 'youtube.com' or host.endswith('.youtube.com'):
        if host == 'youtu.be': vid = p.path.strip('/')
        elif p.path.startswith(('/shorts/','/live/','/embed/')): vid = p.path.split('/')[2]
        else: vid = parse_qs(p.query).get('v',[''])[0]
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}',vid): raise ValueError('Invalid YouTube ID')
        return 'youtube', 'https://www.youtube.com/watch?v='+vid, vid
    if host == 'rumble.com' or host.endswith('.rumble.com'):
        if not p.path.strip('/'): raise ValueError('Missing Rumble video path')
        return 'rumble','https://rumble.com'+p.path,None
    raise ValueError('Unsupported platform')

class VideoRegistry:
    def __init__(self,path=DB_PATH):
        self.path=Path(path); self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY, platform TEXT NOT NULL, platform_video_id TEXT,
            url TEXT NOT NULL UNIQUE, title TEXT NOT NULL DEFAULT '', channel TEXT,
            duration REAL, transcript_path TEXT, transcript_source TEXT,
            status TEXT NOT NULL DEFAULT 'registered', notes TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
            db.execute('CREATE UNIQUE INDEX IF NOT EXISTS videos_platform_id ON videos(platform,platform_video_id) WHERE platform_video_id IS NOT NULL')
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10); db.row_factory=sqlite3.Row
        try:
            with db: yield db
        finally: db.close()
    @staticmethod
    def decode(row):
        if row is None: return None
        d=dict(row); d['tags']=json.loads(d['tags']); return d
    def register(self,url,platform_video_id=None,**metadata):
        platform,url,derived=normalize(url)
        if derived and platform_video_id and derived != str(platform_video_id): raise ValueError('Video ID mismatch')
        vid=derived or (str(platform_video_id) if platform_video_id else None)
        allowed={'title','channel','duration','transcript_path','transcript_source','status'}
        if set(metadata)-allowed: raise ValueError('Unsupported metadata fields')
        fields={k:v for k,v in metadata.items() if v is not None and v!=''}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM videos WHERE url=? OR (platform=? AND platform_video_id=?)',(url,platform,vid)).fetchall()
            if len(row)>1: raise ValueError('Conflicting video identities')
            if row:
                ident=row[0]['id']
                if vid and row[0]['platform_video_id'] not in (None,vid): raise ValueError('Conflicting video ID')
                if vid: fields['platform_video_id']=vid
                if fields: db.execute('UPDATE videos SET '+','.join(k+'=?' for k in fields)+',updated_at=CURRENT_TIMESTAMP WHERE id=?',(*fields.values(),ident))
            else:
                fields=dict(platform=platform,url=url,platform_video_id=vid,**fields)
                ident=db.execute('INSERT INTO videos ('+','.join(fields)+') VALUES ('+','.join('?' for _ in fields)+')',tuple(fields.values())).lastrowid
            return self.decode(db.execute('SELECT * FROM videos WHERE id=?',(ident,)).fetchone())
    def get(self,video_id):
        with self.connect() as db: return self.decode(db.execute('SELECT * FROM videos WHERE id=?',(video_id,)).fetchone())
    def search(self,query=''):
        q='%'+query+'%'
        with self.connect() as db: return [self.decode(r) for r in db.execute('SELECT * FROM videos WHERE title LIKE ? OR url LIKE ? OR notes LIKE ? OR tags LIKE ? OR channel LIKE ? ORDER BY updated_at DESC,id DESC',(q,)*5)]
    def update(self,video_id,*,notes=None,tags=None):
        fields={}
        if notes is not None: fields['notes']=str(notes)
        if tags is not None:
            if not isinstance(tags,list) or not all(isinstance(t,str) for t in tags): raise ValueError('Tags must be a list of strings')
            fields['tags']=json.dumps(list(dict.fromkeys(t.strip() for t in tags if t.strip())),ensure_ascii=False)
        with self.connect() as db:
            if fields: db.execute('UPDATE videos SET '+','.join(k+'=?' for k in fields)+',updated_at=CURRENT_TIMESTAMP WHERE id=?',(*fields.values(),video_id))
            return self.decode(db.execute('SELECT * FROM videos WHERE id=?',(video_id,)).fetchone())
    def register_transcript(self,result,path=None):
        return self.register(result['url'],result.get('video_id'),title=result.get('title'),channel=result.get('channel'),duration=result.get('duration'),transcript_source=result.get('source'),transcript_path=str(path) if path else None,status='transcribed')

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'test.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('CREATE TABLE highlights(id INTEGER PRIMARY KEY, title TEXT)'); db.execute("INSERT INTO highlights VALUES(1,'preserved')")
        r=VideoRegistry(path); print('PASS: Registry schema created')
        a=r.register('https://youtu.be/L58bijT-v1E',title='Test video'); assert a['platform']=='youtube'; print('PASS: YouTube registration')
        b=r.register('https://www.youtube.com/watch?v=L58bijT-v1E&t=20',title='Updated'); assert a['id']==b['id'] and len(r.search())==1; print('PASS: Duplicate prevention')
        r.update(a['id'],notes='Research note',tags=['AI','AI']); assert r.get(a['id'])['tags']==['AI']; print('PASS: Notes and tags')
        r.register_transcript({'url':a['url'],'video_id':'L58bijT-v1E','source':'automatic_captions','duration':120},'transcripts/test.json'); assert r.get(a['id'])['notes']=='Research note' and r.get(a['id'])['status']=='transcribed'; print('PASS: Transcript metadata preserves notes')
        r.register('https://rumble.com/vtest.html','test'); assert len(r.search())==2; print('PASS: Rumble registration')
        assert VideoRegistry(path).search('Research note')[0]['id']==a['id']; print('PASS: Persistence and search')
        with closing(sqlite3.connect(path)) as db, db: assert db.execute('SELECT title FROM highlights').fetchone()[0]=='preserved'
        print('PASS: Existing highlights preserved')
    print('All 8 checks passed. Temporary database removed.')

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(); p.add_argument('--self-test',action='store_true'); p.add_argument('--init',action='store_true'); args=p.parse_args()
    if args.self_test: self_test()
    elif args.init: VideoRegistry(); print('Registry initialized:',DB_PATH)
    else: p.print_help()
