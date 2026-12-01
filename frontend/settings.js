const $ = (s) => document.querySelector(s);
let cfg = null;
let charId = '';                 // the friend's folder name in characters\

const get = (obj, path) => path.split('.').reduce((o, k) => (o ? o[k] : undefined), obj);
function set(obj, path, v) {
  const keys = path.split('.');
  const last = keys.pop();
  keys.reduce((o, k) => (o[k] ??= {}), obj)[last] = v;
}

function toast(t, ms = 2200) {
  const el = $('#toast');
  el.textContent = t;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.hidden = true), ms);
}

async function load() {
  const s = await (await fetch('/api/settings')).json();
  if (s.no_friend) { noFriend(s); return; }
  document.body.classList.remove('no-friend');
  cfg = s.config;
  charId = s.character_id || '';
  if (s.version) $('#version').textContent = `v${s.version}`;
  if (!s.welcome_seen && !welcomed) {
    welcomed = true;
    fetch('/api/welcome_seen', { method: 'POST' });
    setTimeout(() => showWelcome(), 300);
  }
  $('#char-title').textContent = `Character: ${cfg.character.name}`;
  $('#avatar-preview').src = `/avatar?t=${Date.now()}`;
  loadFriends();
  loadImports();
  refreshIdle();
  loadIdleSettings();
  loadIdleVideos();
  loadLook();
  loadLipSlots();
  loadEmotions();
  $('#identity').value = s.identity;
  loadPipeline();
  setTimeout(checkThinking, 0);          // after the model lists below are filled
  $('#situation').value = s.situation || '(nothing yet)';

  const voice = $('#voice');
  voice.innerHTML = Object.entries(s.voices).map(([id, label]) => `<option value="${id}">${label}</option>`).join('');
  const models = new Set(s.ollama_models);
  [cfg.llm.model, cfg.subconscious.model, cfg.sleep.model].forEach((m) => models.add(m));
  const asrLike = (m) => /asr|whisper/i.test(m);
  const embedLike = (m) => /embed|bge|minilm|e5-/i.test(m);
  const chatModels = [...models].filter((m) => !asrLike(m) && !embedLike(m));
  document.querySelectorAll('select.models').forEach((sel) => {
    sel.innerHTML = chatModels.map((m) => `<option>${m}</option>`).join('');
  });
  const rc = cfg.recall || {};
  $('#recall-model').innerHTML = '<option value="">Same as the subconscious model</option>' +
    chatModels.map((m) => `<option>${m}</option>`).join('');
  const embeds = [...new Set([...s.ollama_models.filter(embedLike), ...(rc.embed_model ? [rc.embed_model] : [])])];
  $('#embed-model').innerHTML = '<option value="">None: find memories by words only</option>' +
    embeds.map((m) => `<option value="${m}">${m}${s.ollama_models.includes(m) ? '' : ' (not in Ollama yet: ollama pull ' + m + ')'}</option>`).join('');
  // Hearing: every ASR model Ollama has (pull a bigger Qwen3-ASR and it appears here)
  const asr = [...new Set([...s.ollama_models.filter(asrLike), ...(cfg.stt.backend === 'ollama-asr' ? [cfg.stt.model] : [])])];
  $('#stt-model-ollama').innerHTML = asr.map((m) => `<option>${m}</option>`).join('') ||
    '<option value="">(no ASR model in Ollama: ollama pull frozenlab/qwen3-asr:0.6b)</option>';
  $('#stt-model-ollama').value = cfg.stt.backend === 'ollama-asr' ? cfg.stt.model : (asr[0] || '');
  $('#stt-model-whisper').value = cfg.stt.backend === 'faster-whisper' ? cfg.stt.model : 'small.en';
  phononReady = s.phonon_ready;
  gpu = s.gpu || {};

  document.querySelectorAll('#f [data-k]:not(#prompts [data-k])').forEach((el) => {
    const v = get(cfg, el.dataset.k);
    if (el.dataset.type === 'check') { el.checked = v !== false; return; }
    el.value = el.dataset.type === 'lines' ? (v || []).join('\n') : (v ?? '');
  });
  fillPreviewEmotions();
  showVoiceOpts();
  const ls = cfg.lipsync || {};

  $('#lip-offset').value = ls.offset_ms ?? -300;
  $('#lip-engine').value = ls.engine || 'musetalk';
  $('#lip-meyou-quality').value = (ls.meyoutalk || {}).quality || 'standard';
  $('#lip-decoder').value = ls.enabled === false ? 'none' : (ls.decoder || 'fast');
  $('#lip-fps').value = String(Number(ls.fps || 0));
  showLipOffset();
  showHearing();
  showFullWarning();
  $('#categories').value = Object.entries(cfg.memory.categories)
    .map(([k, v]) => `${k}: ${(v || {}).max_memories ?? 100}`).join('\n');
  loadMemories();
}

// The lip-sync model settings (quality, frame rate, Advanced) are only sent by "Apply lip-sync model"; every other
// save keeps what's running, so trying settings never restarts the lips by accident.
const LIP_FIELDS = '#lip-decoder, #lip-fps, [data-k="lipsync.batch"], [data-k^="lipsync.advanced."], #lip-engine, #lip-meyou-quality';
function lipDraft() {
  const lipQ = $('#lip-decoder').value;            // "None" = lip-sync off (nothing loaded)
  const adv = {};
  document.querySelectorAll('[data-k^="lipsync.advanced."]').forEach((el) => {
    adv[el.dataset.k.split('.').pop()] = el.dataset.type === 'number' ? Number(el.value) : el.value;
  });
  return { enabled: lipQ !== 'none', decoder: lipQ === 'none' ? ((cfg.lipsync || {}).decoder || 'fast') : lipQ,
           fps: Number($('#lip-fps').value), batch: Number(document.querySelector('[data-k="lipsync.batch"]').value),
           advanced: { ...((cfg.lipsync || {}).advanced || {}), ...adv },
           engine: $('#lip-engine').value, meyoutalk: { quality: $('#lip-meyou-quality').value } };
}
function lipRunning() {
  const ls = cfg.lipsync || {};
  return { enabled: ls.enabled !== false, decoder: ls.decoder || 'fast', fps: Number(ls.fps || 0),
           batch: Number(ls.batch || 8), advanced: { ...(ls.advanced || {}) },
           engine: ls.engine || 'musetalk', meyoutalk: { quality: (ls.meyoutalk || {}).quality || 'standard' } };
}
// Which engine this friend uses (MeYouTalk needs a mouth pack for their idle video) and why
function showEngine() {
  const meyou = $('#lip-engine').value === 'meyoutalk';
  const e = lookInfo.engine || {};
  $('#lip-meyou-box').hidden = !meyou;
  document.querySelectorAll('.musetalk-only').forEach((el) => { el.hidden = meyou; });   // as soon as it's chosen
  document.querySelectorAll('.meyoutalk-only').forEach((el) => { el.hidden = !meyou; });
  if (meyou) $('#lip-full-warn').hidden = true;
  for (const q of ['transitions', 'video']) {
    $('#lip-meyou-quality').querySelector(`option[value="${q}"]`).disabled =
      meyou && e.using === 'meyoutalk' && !(e.qualities || []).includes(q);
  }
  let note = '';
  if (meyou && e.using === 'meyoutalk') {
    const qs = e.qualities || ['standard'];
    note = `${friendName()} uses MeYouTalk with the mouth pack ${e.pack}` +
      (qs.length > 1 ? ` (${qs.join(', ')}).` : ' (standard only: it has no in-between shapes or mouth videos).') +
      (e.running_quality ? ` Running: ${e.running_quality}.` : '');
  } else if (meyou) note = e.wanted === 'meyoutalk' && e.note ? e.note : 'Press "Update lip-sync" to switch.';
  $('#lip-engine-note').textContent = note;
  $('#look-pos-box').hidden = lookInfo.geometry === false;   // MeYouTalk uses its calibration, not a mouth zone
  $('#look-motion-box').hidden = lookInfo.geometry !== false;  // its picture-to-picture dissolve
}
['#lip-engine', '#lip-meyou-quality'].forEach((s) => $(s).addEventListener('change', showEngine));
function lipModelChanged() { return JSON.stringify(lipDraft()) !== JSON.stringify(lipRunning()); }
function showLipPending() {                       // the whole section: model settings + this video's mouth look
  const changed = lipModelChanged() || lookChanged();
  $('#lip-pending').hidden = !changed;
  $('#lip-undo').hidden = !changed;
  updateLookState();
}
document.querySelectorAll(LIP_FIELDS).forEach((el) => el.addEventListener('change', showLipPending));
function fillLips() {
  const ls = lipRunning();
  $('#lip-engine').value = ls.engine;
  $('#lip-meyou-quality').value = ls.meyoutalk.quality;
  $('#lip-decoder').value = ls.enabled ? ls.decoder : 'none';
  $('#lip-fps').value = String(ls.fps);
  document.querySelector('[data-k="lipsync.batch"]').value = String(ls.batch);
  document.querySelectorAll('[data-k^="lipsync.advanced."]').forEach((el) => {
    const v = ls.advanced[el.dataset.k.split('.').pop()];
    if (v !== undefined) el.value = String(v);
  });
  showFullWarning();
  look = structuredClone(lookSaved);               // the mouth look back to what's in use too
  fillLook();
  fillZoneFrom(lookSaved);
  showLipPending();
  if (lookInfo.video) previewLook();
}
$('#lip-undo').onclick = fillLips;
$('#advanced-default').onclick = async () => {
  if (!lookInfo.advanced_defaults) lookInfo = { ...lookInfo, ...(await (await fetch('/api/lips/look')).json()) };
  const d = lookInfo.advanced_defaults || { batch: 8, advanced: {} };
  document.querySelector('[data-k="lipsync.batch"]').value = String(d.batch);
  document.querySelectorAll('[data-k^="lipsync.advanced."]').forEach((el) => {
    const v = d.advanced[el.dataset.k.split('.').pop()];
    if (v !== undefined) el.value = String(v);
  });
  showLipPending();
};

function collect(applyLips = false) {
  const out = structuredClone(cfg);
  document.querySelectorAll('#f [data-k]:not(#prompts [data-k])').forEach((el) => {
    let v = el.value;
    if (el.dataset.type === 'check') v = el.checked;
    if (el.dataset.type === 'number') v = Number(v);
    if (el.dataset.type === 'lines') v = v.split('\n').map((x) => x.trim()).filter(Boolean);
    set(out, el.dataset.k, v);
  });
  const cats = {};
  for (const line of $('#categories').value.split('\n')) {
    const [name, max] = line.split(':').map((x) => x && x.trim());
    if (name) cats[name.toLowerCase().replace(/\s+/g, '_')] = { max_memories: Number(max) || 100 };
  }
  out.memory.categories = cats;
  if (!out.emotion.available.includes(out.emotion.default)) out.emotion.default = out.emotion.available[0];
  if (out.stt.backend === 'ollama-asr') out.stt.model = $('#stt-model-ollama').value;
  else if (out.stt.backend === 'faster-whisper') out.stt.model = $('#stt-model-whisper').value.trim() || 'small.en';
  const lips = applyLips ? lipDraft() : lipRunning();
  out.lipsync = { ...(cfg.lipsync || {}), ...lips, offset_ms: Number($('#lip-offset').value) };
  return out;
}

async function saveAll(applyLips = false) {
  $('#save').disabled = true;
  toast('Saving…', 60000);
  try {
    const r = await fetch('/api/settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ config: collect(applyLips), identity: $('#identity').value }),
    });
    if (!r.ok) {
      const body = await r.text();
      let msg = body;
      try { msg = JSON.parse(body).error || body; } catch (e) {}
      throw new Error(msg.slice(0, 300));
    }
    const lips = applyLips ? lipDraft() : null;
    cfg = collect(applyLips);
    if (lips) cfg.lipsync = { ...cfg.lipsync, ...lips };
    showLipPending();
    toast(applyLips ? 'Saved ✓ - the lip-sync restarts with the new settings' : 'Saved ✓');
  } catch (e) {
    toast(`Save failed: ${e.message}`, 5000);
  }
  $('#save').disabled = false;
}
$('#save').onclick = () => saveAll(false);

function showLipOffset() {
  const v = Number($('#lip-offset').value);
  $('#lip-offset-val').textContent = `${v > 0 ? '+' : ''}${v} ms ${v < 0 ? '(mouth earlier)' : v > 0 ? '(mouth later)' : ''}`;
}
$('#lip-offset').addEventListener('input', showLipOffset);

function showVoiceOpts() {
  const engine = $('#tts-backend').value;            // qwen3-clone(-small) / qwen3-tts / kokoro / none
  const qwen = engine.startsWith('qwen3'), clone = engine.startsWith('qwen3-clone'), kokoro = engine === 'kokoro';
  $('#qwen-opts').hidden = !qwen;
  $('#clone-opts').hidden = !clone;
  document.querySelectorAll('.design-only').forEach((el) => (el.hidden = engine !== 'qwen3-tts'));
  $('#kokoro-opts').hidden = !kokoro;
  if (clone) loadVoiceRef();
  document.querySelectorAll('.qwen-only').forEach((el) => (el.hidden = !qwen));
  document.querySelectorAll('.kokoro-only').forEach((el) => (el.hidden = !kokoro));
  $('#preview').hidden = engine === 'none';
}
$('#tts-backend').onchange = showVoiceOpts;

// Each speech-to-text backend has its own kind of model name.
const STT_DEFAULTS = { 'faster-whisper': 'small.en', 'ollama-asr': 'frozenlab/qwen3-asr:0.6b' };
document.querySelector('[data-k="stt.backend"]').onchange = (e) => {
  const model = document.querySelector('[data-k="stt.model"]');
  const isOllama = model.value.includes(':');
  if ((e.target.value === 'faster-whisper') === isOllama) model.value = STT_DEFAULTS[e.target.value];
};

$('#avatar-file').onchange = async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  const r = await fetch('/api/avatar', { method: 'POST', body: fd });
  if (r.ok) {
    const j = await r.json();
    cfg.character.avatar = j.avatar;
    $('#avatar-preview').src = `/avatar?t=${Date.now()}`;
    toast('Avatar updated ✓');
  } else toast((await r.json()).error || 'Upload failed', 4000);
};

$('#preview').onclick = async () => {
  $('#preview').disabled = true;
  const r = await fetch('/api/preview_voice', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ voice: $('#voice').value, speed: Number(get(collect(), 'tts.speed')),
                           voice_description: $('#voice-desc').value, emotion: $('#preview-emotion').value }),
  });
  const url = URL.createObjectURL(await r.blob());
  const a = new Audio(url);
  a.onended = () => ($('#preview').disabled = false);
  a.play().catch(() => ($('#preview').disabled = false));
};

$('#sleep-now').onclick = async () => {
  await fetch('/api/sleep_now', { method: 'POST' });
  toast('Going to sleep in a moment — memories are made while asleep.');
};

$('#clear-situation').onclick = async () => {
  if (!confirm('Clear the Current situation? It starts again from what you say next.')) return;
  await fetch('/api/situation/clear', { method: 'POST' });
  $('#situation').value = '(nothing yet)';
};

$('#start-fresh').onclick = async () => {
  if (!confirm(`Forget ALL memories, the conversation history and the Current situation?\n\n` +
               `${cfg.character.name} will meet you as if for the first time. (A backup is kept in characters\\${charId || '<friend>'}\\data\\old_<date>.)`)) return;
  const r = await fetch('/api/start_fresh', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ confirm: 'START FRESH' }) });
  if (r.ok) { toast('Fresh start ✓'); load(); } else toast('Could not start fresh', 4000);
};

