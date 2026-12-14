import os
import json
import re
import secrets
from pathlib import Path
from fastapi import FastAPI, HTTPException, Security, Depends
from fastapi.security import APIKeyHeader
from dotenv import load_dotenv
from pydantic import BaseModel
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from uuid import uuid4
from datetime import datetime, timezone
from transcript_engine import generate_transcript, normalize_url, detect_platform, find_cached_by_url, get_cache_paths
from analysis_engine import analyze_transcript, PRESETS

load_dotenv(Path(__file__).resolve().parent / '.env')
API_KEY = os.getenv('CLIPINTEL_API_KEY')
if not API_KEY:
    raise RuntimeError('CLIPINTEL_API_KEY is missing from the .env file.')

app = FastAPI(title='ClipIntel API', version='0.8.2', description='Local AI video transcription API')
api_key_header = APIKeyHeader(name='X-API-Key', auto_error=False)

def verify_api_key(api_key: str | None = Security(api_key_header)):
    if not api_key or not secrets.compare_digest(api_key.encode('utf-8'), API_KEY.encode('utf-8')):
        raise HTTPException(status_code=401, detail='Invalid or missing API key')
    return api_key

from job_engine import JobStore
from threading import RLock
from functools import wraps
job_store = JobStore()
jobs_lock = RLock()

@app.on_event('startup')
def recover_jobs():
    job_store.interrupt_unfinished()

def exclusive_submission(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with jobs_lock:
            return fn(*args, **kwargs)
    return wrapped

def submit_job(job, request, pool, worker, *args):
    job_store.create(job, request)
    try:
        pool.submit(worker, job['job_id'], *args)
    except Exception as exc:
        job_store.update(job['job_id'], status='failed', stage='failed', error=str(exc), message='Job submission failed.')
        raise HTTPException(status_code=503, detail='Job submission failed.') from exc
executor = ThreadPoolExecutor(max_workers=1)

class TranscriptRequest(BaseModel):
    url: str
    force: bool = False

def current_time():
    return datetime.now(timezone.utc).isoformat()

def update_job(job_id, **kwargs):
    with jobs_lock:
        job_store.update(job_id, **kwargs)

def process_transcript(job_id, url, force):
    update_job(job_id, status='processing', stage='initializing', message='Starting transcription...', started_at=current_time())
    def progress(stage, message):
        update_job(job_id, stage=stage, message=message)
    try:
        result = generate_transcript(url, force=force, progress_callback=progress)
        registry_warning = None
        registered_video = None
        try:
            path = get_cache_paths(result['platform'], result['video_id'])[0]
            registered_video = registry.register_transcript(result, path)
        except Exception as error:
            registry_warning = str(error)
        mark_search_dirty()
        update_job(job_id, video_registry_id=registered_video['id'] if registered_video else None, registry_warning=registry_warning)
        update_job(job_id, status='completed', stage='completed', message='Loaded cached transcript.' if result.get('cached') else 'Transcript ready.', completed_at=current_time(), result=result, source=result.get('source', 'legacy'), cached=result.get('cached', False))
    except Exception as error:
        update_job(job_id, status='failed', stage='failed', message='Transcription failed.', completed_at=current_time(), error=str(error))

@app.get('/')
def root():
    return {'application':'ClipIntel','version':app.version,'status':'online'}

@app.get('/health')
def health():
    return {'status':'healthy','supported_platforms':['youtube','rumble'],'version':app.version}

@app.post('/transcribe', status_code=202, dependencies=[Depends(verify_api_key)])
@exclusive_submission
def transcribe(request: TranscriptRequest):
    try:
        url = normalize_url(request.url.strip())
        platform = detect_platform(url)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    job_id = str(uuid4())
    job = {'job_id':job_id,'url':url,'platform':platform,'force':request.force,'status':'queued','stage':'queued','message':'Waiting to begin...','created_at':current_time(),'started_at':None,'completed_at':None,'result':None,'error':None,'source':None,'cached':None}
    submit_job(job, {"url":url,"force":request.force}, executor, process_transcript, url, request.force)
    return {'job_id':job_id,'status':'queued','platform':platform}

@app.get('/jobs', dependencies=[Depends(verify_api_key)])
def list_jobs():
    with jobs_lock:
        return job_store.list()

@app.get('/jobs/{job_id}', dependencies=[Depends(verify_api_key)])
def get_job(job_id: str):
    with jobs_lock:
        job = job_store.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail='Job not found')
        return job


