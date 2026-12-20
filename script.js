let currentFocus = 'combined';
let uploadedPhotos = [];
let lastReport = null;

function setCoords(lat, lng, label) {
  const latNum = Number(lat).toFixed(4);
  const lngNum = Number(lng).toFixed(4);
  document.getElementById('latInput').value = latNum;
  document.getElementById('lngInput').value = lngNum;

  if (label) {
    document.getElementById('locationLabel').textContent =
      `Selected: ${label} (${latNum}, ${lngNum})`;
  }

  document.getElementById('googleMapFrame').src =
    `https://maps.google.com/maps?q=${latNum},${lngNum}&z=15&output=embed`;
}

function updateMarkerFromInputs() {
  const lat = parseFloat(document.getElementById('latInput').value);
  const lng = parseFloat(document.getElementById('lngInput').value);
  if (!isNaN(lat) && !isNaN(lng)) {
    setCoords(lat, lng, 'Manual Coordinates');
  }
}

function setFocus(focus) {
  currentFocus = focus;
  document.querySelectorAll('.focus-btn').forEach(btn => {
    const active = btn.dataset.focus === focus;
    btn.className = active
      ? 'focus-btn py-2 px-2 rounded-lg border font-semibold transition bg-emerald-500/20 border-emerald-400 text-emerald-300'
      : 'focus-btn py-2 px-2 rounded-lg border font-semibold transition bg-slate-900 border-slate-700 text-slate-300';
  });
}

function loadPreset(type) {
  if (type === 'hillside') {
    setCoords(27.6285, 85.3168, 'Lalitpur Steep Hillside (Demo Preset A)');
    setFocus('landslide');
  } else {
    setCoords(27.6900, 85.2975, 'Kuleshwor Riverbank Street (Demo Preset B)');
    setFocus('flood');
  }
  runAnalysis();
}

async function searchPlace(e) {
  e.preventDefault();
  const q = document.getElementById('searchInput').value.trim();
  if (!q) return;
  const box = document.getElementById('searchResults');
  box.innerHTML = '<p class="text-xs text-slate-400 p-2">Searching Nepal...</p>';
  box.classList.remove('hidden');

  try {
    const res = await fetch(
      `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(q)}&count=6&language=en&countryCode=NP&format=json`
    );
    const data = await res.json();
    if (!data.results || data.results.length === 0) {
      box.innerHTML = '<p class="text-xs text-amber-300 p-2">No location found in Nepal. Try another name.</p>';
      return;
    }
    box.innerHTML = '';
    data.results.forEach(place => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'w-full text-left px-3 py-2 text-xs rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200';
      btn.textContent = `${place.name}${place.admin1 ? ', ' + place.admin1 : ''} (${place.latitude.toFixed(3)}, ${place.longitude.toFixed(3)})`;
      btn.onclick = () => {
        setCoords(place.latitude, place.longitude, `${place.name}${place.admin1 ? ', ' + place.admin1 : ''}`);
        box.classList.add('hidden');
        runAnalysis();
      };
      box.appendChild(btn);
    });
  } catch (err) {
    box.innerHTML = '<p class="text-xs text-rose-300 p-2">Search failed. Check your internet connection.</p>';
  }
}

// Multiple photo upload (appends new photos instead of replacing old ones)
function handlePhotos(event) {
  const files = Array.from(event.target.files || []);
  if (files.length === 0) return;

  files.forEach(file => {
    const reader = new FileReader();
    reader.onload = (e) => {
      uploadedPhotos.push({
        name: file.name,
        dataUrl: e.target.result
      });
      renderPhotoPreviews();
    };
    reader.readAsDataURL(file);
  });

  // Reset input so selecting the same file again still triggers change
  event.target.value = '';
}

function removePhoto(index) {
  uploadedPhotos.splice(index, 1);
  renderPhotoPreviews();
}

function clearAllPhotos() {
  uploadedPhotos = [];
  renderPhotoPreviews();
}

