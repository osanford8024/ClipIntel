# ClipIntel

**Local-first video research, transcript analysis, highlight discovery, and clip extraction.**

ClipIntel pairs a Chrome side-panel extension with a Python FastAPI backend. It is designed to help creators research source videos, evaluate potential commentary segments, and export working clips.

> **Development status:** MVP in progress. The code here is a development project, not a packaged, production-ready application. You must run the backend locally. Publishing this repository does not grant permission to reuse third-party videos.

## Features

- Timestamped video transcripts with caption-first extraction and speech-to-text fallback.
- AI-assisted analysis of source videos, including selectable review and research modes.
- Save and organize highlights, videos, and projects.
- Search across imported research.
- Export timestamped H.264/AAC clips, individually or through the backend batch API.
- Keep an export history and manage local output locations.
- Local SQLite storage for research data and jobs.

## Requirements

- Windows (current development/testing environment)
- Python 3.13 (currently used in development)
- FFmpeg and FFprobe available on PATH
- yt-dlp
- Node.js (used by yt-dlp for supported video extraction)
- Google Gemini API key for AI analysis
- Google Chrome

## Setup

1. Clone the repository.
2. Create and activate a Python virtual environment.
3. Install the Python dependencies listed in `requirements.txt`.
4. Create a local `.env` from `.env.example` and populate your own API keys.
5. Start the local backend:

```powershell
python -m uvicorn api:app --host 127.0.0.1 --port 8765
```

6. Open `http://127.0.0.1:8765/docs` for the local API.
7. In Chrome, open `chrome://extensions`, enable **Developer mode**, click **Load unpacked**, and select the `extension` folder.
8. Configure the extension with the same `CLIPINTEL_API_KEY` used by your local backend.

**Note:** Some third-party video platforms change access restrictions and caption behavior; successful extraction cannot be guaranteed.

## Repository structure

```text
ClipIntel/
├── api.py                 # FastAPI backend
├── transcript_engine.py   # Caption and speech-to-text pipeline
├── analysis_engine.py     # AI insight generation
├── clip_engine.py         # yt-dlp and FFmpeg clip exports
├── library_engine.py      # Saved highlights
├── video_registry.py      # Video catalog
├── project_engine.py      # Project organization
├── search_engine.py       # Research search index
├── export_history.py      # Clip export history
├── relocate_engine.py     # Move exported clips
├── settings_engine.py     # Local settings
├── data_reset.py          # Backup and research reset
├── historical_import.py   # Import earlier research
├── analysis_history.py    # Historical AI insights
├── job_engine.py          # Persistent background job state
├── batch_engine.py        # Batch export orchestration
├── extension/             # Chrome side-panel source
├── requirements.txt
└── .env.example
```

## Privacy and safety

API keys belong in a local `.env` file, **never in source control**. Research data, SQLite databases, downloaded media, and backups are excluded by `.gitignore`.

The backend API is designed to bind to loopback (`127.0.0.1`) on your own computer. Do not expose it to the public internet without additional security review.

Clips may be used in research, criticism, commentary, and education, but **fair use is a case-by-case legal analysis**. There is no universal safe clip length. You are responsible for checking rights, licensing, platform terms, and applicable law.

## Current limitations

- The backend's batch export API is newer than the current extension's batch workflow; verify the extension's behavior before leaving a batch unattended.
- Job interruption is recorded, but automatic recovery after a backend restart is not yet provided.
- This is a development snapshot. Reproduce and test the complete workflow on your own machine before relying on it.

## License

License selection is pending; no open-source license has been granted yet. Please do not assume the project is MIT-licensed unless and until a LICENSE file is added.