class AnalysisRequest(BaseModel):
    url: str
    mode: str = 'review'
    instructions: str = ''
    force: bool = False

analysis_executor = ThreadPoolExecutor(max_workers=1)

def process_analysis(job_id, transcript, mode, instructions, force):
    update_job(job_id, status='processing', stage='analyzing', message='Analyzing transcript with AI...', started_at=current_time())
    try:
        result = analyze_transcript(transcript, mode, instructions, force=force, progress_callback=lambda stage, message: update_job(job_id, stage=stage, message=message))
        folder = Path(__file__).resolve().parent / 'analyses'
        folder.mkdir(exist_ok=True)
        stem = re.sub(r'[^a-zA-Z0-9_-]', '_', str(transcript.get('video_id', 'video')))
        path = folder / f'{transcript["platform"]}_{stem}_{mode}_{job_id}.json'
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        mark_search_dirty()
        update_job(job_id, status='completed', stage='completed', message='Loaded cached analysis.' if result['cached'] else 'Analysis ready.', completed_at=current_time(), result=result, cached=result['cached'])
    except Exception as error:
        update_job(job_id, status='failed', stage='failed', message='Analysis failed.', completed_at=current_time(), error=str(error))

@app.post('/analyze', status_code=202, dependencies=[Depends(verify_api_key)])
@exclusive_submission
def analyze(request: AnalysisRequest):
    if request.mode not in PRESETS or (request.mode == 'custom' and not request.instructions.strip()):
        raise HTTPException(status_code=400, detail='Invalid research mode or missing custom instructions.')
    try:
        url = normalize_url(request.url.strip())
        platform = detect_platform(url)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    transcript = find_cached_by_url(url)
    if not transcript:
        raise HTTPException(status_code=404, detail='No cached transcript. Generate a transcript first.')
    job_id = str(uuid4())
    job = {'job_id':job_id,'type':'analysis','url':url,'platform':platform,'mode':request.mode,'status':'queued','stage':'queued','message':'Waiting to analyze...','created_at':current_time(),'started_at':None,'completed_at':None,'result':None,'error':None}
    submit_job(job, {"url":url,"mode":request.mode,"instructions":request.instructions,"force":request.force}, analysis_executor, process_analysis, transcript, request.mode, request.instructions, request.force)
    return {'job_id':job_id,'status':'queued','platform':platform}

# Persistent highlight library
import sqlite3
from library_engine import HighlightLibrary
from pydantic import Field, ConfigDict

library = HighlightLibrary()

class HighlightRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    video_url: str
    title: str
    start: float
    end: float
    video_title: str = ''
    summary: str = ''
    relevance: float | None = None
    notes: str = ''
    tags: list[str] = Field(default_factory=list)

class HighlightUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str | None = None
    start: float | None = None
    end: float | None = None
    notes: str | None = None
    tags: list[str] | None = None

@app.post('/highlights', dependencies=[Depends(verify_api_key)])
def save_highlight(request: HighlightRequest):
    try:
        data = request.model_dump()
        data['video_url'] = normalize_url(data['video_url'])
        return library.save(**data)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

@app.get('/highlights', dependencies=[Depends(verify_api_key)])
def list_highlights(q: str = ''):
    return library.search(q)

@app.get('/highlights/{highlight_id}', dependencies=[Depends(verify_api_key)])
def get_highlight(highlight_id: int):
    result = library.get(highlight_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Highlight not found')
    return result

@app.patch('/highlights/{highlight_id}', dependencies=[Depends(verify_api_key)])
def update_highlight(highlight_id: int, request: HighlightUpdate):
    changes = request.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise HTTPException(status_code=400, detail='Highlight fields cannot be null')
    try:
        return library.update(highlight_id, **changes)
    except KeyError:
        raise HTTPException(status_code=404, detail='Highlight not found')
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail='A highlight with these boundaries already exists')

@app.delete('/highlights/{highlight_id}', dependencies=[Depends(verify_api_key)])
def delete_highlight(highlight_id: int):
    if not library.delete(highlight_id):
        raise HTTPException(status_code=404, detail='Highlight not found')
    return {'deleted': True, 'id': highlight_id}


# Background clip export
from clip_engine import export_clip
from export_history import ExportHistory
export_history = ExportHistory()
from typing import Literal

