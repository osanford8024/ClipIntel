"""ClipIntel local full-text research index, v0.7.5.1."""
import argparse
import json
import re
import sqlite3
import tempfile
from pathlib import Path
from contextlib import closing

VERSION = '0.7.5.1'
ROOT = Path(__file__).resolve().parent
KINDS = ('video', 'transcript', 'analysis', 'highlight', 'project')

def words(*values):
    return ' '.join(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in values if v is not None)

class SearchEngine:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.source = self.root / 'data' / 'clipintel.db'
        self.path = self.root / 'data' / 'search.db'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('CREATE VIRTUAL TABLE IF NOT EXISTS research USING fts5(kind UNINDEXED, ref UNINDEXED, url UNINDEXED, start UNINDEXED, end UNINDEXED, title, content, tokenize="unicode61")')

    def rebuild(self):
        counts = dict.fromkeys(KINDS, 0)
        warnings = []
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute('DELETE FROM research')
            seen = set()
            def add(kind, ref, url, title, content, start=None, end=None):
                if kind == 'analysis':
                    key = (url, start, end, ' '.join((content or '').split()), ' '.join((title or '').split()) if start is not None else '')
                    if key in seen: return
                    seen.add(key)
                db.execute('INSERT INTO research VALUES (?,?,?,?,?,?,?)', (kind,str(ref),url,start,end,title or '',content or ''))
                counts[kind] += 1
            if self.source.exists():
                with closing(sqlite3.connect(self.source.resolve().as_uri()+'?mode=ro', uri=True)) as src:
                    src.row_factory = sqlite3.Row
                    tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    for table, kind in [('videos','video'),('highlights','highlight'),('projects','project')]:
                        if table not in tables: continue
                        for row in src.execute('SELECT * FROM '+table):
                            r = dict(row)
                            add(kind,r['id'],r.get('url') or r.get('video_url'),r.get('title') or r.get('name'),words(*(r.get(k) for k in ('channel','notes','tags','summary','description','video_title','url'))),r.get('start'),r.get('end'))
            for folder, kind in [('transcripts','transcript'),('analyses','analysis')]:
                for path in sorted((self.root/folder).rglob('*.json')):
                    try:
                        r = json.loads(path.read_text(encoding='utf-8-sig'))
                        if not isinstance(r,dict): raise ValueError('Expected JSON object')
                        ref = str(path.relative_to(self.root))
                        url, title = r.get('url'), r.get('title') or path.stem
                        if kind == 'transcript':
                            for i,s in enumerate(r['segments']):
                                add(kind,f'{ref}#{i}',url,title,s['text'],s['start'],s['end'])
                        else:
                            if 'summary' not in r: continue
                            add(kind,ref,url,title,words(r['summary'],r.get('key_takeaways')))
                            for i,h in enumerate(r.get('highlights',[])):
                                add(kind,f'{ref}#{i}',url,h.get('title') or title,words(h.get('summary'),h.get('reason'),h.get('excerpt')),h.get('start'),h.get('end'))
                    except (ValueError,KeyError,TypeError,OSError,AttributeError) as exc:
                        warnings.append(f'{path.name}: {exc}')
        return {'counts':counts,'warnings':warnings}

    def search(self, query, kind='all', limit=50):
        if kind not in ('all',*KINDS): raise ValueError('Invalid search category')
        if not 1 <= limit <= 200: raise ValueError('Limit must be 1–200')
        # Quote user input rather than expose FTS operators; quoted phrases stay intact.
        terms = re.findall(r'"([^"\n]+)"|([^\s"]+)',query)
        tokens = [a or b for a,b in terms if re.search(r'\w',a or b)]
        if not tokens: return []
        expression = ' AND '.join('"'+t.replace('"','""')+'"' for t in tokens)
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute('''SELECT kind,ref,url,start,end,title,snippet(research,-1,'[',']',' … ',28) AS snippet,bm25(research,0,0,0,0,0,3,1) AS rank FROM research WHERE research MATCH ? AND (kind!='transcript' OR rowid IN (SELECT rowid FROM research WHERE research MATCH ?)) AND (?='all' OR kind=?) ORDER BY rank, rowid LIMIT ?''',(expression,'content : ('+expression+')',kind,kind,limit))]

def self_test():
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp); engine=SearchEngine(root)
        with closing(sqlite3.connect(engine.source)) as db, db:
            db.executescript("CREATE TABLE videos(id INTEGER,title TEXT,url TEXT,notes TEXT); INSERT INTO videos VALUES(1,'Automation','https://example.com','lead generation'); CREATE TABLE highlights(id INTEGER,title TEXT,notes TEXT,start REAL,end REAL); INSERT INTO highlights VALUES(1,'lead generation','notes',10,20); CREATE TABLE projects(id INTEGER,name TEXT,description TEXT); INSERT INTO projects VALUES(1,'Research','lead generation');")
        for folder,payload in [('transcripts',{'title':'Demo','url':'https://example.com','segments':[{'start':22,'end':30,'text':'lead generation works'}]}),('analyses',{'title':'Demo','summary':'lead generation','key_takeaways':['automation']})]:
            (root/folder).mkdir(); (root/folder/'test.json').write_text(json.dumps(payload),encoding='utf-8')
        original=engine.source.read_bytes()
        result=engine.rebuild(); assert result['counts']==dict.fromkeys(KINDS,1) and not result['warnings']; print('PASS: All five categories indexed')
        assert len(engine.search('lead generation'))==5; print('PASS: Global keyword search')
        assert len(engine.search('"lead generation"'))==5; print('PASS: Phrase search')
        r=engine.search('lead', 'transcript')[0]; assert r['start']==22 and r['end']==30; print('PASS: Category filter and timestamps')
        assert '[' in r['snippet']; print('PASS: Result snippets')
        assert not engine.search('nonexistent'); print('PASS: Empty results')
        assert engine.search('lead OR "')==[]; print('PASS: Literal query handling')
        engine.rebuild(); assert len(engine.search('lead'))==5; print('PASS: Rebuild without duplicates')
        assert SearchEngine(root).search('lead'); print('PASS: Persistent index')
        assert original==engine.source.read_bytes(); print('PASS: Source database unchanged')
        assert not engine.search('Demo', 'transcript'); print('PASS: Transcript title-only matches excluded')
        assert engine.search('Automation', 'video'); print('PASS: Video title matches retained')
        (root/'analyses'/'duplicate.json').write_bytes((root/'analyses'/'test.json').read_bytes())
        assert engine.rebuild()['counts']['analysis']==1; print('PASS: Identical analysis copies deduplicated')
        (root/'analyses'/'unique.json').write_text(json.dumps({'title':'Demo','summary':'different insight'}),encoding='utf-8')
        assert engine.rebuild()['counts']['analysis']==2; print('PASS: Distinct analysis retained')
    print('All 14 checks passed. Temporary files removed.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--self-test',action='store_true'); p.add_argument('--rebuild',action='store_true'); p.add_argument('--search'); p.add_argument('--kind',choices=('all',*KINDS),default='all'); p.add_argument('--limit',type=int,default=50); a=p.parse_args()
    if a.self_test: self_test()
    elif a.rebuild or a.search is not None:
        e=SearchEngine()
        if a.rebuild: print(json.dumps(e.rebuild(),indent=2,ensure_ascii=True))
        if a.search is not None: print(json.dumps(e.search(a.search,a.kind,a.limit),indent=2,ensure_ascii=True))
    else: p.print_help()
