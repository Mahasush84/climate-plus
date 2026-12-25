#!/usr/bin/env python3
"""
Builds training/sajagguard_train.jsonl directly from SajagGuard AI's real
compute_assessment() scoring engine across Nepal locations, weather regimes,
hazard focuses, photo-evidence questions, and preparedness suggestions.

This dataset can be used directly for QLoRA/LoRA fine-tuning of
Qwen/Qwen2.5-1.5B-Instruct (e.g. with Python 3.12 + PyTorch + PEFT + TRL).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import app  # noqa: E402

OUT_PATH = Path(__file__).resolve().parent / "sajagguard_train.jsonl"

PLACES = [
    ("Kathmandu Valley", 27.7172, 85.3240, 1350, 2.4, "SW"),
    ("Lalitpur Steep Hillside", 27.6285, 85.3168, 1401, 2.8, "NW"),
    ("Kuleshwor Riverbank Street", 27.6900, 85.2975, 1295, 1.6, "S"),
    ("Pokhara, Gandaki Pradesh", 28.2669, 83.9685, 1008, 6.2, "SW"),
    ("Birgunj, Madhesh Pradesh", 27.0104, 84.8774, 82, 0.7, "S"),
    ("Biratnagar, Koshi Pradesh", 26.4525, 87.2718, 72, 0.5, "SE"),
    ("Butwal, Lumbini Pradesh", 27.7006, 83.4484, 150, 4.1, "S"),
    ("Dharan, Koshi Pradesh", 26.8121, 87.2836, 368, 9.5, "SE"),
    ("Sindhupalchok Hillside", 27.8500, 85.7000, 1680, 28.4, "S"),
    ("Nagarkot Ridge, Bhaktapur", 27.7174, 85.5200, 2175, 22.8, "W"),
    ("Ilam Tea Hills", 26.9094, 87.9282, 1220, 18.6, "E"),
    ("Chitwan (Bharatpur)", 27.6833, 84.4333, 198, 1.2, "W"),
    ("Mustang (Jomsom)", 28.7805, 83.7228, 2743, 26.1, "SE"),
    ("Chandragiri, Bagmati", 27.6921, 85.2205, 1540, 16.4, "N"),
    ("Hetauda, Bagmati", 27.4284, 85.0322, 465, 5.4, "S"),
    ("Janakpur, Madhesh", 26.7288, 85.9263, 74, 0.4, "S"),
    ("Nepalgunj, Lumbini", 28.0500, 81.6167, 150, 0.6, "SW"),
    ("Dhangadhi, Sudurpashchim", 28.6833, 80.6000, 185, 0.9, "S"),
    ("Gorkha Bazaar", 28.0000, 84.6333, 1080, 19.2, "SW"),
    ("Palpa (Tansen)", 27.8667, 83.5500, 1343, 25.5, "S"),
]

WEATHER_SCENARIOS = [
    ("dry_winter", "2026-12-26", 17.5, 19.0, 7.0, 0.0, 0, 5.5, [0.0, 0.0, 0.0, 0.0, 0.0]),
    ("light_shower", "2026-05-14", 24.0, 26.5, 16.0, 4.5, 45, 9.2, [2.0, 4.5, 3.0, 1.0, 0.5]),
    ("moderate_monsoon", "2026-07-08", 25.0, 27.0, 20.0, 14.0, 75, 13.5, [8.0, 14.0, 11.0, 5.0, 4.0]),
    ("heavy_monsoon", "2026-07-22", 24.0, 25.5, 20.5, 26.5, 88, 17.8, [16.0, 26.5, 22.0, 10.0, 6.0]),
    ("extreme_cloudburst", "2026-08-03", 23.0, 24.5, 19.5, 42.0, 95, 24.0, [25.0, 42.0, 31.0, 12.0, 8.0]),
]


def make_report(place, scenario, focus="combined", photo_count=0):
    name, lat, lng, elev, slope, aspect = place
    _, date_tom, curr_t, t_max, t_min, rain, prob, wind, rains = scenario
    weather = {
        "elevation": elev,
        "current": {"temperature_2m": curr_t, "relative_humidity_2m": 65, "wind_speed_10m": wind * 0.6, "precipitation": 0.0},
        "daily": {
            "time": ["2026-07-07", date_tom, "2026-07-09", "2026-07-10", "2026-07-11"],
            "temperature_2m_max": [t_max + 0.5, t_max, t_max - 0.5, t_max + 1.0, t_max + 1.2],
            "temperature_2m_min": [t_min, t_min, t_min + 0.2, t_min - 0.3, t_min],
            "precipitation_sum": rains,
            "precipitation_probability_max": [max(0, prob - 15), prob, max(0, prob - 10), max(0, prob - 30), max(0, prob - 35)],
            "wind_speed_10m_max": [wind - 2, wind, wind - 1, wind - 3, wind - 4],
        },
    }
    terrain = {"elevation_m": elev, "slope_deg": slope, "slope_aspect": aspect, "source": "Open-Elevation (5-point terrain grid)"}
    fake_photos = [{"name": f"site_{i+1}.jpg", "saved_as": f"fake{i}.jpg", "url": f"/uploads/fake{i}.jpg", "size_kb": 120.0} for i in range(photo_count)]
    return app.compute_assessment(lat, lng, name, focus, weather, terrain, fake_photos)


def example_row(system_prompt: str, user_msg: str, assistant_msg: str, category: str) -> dict:
    return {
        "category": category,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_msg},
            {"role": "assistant", "content": assistant_msg},
        ],
    }


def main() -> None:
    system_prompt = (
        "You are SajagGuard AI, a climate, flood, and landslide preparedness assistant for Nepal built by TEAM RS CUBE. "
        "Always base your answers strictly on the Assessment Context produced by the website. "
        "Copy every score and its exact risk label verbatim (0-39 Low Risk, 40-69 Moderate Risk, 70-100 High Risk). "
        "Give practical safety suggestions tailored to the scores. "
        "You are text-only and cannot inspect uploaded photos. "
        "Remind users to cross-check official Nepal DHM warnings and ICIMOD's 54-hour Nepal Flash Flood Prediction Tool."
    )

    rows = []
    for idx, place in enumerate(PLACES):
        name, _, _, elev, slope, aspect = place
        focus = ["combined", "flood", "landslide"][idx % 3]
        for s_idx, scenario in enumerate(WEATHER_SCENARIOS):
            photo_count = 1 if (idx + s_idx) % 4 == 0 else (2 if (idx + s_idx) % 7 == 0 else 0)
            rep = make_report(place, scenario, focus=focus, photo_count=photo_count)
            ctx = app.format_assessment_context(rep)
            sc = rep["scores"]
            fc = rep["forecast"]
            ov_lbl = rep["risk_level"]
            fl_lbl = app.risk_label_for_score(sc["flood"])
            ls_lbl = app.risk_label_for_score(sc["landslide"])
            slope_cat = app.slope_category(slope)
            mit_bullets = "\n".join(f"- {m}" for m in rep["mitigations"])

            # 1) Direct condition Q&A
            q_cond = f"What is the flood and landslide condition of {name} tomorrow?"
            a_cond = (
                f"Based on the SajagGuard AI website prediction for **{name}**:\n"
                f"- **Overall Risk:** {sc['overall']}/100 (**{ov_lbl}**)\n"
                f"- **Flood Risk:** {sc['flood']}/100 (**{fl_lbl}**)\n"
                f"- **Landslide Risk:** {sc['landslide']}/100 (**{ls_lbl}**)\n"
                f"- **Forecast ({rep['tomorrow_date']}):** **{fc['rain_mm']} mm** rain (**{fc['rain_prob_pct']}% chance**), "
                f"**{fc['three_day_rain_mm']} mm** over 3 days, temp **{fc['temp_max_c']}° / {fc['temp_min_c']}°C**, wind **{fc['wind_kmh']} km/h**.\n"
                f"- **Terrain:** Elevation **{elev} m**, measured slope **{slope}° facing {aspect} ({slope_cat})**.\n\n"
                f"*Note: SajagGuard AI is a preliminary awareness tool. Always cross-check official **Nepal DHM** alerts and **ICIMOD's 54-hour Nepal Flash Flood Prediction Tool**.*"
            )
            rows.append(example_row(system_prompt, f"{ctx}\n\nUser Question: {q_cond}", a_cond, "condition"))

            # 2) Tailored suggestions Q&A (every other scenario to keep dataset compact & balanced)
            if (idx + s_idx) % 2 == 0:
                q_sug = f"What safety suggestions do you recommend for {name} based on this prediction?"
                a_sug = (
                    f"With **{name}** rated **{sc['overall']}/100 ({ov_lbl})** — **Flood {sc['flood']}/100 ({fl_lbl})** "
                    f"and **Landslide {sc['landslide']}/100 ({ls_lbl})** — here are your prioritized safety suggestions:\n"
                    f"{mit_bullets}\n\n"
                    f"Also check **ICIMOD's 54-hour Nepal Flash Flood Prediction Tool** for upstream river hazards and follow **Nepal DHM** advisories."
                )
                rows.append(example_row(system_prompt, f"{ctx}\n\nUser Question: {q_sug}", a_sug, "suggestions"))

            # 3) Photo honesty Q&A when photos attached
            if photo_count > 0 and s_idx in (1, 3):
                q_pic = f"Can you check my {photo_count} uploaded photo(s) for cracks or waterlogging at {name}?"
                a_pic = (
                    f"I cannot inspect your uploaded photo(s) directly because I am a text-only assistant. "
                    f"The **{photo_count} attached photo(s)** for **{name}** are saved for your documentation only—please visually inspect them yourself or share them with a local ward office or certified civil engineer.\n\n"
                    f"From the website's live prediction, **{name}** is currently **{sc['overall']}/100 ({ov_lbl})** "
                    f"(**Flood {sc['flood']}/100 ({fl_lbl})**, **Landslide {sc['landslide']}/100 ({ls_lbl})**) with **{fc['rain_mm']} mm** rain forecast tomorrow.\n"
                    f"{mit_bullets}"
                )
                rows.append(example_row(system_prompt, f"{ctx}\n\nUser Question: {q_pic}", a_pic, "photo_honesty"))

    # Save JSONL
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"Generated {len(rows)} training examples -> {OUT_PATH}")


if __name__ == "__main__":
    main()