export_executor = ThreadPoolExecutor(max_workers=1)

class ExportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    highlight_id: int
    resolution: Literal['best', '1080', '720', '480'] = '1080'
    filename: str | None = None
    output_dir: str | None = None


def process_export(job_id, highlight, resolution, filename, output_dir):
    update_job(job_id, status='processing', stage='initializing', message='Starting clip export...', started_at=current_time())
    try:
        result = export_clip(highlight['video_url'], highlight['start'], highlight['end'], resolution=resolution, filename=filename, output_dir=output_dir, progress_callback=lambda stage, message: update_job(job_id, stage=stage, message=message))
        history_warning = None
        export_id = None
        try:
            export_id = export_history.record(job_id, highlight, resolution, result)['id']
        except Exception as error:
            history_warning = str(error)
        update_job(job_id, status='completed', stage='completed', message='Clip ready.', completed_at=current_time(), result=result, export_id=export_id, history_warning=history_warning)
    except Exception as error:
        update_job(job_id, status='failed', stage='failed', message='Clip export failed.', completed_at=current_time(), error=str(error))

@app.post('/export', status_code=202, dependencies=[Depends(verify_api_key)])
@exclusive_submission
def export_highlight(request: ExportRequest):
    highlight = library.get(request.highlight_id)
    if highlight is None:
        raise HTTPException(status_code=404, detail='Highlight not found')
    filename = (request.filename or highlight['title']).strip() or 'clip'
    output_dir = (request.output_dir or '').strip() or settings_engine.get()['export_folder']
    job_id = str(uuid4())
    job = {'job_id':job_id,'type':'export','highlight_id':request.highlight_id,'url':highlight['video_url'],'resolution':request.resolution,'status':'queued','stage':'queued','message':'Waiting to export...','created_at':current_time(),'started_at':None,'completed_at':None,'result':None,'error':None}
    submit_job(job, {"highlight_id":request.highlight_id,"resolution":request.resolution,"filename":filename,"output_dir":output_dir,"highlight":highlight}, export_executor, process_export, highlight, request.resolution, filename, output_dir)
    return {'job_id':job_id,'status':'queued','type':'export'}


# Persistent backend batch exports
from batch_engine import prepare_items, run_batch
from pydantic import Field

class BatchExportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    highlight_ids: list[int] = Field(min_length=1, max_length=100)
    resolution: Literal['best', '1080', '720', '480'] = '1080'
    output_dir: str | None = None
    request_id: str | None = Field(default=None, max_length=128)


def process_batch_export(job_id, highlights, resolution, output_dir):
    by_id = {h['id']: h for h in highlights}
    def export_one(item, progress):
        h = by_id[item['highlight_id']]
        result = export_clip(h['video_url'], h['start'], h['end'], resolution=resolution,
                             filename=h['title'].strip() or 'clip', output_dir=output_dir,
                             progress_callback=progress)
        try:
            result['export_id'] = export_history.record(item['export_job_id'], h, resolution, result)['id']
        except Exception as exc:
            result['history_warning'] = str(exc)
        return result
    try:
        run_batch(job_store, job_id, export_one)
    except Exception as exc:
        job = job_store.get(job_id)
        if job and job['status'] in ('queued', 'processing'):
            update_job(job_id, status='failed', stage='failed', error=str(exc), message='Batch processing failed.')


@app.post('/export/batch', status_code=202, dependencies=[Depends(verify_api_key)])
@exclusive_submission
def export_batch(request: BatchExportRequest):
    ids = list(dict.fromkeys(request.highlight_ids))
    output_dir = (request.output_dir or '').strip() or settings_engine.get()['export_folder']
    params = {'highlight_ids': ids, 'resolution': request.resolution, 'output_dir': output_dir,
              'request_id': request.request_id}
    for existing in job_store.list():
        if existing['type'] != 'batch_export':
            continue
        old = existing['request']
        same = all(old.get(k) == params[k] for k in ('highlight_ids', 'resolution', 'output_dir'))
        if request.request_id and old.get('request_id') == request.request_id:
            if not same:
                raise HTTPException(status_code=409, detail='Request ID already used with different parameters')
            return {'job_id': existing['job_id'], 'status': existing['status'], 'type': 'batch_export', 'reused': True}
        if same and existing['status'] in ('queued', 'processing'):
            return {'job_id': existing['job_id'], 'status': existing['status'], 'type': 'batch_export', 'reused': True}
    highlights = []
    for highlight_id in ids:
        h = library.get(highlight_id)
        if h is None:
            raise HTTPException(status_code=404, detail=f'Highlight {highlight_id} not found')
        highlights.append(h)
    items = prepare_items(highlights)
    job_id = str(uuid4())
    job = {'job_id': job_id, 'type': 'batch_export', 'items': items, 'total': len(items),
           'succeeded': 0, 'failed': 0, 'pending': len(items), 'status': 'queued',
           'stage': 'queued', 'message': 'Waiting to export batch...', 'created_at': current_time()}
    submit_job(job, {**params, 'highlights': highlights}, export_executor, process_batch_export,
               highlights, request.resolution, output_dir)
    return {'job_id': job_id, 'status': 'queued', 'type': 'batch_export', 'reused': False}


