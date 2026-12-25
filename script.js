let currentFocus = 'combined';
let currentLabel = 'Kathmandu Valley';
let baseCenter = { lat: 27.7172, lng: 85.3240, label: 'Kathmandu Valley' };
let uploadedPhotos = [];
let lastReport = null;
let backendAvailable = false;
let aiAvailable = false;
let aiModelName = null;
let aiChatHistory = [];

function escapeHtml(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function shortPlaceName(label) {
  return String(label || 'location').split(',')[0].split('(')[0].trim() || 'location';
}

function updatePresetLabels(baseLabel) {
  const short = shortPlaceName(baseLabel);
  const lsSub = document.getElementById('presetLandslideSub');
  const flSub = document.getElementById('presetFloodSub');
  if (lsSub) lsSub.textContent = `Steepest slope near ${short}`;
  if (flSub) flSub.textContent = `Lowest basin near ${short}`;
}

function setCoords(lat, lng, label, updateBase = true) {
  const latNum = Number(lat).toFixed(4);
  const lngNum = Number(lng).toFixed(4);
  document.getElementById('latInput').value = latNum;
  document.getElementById('lngInput').value = lngNum;

  if (label) {
    currentLabel = label;
    document.getElementById('locationLabel').textContent =
      `Selected: ${label} (${latNum}, ${lngNum})`;
  }

  if (updateBase) {
    baseCenter = {
      lat: Number(lat),
      lng: Number(lng),
      label: label || currentLabel || 'Selected Area'
    };
    updatePresetLabels(baseCenter.label);
  }

  document.getElementById('googleMapFrame').src =
    `https://maps.google.com/maps?q=${latNum},${lngNum}&z=15&output=embed`;
}

function updateMarkerFromInputs() {
  const lat = parseFloat(document.getElementById('latInput').value);
  const lng = parseFloat(document.getElementById('lngInput').value);
  if (!isNaN(lat) && !isNaN(lng)) {
    setCoords(lat, lng, 'Manual Coordinates', true);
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

async function findNearestHazardBrowserFallback(centerLat, centerLng, hazardType, baseLabel) {
  const cosLat = Math.max(0.1, Math.cos(centerLat * Math.PI / 180));
  const dirs = [
    ['N', 0, 1], ['NE', 0.7071, 0.7071], ['E', 1, 0], ['SE', 0.7071, -0.7071],
    ['S', 0, -1], ['SW', -0.7071, -0.7071], ['W', -1, 0], ['NW', -0.7071, 0.7071]
  ];
  const radii = [2, 5];
  const stepM = 100;
  const dLatS = stepM / 111320;
  const dLngS = stepM / (111320 * cosLat);
  const candidates = [];
  const allLats = [];
  const allLngs = [];

  for (const r of radii) {
    for (const [dir, ex, ny] of dirs) {
      const pLat = centerLat + (r * 1000 * ny) / 111320;
      const pLng = centerLng + (r * 1000 * ex) / (111320 * cosLat);
      candidates.push({ lat: pLat, lng: pLng, dir, distance_km: r });
      const pts = [
        [pLat, pLng], [pLat + dLatS, pLng], [pLat - dLatS, pLng],
        [pLat, pLng + dLngS], [pLat, pLng - dLngS]
      ];
      for (const [la, ln] of pts) {
        allLats.push(la.toFixed(5));
        allLngs.push(ln.toFixed(5));
      }
    }
  }
  const url = `https://api.open-meteo.com/v1/elevation?latitude=${allLats.join(',')}&longitude=${allLngs.join(',')}`;
  const res = await fetch(url);
  const data = await res.json();
  const elevs = data.elevation || [];
  if (elevs.length !== candidates.length * 5) {
    throw new Error('Could not scan surrounding terrain.');
  }

  const scored = candidates.map((c, i) => {
    const [zC, zN, zS, zE, zW] = elevs.slice(i * 5, i * 5 + 5);
    const dzDx = (zE - zW) / (2 * stepM);
    const dzDy = (zN - zS) / (2 * stepM);
    const slope = Math.round(Math.atan(Math.sqrt(dzDx * dzDx + dzDy * dzDy)) * 180 / Math.PI * 10) / 10;
    return { ...c, elevation_m: Math.round(zC), slope_deg: slope };
  });

  const best = hazardType === 'landslide'
    ? scored.reduce((a, b) => (b.slope_deg > a.slope_deg || (b.slope_deg === a.slope_deg && b.elevation_m > a.elevation_m) ? b : a))
    : scored.reduce((a, b) => ((b.elevation_m + b.slope_deg * 8) < (a.elevation_m + a.slope_deg * 8) ? b : a));

  const shortBase = shortPlaceName(baseLabel);
  const tag = hazardType === 'landslide' ? 'Nearest High Landslide Slope' : 'Nearest Low Flood Basin';
  return {
    ...best,
    place_name: `${best.dir} of ${shortBase}`,
    label: `${best.dir} of ${shortBase} (${tag} · ${best.distance_km} km)`
  };
}

async function loadPreset(type) {
  const hazardType = (type === 'hillside' || type === 'landslide') ? 'landslide' : 'flood';
  const status = document.getElementById('statusMsg');
  const lsBtn = document.getElementById('presetLandslideBtn');
  const flBtn = document.getElementById('presetFloodBtn');
  const shortBase = shortPlaceName(baseCenter.label);

  if (lsBtn) lsBtn.disabled = true;
  if (flBtn) flBtn.disabled = true;
  status.classList.remove('hidden');
  status.textContent = hazardType === 'landslide'
    ? `Scanning 16 terrain sites around ${shortBase} for the steepest landslide-prone slope...`
    : `Scanning 16 terrain sites around ${shortBase} for the lowest flood/waterlogging basin...`;

  try {
    let best;
    if (backendAvailable) {
      const url = `/api/nearest-hazard?lat=${baseCenter.lat}&lng=${baseCenter.lng}&type=${hazardType}&label=${encodeURIComponent(baseCenter.label)}`;
      const res = await fetch(url, { cache: 'no-store' });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Terrain scan failed.');
      best = data;
    } else {
      best = await findNearestHazardBrowserFallback(baseCenter.lat, baseCenter.lng, hazardType, baseCenter.label);
    }

    // Keep baseCenter anchored to the user's chosen city so switching A <-> B stays near that city
    setCoords(best.lat, best.lng, best.label, false);
    setFocus(hazardType);
    await runAnalysis();

    status.classList.remove('hidden');
    status.textContent = hazardType === 'landslide'
      ? `Found nearest steep terrain near ${shortBase}: ${best.place_name} (${best.distance_km} km ${best.dir}, ${best.slope_deg}° slope, ${best.elevation_m} m).`
      : `Found nearest low basin near ${shortBase}: ${best.place_name} (${best.distance_km} km ${best.dir}, ${best.elevation_m} m, ${best.slope_deg}° slope).`;
  } catch (err) {
    status.classList.remove('hidden');
    status.textContent = `Could not find nearest ${hazardType} zone around ${shortBase}: ${err.message || 'try again.'}`;
  } finally {
    if (lsBtn) lsBtn.disabled = false;
    if (flBtn) flBtn.disabled = false;
  }
}

async function checkBackend() {
  const pill = document.getElementById('backendStatusPill');
  if (window.location.protocol === 'file:') {
    backendAvailable = false;
    updateBackendPill(false, 'Browser-Only Mode');
    return;
  }
  try {
    const res = await fetch('/api/health', { cache: 'no-store' });
    if (!res.ok) throw new Error('Health check failed');
    const data = await res.json();
    if (data && data.status === 'ok') {
      backendAvailable = true;
      updateBackendPill(true, `Python API · ${data.assessments_count} saved`);
      applyAiStatus(data.ai);
      await loadHistory();
      return;
    }
  } catch (_) {}
  backendAvailable = false;
  updateBackendPill(false, 'Browser-Only Mode');
  applyAiStatus(null);
}

function applyAiStatus(ai) {
  const pill = document.getElementById('aiStatusPill');
  const badge = document.getElementById('aiModelBadge');
  if (ai && ai.ready && ai.model) {
    aiAvailable = true;
    aiModelName = ai.model;
    const tag = ai.is_specialized ? `${ai.model} (Local)` : `${ai.model} (Base)`;
    if (pill) {
      pill.textContent = `🤖 ${ai.model.split(':')[0]}`;
      pill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-cyan-500/15 border border-cyan-400/40 text-cyan-300';
      pill.title = `Ollama local model ready: ${ai.model}`;
    }
    if (badge) {
      badge.textContent = tag;
      badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-500/15 border border-emerald-400/40 text-emerald-300';
    }
  } else {
    aiAvailable = false;
    aiModelName = null;
    if (pill) {
      pill.textContent = 'AI Offline';
      pill.className = 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-slate-800 border border-slate-700 text-slate-400';
      pill.title = 'Start Ollama and Python backend to enable Qwen 2.5 1.5B';
    }
    if (badge) {
      badge.textContent = 'Ollama Offline';
      badge.className = 'px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/15 border border-amber-400/30 text-amber-300';
    }
  }
}

function formatSimpleMarkdown(text) {
  const safe = escapeHtml(text || '');
  const lines = safe.split(/\r?\n/);
  let html = '';
  let inList = false;

  const formatInline = (line) =>
    line
      .replace(/\*\*(.+?)\*\*/g, '<strong class="text-white font-semibold">$1</strong>')
      .replace(/\*([^*]+?)\*/g, '<em class="text-slate-300">$1</em>');

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      if (inList) {
        html += '</ul>';
        inList = false;
      }
      continue;
    }
    if (/^[-•]\s+/.test(trimmed) || /^\d+\)\s+/.test(trimmed) || /^\d+\.\s+/.test(trimmed)) {
      if (!inList) {
        html += '<ul class="list-disc pl-4 space-y-1">';
        inList = true;
      }
      const item = trimmed.replace(/^([-•]|\d+[.)])\s+/, '');
      html += `<li>${formatInline(item)}</li>`;
    } else {
      if (inList) {
        html += '</ul>';
        inList = false;
      }
      html += `<p>${formatInline(trimmed)}</p>`;
    }
  }
  if (inList) html += '</ul>';
  return html;
}

