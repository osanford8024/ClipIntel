"""ClipIntel project collections, standalone SQLite engine."""
import argparse
import sqlite3
import tempfile
from pathlib import Path
from contextlib import contextmanager
from video_registry import VideoRegistry, DB_PATH

VERSION = '0.7.3'

class ProjectEngine:
    def __init__(self, path=DB_PATH):
        self.path = Path(path)
        VideoRegistry(self.path)
        with self.connect() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                description TEXT NOT NULL DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP)''')
            db.execute('''CREATE TABLE IF NOT EXISTS project_videos (
                project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
                video_id INTEGER NOT NULL REFERENCES videos(id) ON DELETE CASCADE,
                added_at TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project_id,video_id))''')
            db.execute('CREATE INDEX IF NOT EXISTS project_videos_video ON project_videos(video_id)')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def name(value):
        value = value.strip()
        if not value or len(value)>150:
            raise ValueError('Project name must contain 1–150 characters')
        return value

    def create(self, name, description=''):
        with self.connect() as db:
            try:
                ident = db.execute('INSERT INTO projects(name,description) VALUES (?,?)',(self.name(name),description)).lastrowid
            except sqlite3.IntegrityError as e:
                raise ValueError('Project name already exists') from e
        return self.get(ident)

    def get(self, project_id):
        with self.connect() as db:
            row = db.execute('SELECT p.*, (SELECT COUNT(*) FROM project_videos WHERE project_id=p.id) AS video_count FROM projects p WHERE p.id=?',(project_id,)).fetchone()
            return dict(row) if row else None

    def list(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT p.*, (SELECT COUNT(*) FROM project_videos WHERE project_id=p.id) AS video_count FROM projects p ORDER BY name COLLATE NOCASE')]

    def update(self, project_id, *, name=None, description=None):
        fields = {}
        if name is not None: fields['name'] = self.name(name)
        if description is not None: fields['description'] = description
        if fields:
            with self.connect() as db:
                try:
                    db.execute('UPDATE projects SET '+','.join(k+'=?' for k in fields)+',updated_at=CURRENT_TIMESTAMP WHERE id=?',(*fields.values(),project_id))
                except sqlite3.IntegrityError as e:
                    raise ValueError('Project name already exists') from e
        return self.get(project_id)

    def delete(self, project_id):
        with self.connect() as db:
            return bool(db.execute('DELETE FROM projects WHERE id=?',(project_id,)).rowcount)

    def add_video(self, project_id, video_id):
        with self.connect() as db:
            try:
                return bool(db.execute('INSERT INTO project_videos(project_id,video_id) VALUES (?,?) ON CONFLICT(project_id,video_id) DO NOTHING',(project_id,video_id)).rowcount)
            except sqlite3.IntegrityError as e:
                raise ValueError('Project or video does not exist') from e

    def remove_video(self, project_id, video_id):
        with self.connect() as db:
            return bool(db.execute('DELETE FROM project_videos WHERE project_id=? AND video_id=?',(project_id,video_id)).rowcount)

    def videos(self, project_id):
        with self.connect() as db:
            return [VideoRegistry.decode(r) for r in db.execute('SELECT v.* FROM videos v JOIN project_videos pv ON v.id=pv.video_id WHERE pv.project_id=? ORDER BY pv.added_at DESC,v.id DESC',(project_id,))]

    def projects_for_video(self, video_id):
        with self.connect() as db:
            return [dict(r) for r in db.execute('SELECT p.* FROM projects p JOIN project_videos pv ON p.id=pv.project_id WHERE pv.video_id=? ORDER BY p.name',(video_id,))]

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/'test.db'; registry=VideoRegistry(path)
        v=registry.register('https://youtu.be/L58bijT-v1E',title='Test')
        e=ProjectEngine(path)
        with e.connect() as db:
            db.execute('CREATE TABLE highlights(id INTEGER PRIMARY KEY, title TEXT)'); db.execute("INSERT INTO highlights VALUES(1,'preserved')")
        a=e.create('Research'); b=e.create('Content'); assert len(e.list())==2; print('PASS: Project creation and listing')
        try: e.create('research')
        except ValueError: pass
        else: raise AssertionError('Duplicate name accepted')
        print('PASS: Duplicate name protection')
        assert e.update(a['id'],name='Updated',description='Notes')['description']=='Notes'; print('PASS: Project editing')
        assert e.add_video(a['id'],v['id']) and e.add_video(b['id'],v['id']); assert len(e.projects_for_video(v['id']))==2; print('PASS: Multiple project membership')
        assert not e.add_video(a['id'],v['id']); assert e.get(a['id'])['video_count']==1; print('PASS: Duplicate membership protection')
        try: e.add_video(a['id'],99999)
        except ValueError: pass
        else: raise AssertionError('Invalid video accepted')
        print('PASS: Invalid membership rejected')
        assert ProjectEngine(path).videos(a['id'])[0]['id']==v['id']; print('PASS: Persistent membership')
        assert e.remove_video(a['id'],v['id']) and not e.videos(a['id']); print('PASS: Remove membership')
        assert e.delete(b['id']) and not e.projects_for_video(v['id']) and registry.get(v['id']); print('PASS: Project deletion preserves video')
        with e.connect() as db: assert db.execute('SELECT title FROM highlights').fetchone()[0]=='preserved'
        print('PASS: Existing highlights preserved')
    print('All 10 checks passed. Temporary database removed.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--self-test',action='store_true'); args=parser.parse_args()
    if args.self_test: self_test()
    else: parser.print_help()