# Persistent video research registry
from video_registry import VideoRegistry
registry = VideoRegistry()

class VideoUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    notes: str | None = None
    tags: list[str] | None = None

@app.get('/videos', dependencies=[Depends(verify_api_key)])
def list_videos(q: str = ''):
    return registry.search(q)

@app.get('/videos/{video_id}', dependencies=[Depends(verify_api_key)])
def get_video(video_id: int):
    result = registry.get(video_id)
    if result is None:
        raise HTTPException(status_code=404, detail='Video not found')
    return result

@app.patch('/videos/{video_id}', dependencies=[Depends(verify_api_key)])
def update_video(video_id: int, request: VideoUpdate):
    changes = request.model_dump(exclude_unset=True)
    if any(value is None for value in changes.values()):
        raise HTTPException(status_code=400, detail='Video fields cannot be null')
    try:
        result = registry.update(video_id, **changes)
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if result is None:
        raise HTTPException(status_code=404, detail='Video not found')
    return result

from project_engine import ProjectEngine
projects = ProjectEngine()

class ProjectCreate(BaseModel):
    name: str
    description: str = ''

class ProjectUpdate(BaseModel):
    name: str | None = None
    description: str | None = None

class ProjectMembership(BaseModel):
    video_id: int

def require_project(project_id: int):
    result = projects.get(project_id)
    if result is None:
        raise HTTPException(404, 'Project not found')
    return result

def require_video(video_id: int):
    if registry.get(video_id) is None:
        raise HTTPException(404, 'Video not found')

@app.get('/projects', dependencies=[Depends(verify_api_key)])
def list_projects():
    return projects.list()

@app.post('/projects', status_code=201, dependencies=[Depends(verify_api_key)])
def create_project(request: ProjectCreate):
    try:
        return projects.create(request.name, request.description)
    except ValueError as error:
        raise HTTPException(409 if 'already exists' in str(error) else 422, str(error))

@app.get('/projects/{project_id}', dependencies=[Depends(verify_api_key)])
def get_project(project_id: int):
    return require_project(project_id)

@app.patch('/projects/{project_id}', dependencies=[Depends(verify_api_key)])
def update_project(project_id: int, request: ProjectUpdate):
    require_project(project_id)
    try:
        return projects.update(project_id, name=request.name, description=request.description)
    except ValueError as error:
        raise HTTPException(409 if 'already exists' in str(error) else 422, str(error))

@app.delete('/projects/{project_id}', dependencies=[Depends(verify_api_key)])
def delete_project(project_id: int):
    if not projects.delete(project_id):
        raise HTTPException(404, 'Project not found')
    return {'deleted': True, 'project_id': project_id}

@app.get('/projects/{project_id}/videos', dependencies=[Depends(verify_api_key)])
def list_project_videos(project_id: int):
    require_project(project_id)
    return projects.videos(project_id)

@app.post('/projects/{project_id}/videos', dependencies=[Depends(verify_api_key)])
def add_project_video(project_id: int, request: ProjectMembership):
    require_project(project_id)
    require_video(request.video_id)
    try:
        created = projects.add_video(project_id, request.video_id)
    except ValueError as error:
        raise HTTPException(404, str(error))
    return {'created': created, 'project_id': project_id, 'video_id': request.video_id}

@app.delete('/projects/{project_id}/videos/{video_id}', dependencies=[Depends(verify_api_key)])
def remove_project_video(project_id: int, video_id: int):
    require_project(project_id)
    require_video(video_id)
    return {'removed': projects.remove_video(project_id, video_id), 'project_id': project_id, 'video_id': video_id}

