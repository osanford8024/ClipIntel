"""ClipIntel highlight library. Standard library only."""
import sqlite3
import json
import math
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(__file__).resolve().parent / 'data' / 'clipintel.db'

class HighlightLibrary:
    def __init__(self, path=DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS highlights (
                id INTEGER PRIMARY KEY, video_url TEXT NOT NULL, video_title TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
                summary TEXT NOT NULL DEFAULT '', relevance REAL, notes TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(video_url,start,end),
                CHECK(start >= 0 AND end > start))''')
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()
    @staticmethod
    def decode(row):
        if row is None: return None
        result = dict(row)
        result['tags'] = json.loads(result['tags'])
        return result
    @staticmethod
    def bounds(start,end):
        start,end = float(start),float(end)
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            raise ValueError('Invalid highlight boundaries')
        return start,end
    @staticmethod
    def encode_tags(tags):
        if not isinstance(tags,list) or not all(isinstance(t,str) for t in tags):
            raise ValueError('Tags must be a list of strings')
        return json.dumps(list(dict.fromkeys(t.strip() for t in tags if t.strip())))
    def save(self, video_url, title, start, end, video_title='', summary='', relevance=None, notes='', tags=None):
        start,end = self.bounds(start,end)
        if not video_url.strip() or not title.strip(): raise ValueError('URL and title required')
        if relevance is not None and not 0 <= float(relevance) <= 100: raise ValueError('Invalid relevance')
        with self.connect() as db:
            cursor = db.execute('INSERT INTO highlights(video_url,title,start,end,video_title,summary,relevance,notes,tags) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(video_url,start,end) DO NOTHING', (video_url,title,start,end,video_title,summary,relevance,notes,self.encode_tags(tags or [])))
            result = self.decode(db.execute('SELECT * FROM highlights WHERE video_url=? AND start=? AND end=?',(video_url,start,end)).fetchone())
            result['created'] = cursor.rowcount == 1
            return result
    def get(self, highlight_id):
        with self.connect() as db:
            return self.decode(db.execute('SELECT * FROM highlights WHERE id=?',(highlight_id,)).fetchone())
    def search(self, query=''):
        with self.connect() as db:
            rows = db.execute('SELECT * FROM highlights ORDER BY id DESC').fetchall()
        query = query.casefold().strip()
        return [self.decode(r) for r in rows if not query or any(query in str(r[k]).casefold() for k in ('title','video_title','video_url','summary','notes','tags'))]
    def update(self, highlight_id, **changes):
        allowed = {'title','start','end','notes','tags'}
        if not changes.keys() <= allowed: raise ValueError('Unsupported field')
        with self.connect() as db:
            row = db.execute('SELECT * FROM highlights WHERE id=?',(highlight_id,)).fetchone()
            if row is None: raise KeyError(highlight_id)
            start,end = self.bounds(changes.get('start',row['start']),changes.get('end',row['end']))
            changes.update(start=start,end=end)
            if 'title' in changes and not changes['title'].strip(): raise ValueError('Title required')
            if 'tags' in changes: changes['tags'] = self.encode_tags(changes['tags'])
            db.execute('UPDATE highlights SET '+','.join(k+'=?' for k in changes)+',updated_at=CURRENT_TIMESTAMP WHERE id=?',(*changes.values(),highlight_id))
            return self.decode(db.execute('SELECT * FROM highlights WHERE id=?',(highlight_id,)).fetchone())
    def delete(self, highlight_id):
        with self.connect() as db:
            return db.execute('DELETE FROM highlights WHERE id=?',(highlight_id,)).rowcount == 1

def self_test():
    from tempfile import TemporaryDirectory
    with TemporaryDirectory() as tmp:
        path = Path(tmp)/'test.db'
        lib = HighlightLibrary(path)
        args = dict(video_url='https://www.youtube.com/watch?v=L58bijT-v1E', title='Test highlight',start=22,end=97,tags=['AI Contractor Lab'])
        a = lib.save(**args); assert a['created']; print('PASS: Save highlight')
        b = lib.save(**args); assert not b['created'] and a['id']==b['id']; print('PASS: Duplicate protection')
        lib = HighlightLibrary(path); assert lib.get(a['id']); print('PASS: Persistent storage')
        assert len(lib.search('contractor'))==1; print('PASS: Search and tags')
        c=lib.update(a['id'],notes='Review later',end=100); assert c['notes']=='Review later' and c['end']==100; print('PASS: Edit notes and timestamps')
        try: lib.update(a['id'],end=1)
        except ValueError: print('PASS: Invalid timestamp protection')
        else: raise AssertionError('Invalid timestamp accepted')
        assert lib.delete(a['id']) and not lib.search(); print('PASS: Delete highlight')
    print('All library tests passed. No production data modified.')

if __name__ == '__main__':
    self_test()