function setAiButtonsDisabled(disabled) {
  ['aiBriefEnBtn', 'aiBriefNeBtn', 'aiSendBtn'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = disabled;
  });
}

async function generateAiBriefing(language = 'en') {
  const box = document.getElementById('aiBriefingBox');
  const title = document.getElementById('aiBriefingTitle');
  const meta = document.getElementById('aiBriefingMeta');
  const content = document.getElementById('aiBriefingContent');
  if (!box || !content) return;

  if (!backendAvailable) {
    box.classList.remove('hidden');
    title.textContent = 'Backend Required';
    meta.textContent = '';
    content.innerHTML = '<p class="text-amber-300">Run <code class="text-white">python app.py</code> with Ollama active to use local Qwen 2.5 1.5B.</p>';
    return;
  }
  if (!lastReport) {
    box.classList.remove('hidden');
    title.textContent = 'No Report Yet';
    meta.textContent = '';
    content.innerHTML = '<p class="text-amber-300">Please run a site risk analysis first so Qwen can ground its briefing in live data.</p>';
    return;
  }

  setAiButtonsDisabled(true);
  box.classList.remove('hidden');
  title.textContent = language === 'ne' ? 'नेपाली जोखिम सारांश तयार हुँदैछ...' : 'Generating AI Risk Briefing...';
  meta.textContent = aiModelName || 'Qwen';
  content.innerHTML = '<p class="text-slate-400">Thinking locally on your PC...</p>';

  try {
    const res = await fetch('/api/ai/advise', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        report_id: lastReport.id || null,
        report: lastReport,
        language
      })
    });
    const data = await res.json();
    if (!res.ok) {
      title.textContent = 'AI Unavailable';
      meta.textContent = '';
      content.innerHTML = `<p class="text-rose-300">${escapeHtml(data.error || 'Could not generate AI briefing.')}</p>`;
      return;
    }
    title.textContent = language === 'ne' ? 'नेपाली जोखिम सारांश' : 'AI Risk Briefing';
    meta.textContent = `${data.model} · ${(data.latency_ms / 1000).toFixed(1)}s`;
    content.innerHTML = formatSimpleMarkdown(data.reply);
    applyAiStatus({ ready: true, model: data.model, is_specialized: data.specialized });
  } catch (_) {
    title.textContent = 'Connection Error';
    meta.textContent = '';
    content.innerHTML = '<p class="text-rose-300">Could not reach the local Python/Ollama backend.</p>';
  } finally {
    setAiButtonsDisabled(false);
  }
}