@app.get('/videos/{video_id}/projects', dependencies=[Depends(verify_api_key)])
def list_video_projects(video_id: int):
    require_video(video_id)
    return projects.projects_for_video(video_id)


# Global research search
from search_engine import SearchEngine, KINDS
from fastapi import Query, Request
from contextlib import closing

search_engine = SearchEngine()
search_lock = Lock()
search_dirty = True
search_last_build = None
search_warnings = []

def mark_search_dirty():
    global search_dirty
    with search_lock:
        search_dirty = True

import asyncio
request_gate = asyncio.Lock()

@app.middleware('http')
async def invalidate_search_after_write(request: Request, call_next):
    async with request_gate:
        return await dispatch_serialized(request, call_next)

async def dispatch_serialized(request, call_next):
    response = await call_next(request)
    if (request.method in ('POST', 'PATCH', 'DELETE')
        and request.url.path.split('/')[1:2] in (['videos'], ['highlights'], ['projects'])
        and 200 <= response.status_code < 300):
        # Avoid blocking the event loop while a search rebuild is running.
        from starlette.concurrency import run_in_threadpool
        await run_in_threadpool(mark_search_dirty)
    return response

def rebuild_search_locked():
    global search_dirty, search_last_build, search_warnings
    result = search_engine.rebuild()
    search_last_build = current_time()
    search_warnings = result['warnings']
    search_dirty = False
    return result

@app.get('/search/status', dependencies=[Depends(verify_api_key)])
def search_status():
    with search_lock:
        counts = dict.fromkeys(KINDS, 0)
        with closing(sqlite3.connect(search_engine.path)) as db:
            counts.update(dict(db.execute('SELECT kind, count(*) FROM research GROUP BY kind')))
        return {'counts': counts, 'dirty': search_dirty, 'last_rebuild': search_last_build, 'warnings': search_warnings}

@app.post('/search/rebuild', dependencies=[Depends(verify_api_key)])
def rebuild_search():
    with search_lock:
        return rebuild_search_locked()

@app.get('/search', dependencies=[Depends(verify_api_key)])
def global_search(q: str = Query(min_length=1, max_length=500), kind: Literal['all','video','transcript','analysis','highlight','project'] = 'all', limit: int = Query(default=50, ge=1, le=200)):
    with search_lock:
        if search_dirty:
            rebuild_search_locked()
        return search_engine.search(q, kind, limit)


# Persistent export history
@app.get('/exports', dependencies=[Depends(verify_api_key)])
def list_exports(q: str = '', highlight_id: int | None = None, limit: int = 100, offset: int = 0):
    return export_history.list(q=q, highlight_id=highlight_id, limit=limit, offset=offset)

@app.get('/exports/{export_id}', dependencies=[Depends(verify_api_key)])
def get_export(export_id: int):
    item = export_history.get(export_id)
    if item is None:
        raise HTTPException(status_code=404, detail='Export not found')
    return item

@app.delete('/exports/{export_id}', dependencies=[Depends(verify_api_key)])
def delete_export(export_id: int):
    if not export_history.delete(export_id):
        raise HTTPException(status_code=404, detail='Export not found')
    return {'deleted': True, 'export_id': export_id}

@app.post('/exports/{export_id}/open-folder', dependencies=[Depends(verify_api_key)])
def open_export_folder(export_id: int):
    item = get_export(export_id)
    folder = Path(item['path']).parent
    if not folder.is_dir():
        raise HTTPException(status_code=404, detail='Export folder not found')
    if os.name != 'nt':
        raise HTTPException(status_code=501, detail='Opening folders is supported on Windows only')
    try:
        os.startfile(str(folder))
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    return {'opened': True, 'path': str(folder)}


# Persistent application settings
from settings_engine import SettingsEngine
settings_engine = SettingsEngine()

class ExportSettingsRequest(BaseModel):
    export_folder: str | None = None

@app.get('/settings', dependencies=[Depends(verify_api_key)])
def get_settings():
    return settings_engine.get()