// ---- idle video studio ----
let idlePoll = null;
let lipsWasPreparing = false;
async function refreshIdle() {
  const s = await (await fetch('/api/idle/status')).json();
  const v = $('#idle-preview');
  const src = s.has_candidate ? '/idle_candidate' : s.has_idle ? '/idle' : '';
  const key = `${src}|${s.has_candidate}|${s.idle_key}`;     // another friend or video: show it
  if (!s.running && src && v.dataset.src !== key) {
    v.src = `${src}?t=${Date.now()}`;
    v.dataset.src = key;
  }
  v.hidden = !src || s.running;
  $('#idle-none').hidden = !!src || s.running;
  $('#idle-keep').hidden = !s.has_candidate || s.running;
  $('#idle-lips').textContent = s.lips_preparing != null
    ? `Getting the lips ready for this video: ${s.lips_preparing}% (once per video; about 30 seconds per 5 seconds of video)`
    : s.has_idle && !s.lips_ready ? 'Lips: getting ready…' : '';
  $('#idle-make').textContent = s.has_candidate ? '↻ Redo' : s.has_idle ? '🎬 Make a new one' : '🎬 Make idle video';
  $('#idle-make').disabled = s.running;
  $('#idle-progress').hidden = !s.running && !s.error;
  $('#idle-bar').style.width = `${s.running ? s.pct || 1 : 0}%`;
  $('#idle-stage').textContent = s.error ? `Problem: ${s.error}` : s.running ? `${s.stage}…` : '';
  if (!s.lips_ready || s.lips_preparing != null) { lookInfo.ready = false; updateLookState(); }
  else if ((!lookInfo.ready || !$('#look-preview').getAttribute('src')) && $('#look-none').hidden) loadLook();
  if (lipsWasPreparing && !lipsJob && s.lips_ready && s.lips_preparing == null && $('#look-none').hidden) {
    $('#look-status').textContent = '';                  // re-prepared: show the new mouth
    previewLook();
  }
  lipsWasPreparing = s.lips_preparing != null;
  clearTimeout(idlePoll);
  if (s.running || s.lips_preparing != null || (s.has_idle && !s.lips_ready)) idlePoll = setTimeout(refreshIdle, 1500);
  else if (s.has_candidate && s.seconds) toast(`Made in ${s.seconds}s (seed ${s.seed}). Keep it, or Redo for another take.`, 5000);
  if (s.seed) { lastSeed = s.seed; $('#idle-last-seed').hidden = false; $('#idle-last-seed').textContent = `Use last seed (${s.seed})`; }
}
const IDLE_FIELDS = ['prompt', 'negative', 'width', 'height', 'seconds', 'steps', 'cfg', 'seed'];
let idleDefaults = {};
let lastSeed = null;
function fillIdle(s) {
  for (const k of IDLE_FIELDS) $(`#idle-${k}`).value = (k === 'seed' && (s[k] == null || s[k] === 'random')) ? '' : (s[k] ?? '');
  estimateIdle();
}
function idleForm() {
  const o = {};
  for (const k of IDLE_FIELDS) o[k] = $(`#idle-${k}`).value.trim();
  return o;
}
function estimateIdle() {
  // Calibrated on an RTX 3060: 480x832, 5 s, 20 steps = ~47 s of generation; CFG > 1 doubles it; +15 s loading.
  const f = idleForm();
  const work = (Number(f.width) * Number(f.height)) / (480 * 832) * (Number(f.seconds) / 5) * (Number(f.steps) / 20);
  const secs = Math.round(15 + 47 * work * (Number(f.cfg) > 1 ? 1.75 : 1));
  $('#idle-estimate').textContent = Number.isFinite(secs) ? `Estimated time on an RTX 3060 (12 GB): about ${secs < 90 ? secs + ' s' : Math.round(secs / 60 * 10) / 10 + ' min'}.` : '';
}
async function loadIdleSettings() {
  const { settings, defaults } = await (await fetch('/api/idle/settings')).json();
  idleDefaults = defaults;
  fillIdle(settings);
}
// The studio form is saved as you type (per friend), so a prompt you're working on is never lost.
let idleSaveTimer = null;
async function saveIdleSettings() {
  clearTimeout(idleSaveTimer);
  const r = await fetch('/api/idle/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify(idleForm()) });
  if (!r.ok) toast((await r.json()).error || 'Could not save the video settings', 4000);
}
IDLE_FIELDS.forEach((k) => $(`#idle-${k}`).addEventListener('input', () => {
  estimateIdle();
  clearTimeout(idleSaveTimer);
  idleSaveTimer = setTimeout(saveIdleSettings, 700);
}));
$('#idle-defaults').onclick = async () => {
  fillIdle({ ...idleDefaults, seed: 'random' });
  await saveIdleSettings();
  toast('Defaults restored');
};

async function loadIdleVideos() {
  const { videos } = await (await fetch('/api/idle/videos')).json();
  const sel = $('#idle-select');
  const label = (v) => `${v.file.replace(/\.mp4$/, '')}` + (v.seconds ? ` — ${v.seconds} s` : '') +
    (v.width ? `, ${v.width}×${v.height}` : '');
  sel.innerHTML = ['<option value="">Just the photo (no video)</option>',
    ...videos.map((v) => `<option value="${v.file}">${label(v)}</option>`)].join('');
  sel.value = (videos.find((v) => v.active) || {}).file || '';
  $('#video-rows').innerHTML = videos.map((v, i) => `<div class="video-row"><div>${v.file}` +
    `<small>${v.used_by.length ? 'used for: ' + v.used_by.join(', ') : 'not used'}` +
    `${v.seconds ? ` · ${v.seconds} s` : ''}</small></div>` +
    `<button type="button" data-i="${i}">Rename</button></div>`).join('') || '<p class="hint">No videos yet.</p>';
  document.querySelectorAll('#video-rows button').forEach((b) => {
    b.onclick = async () => {
      const v = videos[Number(b.dataset.i)];
      const name = prompt(`New name for ${v.file} (without .mp4):`, v.file.replace(/\.mp4$/i, ''));
      if (!name || `${name}.mp4` === v.file) return;
      const r = await fetch('/api/idle/rename', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                  body: JSON.stringify({ file: v.file, name }) });
      const j = await r.json();
      if (!r.ok) { toast(j.error || 'Could not rename', 4000); return; }
      toast(`Renamed to ${j.file} ✓`);
      loadIdleVideos();
      loadEmotions();
    };
  });
}
$('#idle-select').onchange = async () => {
  const file = $('#idle-select').value;
  const r = await fetch('/api/idle/select', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                               body: JSON.stringify({ file }) });
  if (!r.ok) { toast((await r.json()).error || 'Could not switch', 4000); return; }
  toast(file ? 'Switched ✓' : 'Using just the photo');
  $('#idle-preview').dataset.src = '';
  $('#look-preview').removeAttribute('src');
  setTimeout(refreshIdle, 300);
  loadLook();
};
$('#idle-upload').onchange = async (e) => {
  const f = e.target.files[0];
  if (!f) return;
  toast(`Adding ${f.name}…`, 60000);
  const fd = new FormData();
  fd.append('file', f);
  const r = await fetch('/api/idle/upload', { method: 'POST', body: fd });
  e.target.value = '';
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Upload failed', 5000); return; }
  toast(`Added ${j.file} (${j.seconds} s, ${j.width}×${j.height}) and switched to it ✓`, 4000);
  $('#idle-preview').dataset.src = '';
  $('#look-preview').removeAttribute('src');
  loadIdleVideos();
  setTimeout(refreshIdle, 300);
  loadLook();
};
$('#idle-last-seed').onclick = () => { if (lastSeed) $('#idle-seed').value = lastSeed; };

$('#idle-make').onclick = async () => {
  const r = await fetch('/api/idle/generate', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify(idleForm()) });
  if (!r.ok) { toast((await r.json()).error || 'Could not start', 5000); return; }
  $('#idle-preview').dataset.src = '';
  setTimeout(refreshIdle, 300);
};
$('#idle-keep').onclick = async () => {
  await fetch('/api/idle/keep', { method: 'POST' });
  toast('Idle video kept ✓ (earlier ones stay in the list)');
  $('#idle-preview').dataset.src = '';
  loadIdleVideos();
  refreshIdle();
};

async function loadFriends() {
  const { characters } = await (await fetch('/api/characters')).json();
  const list = $('#friend-list');
  list.innerHTML = '';
  for (const f of characters) {
    const card = document.createElement('div');
    card.className = 'friend' + (f.active ? ' active' : '');
    card.innerHTML = `<img alt=""><div class="fname"></div>` +
      (f.active ? `<div class="now">Talking now</div>` : `<button type="button" class="talk">Talk to</button>`) +
      `<div class="friend-tools"><button type="button" class="export">Export</button>` +
      `<button type="button" class="remove">Remove</button></div>`;
    card.querySelector('.export').onclick = () => exportFriend(f);
    card.querySelector('.remove').onclick = () => removeFriend(f);
    card.querySelector('img').src = `/avatar/${encodeURIComponent(f.id)}?t=${Date.now()}`;
    card.querySelector('.fname').textContent = f.name;
    const btn = card.querySelector('button.talk');
    if (btn) {
      btn.textContent = `Talk to ${f.name}`;
      btn.onclick = () => switchFriend(f);
    }
    list.appendChild(card);
  }
}

async function switchFriend(f, models = '') {
  toast(`Calling ${f.name}…`, 30000);
  const r = await fetch('/api/characters/load', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: f.id, models }) });
  if (r.status === 409) {                       // their brain isn't on this computer
    const j = await r.json();
    toast('', 1);
    const choice = await ask(`${f.name}'s model not available`,
      `${f.name} uses ${j.missing.join(' and ')}, which this computer doesn't have yet.\n\n` +
      `Do you want to download the new model and change the current model? (Otherwise ${f.name} keeps using ` +
      `today's brain, and you can choose another one in Brain later.)`,
      [{ label: 'Download and change', value: 'download', primary: true },
       { label: 'Keep the current brain', value: 'keep' }, { label: 'Cancel', value: null }]);
    if (choice === 'keep') return switchFriend(f, 'keep');
    if (choice !== 'download') return;
    for (const model of j.missing) {
      const s = await fetch('/api/ollama/pull', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify({ model }) });
      if (!s.ok) { toast((await s.json()).error || `Could not download ${model}`, 6000); return; }
      for (;;) {
        await new Promise((res) => setTimeout(res, 1500));
        const p = await (await fetch('/api/ollama/pull')).json();
        if (!p.running) {
          if (p.error) { toast(`Could not download ${model}: ${p.error}`, 8000); return; }
          break;
        }
        toast(`Downloading ${model} for ${f.name}: ${p.pct ?? 0}%`, 5000);
      }
    }
    return switchFriend(f);
  }
  if (r.ok) { await load(); toast(`Now talking to ${f.name} ✓`); window.scrollTo(0, 0); }
  else toast('Could not switch friend', 4000);
}

$('#new-friend').onclick = async () => {
  const name = $('#new-friend-name').value.trim();
  if (!name) { $('#new-friend-name').focus(); return; }
  const r = await fetch('/api/characters', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not create friend', 4000); return; }
  $('#new-friend-name').value = '';
  await switchFriend({ id: j.id, name });
  toast(`Say hi to ${name}! Upload a photo and describe them below.`, 5000);
};

async function loadMemories() {
  const { memories } = await (await fetch('/api/memories')).json();
  $('#mem-count').textContent = memories.length;
  $('#mem-list').innerHTML = '';
  for (const m of memories) {
    const li = document.createElement('li');
    li.innerHTML = `<span class="cat"></span> <span class="txt"></span> <button type="button" title="Forget">✕</button>`;
    const who = { user: 'you', friend: cfg.character.name, someone: 'someone' }[m.about] || 'you';
    li.querySelector('.cat').textContent = `about ${who} · ` + [m.category, m.category2].filter(Boolean).join(', ') +
      (m.emotion ? ` · ${m.emotion}` : '');
    li.querySelector('.txt').textContent = m.memory;
    li.querySelector('button').onclick = async () => {
      await fetch(`/api/memories/${m.id}`, { method: 'DELETE' });
      loadMemories();
    };
    $('#mem-list').appendChild(li);
  }
}

load();

// ---- mouth look (per idle video) + "Update lip-sync", the one button for the whole Lip-sync section ----
// Every change here is a draft (shown in the preview right away); "Update lip-sync" sends the model settings and
// this video's look together, and the page follows the update until the new lips are ready.
const LOOK_SLIDERS = {
  color: [['brightness', 'Brightness', 1], ['contrast', 'Contrast', 0.01], ['saturation', 'Saturation', 0.01],
          ['sharpen', 'Sharpness', 0.05]],
  area: [['size_x', 'Width (X size)', 0.01], ['size_y', 'Height (Y size)', 0.01], ['falloff_x', 'X fall-off', 0.01],
         ['falloff_y', 'Y fall-off', 0.01], ['roundness', 'Corner roundness', 0.01],
         ['offset_x', 'Move left / right', 0.01], ['offset_y', 'Move up / down', 0.01]],
  strength: [['opacity', 'Overlay strength', 0.01]],
  mouthmove: [['mouth_dx', 'Mouth left / right', 0.01], ['mouth_dy', 'Mouth up / down', 0.01]],
  motion: [['dissolve_frames', 'Dissolve: up to', 1], ['dissolve_ghost', 'Ghost on quick shapes', 0.05]],   // MeYouTalk
  videomotion: [['video_fade_frames', 'Video fade frames', 1], ['blur_strength', 'Blur strength', 0.5],   // its video quality
                ['blur_frame_cap', 'Blur up to', 1], ['blur_y', 'Blur from', 0.01], ['blur_feather', 'Blur edge', 0.01]],
};
const LOOK_GROUPS = {
  color: ['auto_color', 'brightness', 'contrast', 'saturation', 'sharpen'],
  blend: ['area', 'size_x', 'size_y', 'falloff_x', 'falloff_y', 'roundness', 'offset_x', 'offset_y', 'keep_in_face', 'opacity',
          'mouth_dx', 'mouth_dy'],
  motion: ['dissolve_frames', 'dissolve_ghost', 'video_fade_frames', 'motion_blur', 'blur_strength', 'blur_frame_cap',
           'blur_y', 'blur_feather'],
};
const ZONE_SLIDERS = [['left', 'Zone left'], ['right', 'Zone right'], ['top', 'Zone top'], ['bottom', 'Zone bottom']];
const ZONE_START = { left: 0.28, right: 0.92, top: 0.63, bottom: 0.85 };  // Poppy's zone: a good start for most faces
let look = {};            // the draft
let lookSaved = {};       // what the lips use now
let lookDefaults = {};
let lookInfo = {};        // video, frames, ready, enabled... from the server
let zoneDraft = { ...ZONE_START };
let previewBusy = false;
let previewAgain = false;
let lipsJob = null;       // while "Update lip-sync" runs: {stage, pct}

$('#zone-sliders').innerHTML = ZONE_SLIDERS.map(([k, label]) =>
  `<label class="look-row"><span>${label}</span><input type="range" data-zone="${k}" min="-0.2" max="1.2" ` +
  `step="0.005"><span id="zone-v-${k}"></span></label>`).join('');

async function loadLook() {
  const r = await (await fetch('/api/lips/look')).json();
  lookInfo = r;
  lookDefaults = r.defaults;
  if (r.offset_ms != null) { $('#lip-offset').value = r.offset_ms; showLipOffset(); }   // the engine in use
  lookSaved = structuredClone(r.look);
  look = structuredClone(r.look);
  for (const [group, rows] of Object.entries(LOOK_SLIDERS)) {
    document.querySelector(`.look-sliders[data-group="${group}"]`).innerHTML = rows.map(([k, label, step]) => {
      const [lo, hi] = r.ranges[k];
      return `<label class="look-row"><span>${label}</span><input type="range" data-look="${k}" min="${lo}" ` +
             `max="${hi}" step="${step}"><span id="look-v-${k}"></span></label>`;
    }).join('');
  }
  document.querySelectorAll('[data-look]').forEach((el) => {
    el.oninput = () => {
      look[el.dataset.look] = el.type === 'checkbox' ? el.checked : el.tagName === 'SELECT' ? el.value : Number(el.value);
      showLook();
      showLipPending();
      previewLook();
    };
  });
  $('#look-frame').max = Math.max(0, (r.frames || 1) - 1);
  fillZoneFrom(r.look);
  $('#zone-hint').textContent = (r.stylised && !r.look.zone
    ? "This face isn't human-shaped, so the automatic mouth finder can't place it well: untick Automatic and set the mouth box. "
    : 'Automatic works for human-like faces. For cartoon or creature faces, untick Automatic and set the mouth box: ') +
    'move the zone sliders until the green box covers your friend\'s closed lips, choose a Mouth size, then press ' +
    '"Update lip-sync". The box tells MuseTalk where to work and how big their mouth is; MuseTalk lines its mouth ' +
    'up with the lips it sees there, so the box doesn\'t have to be exact. It follows their face as it moves.';
  $('#look-none').hidden = !!r.video;
  $('#look-body').hidden = !r.video;
  fillLook();
  showEngine();
  loadMeyou();
  showLipPending();
  if (r.updating) followUpdate();
  else if (r.video && r.ready) previewLook();
  else $('#look-status').textContent = !r.video ? '' : r.enabled === false
    ? 'Lip-sync is off (Quality: None).' : 'The preview appears once the lips are ready for this video.';
}
function fillLook() {
  document.querySelectorAll('[data-look]').forEach((el) => {
    const v = look[el.dataset.look];
    if (el.type === 'checkbox') el.checked = !!v; else el.value = v;
  });
  showLook();
}
function showLook() {
  for (const rows of Object.values(LOOK_SLIDERS)) {
    for (const [k] of rows) {
      if (look[k] == null) continue;                       // MeYouTalk's dissolve, while MuseTalk runs
      const v = Number(look[k]);
      $(`#look-v-${k}`).textContent = k === 'dissolve_frames' ? (v ? `${v} frame${v === 1 ? '' : 's'}` : 'hard cut')
        : k === 'video_fade_frames' ? (v ? `${v} frame${v === 1 ? '' : 's'}` : 'off')
        : k === 'blur_frame_cap' ? `${v}-frame movement${v === 1 ? '' : 's'}`
        : k === 'blur_strength' ? (v ? v.toFixed(1) : 'none')
        : k === 'dissolve_ghost' ? `${Math.round(v * 100)}%`
        : k === 'brightness' ? (v > 0 ? '+' : '') + v.toFixed(0)
        : k.startsWith('offset') || k.startsWith('mouth_') ? (v > 0 ? '+' : '') + v.toFixed(2) : v.toFixed(2);
    }
  }
  $('#look-custom').hidden = look.area !== 'custom';
}

// ---- mouth position and size: Automatic, or the zone sliders (a green box in the preview) ----
function fillZoneFrom(l) {
  $('#zone-auto').checked = !l.zone;
  zoneDraft = { ...ZONE_START, ...(l.zone ? { left: l.zone.left, right: l.zone.right, top: l.zone.top, bottom: l.zone.bottom } : {}) };
  const size = Number(l.mouth_size ?? 1);
  $('#look-mouth-size').value = size;
  $('#look-v-mouth_size').textContent = `${size.toFixed(1)}x`;
  fillZone();
}
function fillZone() {
  const auto = $('#zone-auto').checked;
  document.querySelectorAll('[data-zone]').forEach((el) => {
    el.value = zoneDraft[el.dataset.zone];
    el.disabled = auto;
    $(`#zone-v-${el.dataset.zone}`).textContent = Number(zoneDraft[el.dataset.zone]).toFixed(3);
  });
  $('#zone-sliders').classList.toggle('off', auto);
}
document.querySelectorAll('[data-zone]').forEach((el) => {
  el.oninput = () => {
    zoneDraft[el.dataset.zone] = Number(el.value);
    $(`#zone-v-${el.dataset.zone}`).textContent = Number(el.value).toFixed(3);
    showLipPending();
    previewLook();                                       // the green box follows the sliders
  };
});
$('#zone-auto').onchange = () => { fillZone(); showLipPending(); previewLook(); };
$('#look-mouth-size').oninput = () => {
  $('#look-v-mouth_size').textContent = `${Number($('#look-mouth-size').value).toFixed(1)}x`;
  showLipPending();
  previewLook();                                         // the yellow box follows the size
};

// ---- the three "Default ..." buttons: reset that part of the draft ----
// "Default" = this video's own defaults (how the friend arrived: imported or the starter), else FriendAlly's
// (Poppy's look). Automatic stays as it is.
function videoDefaults() { return lookInfo.video_defaults || lookDefaults; }
$('#pos-default').onclick = () => {
  const d = videoDefaults();
  const z = d.zone || ZONE_START;
  zoneDraft = { left: z.left, right: z.right, top: z.top, bottom: z.bottom };
  const size = Number(d.mouth_size ?? 1);
  $('#look-mouth-size').value = size;
  $('#look-v-mouth_size').textContent = `${size.toFixed(1)}x`;
  fillZone();
  showLipPending();
  previewLook();
};
function defaultGroup(group) {
  const d = videoDefaults();
  for (const k of LOOK_GROUPS[group]) look[k] = d[k];
  fillLook();
  showLipPending();
  previewLook();
}
$('#color-default').onclick = () => defaultGroup('color');
$('#blend-default').onclick = () => defaultGroup('blend');
$('#motion-default').onclick = () => defaultGroup('motion');

// ---- draft vs. what's in use ----
function lookDraft() {
  if (lookInfo.geometry === false) return { ...look, zone: null, mouth_size: 1 };   // MeYouTalk: its calibration
  const auto = $('#zone-auto').checked;
  return { ...look, mouth_size: Number($('#look-mouth-size').value),
           zone: auto ? null : { left: zoneDraft.left, right: zoneDraft.right, top: zoneDraft.top, bottom: zoneDraft.bottom } };
}
function lookKey(l) {                                    // comparable: sorted keys, rounded numbers, zone as 4 edges
  const out = {};
  for (const k of Object.keys(l).sort()) {
    let v = l[k];
    if (k === 'zone') v = v ? ['left', 'right', 'top', 'bottom'].map((e) => Math.round(Number(v[e]) * 1e4)) : null;
    else if (typeof v === 'number') v = Math.round(v * 1e4);
    out[k] = v;
  }
  return JSON.stringify(out);
}
function lookChanged() { return !!lookInfo.video && lookKey(lookDraft()) !== lookKey(lookSaved); }

// One line under the preview that says whether to trust the picture: dark red = wait, dark green = up to date.
function updateLookState() {
  let text, busy = true;
  if (lipsJob) {
    text = lipsJob.stage === 'restarting'
      ? 'Updating the lip-sync: restarting with the new settings (loading the models, up to a minute)…'
      : lipsJob.stage === 'preparing'
        ? `Updating the lip-sync: preparing the new mouth… ${lipsJob.pct ?? 0}% (1-3 minutes). The preview shows ` +
          'the old mouth until this finishes.'
        : 'Updating the lip-sync…';
  } else if (lookInfo.enabled === false) {
    text = 'Lip-sync is off (Quality: None).';
  } else if (lookInfo.video && !lookInfo.ready) {
    text = 'Getting the lips ready for this video (once per video, 1-3 minutes): the preview appears when they are ready.';
  } else if (lipModelChanged() || lookChanged()) {
    text = 'Not applied yet: the preview shows your changes (the boxes for position and size). Press "Update lip-sync".';
  } else if (previewBusy) {
    text = 'Updating the preview…';
  } else {
    text = 'Preview up to date';
    busy = false;
  }
  const el = $('#look-state');
  el.textContent = text;
  el.className = `look-state ${busy ? 'busy' : 'ok'}`;
}

async function previewLook() {
  if (!lookInfo.video || lipsJob) return;                 // nothing to show, or the lips are being updated
  if (previewBusy) { previewAgain = true; return; }       // keep only the latest settings in flight
  previewBusy = true;
  previewAgain = false;
  updateLookState();
  $('#look-status').textContent = $('#look-preview').src ? '' : 'Making a preview…';
  try {
    const d = lookDraft();
    // the mouth comes from the lips in use (zone / size need "Update lip-sync"); color and blend are the draft
    const r = await fetch('/api/lips/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ look: { ...d, zone: lookSaved.zone || null, mouth_size: lookSaved.mouth_size ?? 1,
                                     zone_draw: d.zone, size_draw: d.mouth_size },
                             frame: Number($('#look-frame').value), show_area: $('#look-show-area').checked }) });
    if (r.ok) {
      const old = $('#look-preview').src;
      $('#look-preview').src = URL.createObjectURL(await r.blob());
      if (old.startsWith('blob:')) URL.revokeObjectURL(old);
      $('#look-status').textContent = '';
    } else $('#look-status').textContent = (await r.json()).error || 'No preview';
  } catch (e) {
    $('#look-status').textContent = 'No preview (the lip-sync is not running)';
  } finally {
    previewBusy = false;
    updateLookState();
    if (previewAgain) previewLook();
  }
}
$('#look-frame').oninput = previewLook;
$('#look-show-area').onchange = previewLook;

