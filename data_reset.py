"""ClipIntel offline research backup/reset. Stop API before using.
Only known research paths are touched; no media or credentials are copied/deleted.
"""
import argparse
import json
import sqlite3
import tempfile
import shutil
import uuid
from pathlib import Path
from datetime import datetime, timezone
from contextlib import closing

ROOT = Path(__file__).resolve().parent
TABLES = ('project_videos', 'projects', 'highlights', 'videos')

class DataReset:
    def __init__(self, root=ROOT):
        self.root = Path(root).resolve()

    def paths(self):
        paths = [self.root / p for p in ('transcripts', 'analyses', 'data/clipintel.db', 'data/search.db')]
        for p in paths + [self.root/'backups']:
            if p.resolve() != p or p.is_symlink():
                raise ValueError(f'Redirected path refused: {p}')
        return paths

    def backup(self):
        paths = self.paths()
        dest = self.root/'backups'/('research-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
        dest.mkdir(parents=True, exist_ok=False)
        try:
            for p in paths:
                if not p.exists(): continue
                target = dest/p.relative_to(self.root)
                target.parent.mkdir(parents=True, exist_ok=True)
                if p.is_dir():
                    for child in p.rglob('*'):
                        if child.is_symlink() or child.resolve()!=child:
                            raise ValueError(f'Redirected path refused: {child}')
                    shutil.copytree(p,target)
                else:
                    with closing(sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(target)) as out:
                        src.backup(out)
                        if out.execute('PRAGMA integrity_check').fetchone()[0]!='ok':
                            raise RuntimeError('Backup integrity check failed')
            (dest/'manifest.json').write_text(json.dumps({'created_at':datetime.now(timezone.utc).isoformat(),'scope':'research and export history; excludes settings and credentials'},indent=2),encoding='utf-8')
        except Exception:
            shutil.rmtree(dest)
            raise
        return dest

    def reset(self, mode, confirmation):
        if mode not in ('research','full') or confirmation != 'RESET':
            raise ValueError('Valid mode and exact RESET confirmation required')
        paths = self.paths()
        backup = self.backup()
        try:
            dbpath = paths[2]
            if dbpath.exists():
                with closing(sqlite3.connect(dbpath,timeout=5)) as db, db:
                    db.execute('PRAGMA foreign_keys=ON')
                    db.execute('BEGIN IMMEDIATE')
                    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    if 'export_history' in tables:
                        if mode=='full': db.execute('DELETE FROM export_history')
                        else: db.execute('UPDATE export_history SET highlight_id=NULL')
                    for table in TABLES:
                        if table in tables: db.execute('DELETE FROM '+table)
            if paths[3].exists():
                with closing(sqlite3.connect(paths[3],timeout=5)) as db, db:
                    if db.execute("SELECT 1 FROM sqlite_master WHERE name='research'").fetchone(): db.execute('DELETE FROM research')
            for p in paths[:2]:
                if p.exists(): shutil.rmtree(p)
                p.mkdir(parents=True,exist_ok=True)
        except Exception as exc:
            raise RuntimeError(f'Reset may be partial. Backup preserved at {backup}: {exc}') from exc
        return backup

def self_test():
    def check(ok,label):
        assert ok,label
        print('PASS:',label)
    with tempfile.TemporaryDirectory() as tmp:
        r=Path(tmp); (r/'data').mkdir(); (r/'transcripts').mkdir(); (r/'analyses').mkdir()
        for p in ('transcripts/a.json','analyses/a.json','.env','settings.json','clip.mp4'): (r/p).write_text('test')
        with closing(sqlite3.connect(r/'data/clipintel.db')) as db, db:
            for t in TABLES: db.execute(f'CREATE TABLE {t}(id INTEGER)'); db.execute(f'INSERT INTO {t} VALUES(1)')
            db.execute('CREATE TABLE export_history(id INTEGER,highlight_id INTEGER)'); db.execute('INSERT INTO export_history VALUES(1,1)')
        with closing(sqlite3.connect(r/'data/search.db')) as db, db:
            db.execute('CREATE VIRTUAL TABLE research USING fts5(content)'); db.execute("INSERT INTO research VALUES('test')")
        e=DataReset(r); b=e.backup(); check((b/'transcripts/a.json').exists() and (b/'data/clipintel.db').exists(),'Backup research and databases')
        check(not (b/'.env').exists() and not (b/'settings.json').exists(),'Backup excludes credentials and settings')
        try: e.reset('full','wrong')
        except ValueError: pass
        else: raise AssertionError('Confirmation')
        check((r/'transcripts/a.json').exists(),'Confirmation protects data')
        b2=e.reset('research','RESET'); check(not list((r/'transcripts').iterdir()) and not list((r/'analyses').iterdir()),'Research files cleared')
        with closing(sqlite3.connect(r/'data/clipintel.db')) as db:
            check(all(db.execute(f'SELECT count(*) FROM {t}').fetchone()[0]==0 for t in TABLES),'Research tables cleared')
            check(db.execute('SELECT * FROM export_history').fetchall()==[(1,None)],'Research reset preserves export history')
        with closing(sqlite3.connect(r/'data/search.db')) as db: check(db.execute('SELECT count(*) FROM research').fetchone()[0]==0,'Search index cleared')
        b3=e.reset('full','RESET')
        with closing(sqlite3.connect(r/'data/clipintel.db')) as db: check(db.execute('SELECT count(*) FROM export_history').fetchone()[0]==0,'Full reset clears export history')
        check(all((r/p).read_text()=='test' for p in ('.env','settings.json','clip.mp4')),'Credentials settings and MP4 preserved')
        check(all(p.exists() for p in (b,b2,b3)),'Previous backups preserved')
    print('All 10 checks passed. Temporary files removed.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--self-test',action='store_true'); args=parser.parse_args()
    if args.self_test: self_test()
    else: parser.error('Only --self-test is enabled; live reset will be integrated separately.')
