# ClipIntel

Local video research, AI analysis and clip export for content creators.

**Current verified baseline (December 12, 2026):** API v0.8.2 · Chrome extension v0.7.9.3. Pre-release, not yet v1.0.0.

## Purpose

ClipIntel turns YouTube and Rumble videos into searchable research and editing-ready clips. It is designed for a local Windows workflow, including video reviews, educational content and research for The Rogue Farmer and AI Contractor Lab.

## Quick start (existing installation)

Open Windows Terminal (PowerShell):

```powershell
cd "$HOME\Projects\ClipIntel"
.\.venv\Scripts\Activate.ps1
python -m uvicorn api:app --host 127.0.0.1 --port 8765
```

Leave the terminal running while using ClipIntel. Open a supported video in Chrome, open the ClipIntel side panel and check the connection indicator. API documentation is available at http://127.0.0.1:8765/docs and health at http://127.0.0.1:8765/health. Stop the server with Ctrl+C when all jobs are finished.

## Installation / recovery on Windows

Use the complete verified project backup, not an isolated API file. Prerequisites: Chrome, Python (tested with 3.13.5), FFmpeg/ffprobe on PATH, Node.js (tested with 22.17.1), and a Gemini API key for AI analysis.

From the restored project root, create a virtual environment if one does not exist:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
ffmpeg -version
ffprobe -version
node --version
python -m yt_dlp --version
```

Use the requirements file from a current verified installation. If unavailable, generate it from the working environment with `python -m pip freeze | Set-Content requirements.txt` before migrating. The stack includes FastAPI, Uvicorn, python-dotenv, yt-dlp, yt-dlp-ejs, curl_cffi, faster-whisper, PyAV and google-genai. PyAV 16.0.1 was pinned during Windows testing; avoid untested dependency upgrades.

Create or restore `.env` in the project root. Example (replace placeholders with private values):

```dotenv
CLIPINTEL_API_KEY=YOUR_LOCAL_SECRET
AI_PROVIDER=gemini
GEMINI_API_KEY=YOUR_GEMINI_KEY
GEMINI_MODEL=gemini-3.8-flash
GEMINI_FALLBACK_MODEL=gemini-3.5-flash
AI_FALLBACK_ENABLED=false
AI_MAX_RETRIES=3
AI_RETRY_DELAY=5
AI_CACHE_ENABLED=true
```

Model availability depends on your Gemini account. Never publish `.env`, API keys or private research. Keep the API bound to loopback and use a single Uvicorn worker.

### Chrome extension

1. Extract the verified extension ZIP into the project root.
2. Visit `chrome://extensions` and enable Developer mode.
3. Choose **Load unpacked** and select `clipintel-extension` (the folder containing `manifest.json`).
4. Open ClipIntel from the toolbar and enter the same local API key as in `.env`.
5. Start the backend and verify the connection. After updating extension files, click Reload on its Chrome extension card.

Chrome controls side panel placement and width. The extension is not currently distributed through the Chrome Web Store.

## Daily workflow

1. **Transcript:** Open a YouTube or Rumble video. Confirm the detected URL (or use the current-tab control). Generate a transcript. YouTube captions are preferred when available; local Faster-Whisper transcription is the fallback. Playback is not required. Search, copy or download the transcript as TXT/JSON. Click timestamps to seek in the matching video.
2. **AI Insights:** Choose review, summary, clips, actionable or custom analysis. Enter instructions if needed. Analyze the loaded transcript, inspect the summary, takeaways and timestamped highlights. Gemini receives transcript content and instructions; this step is not fully offline. Cached or historical retrieval does not require a new AI request. Force regeneration can incur new charges.
3. **Saved:** Save individual highlights or all highlights. Edit titles, start/end times, notes and tags. Preview against the matching source video or open the source. Export individual clips as MP4 (H.264/AAC) with a resolution limit of 480p, 720p, 1080p or best available. Actual quality depends on the source.
4. **Library:** Browse registered videos, load old transcripts, view saved highlights and previous analyses, and organize videos into projects. Open a historical analysis in AI Insights without rerunning Gemini. Manage exported files through Export History (open folder, copy path, relocate or remove history record).
5. **Search:** Search videos, transcript text, analyses, highlights and projects. Use category filters and quoted phrases. Rebuild the index if results appear stale.