// ---- Update lip-sync: the whole section in one go, then follow it until the new lips are ready ----
$('#lips-update').onclick = async () => {
  const d = lookDraft();
  if (d.zone && (d.zone.right - d.zone.left < 0.01 || d.zone.bottom - d.zone.top < 0.005)) {
    toast('Zone right must be past left, and bottom below top'); return;
  }
  const lips = { ...lipDraft(), offset_ms: Number($('#lip-offset').value) };
  const borrow = $('#lip-engine').value === 'meyoutalk' && !$('#meyou-make').hidden && meyouBorrowing();
  const place = meyouPlaceChanged() || borrow ? { corners: meyouCorners(), size: meyou.scale,     // MeYouTalk's dots
    source: borrow ? $('#meyou-source').value : '' } : null;
  if (place && !cornersOk(place.corners)) {
    toast('Put the red dot on the left lip corner and the blue dot on the right one', 5000); return;
  }
  $('#lips-update').disabled = true;
  try {
    const r = await fetch('/api/lips/update', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lipsync: lips, look: lookInfo.video ? d : null, meyou_place: place }) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || 'Could not update the lip-sync');
    if (j.placed && place) {
      meyouSetSaved(place.corners, place.size);
      $('#meyou-place-state').textContent = borrow ? 'Done ✓' : 'Moved ✓';
      if (borrow) { $('#meyou-source').value = ''; setTimeout(loadMeyou, 1500); }
    }
    cfg.lipsync = { ...(cfg.lipsync || {}), ...lips };
    if (lookInfo.video) lookSaved = structuredClone(d);
    lipsJob = { stage: j.restart ? 'restarting' : j.preparing ? 'preparing' : 'applying', pct: null };
    showLipPending();
    toast(j.restart ? 'Updating the lip-sync: restarting with the new settings…'
      : j.preparing ? 'Updating the lip-sync: preparing the new mouth (1-3 minutes)…' : 'Updating the lip-sync…', 4000);
    followUpdate();
  } catch (e) {
    toast(e.message, 5000);
    $('#lips-update').disabled = false;
  }
};
async function followUpdate() {
  let r;
  try { r = await (await fetch('/api/lips/look')).json(); } catch (e) { setTimeout(followUpdate, 1000); return; }
  lookInfo = { ...lookInfo, ready: r.ready, preparing: r.preparing, enabled: r.enabled, frames: r.frames,
               stylised: r.stylised };
  if (r.updating) {
    lipsJob = { stage: r.preparing != null ? 'preparing' : r.stage || 'applying', pct: r.preparing };
    $('#lips-update').disabled = true;
    updateLookState();
    setTimeout(followUpdate, 1000);
    return;
  }
  lipsJob = null;
  $('#lips-update').disabled = false;
  $('#look-frame').max = Math.max(0, (r.frames || 1) - 1);
  if (r.error) toast(`Update lip-sync failed: ${r.error}`, 6000);
  if ((r.engine || {}).using !== (lookInfo.engine || {}).using || (r.engine || {}).running_quality !==
      (lookInfo.engine || {}).running_quality) {
    await loadLook();                                    // another engine: its own look, defaults and controls
    if (!r.error && r.ready) toast('Lip-sync updated ✓');
    return;
  }
  lookInfo = { ...lookInfo, engine: r.engine };
  if (r.video && r.ready) {
    previewLook();                                       // the new mouth
    if (!r.error) toast('Lip-sync updated ✓');
  } else {
    $('#look-status').textContent = r.enabled === false ? 'Lip-sync is off (Quality: None).' : '';
    if (!r.error && r.enabled === false) toast('Lip-sync is off ✓');
  }
  updateLookState();
}

function fillPreviewEmotions() {   // the voice preview's emotion list
  const strengths = cfg.emotion.intensity || [];
  $('#preview-emotion').innerHTML = ['', ...cfg.emotion.available.flatMap((e) => e === 'neutral' || !strengths.length ? [e]
    : strengths.map((st) => `${st} ${e}`))]
    .map((e) => `<option value="${e}">${e || '(current / none)'}</option>`).join('');
}

// ---- emotions: names, strengths and the video each one shows while the user talks ----
// A row = emotion + strength ("" = all strengths) + video. "angry / All" covers every strength; an
// "angry / intensely" row overrides it for that strength (e.g. a rage clip). Nothing is saved until
// "Update emotions": it saves the whole setup at once (emotions, strengths, default, videos) and reloads it, so
// what's on screen is always what's saved. (Saving each change on its own raced with the main Save and with
// strength changes: rows came back as "new emotion" or idle.)
const emo = { rows: [], sleep: '', videos: [], strengths: [], saved: '', pending: false };
async function loadEmotions() {
  const r = await (await fetch('/api/emotion_videos')).json();
  emo.strengths = r.intensities || [];
  emo.rows = [];
  for (const name of r.emotions) {
    const own = emo.strengths.filter((s) => r.map[`${s} ${name}`]);
    // the "All strengths" row only when it has a video, or when nothing else shows this emotion
    if (r.map[name] || !own.length) emo.rows.push({ name, strength: '', file: r.map[name] || '' });
    for (const s of own) emo.rows.push({ name, strength: s, file: r.map[`${s} ${name}`] });
  }
  emo.sleep = r.sleep;
  emo.videos = r.videos;
  $('#emo-strengths').value = emo.strengths.join('\n');
  $('#emo-default').value = r.default || '';
  $('#emo-fade').value = r.fade_ms;
  $('#emo-hold').value = r.hold_s;
  $('#emo-sound').checked = !!r.sound;
  $('#emo-after').checked = !!r.after_talk;
  $('#emo-volume').value = r.volume ?? 0.6;
  if (cfg) {
    Object.assign(cfg.emotion, { available: r.emotions, intensity: emo.strengths, default: r.default });
    fillPreviewEmotions();
  }
  renderEmotions();
  emo.saved = JSON.stringify(emotionBody());
  showEmotionsPending();
}
function videoOptions(sel) {
  return ['<option value="">— idle video —</option>',
    ...emo.videos.map((f) => `<option value="${f}"${f === sel ? ' selected' : ''}>${f}</option>`)].join('');
}
function renderEmotions() {
  $('#emo-rows').innerHTML = emo.rows.map((r, i) =>
    `<div class="emo-row" data-i="${i}"><input type="text" class="emo-name" value="${escHtml(r.name)}">` +
    `<select class="emo-strength" title="Which strength of this emotion shows this video">` +
    [['', 'All strengths'], ...emo.strengths.map((s) => [s, s])].map(([v, l]) =>
      `<option value="${escHtml(v)}"${v === r.strength ? ' selected' : ''}>${escHtml(l)}</option>`).join('') + '</select>' +
    `<select class="emo-video">${videoOptions(r.file)}</select>` +
    `<label class="emo-up" title="Upload a video for this emotion">⬆<input type="file" accept="video/mp4"></label>` +
    `<button type="button" class="emo-del" title="Remove this row">✕</button></div>`).join('');
  $('#emo-sleep').innerHTML = videoOptions(emo.sleep);
  document.querySelectorAll('#emo-rows .emo-row').forEach((row) => {
    const r = emo.rows[Number(row.dataset.i)];
    row.querySelector('.emo-name').oninput = (e) => { r.name = e.target.value.trim().toLowerCase(); showEmotionsPending(); };
    row.querySelector('.emo-video').onchange = (e) => { r.file = e.target.value; showEmotionsPending(); };
    row.querySelector('.emo-strength').onchange = (e) => { r.strength = e.target.value; showEmotionsPending(); };
    row.querySelector('.emo-del').onclick = () => { emo.rows.splice(Number(row.dataset.i), 1); renderEmotions(); showEmotionsPending(); };
    row.querySelector('.emo-up input').onchange = async (e) => {
      const f = e.target.files[0];
      if (!f) return;
      toast(`Adding ${f.name}…`, 30000);
      const res = await importVideo(f, r.strength ? `${r.strength} ${r.name}` : r.name);
      e.target.value = '';
      if (res.skipped) { toast('Not added'); return; }
      if (res.error) { toast(res.error, 5000); return; }
      emo.videos = [...new Set([...emo.videos, res.file])];
      r.file = res.file;
      renderEmotions();
      showEmotionsPending();
      toast(`${r.name}: ${res.file} ✓ (press Update emotions to keep it)`);
    };
  });
}
function draftStrengths() {
  return [...new Set($('#emo-strengths').value.split('\n').map((s) => s.trim().toLowerCase()).filter(Boolean))];
}
// Strengths edited: the drop-downs follow at once. A strength renamed in the same place ("slightly" -> "slight")
// takes its rows with it.
$('#emo-strengths').oninput = () => {
  const before = emo.strengths, now = draftStrengths();
  emo.rows.forEach((r) => {
    if (r.strength && !now.includes(r.strength)) {
      const i = before.indexOf(r.strength);
      r.strength = i >= 0 && i < now.length && !before.includes(now[i]) ? now[i] : r.strength;
    }
  });
  emo.strengths = now;
  renderEmotions();
  showEmotionsPending();
};
function emotionBody() {
  const names = [...new Set(emo.rows.map((r) => r.name).filter(Boolean))];
  const map = {};
  emo.rows.forEach((r) => { if (r.name && r.file) map[r.strength ? `${r.strength} ${r.name}` : r.name] = r.file; });
  return { emotions: names, map, strengths: draftStrengths(), default: $('#emo-default').value.trim().toLowerCase(),
           sleep: emo.sleep, fade_ms: Number($('#emo-fade').value), hold_s: Number($('#emo-hold').value),
           sound: $('#emo-sound').checked, volume: Number($('#emo-volume').value), after_talk: $('#emo-after').checked };
}
function showEmotionsPending() {
  emo.pending = !!emo.saved && JSON.stringify(emotionBody()) !== emo.saved;
  $('#emo-pending').hidden = !emo.pending;
  $('#emo-undo').hidden = !emo.pending;
}
// Save the whole setup, then show it fresh from what was saved (as if Settings had just been opened).
async function updateEmotions(quiet = false) {
  const body = emotionBody();
  const lost = emo.rows.filter((r) => r.strength && !body.strengths.includes(r.strength));
  if (lost.length && !quiet && !(await ask('Some rows use a strength that is gone',
    `These rows use a strength that isn't in the list any more and will be removed:\n\n` +
    lost.map((r) => `${r.name} / ${r.strength}`).join('\n'),
    [{ label: 'Remove them and update', value: true, danger: true }, { label: 'Cancel', value: false }]))) return false;
  $('#emo-update').disabled = true;
  try {
    const r = await fetch('/api/emotion_videos', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                   body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) { toast(j.error || 'Could not update the emotions', 5000); return false; }
    await loadEmotions();
    if (!quiet) toast(j.dropped && j.dropped.length ? `Emotions updated ✓ (left out: ${j.dropped.join(', ')})` : 'Emotions updated ✓', 4000);
    return true;
  } finally {
    $('#emo-update').disabled = false;
  }
}
$('#emo-update').onclick = () => updateEmotions();
$('#emo-undo').onclick = () => loadEmotions();
window.addEventListener('beforeunload', (e) => { if (emo.pending) { e.preventDefault(); e.returnValue = ''; } });
// Add a video under its own file name for `slot` (an emotion key, "idle" or "sleeping"). Same name for the same
// slot replaces the old video; the same name already used for something else is a double-up: ask to rename it
// Name(1).mp4. `batch` (folder import) remembers "rename all".
async function importVideo(file, slot = '', batch = null) {
  const send = async (mode) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('name', file.name.replace(/\.mp4$/i, ''));
    fd.append('slot', slot);
    fd.append('mode', mode);
    return (await fetch('/api/idle/import_one', { method: 'POST', body: fd })).json();
  };
  const res = await send(batch?.mode || 'auto');
  if (!res.conflict) return res;
  const shown = file.webkitRelativePath || file.name;
  const choice = await ask('Double-up detected',
    `${res.file} is already one of ${friendName()}'s videos: a different video, used for ${res.used_by.join(', ')}.\n\n` +
    `Do you want to rename ${shown} to ${res.suggestion}?`,
    [{ label: `Rename to ${res.suggestion}`, value: 'rename', primary: true },
     ...(batch ? [{ label: 'Rename every double-up', value: 'rename-all' }] : []),
     { label: `Replace the old ${res.file} everywhere`, value: 'replace', danger: true },
     { label: 'Skip this video', value: null }]);
  if (!choice) return { skipped: true };
  if (choice === 'rename-all') batch.mode = 'rename';
  return send(choice === 'rename-all' ? 'rename' : choice);
}
function friendName() { return (cfg && cfg.character && cfg.character.name) || 'your friend'; }
$('#emo-add').onclick = () => {
  emo.rows.push({ name: '', strength: '', file: '' });
  renderEmotions();
  showEmotionsPending();
  const names = document.querySelectorAll('#emo-rows .emo-name');
  names[names.length - 1].focus();
};
$('#emo-sleep').onchange = (e) => { emo.sleep = e.target.value; showEmotionsPending(); };
['#emo-fade', '#emo-hold', '#emo-default'].forEach((s) => ($(s).oninput = showEmotionsPending));
['#emo-sound', '#emo-volume', '#emo-after'].forEach((s) => ($(s).onchange = showEmotionsPending));
// "angry or hateful" answers to "angry" and "hateful"; "Happy_3", "Happy(1)" are "happy".
function emotionWords(name) { return name.toLowerCase().split(/,|\bor\b/).map((w) => w.trim()).filter(Boolean); }
function videoKey(f) {
  const parts = f.webkitRelativePath.split('/');
  const raw = parts.length >= 3 ? parts[parts.length - 2] : f.name.replace(/\.mp4$/i, '');
  return raw.toLowerCase().replace(/[\s_-]*(\(\d+\)|\d+)$/, '').trim();
}
$('#emo-import').onchange = async (e) => {
  const all = [...e.target.files];
  e.target.value = '';
  const videos = all.filter((f) => /\.mp4$/i.test(f.name));
  const pictures = all.filter((f) => /\.(png|jpe?g|webp)$/i.test(f.name) && f.webkitRelativePath.split('/').length <= 2);
  if (!videos.length) { toast('No .mp4 videos in that folder', 5000); return; }
  const status = $('#emo-import-status');
  const jobs = new Map();                                 // key -> the video for it (the first one found)
  for (const f of videos) if (!jobs.has(videoKey(f))) jobs.set(videoKey(f), f);
  const linked = [], added = [], skipped = [], renamed = [];
  const batch = { mode: null };
  let idle = '', i = 0;
  for (const [key, f] of jobs) {
    i++;
    const isIdle = key === 'idle';
    const isSleep = ['sleeping', 'sleep', 'asleep'].includes(key);
    // Rows already showing a video of this name get the new one; otherwise the emotion whose words match
    // ("Angry" -> "angry or hateful"); otherwise a new emotion named after the file.
    let rows = emo.rows.filter((r) => r.file && r.file.toLowerCase() === f.name.toLowerCase());
    if (!rows.length) rows = emo.rows.filter((r) => !r.strength && (r.name === key || emotionWords(r.name).includes(key)));
    if (!rows.length && !isIdle && !isSleep) {
      const row = { name: key, strength: '', file: '' };
      emo.rows.push(row);
      rows = [row];
      added.push(key);
    }
    status.textContent = `Importing ${i} of ${jobs.size}: ${f.name}…`;
    const slot = [...(isIdle ? ['idle'] : []), ...(isSleep ? ['sleeping'] : []),
                  ...rows.map((r) => (r.strength ? `${r.strength} ${r.name}` : r.name))].join('|');
    const res = await importVideo(f, slot, batch);
    if (res.skipped) { skipped.push(f.name); continue; }
    if (res.error) { status.textContent = res.error; skipped.push(f.name); continue; }
    if (res.renamed) renamed.push(`${f.name} → ${res.file}`);
    emo.videos = [...new Set([...emo.videos, res.file])];
    if (isIdle) idle = res.file;
    if (isSleep) emo.sleep = res.file;
    for (const r of rows) r.file = res.file;
    linked.push(...rows.filter((r) => !added.includes(r.name)).map((r) => r.name), ...(isSleep ? ['sleeping video'] : []));
  }
  renderEmotions();
  await updateEmotions(true);                              // the folder import is saved at once
  if (idle) {
    await fetch('/api/idle/select', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                      body: JSON.stringify({ file: idle }) });
    loadLook();
    setTimeout(refreshIdle, 300);
  }
  loadIdleVideos();
  status.textContent = `Imported ${jobs.size - skipped.length} videos. Linked: ${[...new Set(linked)].join(', ') || 'none'}.` +
    (added.length ? ` Added as new emotions: ${added.join(', ')}.` : '') +
    (renamed.length ? ` Renamed double-ups: ${renamed.join(', ')}.` : '') +
    (idle ? ` ${idle} is now the idle video (its lips get prepared once).` : '') +
    (skipped.length ? ` Skipped: ${skipped.join(', ')}.` : '');
  if (pictures.length) {
    const pic = pictures[0];
    const use = await ask('Use this picture as the photo?',
      `The folder has a picture, ${pic.name}. Use it as ${friendName()}'s photo (shown when no video plays and in the friends list)?`,
      [{ label: 'Use as photo', value: true, primary: true }, { label: 'No thanks', value: false }]);
    if (use) {
      const fd = new FormData();
      fd.append('file', pic);
      const r = await fetch('/api/avatar', { method: 'POST', body: fd });
      if (r.ok) {
        cfg.character.avatar = (await r.json()).avatar;
        $('#avatar-preview').src = `/avatar?t=${Date.now()}`;
        toast('Photo updated ✓');
      } else toast((await r.json()).error || 'Could not use the picture', 4000);
    }
  }
};

