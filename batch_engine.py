"""Persistent batch execution using the existing JobStore. No network dependencies."""
from job_engine import JobStore
from tempfile import TemporaryDirectory
from pathlib import Path
import argparse


def prepare_items(highlights):
    seen = set()
    items = []
    for h in highlights:
        if h['id'] in seen:
            continue
        seen.add(h['id'])
        items.append({'highlight_id': h['id'], 'title': h['title'], 'status': 'queued', 'export_job_id': None})
    if not items:
        raise ValueError('Select at least one highlight')
    return items


def run_batch(store, job_id, export_one):
    """export_one(item, progress) returns result; raises on clip failure.
    Only one worker may claim a job. Terminal jobs cannot be replayed.
    """
    job = store.get(job_id)
    if not job or job['status'] != 'queued':
        raise ValueError('Batch is not queued')
    items = job['items']
    # Caller serializes execution on the export executor.
    store.update(job_id, status='processing', stage='exporting', message='Starting batch')
    def persist(**extra):
        store.update(job_id, items=items, total=len(items), succeeded=sum(i['status']=='completed' for i in items), failed=sum(i['status']=='failed' for i in items), pending=sum(i['status']=='queued' for i in items), **extra)
    for index, item in enumerate(items):
        item.update(status='processing', export_job_id=f'{job_id}:{index}')
        persist(message=f'Exporting {index+1} of {len(items)}')
        def progress(stage, message):
            persist(stage=stage, message=f'{index+1}/{len(items)}: {message}')
        try:
            item.update(status='completed', result=export_one(dict(item), progress))
        except Exception as exc:
            item.update(status='failed', error=str(exc))
        persist()
    failed = sum(i['status']=='failed' for i in items)
    persist(status='failed' if failed==len(items) else 'completed', stage='completed' if failed<len(items) else 'failed', message=f'{len(items)-failed}/{len(items)} clips exported', result={'items':items, 'partial_failure':0<failed<len(items)})


def self_test():
    with TemporaryDirectory() as tmp:
        s=JobStore(Path(tmp)/'jobs.db')
        def check(label, value):
            assert value, label
            print('PASS:', label)
        items=prepare_items([{'id':1,'title':'A'},{'id':1,'title':'A'},{'id':2,'title':'B'},{'id':3,'title':'C'}])
        check('Duplicate highlights removed',len(items)==3)
        s.create({'job_id':'batch','type':'batch_export','items':items},{'resolution':'1080'})
        check('Queue persisted',len(JobStore(s.path).get('batch')['items'])==3)
        calls=[]
        def export(item, progress):
            calls.append(item['highlight_id']); progress('encoding','Encoding')
            assert s.get('batch')['items'][len(calls)-1]['status']=='processing'
            if item['highlight_id']==2: raise RuntimeError('mock failure')
            return {'path':str(item['highlight_id'])+'.mp4'}
        run_batch(s,'batch',export)
        j=JobStore(s.path).get('batch')
        check('Sequential execution and continuation',calls==[1,2,3])
        check('Persistent progress counts',j['succeeded']==2 and j['failed']==1 and j['pending']==0)
        check('Partial failure recorded',j['result']['partial_failure'] and j['items'][1]['error']=='mock failure')
        check('Stable per-clip identifiers',j['items'][0]['export_job_id']=='batch:0')
        try: run_batch(s,'batch',export)
        except ValueError: print('PASS: Terminal replay rejected')
        else: raise AssertionError('Replay accepted')
        s.create({'job_id':'interrupted','type':'batch_export','items':items})
        s.interrupt_unfinished()
        check('Restart retains queue and results',s.get('interrupted')['status']=='interrupted' and s.get('batch')['succeeded']==2)
        s.create({'job_id':'bad','items':prepare_items([{'id':1,'title':'A'}])})
        def fail(*args): raise RuntimeError('failed')
        run_batch(s,'bad',fail)
        check('All-failed batch marked failed',s.get('bad')['status']=='failed')
    print('All 9 checks passed.')

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--self-test',action='store_true'); a=p.parse_args()
    if a.self_test: self_test()
    else: p.print_help()