function renderPhotoPreviews() {
  const preview = document.getElementById('photoPreview');
  const countLabel = document.getElementById('photoCountLabel');
  const clearBtn = document.getElementById('clearPhotosBtn');

  countLabel.textContent = `${uploadedPhotos.length} photo${uploadedPhotos.length === 1 ? '' : 's'} added`;
  clearBtn.classList.toggle('hidden', uploadedPhotos.length === 0);

  preview.innerHTML = '';
  uploadedPhotos.forEach((photo, index) => {
    const wrapper = document.createElement('div');
    wrapper.className = 'relative group';

    const img = document.createElement('img');
    img.src = photo.dataUrl;
    img.alt = photo.name;
    img.title = photo.name;
    img.className = 'w-full h-20 object-cover rounded-lg border border-slate-600';

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.textContent = '×';
    removeBtn.title = 'Remove photo';
    removeBtn.className = 'absolute top-1 right-1 w-5 h-5 rounded-full bg-rose-600 hover:bg-rose-500 text-white text-xs font-bold flex items-center justify-center shadow no-print';
    removeBtn.onclick = () => removePhoto(index);

    wrapper.appendChild(img);
    wrapper.appendChild(removeBtn);
    preview.appendChild(wrapper);
  });
}

async function fetchElevation(lat, lng) {
  try {
    const res = await fetch(`https://api.open-elevation.com/api/v1/lookup?locations=${lat},${lng}`);
    const data = await res.json();
    if (data && data.results && data.results[0]) {
      return Math.round(data.results[0].elevation);
    }
  } catch (_) {}
  return null;
}