$('#remove-unused').onclick = async () => {
  if (emo.pending && !(await updateEmotions())) return;  // the list on screen is what counts
  const { videos } = await (await fetch('/api/idle/videos')).json();
  const unused = videos.filter((v) => !v.used_by.length);
  if (!unused.length) { toast('Every video is in use'); return; }
  const ok = await ask('Remove unused videos?',
    `These videos aren't linked to an emotion, the idle video or the sleeping video, and will be deleted:\n\n` +
    unused.map((v) => v.file).join('\n'),
    [{ label: `Delete ${unused.length} videos`, value: true, danger: true }, { label: 'Cancel', value: false }]);
  if (!ok) return;
  const j = await (await fetch('/api/idle/remove_unused', { method: 'POST' })).json();
  toast(`Removed ${j.removed.length} videos (${j.mb} MB) ✓`, 4000);
  loadIdleVideos();
  loadEmotions();
};

// ---- App: full screen and dark mode ----
function applyTheme(theme) {
  document.documentElement.classList.toggle('dark', theme === 'dark');
  document.documentElement.classList.toggle('light', theme === 'light');
  try { localStorage.setItem('fa-theme', theme || ''); } catch (e) { /* fine */ }
}
(async () => {
  try {
    const p = await (await fetch('/api/app_prefs')).json();
    $('#pref-full').checked = p.fullscreen;
    $('#pref-video-cpu').checked = p.video_on_processor !== false;
    $('#pref-background').checked = !!p.background;
    $('#pref-dark').checked = p.theme ? p.theme === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
    applyTheme(p.theme);
  } catch { /* older server */ }
})();
async function savePrefs(body) {
  const r = await fetch('/api/app_prefs', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                            body: JSON.stringify(body) });
  return r.json();
}
$('#pref-dark').onchange = async (e) => {
  const theme = e.target.checked ? 'dark' : 'light';
  applyTheme(theme);
  await savePrefs({ theme });
};
$('#pref-video-cpu').onchange = async (e) => {
  await savePrefs({ video_on_processor: e.target.checked });
  toast('Saved ✓ - used the next time FriendAlly starts', 3500);
};
$('#pref-background').onchange = async (e) => {
  await savePrefs({ background: e.target.checked });
  toast(e.target.checked ? 'Background running on ✓' : 'Background running off', 3000);
};
$('#pref-full').onchange = async (e) => {
  await savePrefs({ fullscreen: e.target.checked });
  toast(e.target.checked ? 'Full screen ✓ (press ← Back, then click anywhere)' : 'Full screen off', 3500);
};

// ---- App: the console window ----
(async () => {
  try {
    const r = await (await fetch('/api/console')).json();
    $('#hide-console').checked = r.hidden;
    if (!r.available) {
      $('#hide-console').disabled = true;
      $('#console-hint').textContent = 'No console window to hide (FriendAlly was not started from start.bat).';
    }
  } catch { /* older server */ }
})();
$('#hide-console').onchange = async (e) => {
  await fetch('/api/console', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ hidden: e.target.checked }) });
  toast(e.target.checked ? 'Console hidden' : 'Console shown');
};

// Tell FriendAlly its window is still open while Settings is showing (with a hidden console, closing the window
// closes FriendAlly; switching to Settings must not).
(function presence() {
  const ws = new WebSocket(`ws://${location.host}/ws/presence`);
  ws.onclose = () => setTimeout(presence, 2000);
})();

// ---- a small question box (instead of the browser's OK/Cancel) ----
function ask(title, text, buttons) {
  return new Promise((resolve) => {
    $('#ask-title').textContent = title;
    $('#ask-text').textContent = text;
    $('#ask-buttons').innerHTML = '';
    for (const b of buttons) {
      const el = document.createElement('button');
      el.type = 'button';
      el.textContent = b.label;
      if (b.primary) el.className = 'primary';
      if (b.danger) el.className = 'danger';
      el.onclick = () => { $('#ask').hidden = true; resolve(b.value); };
      $('#ask-buttons').appendChild(el);
    }
    $('#ask').hidden = false;
  });
}

// ---- share friends: export / import / remove ----
async function exportFriend(f) {
  const choice = await ask(`Export ${f.name}`,
    'Makes one file you can share or keep as a backup: face, personality, voice, videos and mouth settings.',
    [{ label: 'Export without memories (recommended)', value: 'plain', primary: true },
     { label: 'Include memories and conversations…', value: 'memories' },
     { label: 'Cancel', value: null }]);
  if (!choice) return;
  let memories = false;
  if (choice === 'memories') {
    memories = await ask('Include memories? Privacy warning',
      `${f.name}'s memories and conversations can contain private and sensitive things you have told them. ` +
      'Anyone who gets this file can read all of it. Only include them for your own backup or for someone you ' +
      'fully trust.',
      [{ label: 'Export without memories', value: false, primary: true },
       { label: 'Include memories anyway', value: true, danger: true }]);
  }
  toast(`Making ${f.name}'s file… big videos take a little while; it then saves to your Downloads.`, 15000);
  const a = document.createElement('a');
  a.href = `/api/characters/${encodeURIComponent(f.id)}/export?memories=${memories ? 1 : 0}`;
  a.download = '';
  document.body.appendChild(a);
  a.click();
  a.remove();
}

function uploadWithProgress(url, file) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', url);
    x.upload.onprogress = (e) => {
      if (e.lengthComputable) toast(`Reading ${file.name}… ${Math.round(100 * e.loaded / e.total)}%`, 60000);
    };
    x.onload = () => { try { resolve({ ok: x.status < 400, body: JSON.parse(x.responseText) }); } catch (e) { reject(e); } };
    x.onerror = () => reject(new Error('upload failed'));
    const fd = new FormData();
    fd.append('file', file);
    x.send(fd);
  });
}

// ---- importing: the whole friend as a new friend, or some parts of them into a new or an existing friend ----
const IMPORT_PARTS = [
  ['identity', 'Identity', 'identity text, photo, voice'],
  ['prompts', 'Prompts', 'steps, brain (which models), conversation style, memory settings (never the emotions)'],
  ['videos', 'Emotions & videos', 'the videos, the emotions with their strengths and which video each shows, idle and sleeping videos, mouth looks, mouth pack'],
  ['mouth', 'Idle video & mouth', 'only the idle video, its mouth looks and the MeYouTalk mouth pack; emotion videos and emotions stay'],
  ['memories', 'Memories', 'memories, conversations, the Current situation, About the User (private: only from someone you trust)'],
];
async function importDialog(info) {
  const friends = (await (await fetch('/api/characters')).json()).characters;
  const parts = info.parts || { identity: true, prompts: true, videos: info.videos > 0, memories: info.memories };
  $('#imp-title').textContent = `Import ${info.name}`;
  $('#imp-target').innerHTML = '<option value="">A new friend</option>' +
    friends.map((f) => `<option value="${escHtml(f.id)}">${escHtml(f.name)} (replace parts of them)</option>`).join('');
  $('#imp-parts').innerHTML = IMPORT_PARTS.filter(([k]) => parts[k]).map(([k, label, about]) =>
    `<label class="check"><input type="checkbox" class="imp-part" value="${k}"> <span><b>${label}</b>` +
    `${k === 'videos' ? ` (${info.videos})` : ''}${k === 'mouth' && info.pack ? ` (${info.pack === 'video' ? 'with mouth videos' : 'mouth pictures'})` : ''}: ${about}</span></label>`).join('');
  const name = info.name;
  const ticked = () => [...document.querySelectorAll('.imp-part')].filter((x) => x.checked).map((x) => x.value);
  const setDefaults = () => {
    const isNew = !$('#imp-target').value;
    document.querySelectorAll('.imp-part').forEach((x) => (x.checked = isNew && x.value !== 'memories'));
    syncMouth();
  };
  // Emotions & videos already brings the idle video and the mouth pack: the two aren't ticked together
  const syncMouth = () => {
    const v = document.querySelector('.imp-part[value="videos"]'), m = document.querySelector('.imp-part[value="mouth"]');
    if (v && m) { if (v.checked) m.checked = false; m.disabled = v.checked; }
  };
  const update = () => {
    syncMouth();
    const tid = $('#imp-target').value, ps = ticked();
    const t = friends.find((f) => f.id === tid);
    const T = t ? t.name : '';
    $('#imp-rename-row').hidden = !(t && ps.includes('identity') && T !== name);
    $('#imp-rename-text').textContent = `Also change ${T}'s name to ${name}? (Their folder is renamed the next time FriendAlly starts.)`;
    const lines = [];
    if (!t) {
      lines.push(ps.length ? `${name} is added as a new friend with: ${ps.join(', ')}.` +
        (ps.includes('identity') ? '' : ' (A new friend\'s identity, photo and voice for the rest.)') : 'Tick what to import.');
      if (ps.includes('memories')) lines.push(`Memories: ${name}'s memories and conversations come from whoever exported them and can be private.`);
    } else if (ps.length) {
      lines.push(`Replace ${T}'s ${ps.join(', ')} with ${name}'s?`);
      if (ps.includes('identity')) lines.push(`· Identity: ${T}'s identity text, photo and voice are replaced.`);
      if (ps.includes('prompts')) lines.push(`· Prompts: ${T}'s steps, conversation style and memory settings are replaced (and become ${T}'s defaults). ${T}'s emotions and videos stay as they are.`);
      if (ps.includes('videos')) lines.push(`· Emotions & videos: ${name}'s videos are added (the same file names replace ${T}'s), and ${T}'s whole emotion setup is replaced by ${name}'s: the emotions, their strengths and which video each shows; ${name}'s idle and sleeping videos are used.`);
      if (ps.includes('mouth')) lines.push(`· Idle video & mouth: ${T} uses ${name}'s idle video with its mouth looks${info.pack ? ' and mouth pack' : ''}. ${T}'s emotion videos, emotions and memories stay as they are.`);
      if (ps.includes('memories')) lines.push(`· Memories: ${T}'s memories, conversations, Current situation and About the User are replaced — ${T} won't remember what they knew.`);
      lines.push(`A backup of ${T} is saved first (in the backups folder: import it to go back).`);
      if (t.active) lines.push(`${T} hangs up for a moment while this happens.`);
    } else lines.push('Tick what to import.');
    $('#imp-warning').textContent = lines.join('\n');
    $('#imp-warning').classList.toggle('warn', !!t && ps.length > 0);
    $('#imp-go').disabled = !ps.length;
    $('#imp-go').textContent = t && ps.length ? `Replace ${T}'s ${ps.join(', ')}` : 'Import';
  };
  $('#imp-target').onchange = () => { setDefaults(); update(); };
  $('#imp-parts').onchange = update;
  $('#imp-rename').checked = false;
  setDefaults();
  update();
  $('#import-box').hidden = false;
  return new Promise((resolve) => {
    $('#imp-cancel').onclick = () => { $('#import-box').hidden = true; resolve(null); };
    $('#imp-go').onclick = () => {
      $('#import-box').hidden = true;
      const tid = $('#imp-target').value;
      resolve({ parts: ticked(), target: tid || null, new_name: tid && !$('#imp-rename-row').hidden && $('#imp-rename').checked ? name : null,
                active: !!friends.find((f) => f.id === tid && f.active) });
    };
  });
}
async function afterImport(j, choice) {
  if (choice.active || document.body.classList.contains('no-friend')) {
    await load();
    toast(j.backup ? `Done ✓ (backup: backups\\${j.backup})` : `Say hi to ${j.name}! Their lips get prepared once (1-3 minutes).`, 7000);
    return;
  }
  await loadFriends();
  loadImports();
  toast(choice.target ? `Done ✓ ${j.name} has the new ${j.parts.join(', ')}` + (j.backup ? ` (backup: backups\\${j.backup})` : '')
    : `${j.name} added ✓ — press "Talk to ${j.name}" to meet them (their lips get prepared once).`, 7000);
}