### Batch exports — current version distinction

The existing extension supports selecting multiple saved highlights and exporting them sequentially. **Keep its side panel open** until the batch finishes. Backend v0.8.2 additionally supports a persistent batch endpoint that continues even when Chrome closes, as long as the Python server stays running. The extension has not yet been switched to that endpoint.

For backend batches, authorize Swagger with the local API key, use GET `/highlights` to find valid numeric IDs, then POST `/export/batch`:

```json
{
  "highlight_ids": [1, 2, 3],
  "resolution": "720",
  "output_dir": null,
  "request_id": "my-batch-001"
}
```

Replace IDs with actual saved highlights. Null output_dir uses the configured export folder. Monitor GET `/jobs/{job_id}` using the returned ID. Reusing the same request ID for the same submission prevents accidental duplication; use a new ID for an intentional new batch. Up to 100 highlights per batch. Individual clip failures do not stop the remaining clips.

## Settings and data management

Open the settings gear to configure the default export directory (normally `%USERPROFILE%\Videos\ClipIntel`), inspect research counts, create backups or import historical research. Preview historical import before registering missing videos; existing notes, tags and project assignments are preserved.

Research reset clears research while keeping export history; full reset also clears export history. Both clear persistent job history and create a backup. Exported MP4 files, settings and credentials are preserved. Reset requires explicit confirmation (`RESET`). Wait for active jobs to finish. **A successful destructive reset on the live dataset is still pending final acceptance testing.**

## Architecture and storage

```text
Chrome side panel -> authenticated local FastAPI -> Python workers
                                         |-> yt-dlp / FFmpeg / Faster-Whisper
                                         |-> Gemini API (AI analysis only)
                                         |-> JSON files / SQLite databases
```

| Location | Purpose |
|---|---|
| api.py | HTTP API and job orchestration |
| transcript_engine.py | Caption retrieval, transcription, cache |
| analysis_engine.py / analysis_history.py | AI analysis and historical retrieval |
| library_engine.py / video_registry.py / project_engine.py | Saved highlights, videos, projects |
| clip_engine.py / export_history.py / relocate_engine.py | Clip export and file management |
| search_engine.py / historical_import.py | Research search and import |
| settings_engine.py / data_reset.py | Settings, backup and reset |
| job_engine.py / batch_engine.py | Persistent jobs and batch execution |
| clipintel-extension/ | Chrome manifest, UI and background script |
| transcripts/ | Transcript JSON and text |
| analyses/ | Analysis JSON and cache |
| data/clipintel.db | Research and export records |
| data/search.db | SQLite FTS5 search index |
| data/jobs.db | Persistent job requests, progress and results |
| settings.json | Local export preferences |
| backups/ | Recovery snapshots |
| .env | Private credentials and AI configuration |

## API reference

Base URL: `http://127.0.0.1:8765`. All operational endpoints require `X-API-Key`. The root and health endpoints are public on the local server. Swagger provides authoritative request and response schemas.

