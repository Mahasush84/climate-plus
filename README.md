# 🌍 SajagGuard AI — Nepal Climate, Weather & Disaster Risk Evaluator

> **Hyper-local flood and landslide risk checker for Nepal**, combining live weather forecasts, real 5-point terrain slope calculation, site photo documentation, and official ICIMOD river-flood links in one zero-dependency web app.

## At a Glance (Hackathon Summary)

| Section | Summary |
| --- | --- |
| **Team and project** | **TEAM RS CUBE** — **SajagGuard AI** ([GitHub Repo](https://github.com/Mahasush84/climate-plus)) · Rachit Maharjan (Leader), Shreejesh Niraula (Coder), Shalin Sharma (Researcher), Shyamal Churasiya (Presenter) |
| **Problem** | Households and communities in Nepal face sudden monsoon floods, urban waterlogging, and landslides, but standard weather apps do not translate rainfall into *local* flood or slope risk for a specific street or house—or give clear preparedness steps. |
| **What it does** | Automatically detects your current location (or lets you search any place in Nepal), fetches live current & 5-day weather forecasts, calculates real terrain slope from a 5-point elevation grid, computes transparent Flood & Landslide risk scores (0–100), stores site photos & history in SQLite, and links directly to ICIMOD's official 54-hour river flash-flood forecast. |
| **How to run it** | Run `python app.py` (Python 3.9+, **no `pip install` needed**) and open **http://127.0.0.1:5000** — or double-click `index.html` for browser-only mode. |
| **Data** | Live APIs (no API keys required): [Open-Meteo Weather](https://open-meteo.com/en/docs), [Open-Meteo Geocoding](https://open-meteo.com/en/docs/geocoding-api), [Open-Elevation](https://open-elevation.com/), [OpenStreetMap Nominatim](https://nominatim.org/), [Google Maps Embed](https://maps.google.com/), and [ICIMOD Nepal Flash Flood Tool](https://tethys.icimod.org/apps/flashfloodnp/). |

---

## 👥 Team & Project

- **Project Name:** SajagGuard AI *(Nepal Climate, Weather & Disaster Risk Evaluator)*
- **Team Name:** TEAM RS CUBE
- **Team Members:**
  - **Rachit Maharjan** — Leader
  - **Shreejesh Niraula** — Coder
  - **Shalin Sharma** — Researcher
  - **Shyamal Churasiya** — Presenter
- **Repository:** https://github.com/Mahasush84/climate-plus

---

## ❗ The Problem

Every monsoon, floods, urban waterlogging, and landslides cause severe damage across Nepal's hills and river valleys. Two people living just a few kilometers apart—one on a steep hillside, another beside a valley riverbank—face completely different hazards during the same storm.

However, most residents currently have to choose between:
- **Generic weather apps** that only show temperature and rain chance without terrain or disaster-risk context, or
- **Technical hydrological portals** that are difficult to interpret quickly when deciding how to prepare a home or street.

People need a simple, accessible tool that answers: **"Based on tomorrow's weather and the terrain around *my exact location*, how high is my flood or landslide risk—and what should I do?"**

---

## 💡 What It Does (Solution)

**SajagGuard AI** is a fast, zero-setup web application that transforms live weather and terrain telemetry into a clear **0–100 Risk Assessment** and an **Actionable Safety Checklist**. It serves as a preliminary rapid-assessment and awareness tool for homeowners, local ward offices, or community volunteers—not a replacement for certified civil engineers.

SajagGuard AI brings hyper-local site context, live weather telemetry, and official river forecasts into one dashboard:

1. **Starts at Your Current Location:** On load, the app asks for browser GPS permission, centers the map on your position, resolves a readable place name via reverse geocoding, and immediately runs the risk analysis. *(Falls back cleanly to Kathmandu Valley if location access is declined.)*
2. **Easy Location Switching:** Search any place in Nepal, load demo presets (*Lalitpur Steep Hillside* or *Kuleshwor Riverbank*), enter manual coordinates, or click **Use My Location** to return.
3. **Live Weather & 5-Day Rainfall Outlook:** Displays current temperature, tomorrow's max/min temperature, rainfall (mm), rain probability (%), wind speed (km/h), and a 5-day rainfall bar chart.
4. **Real Terrain Slope & Aspect Calculation:** The Python backend queries a **5-point elevation grid** (center + North, South, East, West at ~100 m spacing) and uses central finite differences to compute local slope angle (degrees) and downslope direction (`N`, `NE`, `E`, `SE`, `S`, `SW`, `W`, `NW`).
5. **Transparent Risk Scoring (0–100):** Combines tomorrow's rain, rain probability, 3-day cumulative rain, elevation, computed slope, hazard focus (*Combined*, *Landslide*, or *Flood*), and attached photo evidence into an animated gauge and breakdown bars.
6. **Site Photo Upload & Documentation:** Attach multiple photos of retaining walls, slopes, cracks, or drains. In backend mode, images are validated and stored safely under `data/uploads/`.
7. **SQLite Assessment History & Reports:** Every backend analysis is persisted in a local SQLite database (`data/sajagguard.db`) so users can reopen past evaluations, **export JSON**, **print / save as PDF**, or delete records.
8. **Actionable Safety Checklist:** Generates tailored preparedness steps (e.g., clearing drains, inspecting retaining walls, monitoring DHM advisories, packing an emergency kit).
9. **Official River-Flood Cross-Check (ICIMOD):** Links directly to ICIMOD's official 54-hour river-segment flash-flood prediction tool for upstream river hazards (external link, because ICIMOD blocks iframe embedding).

---

## 📸 Screenshots

### Live Python Backend Dashboard (Preset A: Lalitpur Hillside)
Showing live **Python API** status, GPS **`Use My Location`** button, interactive map, computed **5-point terrain slope (`2.8° NW`)**, **0–100 risk gauge**, current & tomorrow's live weather, and the **5-day rainfall outlook**:

![SajagGuard AI Live Dashboard](assets/dashboard-live.jpg)

---

## 🏗️ How It Works (Architecture)

```mermaid
flowchart LR
    U["User Browser (index.html, script.js, styles.css)"] -->|"GPS / Search / Photos"| B["Python Backend (app.py, stdlib only)"]
    B -->|"5-day weather & geocoding"| OM["Open-Meteo APIs"]
    B -->|"5-point elevation grid"| OE["Open-Elevation API"]
    B -->|"Reverse geocoding"| NOM["OpenStreetMap Nominatim"]
    B -->|"Persist reports & photos"| DB["SQLite (data/sajagguard.db) + data/uploads/"]
    U -.->|"Embedded map"| GM["Google Maps Embed"]
    U -.->|"54-hr river flood cross-check"| IC["ICIMOD Flash Flood Portal"]
```

- **Zero external Python dependencies:** Uses only Python's standard library (`http.server`, `sqlite3`, `urllib`, `json`, `math`, `base64`, `pathlib`, `re`, `uuid`)—no `pip install`, no build step, and instant startup on Python 3.9+.
- **Graceful browser-only fallback:** If opened without `app.py`, the frontend detects that the backend is offline and calls Open-Meteo, Open-Elevation, and Nominatim directly in the browser.
- **Basic security hygiene:** Uses an explicit static file allowlist (so `app.py` and `data/sajagguard.db` cannot be downloaded), parameterized SQLite queries, coordinate/size/MIME validation, strict regex-checked photo filenames, and HTML escaping.

---

## 🚀 How to Run It

### Prerequisites
- **Python 3.9+** (tested on Python 3.15.3)
- Internet connection (for live weather, elevation, maps, and geocoding)
- Modern browser (Chrome / Edge / Firefox)

### Option 1: Full-Stack Mode (Recommended — Python Backend + SQLite)

```powershell
git clone https://github.com/Mahasush84/climate-plus.git
cd climate-plus
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.
- Click **Allow** when prompted for location access (or decline to inspect the Kathmandu Valley default).
- Look for the green **`Python API`** badge in the top-right header confirming the backend is connected.
- Press `Ctrl + C` in the terminal to stop the server.

### Option 2: Browser-Only Mode (No Python Needed)

Double-click `index.html` (or use the **Live Server** extension in VS Code).
All core weather, map, search, location, and risk features work directly in the browser, without SQLite history, server-side photo storage, or 5-point slope calculation.

### Backend API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Backend status, Python version, and saved assessment count |
| `GET` | `/api/search?q=<place>` | Proxies Nepal location search via Open-Meteo Geocoding |
| `GET` | `/api/reverse-geocode?lat=<lat>&lng=<lng>` | Converts coordinates into a readable area name via Nominatim |
| `POST` | `/api/analyze` | Fetches weather + 5-point slope, stores uploaded photos, computes risk, saves to SQLite |
| `GET` | `/api/history?limit=10` | Returns recent saved assessments from SQLite |
| `GET` | `/api/report/<id>?download=1` | Retrieves or downloads a saved assessment report as JSON |
| `DELETE` | `/api/history/<id>` | Deletes a saved assessment and cleans up its stored photos |

---

## 📊 Data Sources & Links

All data is fetched **live** with **zero API keys**:

| Data Type | Source | Used For | Link |
| --- | --- | --- | --- |
| Current & 5-day weather forecast | **Open-Meteo Forecast API** | Current temp, tomorrow's max/min temp, rain (mm), rain chance (%), wind speed, 5-day outlook | https://open-meteo.com/en/docs |
| Nepal location search | **Open-Meteo Geocoding API** | Search places in Nepal (`countryCode=NP`) | https://open-meteo.com/en/docs/geocoding-api |
| Elevation & terrain slope | **Open-Elevation API** | Elevation (m) + 5-point (~100 m) grid slope & aspect calculation | https://open-elevation.com/ |
| Reverse geocoding | **OpenStreetMap Nominatim** | Turning GPS coordinates into a readable place name | https://nominatim.org/ |
| Interactive site map | **Google Maps Embed** | Keyless visual map centered on the selected pin | https://maps.google.com/ |
| River flash-flood forecasts | **ICIMOD Nepal Flash Flood Prediction Tool** | Authoritative 54-hour river-segment upstream flood forecast (external link) | https://tethys.icimod.org/apps/flashfloodnp/ |

---

## 🧮 How Risk Scoring Works (Transparent Methodology)

Every score is calculated on a **0–100** scale (`< 40` Low Risk, `40–69` Moderate Risk, `≥ 70` High Risk):

- **Flood Score:** Combines tomorrow's rainfall (`rain_mm × 2.2`), rain probability (`prob × 0.30`), 3-day cumulative rain (up to `+12`), and terrain waterlogging potential (higher for flatter slopes `< 3°` and lower elevations `< 1310 m`).
- **Landslide Score:** Combines tomorrow's rainfall (`rain_mm × 2.0`), rain probability (`prob × 0.22`), 3-day cumulative rain (up to `+14`), and **computed slope angle** (`≥ 25°`: `+34`, `15–25°`: `+24`, `8–15°`: `+14`, `< 8°`: `+5`; falls back to elevation tier if slope grid is unavailable).
- **Evidence / Media Score:** `15` with no photos uploaded; `min(100, 40 + 15 × photo_count)` when site photos are attached.
- **Overall Risk Score (weighted by selected focus):**
  - *Combined:* `0.42 × Flood + 0.43 × Landslide + 0.15 × Media`
  - *Flood:* `0.75 × Flood + 0.10 × Landslide + 0.15 × Media`
  - *Landslide:* `0.75 × Landslide + 0.10 × Flood + 0.15 × Media`

---

## 📁 Project Structure

```text
climate-plus/
├── app.py              # Zero-dependency Python backend server + SQLite + 5-point slope calc
├── index.html          # Main dashboard UI (Tailwind CSS via CDN)
├── script.js           # Frontend logic, auto-geolocation, API client + browser-only fallback
├── styles.css          # Custom glassmorphism, gauge transition, and print/PDF styles
├── tailwind-config.js  # Tailwind configuration
├── assets/             # App screenshots displayed in README
├── .gitignore          # Excludes local data/ (SQLite DB & uploads) and __pycache__/
└── README.md           # Project documentation (this file)
```

---

## ⚠️ Prototype Disclaimer & Future Roadmap

> **Disclaimer:** SajagGuard AI is a student hackathon prototype built for climate awareness and preparedness education. It is **not** an official early-warning system. Always follow Nepal's Department of Hydrology and Meteorology (DHM) and local authorities during emergencies.

### Limitations Today
- Uploaded site photos are stored and documented in the report, **not yet automatically inspected** by a computer-vision model.
- Terrain slope is approximated from ~100 m Open-Elevation grid sampling, which does not capture small walls or hyper-local micro-slopes.

### Next Steps
- **Automated Photo Analysis:** Connect a vision model to detect visible wall cracks, blocked drains, standing water, or slope seepage in uploaded photos.
- **Official Alerts & SMS / Nepali Language:** Add Nepali (`नेपाली`) UI toggle and push/SMS alerts for high-risk thresholds.
- **Soil Moisture & River Proximity:** Incorporate historical rainfall saturation, soil-type maps, and distance-to-river datasets for even sharper hazard scoring.
- **Hosted Deployment:** Deploy the Python backend with HTTPS so mobile users can run GPS assessments seamlessly from any phone.