$('#import-friend').onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  let r;
  try { r = await uploadWithProgress('/api/characters/import', file); } catch { toast('Could not read that file', 5000); return; }
  if (!r.ok) { toast(r.body.error || 'Could not import that file', 6000); return; }
  const info = r.body;
  const choice = await importDialog(info);
  if (!choice) {
    fetch(`/api/characters/import/${info.token}`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                    body: JSON.stringify({ cancel: true }) });
    toast('Import cancelled');
    return;
  }
  toast(`Importing ${info.name}…`, 60000);
  const f = await fetch(`/api/characters/import/${info.token}`, { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(choice) });
  const j = await f.json();
  if (!f.ok) { toast(j.error || 'Could not import', 6000); return; }
  afterImport(j, choice);
};

async function removeFriend(f) {
  const ok = await ask(`Remove ${f.name}?`,
    `${f.name} comes off your friends list and is kept as one file (removed_friends\\${f.name}.zip), memories ` +
    'included. To bring them back, choose them under "Import a friend". Removing them again later replaces ' +
    'that file.' + (f.active ? `\n\nYou are talking to ${f.name} right now: FriendAlly switches to another ` +
    'friend (or to none, if they are the last).' : ''),
    [{ label: 'Keep them', value: false, primary: true }, { label: `Remove ${f.name}`, value: true, danger: true }]);
  if (!ok) return;
  toast(`Removing ${f.name}…`, 30000);
  const r = await fetch(`/api/characters/${encodeURIComponent(f.id)}/remove`, { method: 'POST' });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not remove', 5000); return; }
  toast(`${f.name} removed (kept as removed_friends\\${j.kept_as})`, 5000);
  if (j.no_friend || f.active) { await load(); return; }
  await loadFriends();
  loadImports();
}

// ---- no friend at all: only Friends and App, and a welcome that explains how to get one ----
let welcomed = false;
async function noFriend(s) {
  document.body.classList.add('no-friend');
  if (s.version) $('#version').textContent = `v${s.version}`;
  await loadFriends();
  await loadImports();
  if (welcomed) return;
  welcomed = true;
  await showWelcome();
}

async function showWelcome() {
  const noFriend = document.body.classList.contains('no-friend');
  if (!noFriend) {
    const now = cfg && cfg.character ? cfg.character.name : 'your friend';
    const choice = await ask('Welcome to FriendAlly',
      'FriendAlly is a little friend who lives on your computer. You talk out loud; they listen, think and answer ' +
      'with their own voice, face and moving lips, remember what matters to you, and have moods of their own. ' +
      `Right now you're talking to ${now}.\n\nYou can also:\n` +
      '• import a friend someone shared with you (copy their .zip into the imports folder, then Import)\n' +
      '• create your own: a name, a photo, a personality and a voice\n' +
      '• change how your friend looks, sounds and listens in the sections below\n\n' +
      'If only the idle video plays, they don\'t fall asleep, or "talking" shows with no voice, the graphics ' +
      'card\'s memory is probably full: the brain, voice, lips and videos all share it. The guide (If something ' +
      'goes wrong) says what helps.\n\n' +
      'The AI models FriendAlly uses each have their own licence (some don\'t allow commercial use): you are ' +
      'responsible for reading and following them. Third-party models says how to find them.\n\n' +
      'Help (next to Friends) shows this again any time.',
      [{ label: 'Import a friend', value: 'import' },
       { label: 'Create a new friend', value: 'create' },
       { label: 'Read the guide', value: 'guide' },
       { label: 'Third-party models', value: 'licences' },
       { label: 'Close', value: null, primary: true }]);
    if (choice === 'import') { $('#imports-select').scrollIntoView({ block: 'center' }); $('#imports-open').click(); }
    else if (choice === 'create') { $('#new-friend-name').scrollIntoView({ block: 'center' }); $('#new-friend-name').focus(); }
    else if (choice === 'guide') location.href = '/readme';
    else if (choice === 'licences') location.href = '/readme?doc=licences';
    return;
  }
  const starter = importFiles.find((f) => f.source === 'starter' && !f.error);
  const choice = await ask('Welcome to FriendAlly',
    'FriendAlly is a little friend who lives on your computer. You talk out loud; they listen, think and answer ' +
    'with their own voice, face and moving lips, remember what matters to you, and have moods of their own.\n\n' +
    'There is no friend here yet. You can:\n' +
    (starter ? `• add the starter friend, ${starter.name}\n` : '') +
    '• import a friend someone shared with you (copy their .zip into the imports folder)\n' +
    '• create your own: a name, a photo, a personality and a voice\n\n' +
    'The AI models FriendAlly uses each have their own licence (some don\'t allow commercial use): you are ' +
    'responsible for reading and following them. Third-party models says how to find them.',
    [...(starter ? [{ label: `Add ${starter.name} (starter friend)`, value: 'starter', primary: true }] : []),
     { label: 'Import a friend', value: 'import', primary: !starter },
     { label: 'Create a new friend', value: 'create' },
     { label: 'Read the guide', value: 'guide' },
     { label: 'Third-party models', value: 'licences' },
     { label: 'Close', value: null }]);
  if (choice === 'starter') await importFrom(starter, false);
  else if (choice === 'import') { $('#imports-select').scrollIntoView({ block: 'center' }); $('#imports-open').click(); }
  else if (choice === 'create') { $('#new-friend-name').scrollIntoView({ block: 'center' }); $('#new-friend-name').focus(); }
  else if (choice === 'guide') location.href = '/readme';
  else if (choice === 'licences') location.href = '/readme?doc=licences';
}

// ---- third-party models: whenever one is chosen, a reminder to read its licence (FriendAlly never says what it is) ----
let licenceList = null;
async function licenceReminder(modelIds) {                 // one model id, or a list
  if (!modelIds) return;
  try { licenceList = licenceList || await (await fetch('/api/model_licences')).json(); } catch (e) { return; }
  const base = (id) => String(id).split(':')[0];
  const named = [].concat(modelIds).map((modelId) => {
    const m = licenceList.models.find((x) => x.id === modelId) || licenceList.models.find((x) => base(x.id) === base(modelId));
    return `${m ? m.name : modelId} (from ${m ? m.source : 'its developer'})`;
  });
  toast(`${named.join('; ')}: ` + licenceList.reminder +
        ' (Help > Third-party models says how to find it.)', 9000);
}
const VOICE_MODELS = { kokoro: 'hexgrad/Kokoro-82M', 'qwen3-tts': 'Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign',
                       'qwen3-clone': 'Qwen/Qwen3-TTS-12Hz-1.7B-Base', 'qwen3-clone-small': 'Qwen/Qwen3-TTS-12Hz-1.7B-Base' };
document.querySelectorAll('select.models, #embed-model').forEach((s) => s.addEventListener('change', () => licenceReminder(s.value)));
$('#tts-backend').addEventListener('change', (e) => licenceReminder(VOICE_MODELS[e.target.value]));
$('#stt-backend').addEventListener('change', (e) => licenceReminder({ phonon: 'FermionResearch/Phonon-2',
  'ollama-asr': $('#stt-model-ollama').value, 'faster-whisper': 'Systran/faster-whisper' }[e.target.value]));
$('#lip-engine').addEventListener('change', (e) => licenceReminder(e.target.value === 'meyoutalk'
  ? 'Qwen/Qwen3-ForcedAligner-0.6B-hf' : 'TMElyralab/MuseTalk'));
$('#model-get').addEventListener('click', () => licenceReminder($('#model-get-name').value.trim()));
$('#idle-make').addEventListener('click', () => licenceReminder('Lightricks/LTX-Video'));

// ---- the imports folder: shared friend files waiting to be imported ----
let importFiles = [];
const SOURCE_LABEL = { imports: '', removed: 'Removed friend: ', backups: 'Backup: ', starter: 'Starter friend: ' };
async function loadImports() {
  const r = await (await fetch('/api/imports')).json();
  importFiles = r.files;
  const sel = $('#imports-select');
  sel.innerHTML = importFiles.length
    ? importFiles.map((f, i) => `<option value="${i}">${SOURCE_LABEL[f.source] || ''}${f.error ? `${f.file} (can't be read)` :
        `${f.name} — ${f.videos} videos, ${f.mb} MB${f.memories ? ', includes memories' : ''} (${f.file})`}</option>`).join('')
    : '<option value="">No friend files yet (put shared .zip files in the imports folder)</option>';
  $('#imports-go').disabled = !importFiles.length;
}
$('#imports-refresh').onclick = loadImports;
$('#imports-open').onclick = () => fetch('/api/imports/open', { method: 'POST' });
$('#imports-go').onclick = async () => {
  const f = importFiles[Number($('#imports-select').value)];
  if (!f) return;
  if (f.error) { toast(f.error, 5000); return; }
  const choice = await importDialog(f);
  if (!choice) return;
  toast(`Importing ${f.name}…`, 60000);
  const r = await fetch('/api/imports/import', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify({ file: f.file, source: f.source, ...choice }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not import', 6000); return; }
  afterImport(j, choice);
};
async function importFrom(f, memories) {
  const r = await fetch('/api/imports/import', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                                 body: JSON.stringify({ file: f.file, source: f.source, memories }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not import', 6000); return; }
  if (document.body.classList.contains('no-friend')) {      // the first friend: straight in
    await load();
    toast(`Say hi to ${j.name}! Their lips get prepared once (1-3 minutes).`, 6000);
    return;
  }
  await loadFriends();
  toast(`${j.name} added ✓ — press "Talk to ${j.name}" to meet them (their lips get prepared once).`, 6000);
};

// ---- Hearing: what each option is for (hover the ⓘ, or read the line under it) ----
let phononReady = false;
let gpu = {};
const STT_ABOUT = {
  'ollama-asr': 'Qwen3-ASR (via Ollama): the fastest, and very accurate (3.4% word errors on real speech, 0.8% on ' +
    'chat in our test). Runs on the graphics card: about 1.7 GB of graphics memory. Bigger Qwen3-ASR models you ' +
    'pull in Ollama appear in the model list.',
  phonon: 'Phonon-2: just as accurate (3.6% / 0.0% in our test), and runs on the processor: about 0.3 s slower ' +
    'per reply than Qwen3-ASR, but about 1.7 GB less graphics memory (room for a better voice or lips). English only.',
  'faster-whisper': 'faster-whisper (OpenAI Whisper): many sizes, from tiny.en to large-v3-turbo. On the graphics ' +
    'card it uses about 0.5-3 GB depending on the size; bigger is more accurate but slower. Not part of our test.',
  none: 'None: nothing listens (no graphics memory or processor used for hearing). Type in the box at the bottom ' +
    'of the main window to talk.',
};
function showHearing() {
  const b = $('#stt-backend').value;
  $('#stt-about').textContent = STT_ABOUT[b] + (b === 'phonon' && !phononReady
    ? ' Not downloaded yet on this computer: press "Download Phonon-2".' : '');
  $('#phonon-get-box').hidden = !(b === 'phonon' && !phononReady);
  $('#stt-tip').title = STT_ABOUT[b];
  $('#stt-model-ollama').hidden = b !== 'ollama-asr';
  $('#stt-model-whisper').hidden = b !== 'faster-whisper';
  $('#stt-model-box').hidden = b === 'phonon' || b === 'none';
}
$('#stt-backend').addEventListener('change', showHearing);

// ---- get another Ollama model (an embedding model, a bigger brain...) without the command line ----
async function modelGetPoll() {
  const j = await (await fetch('/api/ollama/pull')).json();
  $('#model-get').disabled = j.running;
  $('#model-get-state').textContent = j.running ? `Downloading ${j.model}: ${j.pct ?? 0}%`
    : j.error ? `Could not download ${j.model}: ${j.error}` : j.model ? `${j.model} is ready ✓ (choose it above, then Save)` : '';
  if (j.running) setTimeout(modelGetPoll, 1500);
  else if (j.model && !j.error) {
    const s = await (await fetch('/api/settings')).json();
    const sel = $('#embed-model'), cur = sel.value;
    if (/embed|bge|minilm|e5-/i.test(j.model) && ![...sel.options].some((o) => o.value === j.model)) {
      sel.insertAdjacentHTML('beforeend', `<option value="${j.model}">${j.model}</option>`);
      sel.value = cur;
    }
    if (s.ollama_models) document.querySelectorAll('select.models').forEach((m) => {
      if (!/embed|bge|minilm|e5-|asr|whisper/i.test(j.model) && ![...m.options].some((o) => o.value === j.model)) {
        m.insertAdjacentHTML('beforeend', `<option>${j.model}</option>`);
      }
    });
  }
}
$('#model-get').onclick = async () => {
  const model = $('#model-get-name').value.trim();
  if (!model) { $('#model-get-name').focus(); return; }
  const r = await fetch('/api/ollama/pull', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                             body: JSON.stringify({ model }) });
  if (!r.ok) { toast((await r.json()).error || 'Could not start the download', 5000); return; }
  modelGetPoll();
};
async function phononPoll() {
  const j = await (await fetch('/api/phonon')).json();
  phononReady = j.ready;
  $('#phonon-get').disabled = j.running;
  $('#phonon-get-state').textContent = j.ready ? 'Phonon-2 is ready ✓ - press "Apply hearing changes"'
    : j.error ? `Download failed: ${j.error}` : j.running ? `Downloading: ${j.message}` : '';
  showHearing();
  if (j.ready) { $('#phonon-get-box').hidden = false; $('#phonon-get').hidden = true; }
  if (j.running) setTimeout(phononPoll, 2000);
}
$('#phonon-get').onclick = async () => {
  await fetch('/api/phonon/download', { method: 'POST' });
  phononPoll();
};

// ---- Full-quality lips need a big graphics card ----
function showFullWarning() {
  const full = $('#lip-decoder').value === 'full';
  const small = gpu.mb && gpu.mb < 19500;
  $('#lip-full-warn').hidden = !(full && small) || $('#lip-engine').value === 'meyoutalk';
  $('#lip-full-warn').textContent = `Full quality needs a 20 GB+ graphics card (e.g. RTX 3090 / 4090): it takes ` +
    `about 2 GB more graphics memory than Fast, and is about 3 times slower. This computer has ` +
    `${gpu.name || 'a card'} with ${Math.round((gpu.mb || 0) / 1024)} GB: the lips may not keep up, or ` +
    'everything may not fit. Use Fast.';
}
$('#lip-decoder').addEventListener('change', showFullWarning);

// ---- Apply buttons: the same as Save, right where the change is made ----
document.querySelectorAll('.apply-btn').forEach((b) => { b.onclick = () => $('#save').click(); });

// ---- lip-sync status next to Save: always visible, whatever started a preparation ----
async function lipsState() {
  if (document.body.classList.contains('no-friend')) { $('#lips-state').textContent = ''; return; }
  try {
    const s = await (await fetch('/api/idle/status')).json();
    const el = $('#lips-state');
    let text, cls;
    if (!s.lips_enabled) [text, cls] = ['Lip-sync off', 'off'];
    else if (!s.has_idle) [text, cls] = ['Lip-sync: no idle video', 'off'];
    else if (s.lips_preparing != null) [text, cls] = [`Preparing lip-sync… ${s.lips_preparing}% (1-3 min)`, 'busy'];
    else if (!s.lips_running && s.lips_error) [text, cls] = [`Lip-sync couldn't start: ${s.lips_error}`, 'err'];
    else if (!s.lips_running || !s.lips_ready) [text, cls] = ['Starting lip-sync…', 'busy'];
    else [text, cls] = ['Lip-sync ready', 'ok'];
    el.textContent = text;
    el.className = `lips-state ${cls}`;
  } catch { /* server restarting */ }
}
setInterval(lipsState, 2000);
lipsState();

$('#help-btn').onclick = () => showWelcome();

