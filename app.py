#!/usr/bin/env python3
"""
SajagGuard AI — Zero-Dependency Python Backend
Serves the existing HTML/Tailwind/JS frontend and adds:
  - Live Nepal place search proxy (/api/search)
  - Weather forecast + batch terrain elevation & slope analysis (/api/analyze)
  - Server-side photo uploads saved safely under data/uploads/
  - SQLite persistence for assessment history (/api/history, /api/report/<id>)

Run:
  python app.py
Then open http://127.0.0.1:5000
"""

from __future__ import annotations

import base64
import contextlib
import json
import math
import mimetypes
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
DB_PATH = DATA_DIR / "sajagguard.db"

STATIC_ALLOWLIST = {
    "/": "index.html",
    "/index.html": "index.html",
    "/script.js": "script.js",
    "/styles.css": "styles.css",
    "/style.css": "style.css",
    "/tailwind-config.js": "tailwind-config.js",
}

ALLOWED_IMAGE_EXTS = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
SAFE_UPLOAD_NAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp|gif)$")
DATA_URL_RE = re.compile(r"^data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$")

MAX_REQUEST_BYTES = 25 * 1024 * 1024  # 25 MB (supports multiple photos)
MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 5 * 1024 * 1024  # 5 MB per photo
HTTP_TIMEOUT_SEC = 10
USER_AGENT = "SajagGuard-AI/1.0 (+https://github.com/Mahasush84/climate-plus)"


