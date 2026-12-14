"""ClipIntel v0.7.7: persistent successful export history."""
import argparse
import sqlite3
import tempfile
from pathlib import Path
from contextlib import contextmanager

DB_PATH = Path(__file__).resolve().parent / 'data' / 'clipintel.db'

class ExportHistory:
    def __init__(self, path=DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS export_history (
                id INTEGER PRIMARY KEY, job_id TEXT NOT NULL UNIQUE,
                highlight_id INTEGER, video_url TEXT NOT NULL, title TEXT NOT NULL,
                start REAL NOT NULL, end REAL NOT NULL, resolution TEXT NOT NULL,
                duration REAL NOT NULL, path TEXT NOT NULL, size_bytes INTEGER NOT NULL,
                elapsed_seconds REAL NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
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
        if row is None:
            return None
        item = dict(row)
        try:
            item['file_available'] = Path(item['path']).is_file()
        except OSError:
            item['file_available'] = False
        return item
    def record(self, job_id, highlight, resolution, result):
        """Record a completed export; retrying the same job is idempotent."""
        with self.connect() as db:
            db.execute('''INSERT INTO export_history
                (job_id,highlight_id,video_url,title,start,end,resolution,duration,path,size_bytes,elapsed_seconds)
                VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(job_id) DO NOTHING''',
                (job_id, highlight.get('id'), highlight['video_url'], highlight['title'],
                 highlight['start'], highlight['end'], str(resolution), result['duration'],
                 str(Path(result['path']).resolve()), result['size_bytes'], result['elapsed_seconds']))
            row = db.execute('SELECT * FROM export_history WHERE job_id=?',(job_id,)).fetchone()
        return self.decode(row)
    def get(self, export_id):
        with self.connect() as db:
            row = db.execute('SELECT * FROM export_history WHERE id=?',(export_id,)).fetchone()
        return self.decode(row)
    def list(self, q='', highlight_id=None, limit=100, offset=0):
        clauses, args = [], []
        if q:
            clauses.append('(instr(lower(title),lower(?))>0 OR instr(lower(video_url),lower(?))>0 OR instr(lower(path),lower(?))>0)')
            args.extend([q]*3)
        if highlight_id is not None:
            clauses.append('highlight_id=?'); args.append(highlight_id)
        sql = 'SELECT * FROM export_history' + (' WHERE '+' AND '.join(clauses) if clauses else '')
        with self.connect() as db:
            rows = db.execute(sql+' ORDER BY id DESC LIMIT ? OFFSET ?',args+[max(1,min(int(limit),500)),max(0,int(offset))]).fetchall()
        return [self.decode(row) for row in rows]
    def delete(self, export_id):
        """Remove history only; never delete the media file."""
        with self.connect() as db:
            return db.execute('DELETE FROM export_history WHERE id=?',(export_id,)).rowcount == 1

def self_test():
    def check(condition, label):
        assert condition, label
        print('PASS:',label)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp); dbpath=p/'test.db'; h=ExportHistory(dbpath)
        check(h.list()==[], 'Schema initialization')
        with h.connect() as db:
            db.execute('CREATE TABLE highlights (id INTEGER PRIMARY KEY)'); db.execute('INSERT INTO highlights VALUES (1)')
        clip=p/'sample.mp4'; clip.write_bytes(b'test')
        highlight=dict(id=1,video_url='https://www.youtube.com/watch?v=test',title='Automation demo',start=10,end=25)
        result=dict(path=str(clip),duration=15,size_bytes=4,elapsed_seconds=2)
        a=h.record('job1',highlight,'1080',result)
        check(a['duration']==15 and a['size_bytes']==4 and a['file_available'], 'Record export metadata')
        check(h.record('job1',highlight,'1080',result)['id']==a['id'] and len(h.list())==1,'Duplicate job protection')
        b=h.record('job2',highlight,'720',result)
        check(b['id']!=a['id'] and len(h.list(highlight_id=1))==2,'Multiple exports per highlight')
        check(len(ExportHistory(dbpath).list())==2,'Persistence')
        check(len(h.list(q='automation'))==2 and not h.list(q='missing'),'Search')
        check(h.list(limit=1)[0]['id']==b['id'] and h.list(limit=1,offset=1)[0]['id']==a['id'],'Ordering and pagination')
        check(h.delete(b['id']) and clip.exists() and h.get(b['id']) is None,'History deletion preserves file')
        clip.unlink(); check(not h.get(a['id'])['file_available'],'Missing file detection')
        with h.connect() as db:
            db.execute('DELETE FROM highlights WHERE id=1')
            check(db.execute('SELECT count(*) FROM export_history').fetchone()[0]==1,'Highlight deletion preserves export history')
    print('All 10 checks passed. Temporary files removed.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--self-test',action='store_true'); args=parser.parse_args()
    if args.self_test: self_test()
    else: parser.print_help()
