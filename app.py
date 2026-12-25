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
import time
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
OLLAMA_BASE_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_PREFERRED_MODEL = os.environ.get("OLLAMA_MODEL", "sajagguard-qwen")
OLLAMA_FALLBACK_MODEL = "qwen2.5:1.5b"
OLLAMA_TIMEOUT_SEC = 90
MAX_CHAT_HISTORY_TURNS = 8
MAX_CHAT_MESSAGE_LEN = 1200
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


def post_json(url: str, payload: dict[str, Any], timeout: int = OLLAMA_TIMEOUT_SEC) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _match_ollama_model(models: list[str], target: str) -> str | None:
    target_lower = target.lower()
    for name in models:
        if name.lower() == target_lower or name.lower() == f"{target_lower}:latest":
            return name
    for name in models:
        if name.lower().startswith(f"{target_lower}:"):
            return name
    return None


def get_ollama_status() -> dict[str, Any]:
    try:
        data = fetch_json(f"{OLLAMA_BASE_URL}/api/tags", timeout=3)
        models = [str(m.get("name")) for m in (data.get("models") or []) if m.get("name")]
        selected = (
            _match_ollama_model(models, OLLAMA_PREFERRED_MODEL)
            or _match_ollama_model(models, OLLAMA_FALLBACK_MODEL)
        )
        return {
            "online": True,
            "ready": selected is not None,
            "model": selected,
            "preferred_model": OLLAMA_PREFERRED_MODEL,
            "is_specialized": bool(selected and selected.split(":")[0].lower() == OLLAMA_PREFERRED_MODEL.lower()),
            "available_models": models,
        }
    except Exception:
        return {
            "online": False,
            "ready": False,
            "model": None,
            "preferred_model": OLLAMA_PREFERRED_MODEL,
            "is_specialized": False,
            "available_models": [],
        }


def risk_label_for_score(score: Any) -> str:
    try:
        val = int(round(float(score)))
    except (TypeError, ValueError):
        return "Unknown"
    if val >= 70:
        return "High Risk"
    if val >= 40:
        return "Moderate Risk"
    return "Low Risk"


def slope_category(slope: Any) -> str:
    try:
        val = float(slope)
    except (TypeError, ValueError):
        return "unknown slope"
    if val >= 25.0:
        return "steep slope"
    if val >= 15.0:
        return "moderate-steep slope"
    if val >= 8.0:
        return "moderate slope"
    if val < 3.0:
        return "flat/gentle slope"
    return "gentle slope"


