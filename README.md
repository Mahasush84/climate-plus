# SajagGuard AI — Full-Stack Climate, Weather & Disaster Risk Evaluator

This project combines **TerraGuard AI** (interactive map, house/area photo upload, risk gauge, and safety checklist) with **Sajag Nepal** (live Nepal location search, Open-Meteo weather forecast, terrain slope analysis, and ICIMOD flood forecast link).

It includes a **zero-dependency Python backend** (`app.py`) using only the Python standard library + SQLite, and still falls back gracefully to browser-only mode if opened directly without Python.

## How to Run with Python Backend (Recommended)
No `pip install` needed — requires Python 3.9+ only.

```powershell
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

### Backend Features & Endpoints
- `GET /api/health` — Backend status and saved assessment count.
- `GET /api/search?q=<place>` — Live Nepal geocoding proxy (Open-Meteo).
- `POST /api/analyze` — Fetches live Open-Meteo weather (including **5-day rainfall outlook**), computes **real terrain slope & aspect** from a 5-point Open-Elevation grid, saves uploaded site photos under `data/uploads/`, scores flood/landslide risk, and stores the report in SQLite (`data/sajagguard.db`).
- `GET /api/history?limit=10` — Lists recent saved assessments.
- `GET /api/report/<id>?download=1` — Fetches or downloads a stored JSON report.
- `DELETE /api/history/<id>` — Deletes a saved assessment and its uploaded photos.

## Alternative: Browser-Only Mode
You can also double-click `index.html` (or use VS Code Live Server) without Python. In that mode the frontend calls Open-Meteo and Open-Elevation directly, without SQLite history or server-side slope computation.

## What It Does
- **Search any place in Nepal** or enter coordinates (or click Preset A / Preset B).
- **Predicts current & 5-day weather** (temp, tomorrow's rainfall mm, rain probability, wind speed) live from Open-Meteo.
- **Computes terrain elevation & slope** to evaluate flood & landslide risk transparently.
- **Uploads & stores multiple site photos** of your house/area safely on disk (backend mode).
- **Saves assessment history** in SQLite so you can reopen, export JSON, or delete past runs.
- **Links to the official ICIMOD Nepal Flash Flood Prediction Tool**.