| Method | Path | Purpose |
|---|---|---|
| GET | /, /health | Service information and health |
| POST | /transcribe | Queue transcription |
| POST | /analyze | Queue AI analysis |
| GET | /jobs, /jobs/{job_id} | Job history and status |
| GET, POST | /highlights | List/search or save highlights |
| GET, PATCH, DELETE | /highlights/{highlight_id} | Read, edit or delete highlight |
| POST | /export, /export/batch | Individual or batch export |
| GET | /exports, /exports/{export_id} | Export history |
| DELETE | /exports/{export_id} | Remove history record |
| POST | /exports/{export_id}/open-folder | Open containing folder |
| POST | /exports/{export_id}/relocate | Move exported file |
| GET | /videos | List registered videos |
| GET, PATCH | /videos/{video_id} | Read or update video metadata |
| GET, POST | /projects | List or create projects |
| GET, PATCH, DELETE | /projects/{project_id} | Manage project |
| GET, POST | /projects/{project_id}/videos | List or add project videos |
| DELETE | /projects/{project_id}/videos/{video_id} | Remove video from project |
| GET | /videos/{video_id}/projects | List video memberships |
| GET | /search, /search/status | Search and index status |
| POST | /search/rebuild | Rebuild search index |
| GET | /settings | Read settings |
| PUT | /settings/export-folder | Change default export folder |
| GET | /data/status | Research and job counts |
| POST | /data/backup, /data/reset | Backup or reset research |
| GET | /research/import/preview | Preview historical import |
| POST | /research/import | Register historical research |
| GET | /analyses, /analyses/{analysis_id} | List or retrieve historical analyses |

Example transcription body: `{"url":"https://www.youtube.com/watch?v=VIDEO_ID","force":false}`. Example analysis body: `{"url":"https://www.youtube.com/watch?v=VIDEO_ID","mode":"review","instructions":"","force":false}`. Long-running submissions return HTTP 202 and a job ID. Poll the job endpoint for results. Internal numeric video IDs differ from platform video IDs.

## Troubleshooting

| Symptom | Action |
|---|---|
| Extension disconnected | Start API; check /health and port 8765. |
| HTTP 401/403 from local API | Verify the local API key in extension or Swagger. |
| Source download HTTP 403/429 | Source restrictions or rate limits may apply. Wait and retry; inspect yt-dlp errors. Playback is not a proven fix. |
| YouTube captions unavailable | Allow local transcription fallback; long videos take longer on CPU. |
| Rumble transcript empty | Check whether the video contains clear speech. |
| Gemini 503 | Wait for service availability; prefer cached or historical results. |
| Timestamp does not seek | Open the matching source video and retry. |
| Export folder missing | Check Settings and write permissions; verify FFmpeg and available disk space. |
| Search results stale | Rebuild the index from Search. |
| Interrupted job | Inspect persistent job history and existing output files before manually resubmitting. |

## Backup and recovery

Use Settings > Data Management for research backups. For a complete version snapshot, stop the API after jobs finish, activate the working environment, then run from the project root:

```powershell
$backup = ".\backups\pre-mvp-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Path $backup -Force
Get-ChildItem -Force | Where-Object {
    $_.Name -notin @('backups','.venv','__pycache__','.git')
} | Copy-Item -Destination $backup -Recurse -Force
python -m pip freeze | Set-Content "$backup\requirements.txt"
Get-ChildItem $backup -Force
```

Keep snapshots private because they may contain credentials and research. External exported MP4s are not included; back those up separately. To recover, stop the API, preserve the current project, restore a matching snapshot into a separate project directory, recreate the environment if necessary, and verify the API and extension before replacing the working installation. There is no automated restore workflow documented or verified yet.

## Known limitations and release checklist

- Local Windows/Chrome application; not a hosted or multi-user service.
- Source availability, captions, rate limits and AI model availability can change.
- Interrupted jobs persist but do not automatically resume. Inspect output and history before retrying to avoid duplicate clips or charges.
- Current extension batch queue still requires an open panel; the backend batch endpoint does not.
- Use only content you have permission or another lawful basis to download, process and reuse. Fair use is context-dependent; the tool does not determine legality.

Remaining MVP work: connect extension batch UI to the backend, provide one-click startup, perform final end-to-end acceptance (including backup/reset on safe test data), fix blocking bugs, and create a v1.0.0 snapshot. Defer advanced recovery, dashboards, additional AI providers and automated short-form production until real usage establishes a need.

## Documentation status

Prepared from the verified development history and inspected API v0.8.2 and extension v0.7.9.3 source. This is a current-state guide, not a fresh installation certification. Dependency lockfile and live Windows settings remain local to the owner. No new live tests were performed while writing this document.