def init_storage() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS assessments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                location_label TEXT NOT NULL,
                lat REAL NOT NULL,
                lng REAL NOT NULL,
                elevation_m INTEGER,
                slope_deg REAL,
                slope_aspect TEXT,
                hazard_focus TEXT NOT NULL,
                tomorrow_date TEXT,
                overall_score INTEGER NOT NULL,
                flood_score INTEGER NOT NULL,
                landslide_score INTEGER NOT NULL,
                media_score INTEGER NOT NULL,
                risk_level TEXT NOT NULL,
                rain_mm REAL,
                rain_prob_pct REAL,
                wind_kmh REAL,
                curr_temp_c REAL,
                temp_max_c REAL,
                temp_min_c REAL,
                photos_json TEXT NOT NULL,
                report_json TEXT NOT NULL
            )
            """
        )
        conn.commit()


@contextlib.contextmanager
def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def fetch_json(url: str, timeout: int = HTTP_TIMEOUT_SEC) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def compass_aspect(dz_dx: float, dz_dy: float) -> str:
    """Return cardinal/intercardinal direction that the slope faces (downslope)."""
    if abs(dz_dx) < 1e-6 and abs(dz_dy) < 1e-6:
        return "Flat"
    # Downslope vector is (-dz_dx, -dz_dy) where +x is East, +y is North.
    angle = math.degrees(math.atan2(-dz_dx, -dz_dy)) % 360
    directions = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    idx = int((angle + 22.5) // 45) % 8
    return directions[idx]


def fetch_elevation_and_slope(lat: float, lng: float) -> dict[str, Any]:
    """
    Query Open-Elevation for center + N/S/E/W neighbors (~100 m spacing)
    to compute actual terrain slope (degrees) and downslope aspect.
    """
    step_m = 100.0
    d_lat = step_m / 111_320.0
    cos_lat = max(0.1, math.cos(math.radians(lat)))
    d_lng = step_m / (111_320.0 * cos_lat)

    points = [
        (lat, lng),           # 0: center
        (lat + d_lat, lng),   # 1: north
        (lat - d_lat, lng),   # 2: south
        (lat, lng + d_lng),   # 3: east
        (lat, lng - d_lng),   # 4: west
    ]
    loc_param = "|".join(f"{p_lat:.5f},{p_lng:.5f}" for p_lat, p_lng in points)
    url = f"https://api.open-elevation.com/api/v1/lookup?locations={loc_param}"

    try:
        data = fetch_json(url, timeout=8)
        results = data.get("results") or []
        if len(results) == 5:
            z_c, z_n, z_s, z_e, z_w = [float(r["elevation"]) for r in results]
            dz_dx = (z_e - z_w) / (2.0 * step_m)
            dz_dy = (z_n - z_s) / (2.0 * step_m)
            slope_rad = math.atan(math.sqrt(dz_dx * dz_dx + dz_dy * dz_dy))
            slope_deg = round(math.degrees(slope_rad), 1)
            return {
                "elevation_m": round(z_c),
                "slope_deg": slope_deg,
                "slope_aspect": compass_aspect(dz_dx, dz_dy),
                "source": "Open-Elevation (5-point terrain grid)",
            }
        if results:
            return {
                "elevation_m": round(float(results[0]["elevation"])),
                "slope_deg": None,
                "slope_aspect": None,
                "source": "Open-Elevation (single point)",
            }
    except Exception:
        pass

    return {
        "elevation_m": None,
        "slope_deg": None,
        "slope_aspect": None,
        "source": "fallback",
    }


def fetch_weather(lat: float, lng: float) -> dict[str, Any]:
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lng:.4f}",
            "current": "temperature_2m,relative_humidity_2m,precipitation,rain,wind_speed_10m",
            "daily": (
                "temperature_2m_max,temperature_2m_min,"
                "precipitation_sum,precipitation_probability_max,wind_speed_10m_max"
            ),
            "forecast_days": "5",
            "timezone": "auto",
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{params}"
    return fetch_json(url, timeout=HTTP_TIMEOUT_SEC)


def save_uploaded_photos(raw_photos: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_photos, list):
        return []

    saved: list[dict[str, Any]] = []
    for item in raw_photos[:MAX_PHOTOS]:
        if not isinstance(item, dict):
            continue
        orig_name = str(item.get("name") or "photo")[:120]
        # Strip any directory components from display name
        orig_name = Path(orig_name).name or "photo"
        data_url = str(item.get("dataUrl") or "")
        match = DATA_URL_RE.match(data_url.strip())
        if not match:
            continue

        mime_type = match.group(1).lower()
        ext = ALLOWED_IMAGE_EXTS.get(mime_type)
        if not ext:
            continue

        try:
            raw_bytes = base64.b64decode(match.group(2), validate=False)
        except Exception:
            continue

        if not raw_bytes or len(raw_bytes) > MAX_PHOTO_BYTES:
            continue

        filename = f"{uuid.uuid4().hex}{ext}"
        dest = (UPLOADS_DIR / filename).resolve()
        if dest.parent != UPLOADS_DIR.resolve():
            continue
        dest.write_bytes(raw_bytes)

        saved.append(
            {
                "name": orig_name,
                "saved_as": filename,
                "url": f"/uploads/{filename}",
                "size_kb": round(len(raw_bytes) / 1024, 1),
            }
        )
    return saved


def compute_assessment(
    lat: float,
    lng: float,
    label: str,
    hazard_focus: str,
    weather: dict[str, Any],
    terrain: dict[str, Any],
    saved_photos: list[dict[str, Any]],
) -> dict[str, Any]:
    elev_val = terrain["elevation_m"]
    if elev_val is None:
        elev_val = round(float(weather.get("elevation") or 1350))
    slope_deg = terrain["slope_deg"]
    slope_aspect = terrain["slope_aspect"]

    curr = weather.get("current") or {}
    daily = weather.get("daily") or {}
    times = daily.get("time") or []
    t_max_list = daily.get("temperature_2m_max") or []
    t_min_list = daily.get("temperature_2m_min") or []
    rain_list = daily.get("precipitation_sum") or []
    prob_list = daily.get("precipitation_probability_max") or []
    wind_list = daily.get("wind_speed_10m_max") or []

    idx = 1 if len(times) > 1 else 0
    tom_date = times[idx] if idx < len(times) else "Tomorrow"
    tom_max = t_max_list[idx] if idx < len(t_max_list) else None
    tom_min = t_min_list[idx] if idx < len(t_min_list) else None
    tom_rain = float(rain_list[idx] or 0.0) if idx < len(rain_list) else 0.0
    tom_prob = float(prob_list[idx] or 0.0) if idx < len(prob_list) else 0.0
    tom_wind = float(wind_list[idx] or 0.0) if idx < len(wind_list) else 0.0
    curr_temp = curr.get("temperature_2m")
    curr_humidity = curr.get("relative_humidity_2m")

    # 5-day outlook for dashboard visualization
    five_day_forecast = []
    for i in range(min(5, len(times))):
        five_day_forecast.append(
            {
                "date": times[i],
                "temp_max_c": t_max_list[i] if i < len(t_max_list) else None,
                "temp_min_c": t_min_list[i] if i < len(t_min_list) else None,
                "rain_mm": round(float(rain_list[i] or 0.0), 1) if i < len(rain_list) else 0.0,
                "rain_prob_pct": round(float(prob_list[i] or 0.0)) if i < len(prob_list) else 0,
                "wind_kmh": round(float(wind_list[i] or 0.0), 1) if i < len(wind_list) else 0.0,
            }
        )

    # Multi-day rain accumulation adds soil saturation signal
    near_term_rain = sum(d["rain_mm"] for d in five_day_forecast[:3])

    # Flood terrain factor: lower elevation + flatter slope holds waterlogging longer
    if slope_deg is not None:
        flood_terrain = 22 if slope_deg < 3.0 else (14 if slope_deg < 8.0 else 5)
        if elev_val < 1310:
            flood_terrain += 8
    else:
        flood_terrain = 22 if elev_val < 1310 else (12 if elev_val < 1400 else 4)

    # Landslide terrain factor: real slope angle is the primary physical driver
    if slope_deg is not None:
        if slope_deg >= 25.0:
            slope_factor = 34
        elif slope_deg >= 15.0:
            slope_factor = 24
        elif slope_deg >= 8.0:
            slope_factor = 14
        else:
            slope_factor = 5
    else:
        slope_factor = 28 if elev_val >= 1450 else (14 if elev_val >= 1320 else 4)

    flood_score = min(
        100,
        round(tom_rain * 2.2 + tom_prob * 0.30 + min(12, near_term_rain * 0.25) + flood_terrain),
    )
    landslide_score = min(
        100,
        round(tom_rain * 2.0 + tom_prob * 0.22 + min(14, near_term_rain * 0.30) + slope_factor),
    )

    photo_count = len(saved_photos)
    media_score = min(100, 40 + photo_count * 15) if photo_count > 0 else 15

    if hazard_focus == "flood":
        overall = round(flood_score * 0.75 + landslide_score * 0.10 + media_score * 0.15)
    elif hazard_focus == "landslide":
        overall = round(landslide_score * 0.75 + flood_score * 0.10 + media_score * 0.15)
    else:
        overall = round(flood_score * 0.42 + landslide_score * 0.43 + media_score * 0.15)

    if overall >= 70:
        level = "High Risk"
    elif overall >= 40:
        level = "Moderate Risk"
    else:
        level = "Low Risk"

    findings = [
        f"Elevation at ({lat:.4f}, {lng:.4f}) is approximately {elev_val} m above sea level.",
    ]
    if slope_deg is not None:
        aspect_note = f" facing {slope_aspect}" if slope_aspect and slope_aspect != "Flat" else ""
        findings.append(
            f"Estimated local terrain slope is {slope_deg:.1f}°{aspect_note} (computed from a 5-point Open-Elevation grid)."
        )
    findings.append(
        f"Tomorrow's forecast rainfall is {tom_rain:.1f} mm ({round(tom_prob)}% chance of rain), with {near_term_rain:.1f} mm over the next 3 days."
    )
    if slope_deg is not None and slope_deg >= 20:
        findings.append(
            "Steep slope angle increases surface runoff and landslide susceptibility after sustained rainfall."
        )
    elif elev_val < 1310 or (slope_deg is not None and slope_deg < 3.0):
        findings.append(
            "Low-lying or flat valley terrain may experience waterlogging if local drains are blocked during heavy rain."
        )
    else:
        findings.append(
            "Moderate terrain profile—monitor nearby retaining walls, streams, and drainage channels during intense showers."
        )

    if photo_count > 0:
        names = ", ".join(p["name"] for p in saved_photos)
        findings.append(
            f"{photo_count} site photo(s) uploaded and stored in the backend database ({names})."
        )
    else:
        findings.append(
            "No ground photos uploaded yet—add photos of retaining walls, slopes, or drains to document site conditions."
        )

    mitigations = []
    if flood_score >= 40:
        mitigations.append("Clear street drains, gutters, and culverts around your house before heavy rainfall arrives.")
        mitigations.append("Elevate electrical appliances, documents, and stored grain above ground level if in a low-lying area.")
    else:
        mitigations.append("Keep outdoor drainage paths free of debris as routine monsoon preparedness.")

    if landslide_score >= 40:
        mitigations.append("Inspect nearby retaining walls and slopes for fresh cracks, leaning trees, or muddy seepage.")
        mitigations.append("Avoid staying near steep cut-slopes during intense overnight rainfall.")
    else:
        mitigations.append("Monitor official DHM weather advisories and local ward notices for sudden storm updates.")

    mitigations.append("Keep an emergency kit ready (drinking water, torch, power bank, medicines, and important documents).")

    created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "project": "SajagGuard AI",
        "backend": True,
        "created_at": created_at,
        "location_label": label,
        "coordinates": {
            "lat": round(lat, 4),
            "lng": round(lng, 4),
            "elevation_m": elev_val,
            "slope_deg": slope_deg,
            "slope_aspect": slope_aspect,
            "terrain_source": terrain["source"],
        },
        "hazard_focus": hazard_focus,
        "tomorrow_date": tom_date,
        "current": {
            "temp_c": curr_temp,
            "humidity_pct": curr_humidity,
            "wind_kmh": curr.get("wind_speed_10m"),
            "precipitation_mm": curr.get("precipitation"),
        },
        "forecast": {
            "temp_max_c": tom_max,
            "temp_min_c": tom_min,
            "rain_mm": round(tom_rain, 1),
            "rain_prob_pct": round(tom_prob),
            "wind_kmh": round(tom_wind, 1),
            "three_day_rain_mm": round(near_term_rain, 1),
        },
        "five_day_forecast": five_day_forecast,
        "scores": {
            "overall": overall,
            "flood": flood_score,
            "landslide": landslide_score,
            "media": media_score,
        },
        "risk_level": level,
        "photos_attached": photo_count,
        "photo_names": [p["name"] for p in saved_photos],
        "saved_photos": saved_photos,
        "findings": findings,
        "mitigations": mitigations,
    }


def save_assessment(report: dict[str, Any]) -> int:
    coords = report["coordinates"]
    scores = report["scores"]
    forecast = report["forecast"]
    current = report["current"]

    with db_connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO assessments (
                created_at, location_label, lat, lng, elevation_m, slope_deg, slope_aspect,
                hazard_focus, tomorrow_date, overall_score, flood_score, landslide_score,
                media_score, risk_level, rain_mm, rain_prob_pct, wind_kmh,
                curr_temp_c, temp_max_c, temp_min_c, photos_json, report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report["created_at"],
                report["location_label"],
                coords["lat"],
                coords["lng"],
                coords["elevation_m"],
                coords["slope_deg"],
                coords["slope_aspect"],
                report["hazard_focus"],
                report["tomorrow_date"],
                scores["overall"],
                scores["flood"],
                scores["landslide"],
                scores["media"],
                report["risk_level"],
                forecast["rain_mm"],
                forecast["rain_prob_pct"],
                forecast["wind_kmh"],
                current["temp_c"],
                forecast["temp_max_c"],
                forecast["temp_min_c"],
                json.dumps(report["saved_photos"]),
                json.dumps(report),
            ),
        )
        conn.commit()
        report_id = int(cur.lastrowid)
        report["id"] = report_id
        conn.execute(
            "UPDATE assessments SET report_json = ? WHERE id = ?",
            (json.dumps(report), report_id),
        )
        conn.commit()
        return report_id


class SajagGuardHandler(BaseHTTPRequestHandler):
    server_version = "SajagGuardAI/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        sys.stdout.write(f"[{timestamp}] {self.address_string()} - {format % args}\n")

    def send_json(self, payload: Any, status: int = 200, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for key, value in extra_headers.items():
                self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, message: str, status: int = 400) -> None:
        self.send_json({"error": message}, status=status)

    def read_json_body(self) -> dict[str, Any]:
        length_raw = self.headers.get("Content-Length", "0")
        try:
            length = int(length_raw)
        except ValueError:
            raise ValueError("Invalid Content-Length header.")
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError("Request body is too large.")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object body.")
        return data

    def serve_static(self, path: str) -> None:
        rel_name = STATIC_ALLOWLIST.get(path)
        if not rel_name:
            self.send_error_json("Not found.", status=404)
            return
        file_path = (BASE_DIR / rel_name).resolve()
        if not file_path.is_file() or file_path.parent != BASE_DIR.resolve():
            self.send_error_json("File not found.", status=404)
            return
        data = file_path.read_bytes()
        content_type, _ = mimetypes.guess_type(str(file_path))
        if not content_type:
            content_type = "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "text/javascript"):
            content_type = f"{content_type}; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def serve_upload(self, filename: str) -> None:
        if not SAFE_UPLOAD_NAME_RE.match(filename):
            self.send_error_json("Invalid photo filename.", status=400)
            return
        file_path = (UPLOADS_DIR / filename).resolve()
        if not file_path.is_file() or file_path.parent != UPLOADS_DIR.resolve():
            self.send_error_json("Photo not found.", status=404)
            return
        data = file_path.read_bytes()
        content_type, _ = mimetypes.guess_type(str(file_path))
        self.send_response(200)
        self.send_header("Content-Type", content_type or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            with db_connect() as conn:
                count = conn.execute("SELECT COUNT(*) FROM assessments").fetchone()[0]
            self.send_json(
                {
                    "status": "ok",
                    "server": "SajagGuard AI Python Backend",
                    "python_version": sys.version.split()[0],
                    "assessments_count": count,
                    "database": str(DB_PATH.name),
                }
            )
            return

        if path == "/api/search":
            q = (query.get("q") or [""])[0].strip()
            if not q:
                self.send_json({"results": []})
                return
            if len(q) > 100:
                self.send_error_json("Search query is too long.", status=400)
                return
            params = urllib.parse.urlencode(
                {
                    "name": q,
                    "count": "6",
                    "language": "en",
                    "countryCode": "NP",
                    "format": "json",
                }
            )
            url = f"https://geocoding-api.open-meteo.com/v1/search?{params}"
            try:
                data = fetch_json(url, timeout=HTTP_TIMEOUT_SEC)
                self.send_json({"results": data.get("results") or []})
            except urllib.error.URLError as exc:
                self.send_error_json(f"Could not reach geocoding service: {exc}", status=502)
            except Exception:
                self.send_error_json("Search request failed.", status=502)
            return

        if path == "/api/reverse-geocode":
            try:
                lat = float((query.get("lat") or [""])[0])
                lng = float((query.get("lng") or [""])[0])
            except (TypeError, ValueError):
                self.send_error_json("Valid numeric 'lat' and 'lng' are required.", status=400)
                return
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                self.send_error_json("Coordinates out of valid range.", status=400)
                return
            params = urllib.parse.urlencode(
                {
                    "lat": f"{lat:.5f}",
                    "lon": f"{lng:.5f}",
                    "format": "jsonv2",
                    "zoom": "14",
                    "accept-language": "en",
                }
            )
            url = f"https://nominatim.openstreetmap.org/reverse?{params}"
            try:
                data = fetch_json(url, timeout=6)
                addr = data.get("address") or {}
                parts = []
                for key in ("suburb", "neighbourhood", "village", "town", "city", "municipality", "county", "state"):
                    val = addr.get(key)
                    if val and val not in parts:
                        parts.append(val)
                    if len(parts) >= 2:
                        break
                label = ", ".join(parts) if parts else (data.get("name") or f"Your Location ({lat:.4f}, {lng:.4f})")
                self.send_json(
                    {
                        "label": label,
                        "display_name": data.get("display_name") or label,
                        "country": addr.get("country"),
                    }
                )
            except Exception:
                self.send_json(
                    {
                        "label": "Your Current Location",
                        "display_name": f"{lat:.4f}, {lng:.4f}",
                        "country": None,
                    }
                )
            return

        if path == "/api/history":
            limit_raw = (query.get("limit") or ["10"])[0]
            try:
                limit = max(1, min(50, int(limit_raw)))
            except ValueError:
                limit = 10
            with db_connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, created_at, location_label, lat, lng, elevation_m, slope_deg,
                           slope_aspect, hazard_focus, tomorrow_date, overall_score,
                           flood_score, landslide_score, risk_level, rain_mm, photos_json
                    FROM assessments
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            items = []
            for row in rows:
                photos = json.loads(row["photos_json"] or "[]")
                items.append(
                    {
                        "id": row["id"],
                        "created_at": row["created_at"],
                        "location_label": row["location_label"],
                        "lat": row["lat"],
                        "lng": row["lng"],
                        "elevation_m": row["elevation_m"],
                        "slope_deg": row["slope_deg"],
                        "slope_aspect": row["slope_aspect"],
                        "hazard_focus": row["hazard_focus"],
                        "tomorrow_date": row["tomorrow_date"],
                        "overall_score": row["overall_score"],
                        "flood_score": row["flood_score"],
                        "landslide_score": row["landslide_score"],
                        "risk_level": row["risk_level"],
                        "rain_mm": row["rain_mm"],
                        "photo_count": len(photos),
                    }
                )
            self.send_json({"items": items})
            return

        report_match = re.match(r"^/api/report/(\d+)$", path)
        if report_match:
            report_id = int(report_match.group(1))
            with db_connect() as conn:
                row = conn.execute(
                    "SELECT report_json, tomorrow_date FROM assessments WHERE id = ?",
                    (report_id,),
                ).fetchone()
            if not row:
                self.send_error_json("Report not found.", status=404)
                return
            report = json.loads(row["report_json"])
            extra = None
            if (query.get("download") or ["0"])[0] == "1":
                date_tag = row["tomorrow_date"] or "assessment"
                extra = {
                    "Content-Disposition": f'attachment; filename="SajagGuard-AI-Report-{report_id}-{date_tag}.json"'
                }
            self.send_json(report, extra_headers=extra)
            return

        if path.startswith("/uploads/"):
            self.serve_upload(path[len("/uploads/"):])
            return

        self.serve_static(path)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/api/analyze":
            self.send_error_json("Not found.", status=404)
            return

        try:
            body = self.read_json_body()
        except ValueError as exc:
            self.send_error_json(str(exc), status=400)
            return
        except json.JSONDecodeError:
            self.send_error_json("Invalid JSON body.", status=400)
            return

        try:
            lat = float(body["lat"])
            lng = float(body["lng"])
        except (KeyError, TypeError, ValueError):
            self.send_error_json("Valid numeric 'lat' and 'lng' are required.", status=400)
            return

        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            self.send_error_json("Coordinates out of valid range.", status=400)
            return

        hazard_focus = str(body.get("hazard_focus") or "combined").lower()
        if hazard_focus not in ("combined", "landslide", "flood"):
            hazard_focus = "combined"

        label = str(body.get("label") or f"Location ({lat:.4f}, {lng:.4f})").strip()[:160]
        if not label:
            label = f"Location ({lat:.4f}, {lng:.4f})"

        try:
            weather = fetch_weather(lat, lng)
        except urllib.error.URLError as exc:
            self.send_error_json(f"Could not reach Open-Meteo weather API: {exc}", status=502)
            return
        except Exception:
            self.send_error_json("Weather forecast request failed.", status=502)
            return

        terrain = fetch_elevation_and_slope(lat, lng)
        saved_photos = save_uploaded_photos(body.get("photos"))
        report = compute_assessment(lat, lng, label, hazard_focus, weather, terrain, saved_photos)
        save_assessment(report)
        self.send_json(report, status=201)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        match = re.match(r"^/api/history/(\d+)$", parsed.path)
        if not match:
            self.send_error_json("Not found.", status=404)
            return
        report_id = int(match.group(1))
        with db_connect() as conn:
            row = conn.execute(
                "SELECT photos_json FROM assessments WHERE id = ?",
                (report_id,),
            ).fetchone()
            if not row:
                self.send_error_json("Assessment not found.", status=404)
                return
            photos = json.loads(row["photos_json"] or "[]")
            conn.execute("DELETE FROM assessments WHERE id = ?", (report_id,))
            conn.commit()

        # Remove stored photos from disk if any
        for photo in photos:
            saved_as = str(photo.get("saved_as") or "")
            if SAFE_UPLOAD_NAME_RE.match(saved_as):
                target = (UPLOADS_DIR / saved_as).resolve()
                if target.parent == UPLOADS_DIR.resolve() and target.is_file():
                    try:
                        target.unlink()
                    except OSError:
                        pass

        self.send_json({"deleted": True, "id": report_id})


def main() -> None:
    init_storage()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5000"))
    server = ThreadingHTTPServer((host, port), SajagGuardHandler)
    print(f"SajagGuard AI backend running at http://{host}:{port}")
    print(f"SQLite database: {DB_PATH}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