def format_assessment_context(report: dict[str, Any] | None) -> str:
    if not isinstance(report, dict) or not report:
        return "Assessment Context: No site analysis has been run yet. Ask the user to select a location and run analysis for exact scores."

    coords = report.get("coordinates") or {}
    curr = report.get("current") or {}
    forecast = report.get("forecast") or {}
    scores = report.get("scores") or {}
    label = str(report.get("location_label") or "Selected Location")
    lat = coords.get("lat")
    lng = coords.get("lng")
    elev = coords.get("elevation_m")
    slope = coords.get("slope_deg")
    aspect = coords.get("slope_aspect")
    if slope is not None:
        dir_part = f" facing {aspect}" if aspect and aspect != "Flat" else ""
        slope_str = f"{slope} deg{dir_part} ({slope_category(slope)})"
    else:
        slope_str = "unavailable"

    tom_date = report.get("tomorrow_date") or "Tomorrow"
    rain_mm = forecast.get("rain_mm", 0)
    rain_prob = forecast.get("rain_prob_pct", 0)
    t_max = forecast.get("temp_max_c", "N/A")
    t_min = forecast.get("temp_min_c", "N/A")
    wind = forecast.get("wind_kmh", "N/A")
    three_day = forecast.get("three_day_rain_mm")
    if three_day is None and isinstance(report.get("five_day_forecast"), list):
        three_day = round(sum(float(d.get("rain_mm") or 0) for d in report["five_day_forecast"][:3]), 1)
    three_day_str = f"{three_day} mm" if three_day is not None else "N/A"

    photos_attached = int(report.get("photos_attached") or 0)
    focus = str(report.get("hazard_focus") or "combined")
    curr_temp = curr.get("temp_c")
    curr_temp_str = f"{curr_temp} C" if curr_temp is not None else "N/A"

    overall_val = scores.get("overall", "N/A")
    flood_val = scores.get("flood", "N/A")
    landslide_val = scores.get("landslide", "N/A")
    media_val = scores.get("media", "N/A")
    overall_lbl = report.get("risk_level") or risk_label_for_score(overall_val)
    flood_lbl = risk_label_for_score(flood_val)
    landslide_lbl = risk_label_for_score(landslide_val)

    five_day_summary = ""
    days = report.get("five_day_forecast") or []
    if isinstance(days, list) and days:
        parts = [
            f"{d.get('date')}: {d.get('rain_mm', 0)} mm ({d.get('rain_prob_pct', 0)}%)"
            for d in days[:5]
        ]
        five_day_summary = "\n5-Day Rainfall: " + " | ".join(parts)

    mitigations = report.get("mitigations") or []
    checklist_summary = ""
    if isinstance(mitigations, list) and mitigations:
        checklist_summary = "\nWebsite Safety Checklist: " + " | ".join(str(m) for m in mitigations[:4])

    return (
        f"Assessment Context:\n"
        f"Location: {label} ({lat}, {lng})\n"
        f"Elevation: {elev} m | Measured Slope: {slope_str}\n"
        f"Hazard Focus: {focus}\n"
        f"Current Temp: {curr_temp_str}\n"
        f"Tomorrow ({tom_date}): Rain {rain_mm} mm ({rain_prob}% chance), Temp {t_max}/{t_min} C, Wind {wind} km/h, 3-day rain {three_day_str}"
        f"{five_day_summary}\n"
        f"Scores: Overall {overall_val}/100 ({overall_lbl}) | "
        f"Flood {flood_val}/100 ({flood_lbl}) | Landslide {landslide_val}/100 ({landslide_lbl}) | "
        f"Media {media_val}/100 ({photos_attached} photos attached)"
        f"{checklist_summary}"
    )


NEPAL_PLACE_STOPWORDS = {
    "a", "an", "the", "my", "me", "our", "your", "this", "that", "these", "those",
    "here", "there", "home", "house", "street", "area", "place", "location", "site",
    "city", "town", "village", "district", "region", "valley", "hill", "hills", "hillside",
    "river", "riverbank", "slope", "elevation", "terrain", "ground", "wall", "drain", "drains",
    "flood", "floods", "flooding", "landslide", "landslides", "waterlogging", "disaster",
    "weather", "forecast", "rain", "rainfall", "monsoon", "storm", "wind", "temp", "temperature",
    "risk", "score", "scores", "level", "levels", "condition", "conditions", "status", "report",
    "prediction", "data", "analysis", "assessment", "safety", "safe", "danger", "dangerous",
    "high", "moderate", "low", "combined", "overall", "media", "photo", "photos", "image",
    "images", "picture", "pictures", "crack", "cracks", "seepage", "evidence",
    "suggestion", "suggestions", "advice", "tip", "tips", "step", "steps", "plan", "action",
    "actions", "checklist", "recommend", "recommended", "recommendation", "recommendations",
    "today", "tomorrow", "tonight", "yesterday", "week", "days", "day", "night", "now", "currently",
    "right", "next", "upcoming", "future", "please", "tell", "give", "show", "check", "explain",
    "about", "what", "how", "why", "when", "where", "which", "who", "is", "are", "was", "were",
    "be", "been", "being", "can", "could", "should", "would", "will", "shall", "do", "does",
    "did", "have", "has", "had", "it", "its", "of", "in", "on", "at", "for", "to", "from", "with",
    "near", "around", "by", "and", "or", "but", "if", "so", "not", "no", "yes", "any", "some",
    "much", "many", "very", "more", "most", "less", "least", "affect", "affected", "impact",
    "upstream", "downstream", "icimod", "dhm", "nepal", "qwen", "ai", "sajagguard", "pack",
    "emergency", "kit", "prepare", "preparedness", "keep", "ready", "items", "uploaded", "inspect",
    "visible", "see", "look", "looks", "make", "need", "know", "want", "like", "good", "bad",
    "better", "worse", "level", "levels", "this", "that", "there", "me", "you", "us", "they",
    "english", "nepali", "summary", "briefing",
}