function renderAiChat() {
  const container = document.getElementById('aiChatMessages');
  if (!container) return;
  if (aiChatHistory.length === 0) {
    container.innerHTML = '<p class="text-slate-500">Click <strong class="text-emerald-300">AI Briefing (EN)</strong> or ask about any place in Nepal (e.g., <em>"What is the flood condition in Birgunj?"</em>).</p>';
    return;
  }
  container.innerHTML = aiChatHistory.map((msg, idx) => {
    if (msg.role === 'user') {
      return `
        <div class="flex justify-end">
          <div class="max-w-[85%] rounded-xl bg-emerald-500/20 border border-emerald-400/30 px-3 py-2 text-emerald-100">
            ${escapeHtml(msg.content)}
          </div>
        </div>
      `;
    }
    let resolvedCard = '';
    if (msg.resolvedReport) {
      const r = msg.resolvedReport;
      const c = r.coordinates || {};
      const s = r.scores || {};
      const f = r.forecast || {};
      const slopeTxt = c.slope_deg !== null && c.slope_deg !== undefined ? ` · Slope ${Number(c.slope_deg).toFixed(1)}°` : '';
      resolvedCard = `
        <div class="mt-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-2 flex flex-wrap items-center justify-between gap-2 text-[11px]">
          <span class="text-emerald-200">
            📍 <strong>${escapeHtml(r.location_label)}</strong> — Overall <strong>${escapeHtml(s.overall)}/100</strong> (Flood ${escapeHtml(s.flood)}, Landslide ${escapeHtml(s.landslide)}) · Rain ${escapeHtml(f.rain_mm)} mm · Elev ${escapeHtml(c.elevation_m)} m${escapeHtml(slopeTxt)}
          </span>
          <button type="button" onclick="loadResolvedReport(${idx})" class="px-2 py-0.5 rounded bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-bold text-[10px] no-print">
            Load on Map
          </button>
        </div>
      `;
    }
    return `
      <div class="flex justify-start">
        <div class="max-w-[90%] rounded-xl bg-slate-900/90 border border-slate-700 px-3 py-2 text-slate-200 space-y-1">
          <div class="text-[10px] text-cyan-300 font-semibold">${escapeHtml(msg.meta || 'SajagGuard AI')}</div>
          <div class="leading-relaxed space-y-1">${formatSimpleMarkdown(msg.content)}</div>
          ${resolvedCard}
        </div>
      </div>
    `;
  }).join('');
  container.scrollTop = container.scrollHeight;
}