async function runAnalysis() {
  const lat = parseFloat(document.getElementById('latInput').value);
  const lng = parseFloat(document.getElementById('lngInput').value);
  const status = document.getElementById('statusMsg');
  const btn = document.getElementById('analyzeBtn');

  btn.disabled = true;
  status.classList.remove('hidden');
  status.textContent = 'Fetching live weather forecast & elevation telemetry...';

  try {
    const weatherUrl =
      `https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lng}` +
      `¤t=temperature_2m,relative_humidity_2m,precipitation,rain,wind_speed_10m` +
      `&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max` +
      `&forecast_days=2&timezone=auto`;

    const [weatherRes, elevation] = await Promise.all([
      fetch(weatherUrl),
      fetchElevation(lat, lng)
    ]);
    const weather = await weatherRes.json();

    const elevVal = elevation !== null ? elevation : Math.round(weather.elevation || 1350);
    document.getElementById('elevInput').value = `${elevVal} m`;

    const curr = weather.current || {};
    const daily = weather.daily || {};
    const tomDate = (daily.time && daily.time[1]) || 'Tomorrow';
    const tomMax = (daily.temperature_2m_max && daily.temperature_2m_max[1]) ?? '—';
    const tomMin = (daily.temperature_2m_min && daily.temperature_2m_min[1]) ?? '—';
    const tomRain = Number((daily.precipitation_sum && daily.precipitation_sum[1]) || 0);
    const tomProb = Number((daily.precipitation_probability_max && daily.precipitation_probability_max[1]) || 0);
    const tomWind = Number((daily.wind_speed_10m_max && daily.wind_speed_10m_max[1]) || 0);

    document.getElementById('forecastDate').textContent = `Tomorrow: ${tomDate} (Open-Meteo)`;
    document.getElementById('currTemp').textContent = `${curr.temperature_2m ?? '—'} °C`;
    document.getElementById('tomTemp').textContent = `${tomMax}° / ${tomMin}°C`;
    document.getElementById('tomRain').textContent = `${tomRain.toFixed(1)} mm`;
    document.getElementById('tomWind').textContent = `${tomProb}% · ${tomWind} km/h`;

    let floodScore = Math.min(100, Math.round(tomRain * 2.2 + tomProb * 0.35 + (elevVal < 1310 ? 22 : elevVal < 1400 ? 12 : 4)));
    let landslideScore = Math.min(100, Math.round(tomRain * 2.0 + tomProb * 0.25 + (elevVal >= 1450 ? 28 : elevVal >= 1320 ? 14 : 4)));
    let mediaScore = uploadedPhotos.length > 0 ? Math.min(100, 40 + uploadedPhotos.length * 15) : 15;

    let overall = 0;
    if (currentFocus === 'flood') {
      overall = Math.round(floodScore * 0.75 + landslideScore * 0.1 + mediaScore * 0.15);
    } else if (currentFocus === 'landslide') {
      overall = Math.round(landslideScore * 0.75 + floodScore * 0.1 + mediaScore * 0.15);
    } else {
      overall = Math.round(floodScore * 0.42 + landslideScore * 0.43 + mediaScore * 0.15);
    }

    const circle = document.getElementById('gaugeCircle');
    const offset = 314 - (314 * overall) / 100;
    circle.style.strokeDashoffset = offset;
    let color = '#10b981', level = 'Low Risk';
    if (overall >= 70) { color = '#f43f5e'; level = 'High Risk'; }
    else if (overall >= 40) { color = '#f59e0b'; level = 'Moderate Risk'; }
    circle.style.stroke = color;

    document.getElementById('riskScoreText').textContent = overall;
    const badge = document.getElementById('riskBadge');
    badge.textContent = level;
    badge.style.color = color;

    document.getElementById('floodScoreText').textContent = `${floodScore} / 100`;
    document.getElementById('floodBar').style.width = `${floodScore}%`;
    document.getElementById('landslideScoreText').textContent = `${landslideScore} / 100`;
    document.getElementById('landslideBar').style.width = `${landslideScore}%`;
    document.getElementById('mediaScoreText').textContent = uploadedPhotos.length > 0 ? `${uploadedPhotos.length} photo(s) attached` : 'No photo uploaded';
    document.getElementById('mediaBar').style.width = `${mediaScore}%`;

    const findings = [
      `Elevation at (${lat.toFixed(4)}, ${lng.toFixed(4)}) is approximately ${elevVal} m above sea level.`,
      `Tomorrow's forecast rainfall is ${tomRain.toFixed(1)} mm (${tomProb}% chance of rain).`,
      elevVal < 1310
        ? 'Lower-elevation terrain may experience waterlogging if drains are blocked during heavy rain.'
        : 'Higher-elevation / hillside terrain should be monitored for slope runoff and soil saturation.',
      uploadedPhotos.length > 0
        ? `${uploadedPhotos.length} ground-level photo(s) attached (${uploadedPhotos.map(p => p.name).join(', ')}). Connect a vision API later for automated crack/drain detection.`
        : 'No ground photos uploaded yet—upload photos of retaining walls, slopes, or drains to document site conditions.'
    ];
    document.getElementById('findingsList').innerHTML = findings
      .map(f => `<li class="flex gap-2"><span class="text-emerald-400">•</span><span>${f}</span></li>`)
      .join('');

    const mitigations = [];
    if (floodScore >= 40) {
      mitigations.push('Clear street drains, gutters, and culverts around your house before heavy rainfall arrives.');
      mitigations.push('Elevate electrical appliances, documents, and stored grain above ground level if in a low-lying area.');
    } else {
      mitigations.push('Keep outdoor drainage paths free of debris as routine monsoon preparedness.');
    }
    if (landslideScore >= 40) {
      mitigations.push('Inspect nearby retaining walls and slopes for fresh cracks, leaning trees, or muddy seepage.');
      mitigations.push('Avoid staying near steep cut-slopes during intense overnight rainfall.');
    } else {
      mitigations.push('Monitor official DHM weather advisories and local ward notices for sudden storm updates.');
    }
    mitigations.push('Keep an emergency kit ready (drinking water, torch, power bank, medicines, and important documents).');

    document.getElementById('mitigationList').innerHTML = mitigations
      .map(m => `<li class="flex gap-2"><span class="text-emerald-400">✔</span><span>${m}</span></li>`)
      .join('');

    lastReport = {
      project: 'SajagGuard AI',
      coordinates: { lat, lng, elevation_m: elevVal },
      hazard_focus: currentFocus,
      tomorrow_date: tomDate,
      forecast: { temp_max_c: tomMax, temp_min_c: tomMin, rain_mm: tomRain, rain_prob_pct: tomProb, wind_kmh: tomWind },
      scores: { overall, flood: floodScore, landslide: landslideScore },
      risk_level: level,
      photos_attached: uploadedPhotos.length,
      photo_names: uploadedPhotos.map(p => p.name),
      findings,
      mitigations
    };

    status.textContent = 'Analysis complete using live Open-Meteo & Open-Elevation data.';
  } catch (err) {
    status.textContent = 'Could not reach live weather API. Check your internet connection and try again.';
  } finally {
    btn.disabled = false;
  }
}

function downloadReport(type) {
  if (!lastReport) {
    alert('Please run an analysis first!');
    return;
  }
  const blob = new Blob([JSON.stringify(lastReport, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `SajagGuard-AI-Report-${lastReport.tomorrow_date || 'assessment'}.json`;
  a.click();
  URL.revokeObjectURL(url);
}