KNOWN_NEPAL_PLACES = [
    "kathmandu", "lalitpur", "patan", "bhaktapur", "pokhara", "birgunj", "biratnagar",
    "bharatpur", "chitwan", "butwal", "bhairahawa", "dharan", "itahari", "hetauda",
    "janakpur", "nepalgunj", "dhangadhi", "ghorahi", "tulsipur", "banepa", "dhulikhel",
    "kuleshwor", "chandragiri", "nagarkot", "sindhupalchok", "mustang", "jomsom", "manang",
    "ilam", "lukla", "namche", "palpa", "tansen", "gorkha", "kavre", "dolakha", "rasuwa",
    "syangja", "lamjung", "tanahun", "baglung", "jumla", "surkhet", "jhapa", "damak",
    "birtamode", "kirtipur", "tokha", "budhanilkantha", "godawari", "suryabinayak",
    "madhyapur", "thimi", "lumbini", "nuwakot", "dhading", "makwanpur", "sunsari",
    "morang", "rupandehi", "kaski", "dang", "banke", "bardiya", "kailali", "kanchanpur",
    "solukhumbu", "sankhuwasabha", "taplejung", "panchthar", "terhathum", "bhojpur",
    "khotang", "okhaldhunga", "udayapur", "saptari", "siraha", "dhanusha", "mahottari",
    "sarlahi", "rautahat", "bara", "parsa", "nawalparasi", "kapilvastu", "arghakhanchi",
    "gulmi", "pyuthan", "rolpa", "rukum", "salyan", "dailekh", "jajarkot", "kalikot",
    "mugu", "humla", "dolpa", "bajura", "bajhang", "achham", "doti", "dadeldhura",
    "baitadi", "darchula", "myagdi", "parbat", "ramechhap", "sindhuli", "palung",
    "kodari", "melamchi", "chautara", "boudha", "swayambhu", "thamel", "kalanki", "balaju",
]


def extract_place_candidates(question: str) -> list[str]:
    text = question.strip()
    lower = text.lower()
    candidates: list[str] = []

    # 1) Direct match against known Nepal cities/districts/areas (fast, high precision)
    for place in KNOWN_NEPAL_PLACES:
        if re.search(rf"\b{re.escape(place)}\b", lower):
            if place not in candidates:
                candidates.append(place)

    # 2) Prepositional phrase fallback: "in/of/for/at/about/near/around <Place>"
    for match in re.finditer(r"\b(?:in|of|for|at|about|near|around)\s+([a-zA-Z][a-zA-Z\s]{1,30})", text):
        raw = match.group(1).strip()
        words = []
        for w in raw.split():
            wl = w.lower().strip(".,?!;:'\"")
            if not wl or wl in NEPAL_PLACE_STOPWORDS:
                break
            words.append(wl)
            if len(words) >= 2:
                break
        if words:
            cand = " ".join(words)
            if len(cand) >= 3 and cand not in candidates:
                candidates.append(cand)

    return candidates[:3]


def geocode_nepal_place(place_query: str) -> dict[str, Any] | None:
    params = urllib.parse.urlencode(
        {
            "name": place_query,
            "count": "5",
            "language": "en",
            "countryCode": "NP",
            "format": "json",
        }
    )
    url = f"https://geocoding-api.open-meteo.com/v1/search?{params}"
    try:
        data = fetch_json(url, timeout=6)
        results = data.get("results") or []
    except Exception:
        return None

    q_norm = place_query.strip().lower()
    # Prefer exact name match, then prefix match to avoid spurious hamlet hits
    for item in results:
        name_norm = str(item.get("name") or "").strip().lower()
        if name_norm == q_norm:
            return item
    for item in results:
        name_norm = str(item.get("name") or "").strip().lower()
        if name_norm.startswith(q_norm) or q_norm in name_norm:
            return item
    return None