function loadResolvedReport(index) {
  const msg = aiChatHistory[index];
  if (!msg || !msg.resolvedReport) return;
  const r = msg.resolvedReport;
  const c = r.coordinates || {};
  setCoords(c.lat, c.lng, r.location_label || 'Selected Location');
  setFocus(r.hazard_focus || 'combined');
  renderReport(r);
  const status = document.getElementById('statusMsg');
  if (status) {
    status.classList.remove('hidden');
    status.textContent = `Loaded live prediction for ${r.location_label} from SajagGuard AI chat.`;
  }
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function clearAiChat() {
  aiChatHistory = [];
  const box = document.getElementById('aiBriefingBox');
  if (box) box.classList.add('hidden');
  renderAiChat();
}

function askAiQuick(question) {
  const input = document.getElementById('aiChatInput');
  if (input) input.value = question;
  sendAiChat(null, question);
}

async function sendAiChat(e, forcedText = null) {
  if (e) e.preventDefault();
  const input = document.getElementById('aiChatInput');
  const message = (forcedText !== null ? forcedText : (input ? input.value : '')).trim();
  if (!message) return;

  if (!backendAvailable) {
    aiChatHistory.push({ role: 'user', content: message });
    aiChatHistory.push({
      role: 'assistant',
      meta: 'Offline',
      content: 'Start **python app.py** with Ollama running to chat with local **qwen2.5:1.5b**.'
    });
    renderAiChat();
    if (input) input.value = '';
    return;
  }

  const priorHistory = aiChatHistory
    .filter(m => m.role === 'user' || (m.role === 'assistant' && m.meta !== 'Error' && m.meta !== 'Offline'))
    .slice(-8)
    .map(m => ({ role: m.role, content: m.content }));

  aiChatHistory.push({ role: 'user', content: message });
  aiChatHistory.push({ role: 'assistant', meta: aiModelName || 'Qwen', content: 'Thinking locally...' });
  renderAiChat();
  if (input) input.value = '';
  setAiButtonsDisabled(true);

  try {
    const res = await fetch('/api/ai/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message,
        report_id: lastReport ? lastReport.id || null : null,
        report: lastReport || null,
        history: priorHistory
      })
    });
    const data = await res.json();
    aiChatHistory.pop();
    if (!res.ok) {
      aiChatHistory.push({
        role: 'assistant',
        meta: 'Error',
        content: data.error || 'Could not get a response from local Qwen.'
      });
    } else {
      const placeTag = data.auto_fetched_place ? ' · Live Site Lookup' : '';
      aiChatHistory.push({
        role: 'assistant',
        meta: `${data.model} · ${(data.latency_ms / 1000).toFixed(1)}s${placeTag}`,
        content: data.reply,
        resolvedReport: data.resolved_report || null
      });
      applyAiStatus({ ready: true, model: data.model, is_specialized: data.specialized });
    }
  } catch (_) {
    aiChatHistory.pop();
    aiChatHistory.push({
      role: 'assistant',
      meta: 'Error',
      content: 'Could not reach the local Python/Ollama backend.'
    });
  } finally {
    renderAiChat();
    setAiButtonsDisabled(false);
  }
}

function updateBackendPill(isOnline, text) {
  const pill = document.getElementById('backendStatusPill');
  if (!pill) return;
  pill.textContent = text;
  pill.className = isOnline
    ? 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-emerald-500/15 border border-emerald-400/40 text-emerald-300'
    : 'px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-500/15 border border-amber-400/30 text-amber-300';
}