// ---- Prompt Builder: every prompt FriendAlly sends, as steps made of entries (core/pipeline.py) ----
function escHtml(t) { return String(t ?? '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch])); }
const pb = { data: null, saved: '', defaults: null, info: [], live: {}, labels: {}, times: {}, open: new Set(),
             pretend: {}, source: {} };
const PB_GROUPS = [['turn', 'Each turn: you talk, your friend answers'], ['window', 'When the window opens'],
                   ['memory', 'Memory making: old lines leaving the conversation'],
                   ['daydream', 'Daydreaming: when the sleep timer ticks (Brain > Daydreaming)'], ['sleep', 'Asleep']];
const PB_LIVE_OPTS = { conversation: ['lines'], chat: ['lines'], memories: ['max', 'only_if_asked', 'guess_label'],
                       memories_last: ['max'], thought: ['part'], leaving: ['context'], found: ['dates'] };
const clone = (x) => JSON.parse(JSON.stringify(x));

async function loadPipeline() {
  const r = await (await fetch('/api/pipeline')).json();
  Object.assign(pb, { data: r.data, saved: JSON.stringify(r.data), defaults: r.defaults, info: r.steps, live: r.live,
                      always: r.always || [],
                      labels: r.stored_labels, times: r.times || {}, guessLabel: r.guess_label, slots: r.slots });
  pbHistoryReset();
  $('#about-you').value = r.about_you || '';
  $('#about-you-auto').checked = !!r.update_about_you;
  $('#about-you-state').textContent = '';
  document.querySelectorAll('.about-name').forEach((el) => (el.textContent = cfg ? cfg.character.name : 'them'));
  showLines();
  renderPipeline();
}

function showLines() {            // Brain says how many lines of conversation the Reply and the situation see
  const lines = (step, key) => {
    const e = (pb.data.steps[step] || []).find((x) => x.t === 'live' && x.key === key && x.on !== false);
    return e ? (e.lines ?? '?') : 'no';
  };
  $('#reply-lines').textContent = lines('reply', 'chat');
  $('#situation-lines').textContent = lines('situation', 'conversation');
}

function stepInfo(id) { return pb.info.find((s) => s.id === id); }
function listAt(path) {           // path: [step, i, 'before', j, 'after', ...] -> that list of entries
  let list = pb.data.steps[path[0]];
  for (let k = 1; k < path.length; k += 2) list = list[path[k]][path[k + 1]];
  return list;
}
function storedLabel(name) { return pb.labels[name] || name; }
function speed(id) {
  const t = pb.times[id];
  return t && t.length ? `~${(t.reduce((a, b) => a + b, 0) / t.length).toFixed(1)} s` : '';
}
function liveKeysIn(list, out = new Set()) {
  for (const e of list || []) {
    if (e.t === 'live') out.add(e.key);
    if (e.t === 'locked' && e.key === 'reply_context') liveKeysIn(pb.data.steps.reply, out);
    liveKeysIn(e.before, out);
    liveKeysIn(e.after, out);
  }
  return out;
}

function renderPipeline() {
  if (!pb.data) return;
  // stored entries
  const names = ['rules', ...Object.keys(pb.data.stored).filter((n) => n !== 'rules')];
  $('#pb-stored-list').innerHTML = names.map((n) => {
    const v = pb.data.stored[n] ?? '';
    return `<div class="pb-stored" data-name="${escHtml(n)}"><div class="prompt-head"><b>📄 ${escHtml(storedLabel(n))}</b>
      ${n === 'rules' ? '<button type="button" class="pb-stored-default">Default</button>'
                      : '<button type="button" class="pb-stored-del" title="Remove">✕</button>'}</div>
      <textarea class="pb-stored-text" spellcheck="false" rows="${Math.min(18, Math.max(3, v.split('\n').length + Math.floor(v.length / 110)))}">${escHtml(v)}</textarea></div>`;
  }).join('');
  // the steps
  renderSlots();
  $('#pb-steps').innerHTML = PB_GROUPS.map(([g, title]) => {
    const steps = pb.info.filter((s) => s.group === g);
    return `<h3 class="sub">${escHtml(title)}</h3>` + steps.map((s, n) => stepHtml(s, g === 'turn' ? n + 1 : null)).join('');
  }).join('');
  pbState();
}

function stepHtml(s, number) {
  const edited = s.id !== 'search' && JSON.stringify(pb.data.steps[s.id]) !== JSON.stringify(pb.defaults.steps[s.id]);
  const head = `<summary><b>${number ? number + '. ' : ''}${escHtml(s.title)}</b> <span class="pb-speed">${speed(s.id)}</span>
    ${edited ? '<span class="prompt-state">edited</span>' : ''}</summary>`;
  const about = `<p class="hint"><b>When:</b> ${escHtml(s.when)}<br><b>Then:</b> ${escHtml(s.then)}<br><b>Model:</b> ${escHtml(
    { subconscious: 'the subconscious model (Brain)', memory: 'the memory model (Memory)', conversation: 'the conversation model (Brain)',
      sleep: 'the sleep model (Brain)', embedding: 'the embedding model (Memory)' }[s.model] || s.model)}</p>`;
  if (s.id === 'search') {
    return `<details class="pb-step" data-step="search" ${pb.open.has('search') ? 'open' : ''}>${head}${about}
      <label>How each memory is fingerprinted for the search (its "card")
        <textarea id="pb-card" spellcheck="false" rows="2">${escHtml(pb.data.card)}</textarea></label>
      <p class="hint">Filled in from each memory: <code>{memory}</code> the memory itself, e.g. "The user has a dog
        called Biscuit." · <code>{about}</code> who it's about: user, friend or someone · <code>{categories}</code> its
        categories, e.g. "pets, family" · <code>{emotion}</code> the feeling that goes with it, e.g. "love" ·
        <code>{keywords}</code> its search words, e.g. "Biscuit, dog, walks". So the default card reads: <i>The user has a
        dog called Biscuit. | About: user | Category: pets, family | Emotion: love | Keywords: Biscuit, dog, walks</i></p>
      <p class="hint">After a change, every memory is fingerprinted again in the background (a second or two per
        hundred). The search settings are under Memory.</p>
      <div class="idle-buttons"><button type="button" class="pb-card-default">Default</button></div></details>`;
  }
  const keys = [...liveKeysIn(pb.data.steps[s.id])].filter((k) => pb.live[k]);
  const pre = pb.pretend[s.id] || {};
  const src = pb.source[s.id] || 'last';
  return `<details class="pb-step" data-step="${s.id}" ${pb.open.has(s.id) ? 'open' : ''}>${head}${about}
    <div class="pb-list">${entriesHtml(pb.data.steps[s.id], [s.id], s)}</div>
    <div class="idle-buttons"><button type="button" class="pb-add" data-list='${JSON.stringify([s.id])}'>+ Add entry</button></div>
    <div class="pb-tools-box">
      <div class="pb-pretend">${keys.length ? 'Preview / Test with: ' + keys.map((k) =>
        `<label class="check inline"><input type="checkbox" class="pb-pre" data-live="${k}" ${pre[k] === false ? '' : 'checked'}> ${escHtml(pb.live[k].label)}</label>`).join('') : ''}
        <select class="pb-src"><option value="last" ${src === 'last' ? 'selected' : ''}>what it last ran with (else sample information)</option>
          <option value="sample" ${src === 'sample' ? 'selected' : ''}>sample information</option></select></div>
      <div class="idle-buttons">
        <button type="button" class="pb-preview">Preview prompt</button>
        <button type="button" class="pb-sent">What was sent last</button>
        <button type="button" class="pb-test">Test this step</button>
        <button type="button" class="pb-default">Default</button>
      </div>
      <pre class="prompt-view pb-out" hidden></pre>
    </div></details>`;
}

function entriesHtml(list, path, s) {
  return (list || []).map((e, i) => entryHtml(e, i, path, s, list.length)).join('');
}

function entryHtml(e, i, path, s, n) {
  const lp = escHtml(JSON.stringify(path));
  const locked = e.t === 'split' || e.t === 'locked';
  const fixed = e.t === 'locked';                       // the answer format, the Reply context: not even moved
  let body = '';
  if (e.t === 'text') {
    const v = e.text || '';
    body = `<textarea class="pb-text" spellcheck="false" rows="${Math.min(14, Math.max(1, v.split('\n').length + Math.floor(v.length / 95)))}">${escHtml(v)}</textarea>`;
  } else if (e.t === 'stored') {
    body = `<span class="pb-tag">📄 ${escHtml(storedLabel(e.name))}</span>`;
  } else if (e.t === 'live') {
    const L = pb.live[e.key] || { label: e.key, about: '' };
    body = `<span class="pb-tag live" title="${escHtml(L.about)}">⚡ ${escHtml(L.label)}</span>` + liveOpts(e);
  } else if (e.t === 'split') {
    body = '<span class="pb-lock">🔒 Above: the instructions (system) · below: the request</span>';
  } else if (e.key === 'answer') {
    body = `<span class="pb-lock">🔒 Answer format: ${escHtml(s.answer)}</span>`;
  } else if (e.key === 'reply_context') {
    body = '<span class="pb-lock">🔒 The Reply step\'s entries up to the conversation (instructions + chat)</span>';
  }
  if (!locked) body += `<label class="pb-opt pb-tight" title="Joined to the entry above with a single line break instead of a blank line (small models can be sensitive to this)"><input type="checkbox" class="pb-o" data-o="tight" ${e.tight ? 'checked' : ''}> no blank line before</label>`;
  const main = e.t === 'stored' || e.t === 'live';
  const tools = (fixed ? '' : `<button type="button" class="pb-up" title="Move up" ${i === 0 ? 'disabled' : ''}>↑</button>` +
      `<button type="button" class="pb-down" title="Move down" ${i === n - 1 ? 'disabled' : ''}>↓</button>`) +
    (locked ? '' : '<button type="button" class="pb-del" title="Remove">✕</button>');
  let subs = '';
  if (main) {
    const p = (side) => escHtml(JSON.stringify([...path, i, side]));
    subs = `<div class="pb-subs">` +
      (e.before?.length ? `<div class="pb-side">before it:</div>${entriesHtml(e.before, [...path, i, 'before'], s)}` : '') +
      (e.after?.length ? `<div class="pb-side">after it:</div>${entriesHtml(e.after, [...path, i, 'after'], s)}` : '') +
      `<div class="pb-sub-add"><button type="button" class="pb-add small" data-list="${p('before')}">+ before it</button>` +
      `<button type="button" class="pb-add small" data-list="${p('after')}">+ after it</button>` +
      `<label class="pb-opt">if empty: <input class="pb-empty" placeholder="leave it all out" value="${escHtml(e.empty || '')}"></label></div></div>`;
  }
  return `<div class="pb-entry pb-${e.t}${e.on === false ? ' off' : ''}" data-list="${lp}" data-i="${i}">
    <div class="pb-row">${locked ? '<span class="pb-check-space"></span>' : `<input type="checkbox" class="pb-on" title="On / off" ${e.on === false ? '' : 'checked'}>`}
      <div class="pb-body">${body}</div><span class="pb-tools">${tools}</span></div>${subs}</div>`;
}

function liveOpts(e) {
  const o = PB_LIVE_OPTS[e.key] || [];
  let h = '';
  if (o.includes('lines')) h += `<label class="pb-opt">last <input type="number" min="0" max="200" class="pb-o" data-o="lines" value="${e.lines ?? (e.key === 'chat' ? 40 : 4)}"> lines</label>`;
  if (o.includes('max')) h += `<label class="pb-opt">at most <input type="number" min="1" max="20" class="pb-o" data-o="max" value="${e.max ?? ''}" placeholder="all the Judge kept" style="width:11em"></label>`;
  if (o.includes('context')) h += `<label class="pb-opt">plus <input type="number" min="0" max="20" class="pb-o" data-o="context" value="${e.context ?? 0}"> earlier lines, only to understand them</label>`;
  if (o.includes('dates')) h += `<label class="pb-opt"><input type="checkbox" class="pb-o" data-o="dates" ${e.dates ? 'checked' : ''}> how long ago each was made</label>`;
  if (o.includes('part')) h += `<label class="pb-opt">part <select class="pb-o" data-o="part">${['about', 'guess', 'subject'].map((p) =>
    `<option ${(e.part || 'about') === p ? 'selected' : ''}>${p}</option>`).join('')}</select></label>`;
  if (o.includes('only_if_asked')) h += `<label class="pb-opt"><input type="checkbox" class="pb-o" data-o="only_if_asked" ${e.only_if_asked ? 'checked' : ''}> only when you ask them to remember</label>`;
  if (o.includes('guess_label')) h += `<label class="pb-opt wide">a guess is labelled <input class="pb-o" data-o="guess_label" value="${escHtml(e.guess_label ?? pb.guessLabel)}"></label>`;
  h += `<label class="pb-opt"><input type="checkbox" class="pb-o" data-o="show" ${e.show === false ? '' : 'checked'}> show the information itself</label>`;
  return `<div class="pb-opts">${h}</div>`;
}

function pbState() {
  const dirty = JSON.stringify(pb.data) !== pb.saved;
  const edited = Object.keys(pb.defaults.steps).filter((k) => JSON.stringify(pb.data.steps[k]) !== JSON.stringify(pb.defaults.steps[k])).length +
    (JSON.stringify(pb.data.stored) !== JSON.stringify(pb.defaults.stored) ? 1 : 0) + (pb.data.card !== pb.defaults.card ? 1 : 0);
  $('#pb-state').textContent = (dirty ? 'Not saved yet. ' : '') +
    (edited ? 'Some prompts differ from this friend\'s defaults.' : 'All prompts are this friend\'s defaults.');
  $('#pb-save').classList.toggle('attention', dirty);
}
function pbChanged(rerender) {
  pbRecord(!rerender);
  if (rerender) renderPipeline(); else pbState();
}
// Undo / redo (Ctrl+Z, Ctrl+Y or Ctrl+Shift+Z) for everything in Prompts: every change is a step back in
// history; typing in one go (less than a second between keys) is one step.
const pbHist = { list: [], i: -1, at: 0 };
function pbHistoryReset() { pbHist.list = [JSON.stringify(pb.data)]; pbHist.i = 0; pbHist.at = 0; }
function pbRecord(typing) {
  const now = JSON.stringify(pb.data);
  if (now === pbHist.list[pbHist.i]) return;
  pbHist.list.length = pbHist.i + 1;                   // a new change drops what could be redone
  if (typing && pbHist.i > 0 && Date.now() - pbHist.at < 1000) pbHist.list[pbHist.i] = now;
  else { pbHist.list.push(now); pbHist.i++; }
  pbHist.at = typing ? Date.now() : 0;
  if (pbHist.list.length > 200) { pbHist.list.shift(); pbHist.i--; }
}
function pbUndo(step) {
  const i = pbHist.i + step;
  if (i < 0 || i >= pbHist.list.length) return;
  pbHist.i = i;
  pbHist.at = 0;
  pb.data = JSON.parse(pbHist.list[i]);
  renderPipeline();
}
document.addEventListener('keydown', (ev) => {
  if (!(ev.ctrlKey || ev.metaKey) || ev.altKey || !pb.data) return;
  const k = ev.key.toLowerCase();
  if (k !== 'z' && k !== 'y') return;
  const inPrompts = ev.target.closest && ev.target.closest('#prompts');
  const elsewhere = ev.target.matches && ev.target.matches('input, textarea, select, [contenteditable]') && !inPrompts;
  if (!inPrompts || elsewhere) return;
  ev.preventDefault();
  pbUndo(k === 'y' || ev.shiftKey ? 1 : -1);
});

// what an entry's controls change
$('#pb-steps').addEventListener('toggle', (ev) => {
  const d = ev.target.closest && ev.target.closest('details.pb-step');
  if (d && ev.target === d) d.open ? pb.open.add(d.dataset.step) : pb.open.delete(d.dataset.step);
}, true);
function entryOf(el) {
  const box = el.closest('.pb-entry');
  if (!box) return {};
  const list = listAt(JSON.parse(box.dataset.list));
  return { box, list, i: Number(box.dataset.i), e: list[Number(box.dataset.i)] };
}
$('#pb-steps').addEventListener('input', (ev) => {
  const t = ev.target;
  if (t.id === 'pb-card') { pb.data.card = t.value; return pbChanged(); }
  const { e } = entryOf(t);
  if (!e) return;
  if (t.classList.contains('pb-text')) e.text = t.value;
  else if (t.classList.contains('pb-empty')) { if (t.value.trim()) e.empty = t.value; else delete e.empty; }
  else if (t.classList.contains('pb-o') && t.type !== 'checkbox') {
    const o = t.dataset.o;
    if (t.type === 'number' && t.value === '') delete e[o];        // e.g. at most: blank = all the Judge kept
    else e[o] = t.type === 'number' ? Number(t.value) : t.value;
  } else return;
  pbChanged();
});
$('#pb-steps').addEventListener('change', (ev) => {
  const t = ev.target, step = t.closest('.pb-step')?.dataset.step;
  if (t.classList.contains('pb-pre')) { (pb.pretend[step] ??= {})[t.dataset.live] = t.checked; return; }
  if (t.classList.contains('pb-src')) { pb.source[step] = t.value; return; }
  const { e, box } = entryOf(t);
  if (!e) return;
  if (t.classList.contains('pb-on')) {
    if (t.checked) delete e.on; else e.on = false;
    box.classList.toggle('off', !t.checked);
  } else if (t.classList.contains('pb-o') && t.type === 'checkbox') {
    const o = t.dataset.o;
    if (o === 'show') { if (t.checked) delete e.show; else e.show = false; }
    else if (o === 'tight') { if (t.checked) e.tight = true; else delete e.tight; }
    else if (o === 'dates') { if (t.checked) e.dates = true; else delete e.dates; }
    else e[o] = t.checked;
  } else if (t.classList.contains('pb-o') && t.tagName === 'SELECT') e[t.dataset.o] = t.value;
  else return;
  pbChanged();
});
$('#pb-steps').addEventListener('click', async (ev) => {
  const t = ev.target.closest('button');
  if (!t) return;
  const stepEl = t.closest('.pb-step'), step = stepEl?.dataset.step;
  if (t.classList.contains('pb-add')) return openAddEntry(JSON.parse(t.dataset.list));
  if (t.classList.contains('pb-up') || t.classList.contains('pb-down') || t.classList.contains('pb-del')) {
    const { list, i } = entryOf(t);
    if (t.classList.contains('pb-del')) list.splice(i, 1);
    else {
      const j = i + (t.classList.contains('pb-up') ? -1 : 1);
      if (j < 0 || j >= list.length || list[j].t === 'locked') return;      // the answer format stays last
      [list[i], list[j]] = [list[j], list[i]];
    }
    return pbChanged(true);
  }
  if (t.classList.contains('pb-card-default')) { pb.data.card = pb.defaults.card; return pbChanged(true); }
  if (t.classList.contains('pb-default')) {
    pb.data.steps[step] = clone(pb.defaults.steps[step]);
    toast('This step is back to its default (press Save prompts to keep it)', 3500);
    return pbChanged(true);
  }
  const out = stepEl.querySelector('.pb-out');
  const body = { step, data: pb.data, source: pb.source[step] || 'last', pretend: pb.pretend[step] || {} };
  out.hidden = false;
  if (t.classList.contains('pb-preview')) {
    out.textContent = 'Putting it together…';
    const r = await fetch('/api/pipeline/preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) { out.textContent = j.error || 'Could not preview'; return; }
    out.textContent = `model: ${j.model} · about ${j.tokens} tokens${j.seconds ? ` · usually ${j.seconds} s` : ''} · ` +
      `${j.real ? 'with what it last ran with' : 'with sample information'}\n\n` + messagesText(j.messages) +
      (j.schema ? `\n\n━━━━ 🔒 ANSWER FORMAT (sent as a JSON schema) ━━━━\n${JSON.stringify(j.schema, null, 1)}` : '');
  } else if (t.classList.contains('pb-sent')) {
    const j = await (await fetch(`/api/pipeline/sent?step=${step}`)).json();
    out.textContent = j.messages ? `sent at ${j.time} · model: ${j.model} · took ${j.seconds} s (${j.purpose})\n\n` +
      messagesText(j.messages) + `\n\n━━━━ ANSWER ━━━━\n${j.output}` : 'Nothing sent yet for this step: talk to your friend first.';
  } else if (t.classList.contains('pb-test')) {
    out.textContent = 'Asking the model… (nothing is saved: no memory, note or mood changes)';
    const r = await fetch('/api/pipeline/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const j = await r.json();
    out.textContent = r.ok ? `model: ${j.model} · took ${j.seconds} s\n\n━━━━ ANSWER ━━━━\n` +
      (typeof j.output === 'string' ? j.output : JSON.stringify(j.output, null, 1)) : (j.error || 'The test did not work');
  }
});
function messagesText(msgs) {
  return msgs.map((m) => `━━━━ ${m.role.toUpperCase()} ━━━━\n${m.content}`).join('\n\n');
}

// the "+ Add entry" popup: text, a stored entry, or live information this step can use
function openAddEntry(path) {
  const s = stepInfo(path[0]);
  const stored = ['identity', 'about_you', 'rules', ...Object.keys(pb.data.stored).filter((n) => n !== 'rules')];
  // what this step has, plus what every step has (the conversation, the situation...); the rest is shown greyed
  const live = [...new Set([...s.live, ...pb.always])].filter((k) => pb.live[k]);
  const elsewhere = Object.keys(pb.live).filter((k) => !live.includes(k));
  const choice = (kind, val, label, about, off) =>
    `<button type="button" class="entry-choice" data-kind="${kind}" data-val="${escHtml(val)}"${off ? ' disabled' : ''}><b>${escHtml(label)}</b>` +
    (about ? `<small>${escHtml(about)}</small>` : '') + '</button>';
  $('#entry-choices').innerHTML =
    '<h4>Text</h4>' + choice('text', '', 'Simple text', 'Any text; {assistant_name} and {user_name} are filled in.') +
    '<h4>Stored entries</h4>' + stored.map((n) => choice('stored', n, storedLabel(n),
      n === 'identity' ? 'Character > Identity' : n === 'about_you' ? 'Character > About the User' : '')).join('') +
    '<h4>Live information (what this step has at that moment)</h4>' +
    (live.length ? live.map((k) => choice('live', k, pb.live[k].label, pb.live[k].about)).join('') : '<p class="hint">None for this step.</p>') +
    (elsewhere.length ? '<h4>Not available at this step</h4>' + elsewhere.map((k) =>
      choice('live', k, pb.live[k].label, 'Not available at this step: ' + (pb.live[k].about || ''), true)).join('') : '');
  $('#entry-box').hidden = false;
  $('#entry-choices').onclick = (ev) => {
    const b = ev.target.closest('.entry-choice');
    if (!b || b.disabled) return;
    const kind = b.dataset.kind, val = b.dataset.val;
    const e = kind === 'text' ? { t: 'text', text: '' } : kind === 'stored' ? { t: 'stored', name: val, before: [], after: [] }
      : { t: 'live', key: val, before: [], after: [] };
    const list = listAt(path);
    const ans = path.length === 1 ? list.findIndex((x) => x.t === 'locked' && x.key === 'answer') : -1;
    if (ans >= 0) list.splice(ans, 0, e); else list.push(e);
    $('#entry-box').hidden = true;
    pb.open.add(path[0]);
    pbChanged(true);
  };
}
$('#entry-cancel').onclick = () => ($('#entry-box').hidden = true);

// stored entries (Rules and your own)
$('#pb-stored-list').addEventListener('input', (ev) => {
  const box = ev.target.closest('.pb-stored');
  if (box && ev.target.classList.contains('pb-stored-text')) { pb.data.stored[box.dataset.name] = ev.target.value; pbChanged(); }
});
$('#pb-stored-list').addEventListener('click', (ev) => {
  const box = ev.target.closest('.pb-stored');
  if (!box) return;
  if (ev.target.classList.contains('pb-stored-default')) { pb.data.stored.rules = pb.defaults.stored.rules; pbChanged(true); }
  if (ev.target.classList.contains('pb-stored-del')) { delete pb.data.stored[box.dataset.name]; pbChanged(true); }
});
$('#pb-stored-add').onclick = () => {
  const name = (prompt('Name of the new stored entry (letters, numbers, spaces):') || '').trim();
  if (!name) return;
  if (!/^[\w -]{1,40}$/.test(name) || ['identity', 'about_you', 'rules'].includes(name.toLowerCase())) {
    toast('Use another name (letters, numbers, spaces; up to 40)', 4000); return;
  }
  pb.data.stored[name] = '';
  $('#pb-stored').open = true;
  pbChanged(true);
};

function markBadStep(step, why) {                  // a step that can't be saved: open it and say why
  document.querySelectorAll('.pb-step.bad').forEach((el) => el.classList.remove('bad'));
  const el = step && document.querySelector(`.pb-step[data-step="${step}"]`);
  if (!el) return;
  el.classList.add('bad');
  el.open = true;
  pb.open.add(step);
  const out = el.querySelector('.pb-out');
  if (out) { out.hidden = false; out.textContent = `⚠ ${why}`; }
  el.scrollIntoView({ block: 'center', behavior: 'smooth' });
}
function afterSaved(j, msg) {
  pb.data = j.data;
  pb.saved = JSON.stringify(j.data);
  pbRecord(false);                                    // a load / restore can be undone too
  if (j.slots) pb.slots = j.slots;
  renderPipeline();
  if (msg) toast(msg, 3500);
}
async function postJson(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
  let j = {};
  try { j = await r.json(); } catch (e) { j = { error: `the app answered ${r.status}` }; }
  return { ok: r.ok, j };
}
$('#pb-save').onclick = async () => {
  const { ok, j } = await postJson('/api/pipeline', { data: pb.data });
  if (!ok) { toast(j.error || 'Could not save the prompts', 6000); markBadStep(j.step, j.error); return; }
  afterSaved(j, 'Prompts saved ✓ (used from the next thing you say)');
  pb.slots = (await (await fetch('/api/pipeline')).json()).slots;
  renderSlots();
};

// saved versions: slots 1-9 (named) and the default (load only)
function renderSlots() {
  const sel = $('#pb-slot'), was = sel.value;
  sel.innerHTML = (pb.slots || []).map((s) => `<option value="${s.n}">${s.n === 0 ? s.name : `${s.n}. ${s.used ?
    escHtml(s.name || 'unnamed') + ` — ${s.saved}` : '(empty)'}`}${s.current ? '  · in use' : ''}</option>`).join('');
  if (was && [...sel.options].some((o) => o.value === was)) sel.value = was;
}
$('#pb-slot-save').onclick = async () => {
  const n = Number($('#pb-slot').value);
  const s = (pb.slots || []).find((x) => x.n === n);
  if (!n) { toast('The default can\'t be saved over: choose slot 1 to 9', 4000); return; }
  if (s && s.used) {
    const ok = await ask(`Replace slot ${n}?`, `Slot ${n} holds "${s.name}" (${s.saved}). It will be replaced by the prompts on screen.`,
      [{ label: 'Replace it', value: true, danger: true }, { label: 'Cancel', value: false }]);
    if (!ok) return;
  }
  const name = prompt('A few words to remember this version by:', (s && s.name) || '');
  if (name === null) return;
  const { ok, j } = await postJson('/api/pipeline/slot', { n, name, data: pb.data });
  if (!ok) { toast(j.error || 'Could not save', 6000); markBadStep(j.step, j.error); return; }
  afterSaved(j, `Saved in slot ${n} ✓ (and in use)`);
};
$('#pb-load').onclick = async () => {
  const n = Number($('#pb-slot').value);
  const s = (pb.slots || []).find((x) => x.n === n);
  if (!s || !s.used) { toast('That slot is empty', 3000); return; }
  const dirty = JSON.stringify(pb.data) !== pb.saved;
  const kept = (pb.slots || []).some((x) => x.current);
  if (dirty || !kept) {
    const ok = await ask(`Load ${n ? `slot ${n}` : 'the default'}?`,
      (dirty ? 'Your edits on screen aren\'t saved. ' : '') +
      (kept ? '' : 'The prompts in use aren\'t in any slot: save them into a slot first if you might want them back. ') +
      `Loading "${s.name}" replaces the prompts in use.`,
      [{ label: 'Load it', value: true, danger: true }, { label: 'Cancel', value: false }]);
    if (!ok) return;
  }
  const { ok, j } = await postJson('/api/pipeline/load', { n });
  if (!ok) { toast(j.error || 'Could not load', 5000); return; }
  afterSaved(j, `Loaded ${n ? `slot ${n}` : 'the default'} ✓ (in use from the next thing you say)`);
};

// About the User (Settings > Character)
$('#about-you-save').onclick = async () => {
  const r = await fetch('/api/about_you', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: $('#about-you').value, auto: $('#about-you-auto').checked }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not save', 4000); return; }
  $('#about-you').value = j.text;
  $('#about-you-state').textContent = 'Saved ✓';
};
$('#about-you').oninput = () => ($('#about-you-state').textContent = 'Not saved yet');
$('#about-you-auto').onchange = $('#about-you-save').onclick;

// ---- Lip-sync > Saved versions: mouth look + Advanced in named slots (this friend); Load fills, Update applies ----
let lipSlots = [];
async function loadLipSlots() {
  try { lipSlots = (await (await fetch('/api/lips/slots')).json()).slots || []; } catch { lipSlots = []; }
  const sel = $('#lip-slot'), was = sel.value;
  sel.innerHTML = lipSlots.map((s) => `<option value="${s.n}">${s.n === 0 ? s.name : `${s.n}. ${s.used ?
    escHtml(s.name || 'unnamed') + ` — ${s.saved}` : '(empty)'}`}</option>`).join('');
  if (was && [...sel.options].some((o) => o.value === was)) sel.value = was;
}
function setLipFields(ls) {
  if (ls.fps !== undefined) $('#lip-fps').value = String(ls.fps);
  if (ls.batch !== undefined) document.querySelector('[data-k="lipsync.batch"]').value = String(ls.batch);
  document.querySelectorAll('[data-k^="lipsync.advanced."]').forEach((el) => {
    const v = (ls.advanced || {})[el.dataset.k.split('.').pop()];
    if (v !== undefined) el.value = String(v);
  });
}
$('#lip-load').onclick = async () => {
  const n = Number($('#lip-slot').value);
  const r = await fetch(`/api/lips/slot/${n}`);
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'That slot is empty', 3000); return; }
  look = { ...look, ...(j.look || {}) };
  fillLook();
  fillZoneFrom({ ...look, zone: (j.look || {}).zone ?? null });
  setLipFields(j.lipsync || {});
  showLipPending();
  previewLook();
  toast(`Loaded ${n ? `slot ${n}` : 'the default'}: press "Update lip-sync" to use it`, 4000);
};
$('#lip-slot-save').onclick = async () => {
  const n = Number($('#lip-slot').value);
  const s = lipSlots.find((x) => x.n === n);
  if (!n) { toast('The default can\'t be saved over: choose slot 1 to 9', 4000); return; }
  if (s && s.used) {
    const ok = await ask(`Replace slot ${n}?`, `Slot ${n} holds "${s.name}" (${s.saved}). It will be replaced by the settings on screen.`,
      [{ label: 'Replace it', value: true, danger: true }, { label: 'Cancel', value: false }]);
    if (!ok) return;
  }
  const name = prompt('A few words to remember these settings by:', (s && s.name) || '');
  if (name === null) return;
  const d = lipDraft();
  const r = await fetch('/api/lips/slot', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ n, name, look: lookDraft(), lipsync: { fps: d.fps, batch: d.batch, advanced: d.advanced } }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not save', 4000); return; }
  await loadLipSlots();
  $('#lip-slot').value = String(n);
  toast(`Saved in slot ${n} ✓`);
};

// ---- Brain: warn about models that think before every answer (DeepSeek-R1 and the like) ----
async function checkThinking() {
  const sel = document.querySelector('[data-k="llm.model"]'), el = $('#model-thinks');
  if (!sel || !sel.value) return;
  el.hidden = false;
  el.textContent = `Checking ${sel.value}…`;
  try {
    const j = await (await fetch(`/api/model_info?name=${encodeURIComponent(sel.value)}`)).json();
    el.hidden = !j.always_thinks;
    el.textContent = j.always_thinks ? `${j.name} thinks before every answer (a reasoning model): replies start ` +
      'several seconds later (DeepSeek-R1 8B: 4-7 s more on an RTX 3060 (12 GB)). For talking, a model that answers ' +
      'straight away (qwen3.5:4b, llama3.2:3b, gemma3:4b) feels much more natural.' : '';
  } catch { el.hidden = true; }
}
document.querySelector('[data-k="llm.model"]').addEventListener('change', checkThinking);

// ---- their voice (cloned engines): the reference clip, takes from a description, or a recording ----
let voiceAudio = null, voiceBtn = null;
function playUrl(url, btn) {
  if (voiceAudio) voiceAudio.pause();
  if (voiceBtn) voiceBtn.disabled = false;           // the one cut off never reaches its end: free its button now
  voiceAudio = new Audio(`${url}${url.includes('?') ? '&' : '?'}t=${Date.now()}`);
  voiceBtn = btn || null;
  if (btn) { btn.disabled = true; voiceAudio.onended = voiceAudio.onerror = () => (btn.disabled = false); }
  voiceAudio.play().catch(() => btn && (btn.disabled = false));
}
async function loadVoiceRef() {
  try {
    const j = await (await fetch('/api/voice')).json();
    const r = j.reference;
    $('#voice-ref-play').disabled = !r;
    $('#voice-ref-about').textContent = !r ? 'No clip yet: one is made from the description the first time the cloned voice is used (about a minute).'
      : r.made_from && r.made_from.upload ? `From a recording (${r.made}).`
      : `Made from "${(r.made_from || {}).description || '?'}" (${r.made}).`;
  } catch (e) { /* no friend */ }
}
$('#voice-ref-play').onclick = () => playUrl('/api/voice/reference.wav', $('#voice-ref-play'));
$('#voice-takes-make').onclick = async () => {
  const b = $('#voice-takes-make');
  b.disabled = true;
  $('#voice-takes-state').textContent = 'Making 3 takes… (loads the voice-design model for a moment: about a minute)';
  try {
    const r = await fetch('/api/voice/takes', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ description: $('#voice-desc').value, n: 3 }) });
    const j = await r.json();
    if (!r.ok) { $('#voice-takes-state').textContent = j.error || 'Could not make takes'; return; }
    $('#voice-takes-state').textContent = 'Listen, then use the one you like:';
    $('#voice-takes').innerHTML = j.takes.map((t) => `<div class="voice-take"><button type="button" class="take-play" data-i="${t.i}">▶ Take ${t.i + 1}</button>
      <span class="hint">${t.seconds} s</span><button type="button" class="take-use" data-i="${t.i}">Use this one</button></div>`).join('');
  } finally { b.disabled = false; }
};
$('#voice-takes').onclick = async (e) => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.classList.contains('take-play')) return playUrl(`/api/voice/take/${b.dataset.i}`, b);
  b.disabled = true;
  const r = await fetch('/api/voice/use_take', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ i: Number(b.dataset.i) }) });
  const j = await r.json();
  b.disabled = false;
  if (!r.ok) { toast(j.error || 'Could not use it', 4000); return; }
  toast(`That's ${cfg.character.name}'s voice now ✓`);
  $('#voice-takes').innerHTML = '';
  $('#voice-takes-state').textContent = '';
  loadVoiceRef();
};
$('#voice-upload').onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  toast('Reading the recording…', 30000);
  const fd = new FormData();
  fd.append('file', file);
  const r = await fetch('/api/voice/upload', { method: 'POST', body: fd });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not read it', 5000); return; }
  toast(`Got ${j.seconds} s. Check what FriendAlly heard, then use it.`, 4000);
  $('#voice-upload-after').hidden = false;
  $('#voice-upload-text').value = j.text || '';
};
$('#voice-upload-play').onclick = () => playUrl('/api/voice/upload.wav', $('#voice-upload-play'));
$('#voice-upload-use').onclick = async () => {
  const r = await fetch('/api/voice/use_upload', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: $('#voice-upload-text').value }) });
  const j = await r.json();
  if (!r.ok) { toast(j.error || 'Could not use it', 4000); return; }
  toast(`That's ${cfg.character.name}'s voice now ✓`);
  $('#voice-upload-after').hidden = true;
  loadVoiceRef();
};