def resolve_place_from_question(
    user_msg: str,
    current_report: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, bool]:
    candidates = extract_place_candidates(user_msg)
    if not candidates:
        return current_report, False

    current_label = str((current_report or {}).get("location_label") or "").lower()
    for cand in candidates:
        if cand in current_label:
            return current_report, False

    hazard_focus = "combined"
    msg_lower = user_msg.lower()
    has_flood = "flood" in msg_lower or "waterlog" in msg_lower
    has_landslide = "landslide" in msg_lower or "slope" in msg_lower
    if has_flood and not has_landslide:
        hazard_focus = "flood"
    elif has_landslide and not has_flood:
        hazard_focus = "landslide"

    for cand in candidates:
        place = geocode_nepal_place(cand)
        if not place:
            continue
        lat = float(place["latitude"])
        lng = float(place["longitude"])
        admin1 = str(place.get("admin1") or "").strip()
        label = f"{place['name']}, {admin1}" if admin1 else str(place["name"])
        try:
            weather = fetch_weather(lat, lng)
            terrain = fetch_elevation_and_slope(lat, lng)
            report = compute_assessment(lat, lng, label, hazard_focus, weather, terrain, [])
            return report, True
        except Exception:
            continue

    return current_report, False


def load_report_from_body(body: dict[str, Any]) -> dict[str, Any] | None:
    report_id = body.get("report_id")
    if report_id is not None:
        try:
            rid = int(report_id)
        except (TypeError, ValueError):
            rid = None
        if rid is not None:
            with db_connect() as conn:
                row = conn.execute(
                    "SELECT report_json FROM assessments WHERE id = ?",
                    (rid,),
                ).fetchone()
            if row:
                return json.loads(row["report_json"])
    inline_report = body.get("report")
    return inline_report if isinstance(inline_report, dict) else None