async function searchPlace(e) {
  e.preventDefault();
  const q = document.getElementById('searchInput').value.trim();
  if (!q) return;
  const box = document.getElementById('searchResults');
  box.innerHTML = '<p class="text-xs text-slate-400 p-2">Searching Nepal...</p>';
  box.classList.remove('hidden');

  try {
    const url = backendAvailable
      ? `/api/search?q=${encodeURIComponent(q)}`
      : `https://geocoding-api.open-meteo.com/v1/search?name=${encodeURIComponent(q)}&count=6&language=en&countryCode=NP&format=json`;
    const res = await fetch(url);
    const data = await res.json();
    if (!res.ok) {
      box.innerHTML = `<p class="text-xs text-rose-300 p-2">${escapeHtml(data.error || 'Search failed.')}</p>`;
      return;
    }
    if (!data.results || data.results.length === 0) {
      box.innerHTML = '<p class="text-xs text-amber-300 p-2">No location found in Nepal. Try another name.</p>';
      return;
    }
    box.innerHTML = '';
    data.results.forEach(place => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'w-full text-left px-3 py-2 text-xs rounded-lg bg-slate-900 hover:bg-slate-800 border border-slate-700 text-slate-200';
      const name = `${place.name}${place.admin1 ? ', ' + place.admin1 : ''}`;
      btn.textContent = `${name} (${place.latitude.toFixed(3)}, ${place.longitude.toFixed(3)})`;
      btn.onclick = () => {
        setCoords(place.latitude, place.longitude, name);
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

async function fetchElevationFallback(lat, lng) {
  try {
    const res = await fetch(`https://api.open-elevation.com/api/v1/lookup?locations=${lat},${lng}`);
    const data = await res.json();
    if (data && data.results && data.results[0]) {
      return Math.round(data.results[0].elevation);
    }
  } catch (_) {}
  return null;
}

function renderFiveDayForecast(days) {
  const section = document.getElementById('fiveDaySection');
  const grid = document.getElementById('fiveDayGrid');
  if (!section || !grid) return;

  if (!Array.isArray(days) || days.length === 0) {
    section.classList.add('hidden');
    return;
  }

  const maxRain = Math.max(10, ...days.map(d => Number(d.rain_mm || 0)));
  grid.innerHTML = days.map((day, idx) => {
    const rain = Number(day.rain_mm || 0);
    const pct = Math.max(6, Math.round((rain / maxRain) * 100));
    const dateLabel = idx === 0 ? 'Today' : idx === 1 ? 'Tomorrow' : String(day.date || '').slice(5);
    const barColor = rain >= 20 ? 'bg-rose-400' : rain >= 8 ? 'bg-amber-400' : 'bg-cyan-400';
    return `
      <div class="bg-slate-900/70 rounded-xl p-2.5 border border-slate-800 flex flex-col items-center justify-between gap-2">
        <span class="text-[10px] font-semibold text-slate-300">${escapeHtml(dateLabel)}</span>
        <div class="w-full h-12 bg-slate-800/80 rounded-md flex items-end overflow-hidden">
          <div class="w-full ${barColor} rounded-t-md transition-all duration-700" style="height: ${pct}%"></div>
        </div>
        <div class="leading-tight">
          <p class="text-[11px] font-bold text-white">${rain.toFixed(1)} mm</p>
          <p class="text-[10px] text-slate-400">${escapeHtml(day.rain_prob_pct ?? 0)}% rain</p>
        </div>
      </div>
    `;
  }).join('');
  section.classList.remove('hidden');
}

function renderReport(report) {
  lastReport = report;
  const coords = report.coordinates || {};
  const curr = report.current || {};
  const forecast = report.forecast || {};
  const scores = report.scores || {};

  if (report.location_label) {
    currentLabel = report.location_label;
    document.getElementById('locationLabel').textContent =
      `Selected: ${report.location_label} (${Number(coords.lat).toFixed(4)}, ${Number(coords.lng).toFixed(4)})`;
  }

  document.getElementById('elevInput').value =
    coords.elevation_m !== undefined && coords.elevation_m !== null ? `${coords.elevation_m} m` : '—';
  const slopeInput = document.getElementById('slopeInput');
  if (slopeInput) {
    if (coords.slope_deg !== undefined && coords.slope_deg !== null) {
      const dir = coords.slope_aspect && coords.slope_aspect !== 'Flat' ? ` ${coords.slope_aspect}` : '';
      slopeInput.value = `${Number(coords.slope_deg).toFixed(1)}°${dir}`;
    } else {
      slopeInput.value = 'N/A';
    }
  }

  const tomDate = report.tomorrow_date || 'Tomorrow';
  const tomMax = forecast.temp_max_c ?? '—';
  const tomMin = forecast.temp_min_c ?? '—';
  const tomRain = Number(forecast.rain_mm || 0);
  const tomProb = Number(forecast.rain_prob_pct || 0);
  const tomWind = Number(forecast.wind_kmh || 0);

  document.getElementById('forecastDate').textContent = `Tomorrow: ${tomDate} (Open-Meteo)`;
  document.getElementById('currTemp').textContent = curr.temp_c !== undefined && curr.temp_c !== null ? `${curr.temp_c} °C` : '—';
  document.getElementById('tomTemp').textContent = `${tomMax}° / ${tomMin}°C`;
  document.getElementById('tomRain').textContent = `${tomRain.toFixed(1)} mm`;
  document.getElementById('tomWind').textContent = `${tomProb}% · ${tomWind} km/h`;

  renderFiveDayForecast(report.five_day_forecast || []);

  const overall = Number(scores.overall || 0);
  const floodScore = Number(scores.flood || 0);
  const landslideScore = Number(scores.landslide || 0);
  const mediaScore = Number(scores.media ?? (report.photos_attached > 0 ? Math.min(100, 40 + report.photos_attached * 15) : 15));

  const circle = document.getElementById('gaugeCircle');
  circle.style.strokeDashoffset = 314 - (314 * overall) / 100;
  let color = '#10b981';
  if (overall >= 70) color = '#f43f5e';
  else if (overall >= 40) color = '#f59e0b';
  circle.style.stroke = color;

  document.getElementById('riskScoreText').textContent = overall;
  const badge = document.getElementById('riskBadge');
  badge.textContent = report.risk_level || 'Low Risk';
  badge.style.color = color;

  document.getElementById('floodScoreText').textContent = `${floodScore} / 100`;
  document.getElementById('floodBar').style.width = `${floodScore}%`;
  document.getElementById('landslideScoreText').textContent = `${landslideScore} / 100`;
  document.getElementById('landslideBar').style.width = `${landslideScore}%`;
  document.getElementById('mediaScoreText').textContent =
    report.photos_attached > 0 ? `${report.photos_attached} photo(s) attached` : 'No photo uploaded';
  document.getElementById('mediaBar').style.width = `${mediaScore}%`;

  document.getElementById('findingsList').innerHTML = (report.findings || [])
    .map(f => `<li class="flex gap-2"><span class="text-emerald-400">•</span><span>${escapeHtml(f)}</span></li>`)
    .join('');

  document.getElementById('mitigationList').innerHTML = (report.mitigations || [])
    .map(m => `<li class="flex gap-2"><span class="text-emerald-400">✔</span><span>${escapeHtml(m)}</span></li>`)
    .join('');
}

async function runAnalysis() {
  const lat = parseFloat(document.getElementById('latInput').value);
  const lng = parseFloat(document.getElementById('lngInput').value);
  const status = document.getElementById('statusMsg');
  const btn = document.getElementById('analyzeBtn');

  if (isNaN(lat) || isNaN(lng)) {
    status.classList.remove('hidden');
    status.textContent = 'Please enter valid latitude and longitude values.';
    return;
  }

  btn.disabled = true;
  status.classList.remove('hidden');
  status.textContent = backendAvailable
    ? 'Running Python backend analysis (weather + 5-point terrain slope + SQLite save)...'
    : 'Fetching live weather forecast & elevation telemetry...';

  try {
    if (backendAvailable) {
      const res = await fetch('/api/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          lat,
          lng,
          label: currentLabel,
          hazard_focus: currentFocus,
          photos: uploadedPhotos
        })
      });
      const report = await res.json();
      if (!res.ok) {
        status.textContent = report.error || 'Backend analysis failed.';
        return;
      }
      renderReport(report);
      status.textContent = `Saved as Assessment #${report.id} using Python backend, live Open-Meteo & 5-point terrain slope.`;
      await loadHistory();
      return;
    }

    // Fallback when running directly in the browser without app.py
    const weatherUrl =
      `https://api.open-meteo.com/v1/forecast?latitude=${lat}&longitude=${lng}` +
      `&current=temperature_2m,relative_humidity_2m,precipitation,rain,wind_speed_10m` +
      `&daily=temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,wind_speed_10m_max` +
      `&forecast_days=5&timezone=auto`;

    const [weatherRes, elevation] = await Promise.all([
      fetch(weatherUrl),
      fetchElevationFallback(lat, lng)
    ]);
    const weather = await weatherRes.json();

    const elevVal = elevation !== null ? elevation : Math.round(weather.elevation || 1350);
    const curr = weather.current || {};
    const daily = weather.daily || {};
    const times = daily.time || [];
    const idx = times.length > 1 ? 1 : 0;
    const tomDate = times[idx] || 'Tomorrow';
    const tomMax = (daily.temperature_2m_max && daily.temperature_2m_max[idx]) ?? '—';
    const tomMin = (daily.temperature_2m_min && daily.temperature_2m_min[idx]) ?? '—';
    const tomRain = Number((daily.precipitation_sum && daily.precipitation_sum[idx]) || 0);
    const tomProb = Number((daily.precipitation_probability_max && daily.precipitation_probability_max[idx]) || 0);
    const tomWind = Number((daily.wind_speed_10m_max && daily.wind_speed_10m_max[idx]) || 0);

    const fiveDay = times.slice(0, 5).map((d, i) => ({
      date: d,
      temp_max_c: daily.temperature_2m_max ? daily.temperature_2m_max[i] : null,
      temp_min_c: daily.temperature_2m_min ? daily.temperature_2m_min[i] : null,
      rain_mm: Number((daily.precipitation_sum && daily.precipitation_sum[i]) || 0),
      rain_prob_pct: Math.round(Number((daily.precipitation_probability_max && daily.precipitation_probability_max[i]) || 0)),
      wind_kmh: Number((daily.wind_speed_10m_max && daily.wind_speed_10m_max[i]) || 0)
    }));

    const floodScore = Math.min(100, Math.round(tomRain * 2.2 + tomProb * 0.35 + (elevVal < 1310 ? 22 : elevVal < 1400 ? 12 : 4)));
    const landslideScore = Math.min(100, Math.round(tomRain * 2.0 + tomProb * 0.25 + (elevVal >= 1450 ? 28 : elevVal >= 1320 ? 14 : 4)));
    const mediaScore = uploadedPhotos.length > 0 ? Math.min(100, 40 + uploadedPhotos.length * 15) : 15;

    let overall = 0;
    if (currentFocus === 'flood') {
      overall = Math.round(floodScore * 0.75 + landslideScore * 0.1 + mediaScore * 0.15);
    } else if (currentFocus === 'landslide') {
      overall = Math.round(landslideScore * 0.75 + floodScore * 0.1 + mediaScore * 0.15);
    } else {
      overall = Math.round(floodScore * 0.42 + landslideScore * 0.43 + mediaScore * 0.15);
    }
    const level = overall >= 70 ? 'High Risk' : overall >= 40 ? 'Moderate Risk' : 'Low Risk';

    const findings = [
      `Elevation at (${lat.toFixed(4)}, ${lng.toFixed(4)}) is approximately ${elevVal} m above sea level.`,
      `Tomorrow's forecast rainfall is ${tomRain.toFixed(1)} mm (${tomProb}% chance of rain).`,
      elevVal < 1310
        ? 'Lower-elevation terrain may experience waterlogging if drains are blocked during heavy rain.'
        : 'Higher-elevation / hillside terrain should be monitored for slope runoff and soil saturation.',
      uploadedPhotos.length > 0
        ? `${uploadedPhotos.length} ground-level photo(s) attached (${uploadedPhotos.map(p => p.name).join(', ')}). Run the Python backend to save them persistently.`
        : 'No ground photos uploaded yet—upload photos of retaining walls, slopes, or drains to document site conditions.'
    ];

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

    renderReport({
      project: 'SajagGuard AI',
      backend: false,
      location_label: currentLabel,
      coordinates: { lat, lng, elevation_m: elevVal, slope_deg: null, slope_aspect: null },
      hazard_focus: currentFocus,
      tomorrow_date: tomDate,
      current: { temp_c: curr.temperature_2m ?? null },
      forecast: { temp_max_c: tomMax, temp_min_c: tomMin, rain_mm: tomRain, rain_prob_pct: tomProb, wind_kmh: tomWind },
      five_day_forecast: fiveDay,
      scores: { overall, flood: floodScore, landslide: landslideScore, media: mediaScore },
      risk_level: level,
      photos_attached: uploadedPhotos.length,
      photo_names: uploadedPhotos.map(p => p.name),
      findings,
      mitigations
    });

    status.textContent = 'Analysis complete (browser-only mode using live Open-Meteo & Open-Elevation data).';
  } catch (err) {
    status.textContent = 'Could not reach live weather API. Check your internet connection and try again.';
  } finally {
    btn.disabled = false;
  }
}

async function loadHistory() {
  const container = document.getElementById('historyList');
  if (!container) return;

  if (!backendAvailable) {
    container.innerHTML = '<p class="text-xs text-slate-500">Start <code class="text-emerald-300">python app.py</code> to enable SQLite assessment history.</p>';
    return;
  }

  try {
    const res = await fetch('/api/history?limit=10', { cache: 'no-store' });
    const data = await res.json();
    const items = data.items || [];
    updateBackendPill(true, `Python API · ${items.length} recent`);

    if (items.length === 0) {
      container.innerHTML = '<p class="text-xs text-slate-500">No saved assessments yet. Click "Run Weather, Flood & Landslide Risk Analysis" to save your first report.</p>';
      return;
    }

    container.innerHTML = items.map(item => {
      const scoreColor = item.overall_score >= 70
        ? 'text-rose-300 bg-rose-500/15 border-rose-500/30'
        : item.overall_score >= 40
          ? 'text-amber-300 bg-amber-500/15 border-amber-500/30'
          : 'text-emerald-300 bg-emerald-500/15 border-emerald-500/30';
      const slopeText = item.slope_deg !== null && item.slope_deg !== undefined ? ` · Slope ${Number(item.slope_deg).toFixed(1)}°` : '';
      const photoText = item.photo_count > 0 ? ` · ${item.photo_count} photo(s)` : '';
      const stamp = String(item.created_at || '').replace('T', ' ').replace('+00:00', ' UTC');
      return `
        <div class="flex flex-wrap items-center justify-between gap-3 bg-slate-900/70 border border-slate-800 rounded-xl px-4 py-3">
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-semibold text-white text-xs">${escapeHtml(item.location_label)}</span>
              <span class="px-2 py-0.5 rounded-full border text-[10px] font-bold ${scoreColor}">${escapeHtml(item.overall_score)}/100 · ${escapeHtml(item.risk_level)}</span>
            </div>
            <p class="text-[11px] text-slate-400 mt-0.5">
              #${escapeHtml(item.id)} · ${escapeHtml(stamp)} · Rain ${Number(item.rain_mm || 0).toFixed(1)} mm · Elev ${escapeHtml(item.elevation_m ?? '—')} m${escapeHtml(slopeText)}${escapeHtml(photoText)}
            </p>
          </div>
          <div class="flex items-center gap-2 no-print">
            <button type="button" onclick="openSavedReport(${Number(item.id)})" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-[11px] font-semibold text-slate-200">View</button>
            <a href="/api/report/${Number(item.id)}?download=1" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-600 text-[11px] font-semibold text-emerald-300">JSON</a>
            <button type="button" onclick="deleteHistoryItem(${Number(item.id)})" class="px-2.5 py-1 rounded-lg bg-rose-500/15 hover:bg-rose-500/25 border border-rose-500/30 text-[11px] font-semibold text-rose-300">Delete</button>
          </div>
        </div>
      `;
    }).join('');
  } catch (_) {
    container.innerHTML = '<p class="text-xs text-rose-300">Could not load assessment history from backend.</p>';
  }
}

async function openSavedReport(id) {
  try {
    const res = await fetch(`/api/report/${id}`, { cache: 'no-store' });
    if (!res.ok) return;
    const report = await res.json();
    const coords = report.coordinates || {};
    setCoords(coords.lat, coords.lng, report.location_label || `Saved Report #${id}`);
    setFocus(report.hazard_focus || 'combined');
    renderReport(report);
    document.getElementById('statusMsg').classList.remove('hidden');
    document.getElementById('statusMsg').textContent = `Loaded saved Assessment #${id} from SQLite database.`;
    window.scrollTo({ top: 0, behavior: 'smooth' });
  } catch (_) {}
}

async function deleteHistoryItem(id) {
  if (!backendAvailable) return;
  try {
    const res = await fetch(`/api/history/${id}`, { method: 'DELETE' });
    if (res.ok) {
      await loadHistory();
    }
  } catch (_) {}
}

async function reverseGeocode(lat, lng) {
  if (backendAvailable) {
    try {
      const res = await fetch(`/api/reverse-geocode?lat=${lat}&lng=${lng}`, { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        if (data && data.label) return data.label;
      }
    } catch (_) {}
  } else {
    try {
      const res = await fetch(
        `https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lng}&format=jsonv2&zoom=14&accept-language=en`
      );
      if (res.ok) {
        const data = await res.json();
        const addr = data.address || {};
        const parts = [];
        for (const key of ['suburb', 'neighbourhood', 'village', 'town', 'city', 'municipality', 'county', 'state']) {
          if (addr[key] && !parts.includes(addr[key])) parts.push(addr[key]);
          if (parts.length >= 2) break;
        }
        if (parts.length > 0) return parts.join(', ');
      }
    } catch (_) {}
  }
  return 'Your Current Location';
}

function detectAndLoadCurrentLocation(isAutoStart = false) {
  const status = document.getElementById('statusMsg');
  const locBtn = document.getElementById('myLocationBtn');
  const locLabel = document.getElementById('locationLabel');

  if (!navigator.geolocation) {
    if (isAutoStart) {
      setCoords(27.7172, 85.3240, 'Kathmandu Valley (Default)');
      status.classList.remove('hidden');
      status.textContent = 'Geolocation is not supported in this browser — showing Kathmandu Valley. You can search any location.';
      runAnalysis();
    } else {
      alert('Geolocation is not supported by your browser.');
    }
    return;
  }

  if (locBtn) {
    locBtn.disabled = true;
    locBtn.textContent = 'Locating...';
  }
  if (isAutoStart && locLabel) {
    locLabel.textContent = 'Requesting your current location...';
  }
  status.classList.remove('hidden');
  status.textContent = 'Detecting your current location for the map and live forecast...';

  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const lat = pos.coords.latitude;
      const lng = pos.coords.longitude;
      const placeName = await reverseGeocode(lat, lng);
      const fullLabel = placeName === 'Your Current Location'
        ? placeName
        : `${placeName} (Current Location)`;
      setCoords(lat, lng, fullLabel);
      if (locBtn) {
        locBtn.disabled = false;
        locBtn.textContent = '🎯 Use My Location';
      }
      await runAnalysis();
    },
    async () => {
      if (locBtn) {
        locBtn.disabled = false;
        locBtn.textContent = '🎯 Use My Location';
      }
      if (isAutoStart) {
        setCoords(27.7172, 85.3240, 'Kathmandu Valley (Default)');
        status.classList.remove('hidden');
        status.textContent = 'Location access unavailable or declined — showing Kathmandu Valley. Search or click "Use My Location" anytime.';
        await runAnalysis();
      } else {
        status.classList.remove('hidden');
        status.textContent = 'Could not access your location. Please allow location permission in the browser or search manually.';
      }
    },
    {
      enableHighAccuracy: true,
      timeout: 8000,
      maximumAge: 60000
    }
  );
}

function downloadReport() {
  if (!lastReport) {
    alert('Please run an analysis first!');
    return;
  }
  if (backendAvailable && lastReport.id) {
    window.location.href = `/api/report/${lastReport.id}?download=1`;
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

document.addEventListener('DOMContentLoaded', async () => {
  await checkBackend();
  detectAndLoadCurrentLocation(true);
});
