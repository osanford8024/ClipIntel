"""ClipIntel persistent job store, v0.8.0. No workers are started here."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse


def now():
    return datetime.now(timezone.utc).isoformat()


class JobStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else Path(__file__).resolve().parent / 'data' / 'jobs.db'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at)')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, job, request=None):
        record = dict(job)
        record.setdefault('type', 'transcript')
        record.setdefault('created_at', now())
        record.setdefault('status', 'queued')
        record.setdefault('stage', 'queued')
        record.setdefault('result', None)
        record.setdefault('error', None)
        record.setdefault('started_at', None)
        record.setdefault('completed_at', None)
        record['request'] = dict(request or {})
        if record['status'] != 'queued':
            raise ValueError('New jobs must be queued')
        with self.connection() as db:
            db.execute('INSERT INTO jobs VALUES (?, ?, ?, ?)', (record['job_id'], record['status'], record['created_at'], json.dumps(record, allow_nan=False)))
        return record

    def get(self, job_id):
        with self.connection() as db:
            row = db.execute('SELECT payload FROM jobs WHERE job_id=?', (job_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list(self, status=None, include_result=False):
        with self.connection() as db:
            rows = db.execute('SELECT payload FROM jobs' + (' WHERE status=?' if status else '') + ' ORDER BY created_at DESC, job_id', (status,) if status else ()).fetchall()
        records = [json.loads(row[0]) for row in rows]
        if not include_result:
            for record in records:
                record.pop('result', None)
        return records

    def update(self, job_id, **changes):
        if {'job_id', 'created_at', 'request', 'type'} & changes.keys():
            raise ValueError('Immutable job fields')
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            if not row:
                raise KeyError(job_id)
            record = json.loads(row[0])
            old = record['status']
            new = changes.get('status', old)
            allowed = {'queued': {'queued', 'processing', 'failed', 'interrupted'}, 'processing': {'processing', 'completed', 'failed', 'interrupted'}}
            if new not in allowed.get(old, set()):
                raise ValueError(f'Invalid job transition: {old} -> {new}')
            record.update(changes)
            if new == 'processing' and not record.get('started_at'):
                record['started_at'] = now()
            if new in ('completed', 'failed', 'interrupted') and not record.get('completed_at'):
                record['completed_at'] = now()
            db.execute('UPDATE jobs SET status=?, payload=? WHERE job_id=?', (new, json.dumps(record, allow_nan=False), job_id))
        return record

    def interrupt_unfinished(self):
        """Call only on exclusive server startup, never while workers run."""
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            rows = db.execute("SELECT job_id,payload FROM jobs WHERE status IN ('queued','processing')").fetchall()
            for job_id, payload in rows:
                record = json.loads(payload)
                record.update(status='interrupted', stage='interrupted', message='Server stopped before job completion.', completed_at=now())
                db.execute('UPDATE jobs SET status=?,payload=? WHERE job_id=?', ('interrupted', json.dumps(record), job_id))
        return len(rows)

    def clear(self):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('queued','processing') LIMIT 1").fetchone():
                raise RuntimeError('Active jobs exist')
            db.execute('DELETE FROM jobs')


def self_test():
    with TemporaryDirectory() as folder:
        path = Path(folder) / 'jobs.db'
        store = JobStore(path)
        def check(name, condition):
            assert condition, name
            print('PASS:', name)
        store.create({'job_id':'a'}, {'url':'example', 'force':False})
        check('Queued job creation', store.get('a')['status']=='queued')
        check('Request persistence', JobStore(path).get('a')['request']['url']=='example')
        try:
            store.create({'job_id':'a'})
        except sqlite3.IntegrityError:
            print('PASS: Duplicate ID rejected')
        else:
            raise AssertionError('Duplicate accepted')
        store.update('a', status='processing', stage='downloading', message='Working')
        check('Progress tracking', store.get('a')['stage']=='downloading' and bool(store.get('a')['started_at']))
        store.update('a', status='completed', result={'segments':[1,2]})
        check('Completed result persistence', JobStore(path).get('a')['result']=={'segments':[1,2]})
        store.create({'job_id':'b'}); store.update('b', status='failed', error='test error')
        check('Failure persistence', JobStore(path).get('b')['error']=='test error')
        check('Filtered listing', len(store.list('completed'))==1 and 'result' not in store.list('completed')[0])
        store.create({'job_id':'c'}); store.create({'job_id':'d'}); store.update('d', status='processing')
        check('Restart interruption recovery', JobStore(path).interrupt_unfinished()==2 and store.get('d')['status']=='interrupted' and store.get('c')['status']=='interrupted' and store.get('a')['status']=='completed')
        try:
            store.update('a', status='processing')
        except ValueError:
            print('PASS: Invalid transition rejected')
        else:
            raise AssertionError('Invalid transition accepted')
        store.create({'job_id':'e'})
        try:
            store.clear()
        except RuntimeError:
            print('PASS: Active job reset blocked')
        else:
            raise AssertionError('Active reset allowed')
        store.interrupt_unfinished(); store.clear()
        check('Safe history reset', store.list()==[])
    print('All 11 checks passed.')

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        parser.print_help()