def call_ollama_chat(model: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    start = time.monotonic()
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    resp = post_json(f"{OLLAMA_BASE_URL}/api/chat", payload, timeout=OLLAMA_TIMEOUT_SEC)
    elapsed_ms = round((time.monotonic() - start) * 1000)
    content = str(((resp.get("message") or {}).get("content")) or "").strip()
    if not content:
        raise RuntimeError("Ollama returned an empty response.")
    return {
        "reply": content,
        "model": model,
        "latency_ms": elapsed_ms,
        "eval_count": resp.get("eval_count"),
    }


def compass_aspect(dz_dx: float, dz_dy: float) -> str:
    """Return cardinal/intercardinal direction that the slope faces (downslope)."""
    if abs(dz_dx) < 1e-6 and abs(dz_dy) < 1e-6:
        return "Flat"
    # Downslope vector is (-dz_dx, -dz_dy) where +x is East, +y is North.
    angle = math.degrees(math.atan2(-dz_dx, -dz_dy)) % 360
    directions = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    idx = int((angle + 22.5) // 45) % 8
    return directions[idx]


def fetch_batch_elevations(points: list[tuple[float, float]]) -> list[float] | None:
    """Batch-fetch elevations via fast Open-Meteo DEM API (up to 100 points per call)."""
    if not points:
        return []
    lats = ",".join(f"{p[0]:.5f}" for p in points)
    lngs = ",".join(f"{p[1]:.5f}" for p in points)
    url = f"https://api.open-meteo.com/v1/elevation?latitude={lats}&longitude={lngs}"
    try:
        data = fetch_json(url, timeout=8)
        elevs = data.get("elevation")
        if isinstance(elevs, list) and len(elevs) == len(points):
            return [float(e) for e in elevs]
    except Exception:
        pass
    return None


def fetch_elevation_and_slope(lat: float, lng: float) -> dict[str, Any]:
    """
    Compute actual terrain slope (degrees) and downslope aspect from a 5-point
    (~100 m spacing) elevation stencil. Uses fast Open-Meteo DEM first, then Open-Elevation.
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

    # 1) Fast Open-Meteo DEM API
    elevs = fetch_batch_elevations(points)
    if elevs is not None and len(elevs) == 5:
        z_c, z_n, z_s, z_e, z_w = elevs
        dz_dx = (z_e - z_w) / (2.0 * step_m)
        dz_dy = (z_n - z_s) / (2.0 * step_m)
        slope_rad = math.atan(math.sqrt(dz_dx * dz_dx + dz_dy * dz_dy))
        slope_deg = round(math.degrees(slope_rad), 1)
        return {
            "elevation_m": round(z_c),
            "slope_deg": slope_deg,
            "slope_aspect": compass_aspect(dz_dx, dz_dy),
            "source": "Open-Meteo DEM (5-point terrain grid)",
        }

    # 2) Fallback: Open-Elevation API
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


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return round(2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a)), 2)


def reverse_geocode_place(lat: float, lng: float) -> dict[str, Any]:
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
        label = ", ".join(parts) if parts else (data.get("name") or f"Location ({lat:.4f}, {lng:.4f})")
        return {
            "label": label,
            "display_name": data.get("display_name") or label,
            "country": addr.get("country"),
        }
    except Exception:
        return {
            "label": "",
            "display_name": f"{lat:.4f}, {lng:.4f}",
            "country": None,
        }


def find_nearest_hazard_site(
    center_lat: float,
    center_lng: float,
    hazard_type: str,
    base_label: str = "",
) -> dict[str, Any]:
    """
    Scan 16 real terrain locations around (center_lat, center_lng) at 2 km and 5 km
    across all 8 compass directions (80 coordinates in one fast Open-Meteo DEM batch).
    - hazard_type='landslide': picks the steepest measured local slope.
    - hazard_type='flood': picks the lowest, flattest valley/basin site.
    """
    cos_lat = max(0.1, math.cos(math.radians(center_lat)))
    directions = [
        ("N", 0.0, 1.0),
        ("NE", 0.7071, 0.7071),
        ("E", 1.0, 0.0),
        ("SE", 0.7071, -0.7071),
        ("S", 0.0, -1.0),
        ("SW", -0.7071, -0.7071),
        ("W", -1.0, 0.0),
        ("NW", -0.7071, 0.7071),
    ]
    radii_km = [2.0, 5.0]
    step_m = 100.0
    d_lat_s = step_m / 111_320.0
    d_lng_s = step_m / (111_320.0 * cos_lat)

    candidates: list[dict[str, Any]] = []
    all_points: list[tuple[float, float]] = []

    for radius in radii_km:
        for d_name, ex, ny in directions:
            p_lat = center_lat + (radius * 1000.0 * ny) / 111_320.0
            p_lng = center_lng + (radius * 1000.0 * ex) / (111_320.0 * cos_lat)
            candidates.append(
                {
                    "lat": p_lat,
                    "lng": p_lng,
                    "dir": d_name,
                    "radius_km": radius,
                    "distance_km": haversine_km(center_lat, center_lng, p_lat, p_lng),
                }
            )
            # 5-point slope stencil per candidate
            all_points.extend(
                [
                    (p_lat, p_lng),
                    (p_lat + d_lat_s, p_lng),
                    (p_lat - d_lat_s, p_lng),
                    (p_lat, p_lng + d_lng_s),
                    (p_lat, p_lng - d_lng_s),
                ]
            )

    elevs = fetch_batch_elevations(all_points)
    if elevs is None or len(elevs) != len(all_points):
        raise RuntimeError("Could not fetch surrounding terrain elevation data.")

    scored: list[dict[str, Any]] = []
    for i, cand in enumerate(candidates):
        z_c, z_n, z_s, z_e, z_w = elevs[i * 5 : (i + 1) * 5]
        dz_dx = (z_e - z_w) / (2.0 * step_m)
        dz_dy = (z_n - z_s) / (2.0 * step_m)
        slope_deg = round(math.degrees(math.atan(math.sqrt(dz_dx * dz_dx + dz_dy * dz_dy))), 1)
        entry = {
            **cand,
            "elevation_m": round(z_c),
            "slope_deg": slope_deg,
            "slope_aspect": compass_aspect(dz_dx, dz_dy),
        }
        scored.append(entry)

    if hazard_type == "landslide":
        # Highest steepness wins; break ties by higher elevation then closer distance
        best = max(scored, key=lambda s: (s["slope_deg"], s["elevation_m"], -s["distance_km"]))
        profile_tag = "Nearest High Landslide Slope"
    else:
        # Lowest elevation + flattest slope wins (where runoff/waterlogging pools)
        best = min(scored, key=lambda s: (s["elevation_m"] + s["slope_deg"] * 8.0, s["distance_km"]))
        profile_tag = "Nearest Low Flood Basin"

    geo = reverse_geocode_place(best["lat"], best["lng"])
    short_base = base_label.split(",")[0].split("(")[0].strip() or "Selected Area"
    place_name = geo["label"] or f"{best['dir']} of {short_base}"
    label = f"{place_name} ({profile_tag} · {best['distance_km']} km {best['dir']})"

    return {
        "hazard_type": hazard_type,
        "lat": round(best["lat"], 5),
        "lng": round(best["lng"], 5),
        "label": label,
        "place_name": place_name,
        "direction": best["dir"],
        "distance_km": best["distance_km"],
        "elevation_m": best["elevation_m"],
        "slope_deg": best["slope_deg"],
        "slope_aspect": best["slope_aspect"],
        "search_radius_km": max(radii_km),
        "candidates_scanned": len(scored),
        "source": "Open-Meteo DEM (16-site 5-point terrain scan)",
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
            ai_status = get_ollama_status()
            self.send_json(
                {
                    "status": "ok",
                    "server": "SajagGuard AI Python Backend",
                    "python_version": sys.version.split()[0],
                    "assessments_count": count,
                    "database": str(DB_PATH.name),
                    "ai": ai_status,
                }
            )
            return

        if path == "/api/ai/status":
            self.send_json(get_ollama_status())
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
            geo = reverse_geocode_place(lat, lng)
            if not geo["label"]:
                geo["label"] = "Your Current Location"
            self.send_json(geo)
            return

        if path == "/api/nearest-hazard":
            try:
                lat = float((query.get("lat") or [""])[0])
                lng = float((query.get("lng") or [""])[0])
            except (TypeError, ValueError):
                self.send_error_json("Valid numeric 'lat' and 'lng' are required.", status=400)
                return
            if not (-90 <= lat <= 90 and -180 <= lng <= 180):
                self.send_error_json("Coordinates out of valid range.", status=400)
                return
            hazard_type = str((query.get("type") or ["landslide"])[0]).strip().lower()
            if hazard_type not in ("landslide", "flood"):
                self.send_error_json("Parameter 'type' must be 'landslide' or 'flood'.", status=400)
                return
            base_label = str((query.get("label") or [""])[0]).strip()[:120]
            try:
                result = find_nearest_hazard_site(lat, lng, hazard_type, base_label)
                self.send_json(result)
            except Exception as exc:
                self.send_error_json(f"Nearest hazard terrain scan failed: {exc}", status=502)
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

    @staticmethod
    def build_nepali_summary(report: dict[str, Any]) -> str:
        """Deterministic Nepali (Devanagari) summary because 1.5B Qwen degrades on Nepali generation."""
        coords = report.get("coordinates") or {}
        forecast = report.get("forecast") or {}
        scores = report.get("scores") or {}

        def ne_level(score: Any) -> str:
            lbl = risk_label_for_score(score)
            if lbl == "High Risk":
                return "उच्च जोखिम"
            if lbl == "Moderate Risk":
                return "मध्यम जोखिम"
            return "न्यून जोखिम"

        label = str(report.get("location_label") or "चुनिएको स्थान")
        lat = coords.get("lat", "—")
        lng = coords.get("lng", "—")
        elev = coords.get("elevation_m", "—")
        slope = coords.get("slope_deg")
        aspect = coords.get("slope_aspect")
        if slope is not None:
            slope_str = f"{slope}°" + (f" ({aspect})" if aspect and aspect != "Flat" else "")
        else:
            slope_str = "उपलब्ध छैन"

        tom_date = report.get("tomorrow_date") or "भोलि"
        rain_mm = forecast.get("rain_mm", 0)
        rain_prob = forecast.get("rain_prob_pct", 0)
        three_day = forecast.get("three_day_rain_mm", 0)
        if three_day is None and isinstance(report.get("five_day_forecast"), list):
            three_day = round(sum(float(d.get("rain_mm") or 0) for d in report["five_day_forecast"][:3]), 1)

        overall_s = scores.get("overall", 0)
        flood_s = scores.get("flood", 0)
        landslide_s = scores.get("landslide", 0)
        photos = int(report.get("photos_attached") or 0)

        tips = []
        if flood_s >= 40:
            tips.append("घर वरपरका नाली, ढल र कलभर्ट तुरुन्त सफा गर्नुहोस् र बिजुलीका सामान तथा कागजात अग्लो ठाउँमा राख्नुहोस्।")
        else:
            tips.append("सामान्य तयारीका रूपमा घर वरपरका नाली र पानी बग्ने बाटो सफा राख्नुहोस्।")
        if landslide_s >= 40:
            tips.append("नजिकका पर्खाल र भिरालो भागमा नयाँ चिरा, ढल्केका रुख वा हिलो पानी रसाएको छ कि जाँच गर्नुहोस्।")
        else:
            tips.append("भारी वर्षाको समयमा नजिकका पर्खाल र सानो भिरालो भागको निरीक्षण गर्नुहोस्।")
        tips.append("आधिकारिक **DHM** मौसम सूचना र **ICIMOD** को ५४ घण्टे बाढी पूर्वानुमान नियमित हेर्नुहोस् र आपतकालीन सामान तयार राख्नुहोस्।")

        photo_note = (
            f"\n- **फोटो जानकारी:** **{photos}** फोटो सुरक्षित गरिएको छ (टेक्स्ट-ओन्ली मोडेलले फोटो भित्रका चिरा आफैँ जाँच गर्न सक्दैन)।"
            if photos > 0
            else ""
        )
        tips_md = "\n".join(f"- {t}" for t in tips)

        return (
            f"**{label} ({lat}, {lng}) — नेपाली जोखिम सारांश:**\n"
            f"- **समग्र जोखिम:** **{overall_s}/100 ({ne_level(overall_s)})**\n"
            f"- **बाढी जोखिम:** **{flood_s}/100 ({ne_level(flood_s)})** | **पहिरो जोखिम:** **{landslide_s}/100 ({ne_level(landslide_s)})**\n"
            f"- **मौसम ({tom_date}):** भोलि **{rain_mm} mm** वर्षा (**{rain_prob}% सम्भावना**), आगामी ३ दिनमा **{three_day} mm** वर्षा अनुमान।\n"
            f"- **भूगोल:** उचाइ **{elev} m**, भिरालोपन **{slope_str}**।{photo_note}\n\n"
            f"**गर्नुपर्ने ३ मुख्य तयारी:**\n"
            f"{tips_md}\n\n"
            f"*नोट: यो सटीक तथ्याङ्कमा आधारित प्रारम्भिक सचेतना सारांश हो; आधिकारिक चेतावनीका लागि सधैँ DHM र स्थानीय निकायलाई पालना गर्नुहोस्।*"
        )

    def handle_ai_advise(self, body: dict[str, Any]) -> None:
        report = load_report_from_body(body)
        if not report:
            self.send_error_json("Please run a site risk analysis first so the AI can ground its briefing.", status=400)
            return

        language = str(body.get("language") or "en").lower()
        if language == "ne":
            self.send_json(
                {
                    "reply": self.build_nepali_summary(report),
                    "model": "verified-ne-template",
                    "latency_ms": 1,
                    "specialized": True,
                }
            )
            return

        ai_status = get_ollama_status()
        if not ai_status["ready"] or not ai_status["model"]:
            self.send_error_json(
                "Local Qwen model is not reachable via Ollama. Ensure Ollama is running and 'qwen2.5:1.5b' or 'sajagguard-qwen' is installed.",
                status=503,
            )
            return

        context = format_assessment_context(report)
        prompt = (
            f"{context}\n\n"
            f"User Question: Provide a short SajagGuard AI risk briefing with:\n"
            f"1) Exact scores and their exact labels (Overall, Flood, Landslide) from the context.\n"
            f"2) Key terrain/weather reason (rain, elevation, and measured slope).\n"
            f"3) Top 3 practical action steps for the household or ward.\n"
            f"4) Brief reminder on official DHM/ICIMOD cross-check."
        )

        messages: list[dict[str, str]] = []
        if not ai_status["is_specialized"]:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "You are SajagGuard AI, a Nepal flood and landslide preparedness assistant. "
                        "Only cite numbers present in the Assessment Context. You cannot inspect uploaded photos."
                    ),
                }
            )
        messages.append({"role": "user", "content": prompt})

        try:
            result = call_ollama_chat(ai_status["model"], messages)
            result["specialized"] = ai_status["is_specialized"]
            self.send_json(result)
        except urllib.error.URLError as exc:
            self.send_error_json(f"Failed to contact local Ollama server: {exc}", status=502)
        except Exception as exc:
            self.send_error_json(f"Local AI briefing failed: {exc}", status=502)

    def handle_ai_chat(self, body: dict[str, Any]) -> None:
        ai_status = get_ollama_status()
        if not ai_status["ready"] or not ai_status["model"]:
            self.send_error_json(
                "Local Qwen model is not reachable via Ollama. Ensure Ollama is running and 'qwen2.5:1.5b' or 'sajagguard-qwen' is installed.",
                status=503,
            )
            return

        user_msg = str(body.get("message") or "").strip()
        if not user_msg:
            self.send_error_json("Please enter a question for SajagGuard AI.", status=400)
            return
        if len(user_msg) > MAX_CHAT_MESSAGE_LEN:
            self.send_error_json(f"Message is too long (max {MAX_CHAT_MESSAGE_LEN} characters).", status=400)
            return

        base_report = load_report_from_body(body)
        report, auto_fetched = resolve_place_from_question(user_msg, base_report)
        context = format_assessment_context(report)

        messages: list[dict[str, str]] = []
        if not ai_status["is_specialized"]:
            messages.append(
                {
                    "role": "system",
                    "content": (
                        "You are SajagGuard AI, a Nepal flood and landslide preparedness assistant. "
                        "Only cite numbers present in the Assessment Context. You cannot inspect uploaded photos."
                    ),
                }
            )

        # If a new Nepal place was just looked up, avoid feeding prior turns about a different city
        if not auto_fetched:
            raw_history = body.get("history")
            if isinstance(raw_history, list):
                for turn in raw_history[-MAX_CHAT_HISTORY_TURNS:]:
                    if not isinstance(turn, dict):
                        continue
                    role = str(turn.get("role") or "")
                    content = str(turn.get("content") or "").strip()
                    if role in ("user", "assistant") and content:
                        messages.append({"role": role, "content": content[:MAX_CHAT_MESSAGE_LEN]})

        messages.append(
            {
                "role": "user",
                "content": f"{context}\n\nUser Question: {user_msg}",
            }
        )

        try:
            result = call_ollama_chat(ai_status["model"], messages)
            result["specialized"] = ai_status["is_specialized"]
            result["auto_fetched_place"] = bool(auto_fetched)
            if auto_fetched and report is not None:
                result["resolved_report"] = report
            self.send_json(result)
        except urllib.error.URLError as exc:
            self.send_error_json(f"Failed to contact local Ollama server: {exc}", status=502)
        except Exception as exc:
            self.send_error_json(f"Local AI chat failed: {exc}", status=502)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path not in ("/api/analyze", "/api/ai/advise", "/api/ai/chat"):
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

        if parsed.path == "/api/ai/advise":
            self.handle_ai_advise(body)
            return

        if parsed.path == "/api/ai/chat":
            self.handle_ai_chat(body)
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