// ---- MeYouTalk: the friend's mouth pack - the lip corners on the idle video's first frame (red left, blue right),
// its size, "Move the mouth here" (re-place the pack, same shapes) and "Make a mouth pack" (the job) ----
const meyou = { base: null, scale: 1, frame: null, status: null, poll: null, video: null, saved: null };
function scaleCorners(c, k) {                              // corners scaled by k around their midpoint
  const [[x1, y1], [x2, y2]] = c, mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
  return [[mx + (x1 - mx) * k, my + (y1 - my) * k], [mx + (x2 - mx) * k, my + (y2 - my) * k]];
}
function meyouCorners() {                                  // the dots: base corners at the Mouth size
  return meyou.base ? scaleCorners(meyou.base, meyou.scale) : null;
}
function meyouSetSaved(corners, size) {                    // where the pack is now: the dots start from it
  meyou.scale = Number(size) || 1;
  meyou.base = scaleCorners(corners, 1 / meyou.scale);
  meyou.saved = { corners: structuredClone(corners), size: meyou.scale };
  showMeyouSize();
}
function meyouPlaceChanged() {                             // the dots or Mouth size differ from the pack's placement
  const c = meyouCorners();
  if (!c || !meyou.saved || $('#meyou-make').hidden || $('#meyou-place-box').hidden) return false;
  if (Math.abs(meyou.scale - meyou.saved.size) > 0.004) return true;
  return c.some((p, i) => p.some((v, j) => Math.abs(v - meyou.saved.corners[i][j]) > 0.5));
}
// Which pack to put on this idle video: the one in use, their own (placed on another idle video), another
// friend's (they get a copy) or one that comes with MeYouTalk
function fillMeyouSources(s) {
  const packs = s.packs || [], sel = $('#meyou-source');
  const keep = sel.value;
  sel.innerHTML = packs.map((p) => `<option value="${p.id}">${escHtml(p.name)} (${p.kind === 'video' ? 'mouth videos' : 'mouth pictures'})` +
    `${p.current ? ': in use' : p.own && s.other_video ? ': placed on another idle video' : ''}</option>`).join('');
  const pick = packs.find((p) => p.id === keep) || packs.find((p) => p.videos) || packs.find((p) => p.current) ||
    packs.find((p) => p.own) || packs[0];
  if (pick) sel.value = pick.id;
  $('#meyou-source-box').hidden = !packs.length || (packs.length === 1 && packs[0].current);
  showMeyouSource();
}
function meyouPicked() { return ((meyou.status || {}).packs || []).find((p) => p.id === $('#meyou-source').value); }
function meyouBorrowing() {                                // a pack that isn't placed on this idle video yet
  const p = meyouPicked();
  return !$('#meyou-source-box').hidden && !!p && !p.current;
}
function showMeyouSource() {
  const p = meyouPicked(), borrow = meyouBorrowing(), n = $('#meyou-source-note');
  $('#meyou-place').textContent = !borrow ? 'Move the mouth here' : p.videos ? 'Make the pack from these videos'
    : 'Use this mouth pack here';
  n.hidden = !borrow;
  if (!borrow) return;
  if (p.videos) {                                          // their own mouth videos, not a pack yet
    const miss = p.videos.missing || [];
    n.textContent = `Makes ${friendName()}'s mouth pack from the videos in ${(meyou.status || {}).videos_folder || 'their MeYouTalk Video folder'}: ` +
      'the mouth shapes come from the videos too, so it takes under a minute and needs no download. Put the dots on the ' +
      'lip corners and press "Make the pack from these videos". The videos then move into the pack' +
      ((meyou.status || {}).own_pack ? `, and ${friendName()}'s earlier pack is kept (lipsync-library.old-…).` : '.') +
      (miss.length ? ` ⚠ Missing ${miss.length}: ${miss.slice(0, 8).join(', ')}${miss.length > 8 ? '…' : ''} ` +
        '(another video stands in for each; name them exactly like the list in the User Guide).' : '');
    return;
  }
  n.textContent = p.own
    ? `This mouth pack was placed on another of ${friendName()}'s idle videos. Put the dots on the lip corners in this ` +
      'one and press "Use this mouth pack here" (or Update lip-sync). Its place on the other video is kept, for switching back.'
    : `${friendName()} gets a copy of ${p.id.startsWith('engine:') ? `MeYouTalk's ${p.owner}` : `${p.owner}'s`} mouth shapes${p.kind === 'video' ? ' and mouth videos' : ''}. ` +
      'They look best on a similar face; the blend settings decide how much of the face around the mouth is theirs. ' +
      `Put the dots on the lip corners and press "Use this mouth pack here". ` +
      (s => s ? `${friendName()}'s own pack is kept in their folder (lipsync-library.old-…).` : '')((meyou.status || {}).own_pack);
}
$('#meyou-source').addEventListener('change', () => { showMeyouSource(); showLipPending(); });
function showMeyouSize() { $('#meyou-size').value = meyou.scale; $('#meyou-size-v').textContent = `${meyou.scale.toFixed(2)}x`; }
async function loadMeyou() {
  const box = $('#meyou-make');
  if ($('#lip-engine').value !== 'meyoutalk') { box.hidden = true; return; }
  let s;
  try { s = await (await fetch('/api/meyou/status')).json(); } catch (e) { return; }
  meyou.status = s;
  box.hidden = !s.engine || !s.video;
  if (box.hidden) return;
  const hasPack = !!s.pack;
  $('#meyou-title').textContent = `${friendName()}'s mouth pack` +
    (hasPack ? `: ${s.pack}` : s.other_video ? ' (placed on another idle video)' : ' (none yet)');
  fillMeyouSources(s);
  $('#meyou-place-box').hidden = !hasPack && !(s.packs || []).length;
  $('#meyou-make-title').textContent = hasPack ? 'Make a new mouth pack' : 'Make a mouth pack';
  $('#meyou-make-box').open = !hasPack || (s.job && s.job.running);
  $('#meyou-licence').hidden = s.model_ready;
  $('#meyou-sheet').hidden = !s.sheet;
  if (s.sheet) $('#meyou-sheet').src = `/api/meyou/sheet?t=${Date.now()}`;
  showMeyouJob(s.job);
  if (s.job.running) followMeyou();
  if (meyou.video !== s.video || !meyou.base) {             // a new video (or first look): start from the pack
    meyou.video = s.video;
    if (s.corners) meyouSetSaved(s.corners, s.size);
    else if (s.other_corners) {                             // the same face on a new idle video, usually
      meyou.scale = Number(s.other_size) || 1;
      meyou.base = scaleCorners(s.other_corners, 1 / meyou.scale);
      meyou.saved = null;
      showMeyouSize();
    } else { meyou.base = null; meyou.saved = null; meyou.scale = 1; showMeyouSize(); }
    $('#meyou-frame').src = `/api/meyou/frame?t=${Date.now()}`;
  }
}
$('#meyou-frame').onload = async () => {
  const img = $('#meyou-frame');
  meyou.frame = [img.naturalWidth, img.naturalHeight];
  if (meyou.base && !meyou.saved) {
    $('#meyou-detect-state').textContent = 'The dots start where the mouth was on the other idle video: check they sit ' +
      'on the lip corners in this one, and drag them if not.';
  } else if (meyou.base) {
    $('#meyou-detect-state').textContent = 'The dots show where the mouth pack is now. Move them (or the size) and ' +
      'press "Move the mouth here" to change it.';
  } else {                                                  // no pack: a first guess, then the detector
    meyou.base = [[0.42 * meyou.frame[0], 0.6 * meyou.frame[1]], [0.58 * meyou.frame[0], 0.6 * meyou.frame[1]]];
    placeDots();
    $('#meyou-detect-state').textContent = 'Looking for the lips…';
    try {
      const d = await (await fetch('/api/meyou/detect', { method: 'POST' })).json();
      if (d.ok) {
        meyou.base = d.corners;
        $('#meyou-detect-state').textContent = 'Found the lip corners: check the red dot sits on the left corner and ' +
          'the blue dot on the right, and drag them if not.';
      } else {
        $('#meyou-detect-state').textContent = `The lips couldn't be found automatically (${d.why}): drag the red ` +
          'dot onto the left corner of the lips and the blue dot onto the right corner.';
        $('#meyou-style').value = 'stylised';            // usually a drawn / cartoon face
      }
    } catch (e) { $('#meyou-detect-state').textContent = 'Drag the red dot onto the left lip corner and the blue dot onto the right.'; }
  }
  placeDots();
};
function placeDots() {
  const corners = meyouCorners();
  if (!meyou.frame || !corners) return;
  const img = $('#meyou-frame');
  document.querySelectorAll('.meyou-dot').forEach((dot) => {
    const [x, y] = corners[Number(dot.dataset.i)];
    dot.style.left = `${(x / meyou.frame[0]) * img.clientWidth}px`;
    dot.style.top = `${(y / meyou.frame[1]) * img.clientHeight}px`;
  });
}
window.addEventListener('resize', placeDots);
$('#meyou-size').oninput = (e) => { meyou.scale = Number(e.target.value); showMeyouSize(); placeDots(); };
document.querySelectorAll('.meyou-dot').forEach((dot) => {
  dot.onpointerdown = (ev) => {
    ev.preventDefault();
    dot.setPointerCapture(ev.pointerId);
    const img = $('#meyou-frame');
    dot.onpointermove = (e) => {
      const r = img.getBoundingClientRect();
      const x = Math.min(Math.max(e.clientX - r.left, 0), r.width), y = Math.min(Math.max(e.clientY - r.top, 0), r.height);
      const corners = meyouCorners();
      corners[Number(dot.dataset.i)] = [x * meyou.frame[0] / r.width, y * meyou.frame[1] / r.height];
      meyou.base = scaleCorners(corners, 1 / meyou.scale); // the dots stay where dragged; the Mouth size stays too
      placeDots();
    };
    dot.onpointerup = () => { dot.onpointermove = null; };
  };
});
function cornersOk(c) { return c && c[1][0] - c[0][0] >= 6; }
$('#meyou-place').onclick = async () => {
  const corners = meyouCorners();
  if (!cornersOk(corners)) { toast('Put the red dot on the left lip corner and the blue dot on the right one', 5000); return; }
  $('#meyou-place').disabled = true;
  const borrow = meyouBorrowing(), fromVideos = borrow && !!(meyouPicked() || {}).videos;
  $('#meyou-place-state').textContent = fromVideos ? 'Making the mouth pack from the videos (under a minute)…' : 'Moving the mouth…';
  try {
    const res = await fetch('/api/meyou/place', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ corners, size: meyou.scale, source: borrow ? $('#meyou-source').value : '' }) });
    const j = await res.json();
    if (!res.ok) throw new Error(j.error || 'it did not work');
    meyouSetSaved(j.corners || corners, j.size ?? meyou.scale);
    placeDots();
    $('#meyou-place-state').textContent = borrow ? 'Done ✓ (the lips restart with it)' : 'Moved ✓ (the lips reload with it)';
    if (borrow) { $('#meyou-source').value = ''; loadMeyou(); }
    setTimeout(loadLook, 4000);
  } catch (e) { $('#meyou-place-state').textContent = `It didn't work: ${e.message}`; }
  $('#meyou-place').disabled = false;
};
$('#meyou-face').onclick = async () => {
  const corners = meyouCorners();
  if (!cornersOk(corners)) { toast('Put the red dot on the left lip corner and the blue dot on the right one', 5000); return; }
  try {
    const res = await fetch('/api/meyou/face', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ corners }) });
    const j = await res.json();
    if (!res.ok) throw new Error(j.error || 'it did not work');
    toast(`Saved ${j.file}${j.scale > 1.6 ? ' (enlarged a lot: a sharper idle video gives a better start)' : ''}`, 8000);
  } catch (e) { toast(`Couldn't save the face: ${e.message}`, 5000); }
};
$('#meyou-videos-open').onclick = async () => {
  try {
    const j = await (await fetch('/api/meyou/videos/open', { method: 'POST' })).json();
    toast(`Put the 37 mouth videos in ${j.folder || 'their MeYouTalk Video folder'}, then reopen Settings`, 7000);
  } catch (e) { toast('Could not open the folder', 4000); }
};
$('#meyou-agree').addEventListener('change', (e) => {
  if (e.target.checked) licenceReminder($('#meyou-model').value === 'best' ? ['Qwen/Qwen-Image-2.1']
    : ['unsloth/Qwen-Image-2.1-Turbo-GGUF', 'unsloth/Qwen-Image-2.1-FP8', 'Qwen/Qwen-Image-2.1']);
});
$('#meyou-go').onclick = async () => {
  const s = meyou.status || {};
  if (!s.model_ready && !$('#meyou-agree').checked) {
    toast('Read the mouth-shape models\' licences and tick that you agree first', 5000);
    return;
  }
  const corners = meyouCorners();
  if (!cornersOk(corners)) { toast('Put the red dot on the left lip corner and the blue dot on the right one', 5000); return; }
  const model = $('#meyou-model').value;
  const gb = (s.model_gb || {})[model];
  const short = !s.model_ready && s.free_gb != null && s.free_gb < (gb || 17) + 2;
  if (!(await ask('Make the mouth pack?',
    `${friendName()} pauses (no talking, no lip-sync) while the mouth shapes are made: about 10 minutes on a ` +
    '12 GB graphics card' + (s.model_ready ? '' : `, plus downloading the model (about ${Math.round(gb || 17)} GB) first`) + '.' +
    (s.ram_gb && s.ram_gb < 20 ? `\n\n⚠ This computer has ${s.ram_gb} GB of memory (RAM). Making mouth shapes works best ` +
      'with 32 GB: with less it can be very slow or stop part-way. Close other programs first.' : '') +
    (short ? `\n\n⚠ Only ${s.free_gb} GB of disk space is free: the download needs about ${Math.round((gb || 17) + 2)} GB. ` +
      'Free up some space first.' : ''),
    [{ label: 'Make it', value: true, primary: true }, { label: 'Cancel', value: false }]))) return;
  const res = await fetch('/api/meyou/make', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ corners, size: meyou.scale, style: $('#meyou-style').value, subject: $('#meyou-subject').value, model,
                           transitions: $('#meyou-transitions').checked, licence_agreed: $('#meyou-agree').checked }) });
  const j = await res.json();
  if (!res.ok) { toast(j.error || 'Could not start', 5000); return; }
  followMeyou();
};
function showMeyouJob(job) {
  const busy = job && job.running;
  $('#meyou-go').disabled = !!busy;
  $('#meyou-place').disabled = !!busy;
  $('#meyou-progress').textContent = busy ? `${job.stage}${job.pct ? ` (${job.pct}%)` : ''}`
    : job && job.error ? `It didn't work: ${job.error}` : job && job.done ? 'Done ✓' : '';
}
async function followMeyou() {
  clearTimeout(meyou.poll);
  const s = await (await fetch('/api/meyou/status')).json();
  showMeyouJob(s.job);
  if (s.job.running) { meyou.poll = setTimeout(followMeyou, 2000); return; }
  if (s.job.done) {
    toast(`${friendName()}'s mouth pack is ready ✓ - the lip-sync is starting with it`, 6000);
    meyou.status = null;
    meyou.base = null;                                     // start the dots from the new pack
    loadMeyou();
    setTimeout(loadLook, 4000);
  }
}
$('#lip-engine').addEventListener('change', loadMeyou);