@app.put('/settings/export-folder', dependencies=[Depends(verify_api_key)])
def set_export_folder(request: ExportSettingsRequest):
    try:
        return settings_engine.set_export_folder(request.export_folder)
    except (ValueError, OSError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


# Data management (single Uvicorn worker only).
from data_reset import DataReset
class PersistentDataReset(DataReset):
    def paths(self):
        paths = super().paths()
        path = self.root / 'data/jobs.db'
        if path.resolve() != path or path.is_symlink():
            raise ValueError('Redirected job database path refused')
        return paths + [path]

reset_engine = PersistentDataReset()

class DataResetRequest(BaseModel):
    mode: Literal['research', 'full']
    confirmation: str

def require_idle():
    with jobs_lock:
        if any(j['status'] in ('queued', 'processing') for j in job_store.list()):
            raise HTTPException(status_code=409, detail='Wait for all background jobs to finish.')

@app.get('/data/status', dependencies=[Depends(verify_api_key)])
def data_status():
    root = reset_engine.root
    counts = {'jobs': len(job_store.list())}
    with closing(sqlite3.connect(root/'data/clipintel.db')) as db:
        for table in ('videos', 'highlights', 'projects', 'export_history'):
            counts[table] = db.execute('SELECT count(*) FROM '+table).fetchone()[0]
    for folder in ('transcripts', 'analyses'):
        counts[folder+'_json_files'] = sum(1 for p in (root/folder).rglob('*.json') if p.is_file())
    with jobs_lock:
        active = sum(j['status'] in ('queued', 'processing') for j in job_store.list())
    return {'counts': counts, 'active_jobs': active}

@app.post('/data/backup', dependencies=[Depends(verify_api_key)])
@exclusive_submission
def backup_data():
    require_idle()
    try:
        path = reset_engine.backup()
    except Exception as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    return {'backup_path': str(path)}

@app.post('/data/reset', dependencies=[Depends(verify_api_key)])
@exclusive_submission
def reset_data(request: DataResetRequest):
    global search_dirty, search_last_build, search_warnings
    if request.confirmation != 'RESET':
        raise HTTPException(status_code=400, detail='Exact RESET confirmation required.')
    require_idle()
    with search_lock:
        try:
            path = reset_engine.reset(request.mode, request.confirmation)
        except Exception as error:
            search_dirty = True
            raise HTTPException(status_code=500, detail=str(error)) from error
        search_dirty = True
        search_last_build = None
        search_warnings = []
    with jobs_lock:
        job_store.clear()
    return {'mode': request.mode, 'backup_path': str(path), 'reset': True}


from relocate_engine import relocate

class RelocateRequest(BaseModel):
    destination: str | None = None

@app.post('/exports/{export_id}/relocate', dependencies=[Depends(verify_api_key)])
def relocate_export(export_id: int, request: RelocateRequest):
    destination = (request.destination or '').strip() or settings_engine.get()['export_folder']
    try:
        return relocate(export_history, export_id, destination)
    except (KeyError, FileNotFoundError) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except FileExistsError as error:
        raise HTTPException(status_code=409, detail='Destination file already exists') from error
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    except OSError as error:
        raise HTTPException(status_code=500, detail=str(error)) from error

from historical_import import import_research

@app.get('/research/import/preview', dependencies=[Depends(verify_api_key)])
@exclusive_submission
def preview_historical_research():
    require_idle()
    try:
        return import_research(root=reset_engine.root, apply=False)
    except (OSError, sqlite3.Error, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error

@app.post('/research/import', dependencies=[Depends(verify_api_key)])
@exclusive_submission
def apply_historical_research():
    require_idle()
    try:
        return import_research(root=reset_engine.root, apply=True)
    except (OSError, sqlite3.Error, ValueError) as error:
        raise HTTPException(status_code=500, detail=str(error)) from error
    finally:
        # Even a partial import can change the registry. Refresh on next search.
        mark_search_dirty()


from analysis_history import list_analyses as list_historical_analyses, get_analysis as get_historical_analysis

@app.get('/analyses', dependencies=[Depends(verify_api_key)])
def analysis_catalog(url: str | None = None):
    try:
        return list_historical_analyses(root=reset_engine.root, url=url)
    except (ValueError, IndexError) as error:
        raise HTTPException(status_code=400, detail=str(error)) from error

@app.get('/analyses/{analysis_id}', dependencies=[Depends(verify_api_key)])
def historical_analysis(analysis_id: str):
    if not re.fullmatch(r'[0-9a-f]{64}', analysis_id):
        raise HTTPException(status_code=404, detail='Analysis not found')
    try:
        return get_historical_analysis(analysis_id, root=reset_engine.root)
    except KeyError as error:
        raise HTTPException(status_code=404, detail='Analysis not found') from error