// ---- Contents (header): every section and the parts inside it; a click opens that part (and the boxes it sits in)
// and scrolls to it. Built each time it opens, so parts hidden right now (the other engine's) aren't listed. ----
function tocText(el) {                                     // a heading's own words (not its <small> note or buttons)
  return [...el.childNodes].filter((n) => n.nodeType === 3 || (n.nodeType === 1 && !/^(SMALL|BUTTON)$/.test(n.tagName)))
    .map((n) => n.textContent).join('').replace(/\s+/g, ' ').trim();
}
function tocShown(el) { return !el.closest('[hidden]'); }
function buildToc() {
  const items = [];
  document.querySelectorAll('#f > section').forEach((sec) => {
    const h2 = sec.querySelector('h2');
    if (!h2 || !tocShown(sec)) return;
    items.push({ el: sec, text: tocText(h2), level: 0 });
    sec.querySelectorAll('h3.sub, #meyou-title, details > summary').forEach((x) => {
      const el = x.tagName === 'SUMMARY' ? x.parentElement : x.id === 'meyou-title' ? $('#meyou-make') : x;
      let depth = 1, d = el.parentElement.closest('details');
      while (d && sec.contains(d)) { depth += 1; d = d.parentElement.closest('details'); }
      if (tocShown(el)) items.push({ el, text: x.id === 'meyou-title' ? 'Mouth pack (MeYouTalk)' : tocText(x), level: Math.min(depth, 2) });
    });
  });
  const nav = $('#toc');
  nav.innerHTML = '';
  items.forEach((it) => {
    const a = document.createElement('a');
    a.href = '#';
    a.className = `l${it.level}`;
    a.textContent = it.text;
    a.onclick = (e) => { e.preventDefault(); tocGo(it.el); };
    nav.appendChild(a);
  });
}
function tocGo(el) {
  for (let d = el; d; d = d.parentElement && d.parentElement.closest('details')) if (d.tagName === 'DETAILS') d.open = true;
  $('#toc').hidden = true;
  el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  el.classList.remove('toc-flash');
  void el.offsetWidth;
  el.classList.add('toc-flash');
}
$('#toc-btn').onclick = (e) => {
  e.stopPropagation();
  const nav = $('#toc');
  if (nav.hidden) buildToc();
  nav.hidden = !nav.hidden;
};
document.addEventListener('click', (e) => { if (!e.target.closest('#toc')) $('#toc').hidden = true; });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') $('#toc').hidden = true; });

// Boxes you open stay open the next time Settings opens (this computer only)
(() => {
  const all = [...document.querySelectorAll('#f details')];
  const key = (d) => d.id || `details-${all.indexOf(d)}`;
  let open = [];
  try { open = JSON.parse(localStorage.getItem('fa-open-boxes') || '[]'); } catch (e) { open = []; }
  all.forEach((d) => { if (d.id !== 'meyou-make-box' && open.includes(key(d))) d.open = true; });
  all.forEach((d) => d.addEventListener('toggle', () => {
    const now = new Set(open);
    if (d.open) now.add(key(d)); else now.delete(key(d));
    open = [...now];
    try { localStorage.setItem('fa-open-boxes', JSON.stringify(open)); } catch (e) { /* private window */ }
  }));
})();
