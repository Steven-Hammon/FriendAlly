// FriendAlly front end: mic capture, audio playback (fillers, speech, barge-in), avatar animation.
const $ = (s) => document.querySelector(s);
const avatar = $('#avatar');
const idleVideo = $('#idle-video');
let hasIdleVideo = false;     // an idle.mp4 brings its own breathing/sway

let ws = null;
let state = 'IDLE';
let currentTurn = 0;
let leaving = false;                     // going to another page (Settings): set by beforeunload
addEventListener('beforeunload', () => { leaving = true; });
let muted = (() => {                     // the mic stays as the user left it (Settings is another page)
  try { return localStorage.getItem('fa-mic-muted') === '1'; } catch (e) { return false; }
})();
let micLevel = 0;

// ---------------------------------------------------------------- connection
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws`);
  ws.onopen = () => {
    log('connected');
    send({ type: 'visibility', visible: !document.hidden });
    while (outbox.length && ws.readyState === 1) ws.send(outbox.shift());   // what was said before it opened
  };
  ws.binaryType = 'arraybuffer';
  ws.onmessage = (e) => (typeof e.data === 'string' ? handle(JSON.parse(e.data)) : onLipFrame(e.data));
  ws.onclose = () => { setStatus('reconnecting…'); setTimeout(connect, 1000); };
}
// Messages sent before the connection is open wait for it (with no microphone the "no mic" note came first and
// was lost, so there was no greeting). Only small text messages wait; microphone audio never does.
const outbox = [];
function send(obj) {
  if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj));
  else if (outbox.length < 50) outbox.push(JSON.stringify(obj));
}

function handle(m) {
  switch (m.type) {
    case 'state':
      // Talking just finished: with "After talking, show how they feel" their emotion's video plays once (then idle).
      // Anything else (they listen, think, talk, sleep) ends it.
      clips.afterTalk = clips.after && m.state === 'IDLE' && (state === 'SPEAKING' || (clips.afterTalk && state === 'IDLE'));
      setState(m.state);
      setEmotion(m.emotion);
      clips.emotion = m.emotion || clips.emotion;
      updateClip();
      break;
    case 'partial':
      $('#cap-user').textContent = m.text;
      break;
    case 'user_text':
      $('#cap-user').textContent = m.text;
      log(`you: ${m.text}`);
      break;
    case 'lipsync': {
      const wasReady = lip.ready, wasEngine = lip.engine;
      // MeYouTalk times the mouth from the words: a whole sentence is analysed first, so it needs a longer lead
      // (it recommends 3 s); its thinking sounds are analysed in advance and can start sooner.
      const slow = m.recommended_lead_ms != null;
      lip = { ready: !!m.ready, frames: m.frames || 0, fps: m.fps || 24, offset: (m.offset_ms ?? -150) / 1000,
              engine: m.engine || 'musetalk', leadMin: slow ? 1.5 : 0.35, leadMax: slow ? 6 : 1.5,
              fillerLead: slow ? 0.6 : null };
      if (m.ready && (lip.engine !== wasEngine || !wasReady)) {
        lipLead = slow ? m.recommended_lead_ms / 1000 : Math.min(lipLead, 1.5);
        lipLatency = null;
      }
      // setting a canvas's size wipes it (even to the same size): only when it changes, or a status message
      // while she talks blanks the mouth layer until the next frame (a one-frame flash of the idle face)
      if (m.w && (talk.width !== m.w || talk.height !== m.h)) { talk.width = m.w; talk.height = m.h; fwNote('mouth layer resized'); }
      if (m.preparing != null && !m.ready) {
        lipPreparing = m.preparing < 100;
        if (state !== 'SPEAKING') setStatus(`preparing lips ${m.preparing}%`);
      }
      if (m.ready && !wasReady) { lipPreparing = false; log('lip-sync ready'); setStatus(STATE_TEXT[state] || state); }
      if (m.error) log(`lip-sync problem: ${m.error}`);
      break;
    }
    case 'thinking':
      currentTurn = m.turn_id;
      lipStop();
      replyShown = [];
      $('#cap-friend').textContent = '';
      $('#cap-friend').classList.remove('long');
      speechStarted = false;
      if (m.filler !== false) startFiller(m.turn_id);       // your friend speaks first (greeting): no "hmm"
      break;
    case 'audio':
      if (m.turn_id === currentTurn) enqueueSpeech(m);
      break;
    case 'caption':                          // voice engine "None": the reply as text
      if (m.turn_id === currentTurn) $('#cap-friend').textContent = m.text;
      break;
    case 'audio_end':
      if (m.turn_id === currentTurn) { speechComplete = true; checkDone(); }
      break;
    case 'prefs':                            // Settings > App changed
      applyPrefs(m);
      break;
    case 'shutting_down':                    // FriendAlly is closing: saving, then this window closes
      $('#closing').hidden = false;
      muted = true;                          // she mustn't hear (and answer) anything while it saves
      $('#btn-mic').classList.add('off');
      if (window.micStream) window.micStream.getTracks().forEach((t) => t.stop());
      stopSpeech(0.05);
      break;
    case 'interrupt':
      currentTurn = m.turn_id;             // everything older is now stale
      if (speechStarted) send({ type: 'log', event: 'SPEECH-STOPPED', detail: 'faded out in 150 ms (barge-in)' });
      stopSpeech(0.15);                    // 150 ms: the sound being said finishes softly instead of a click
      lipStop();
      fadeOutFiller(0.05);
      break;
    case 'cancel':
      if (m.turn_id === currentTurn) fadeOutFiller(0.15);
      break;
    case 'context':
      setEmotion(m.emotion);
      $('#b-recalled').textContent = m.memories.length ? m.memories.join(' | ') : 'none';
      break;
    case 'subconscious':
      if (clips.fresh && m.emotion !== clips.emotion) { clips.since = 0; clips.fresh = false; }   // the first new one: at once
      clips.emotion = m.emotion;                  // their live reaction while the user is talking
      updateClip();
      $('#b-emotion').textContent = m.emotion;
      $('#b-category').textContent = m.category;
      $('#b-recalled').textContent = m.recalled.length ? m.recalled.join(' | ') : 'none';
      $('#b-ms').textContent = `${m.ms} ms` + (m.candidates.length ? ` · ${m.candidates.length} candidates` : '');
      break;
    case 'clips':
      loadClips(m);
      break;
    case 'sleep_report':
      log(`slept: tidied ${m.reviewed} memories (${m.merged} merged, ${m.rewritten} reworded, ${m.kept} fine), ${m.forgotten} forgotten`);
      break;
    case 'reload':
      if (!leaving) location.reload();     // not when on the way to Settings (it cancelled the trip)
      break;
  }
}

// ---------------------------------------------------------------- status / emotion
const STATE_TEXT = { IDLE: 'here', LISTENING: 'listening', THINKING: 'thinking', SPEAKING: 'talking',
                     INTERRUPTED: 'listening', SLEEPING: 'asleep' };
let lipPreparing = false;
let typedAt = 0;               // when the user last typed in the box (she "reads" along)
function setState(s) {
  if (s === 'LISTENING' && state !== 'LISTENING') clips.fresh = true;   // a new message / utterance starts
  state = s;
  document.body.dataset.state = s;
  const reading = s === 'LISTENING' && performance.now() - typedAt < 6000;
  setStatus(lipPreparing && s === 'IDLE' ? 'preparing lips…' : reading ? 'reading…' : STATE_TEXT[s] || s.toLowerCase());
}
function setStatus(t) { $('#status-text').textContent = t; }

const EMOTION_COLORS = [
  [/happy|amused|excited|proud|hopeful|joy|glad/, '255, 200, 90'],
  [/affection|love|tender/, '255, 140, 170'],
  [/curious|interest|confused|surprise/, '90, 200, 190'],
  [/sad|lonely|hurt|grief/, '100, 140, 230'],
  [/worried|afraid|embarrass|anxious|nervous/, '170, 140, 220'],
  [/angry|furious|irritat|hate|resent|jealous|betray/, '230, 80, 70'],
];
const INTENSITY_ALPHA = { slightly: 0.12, moderately: 0.2, strongly: 0.3, intensely: 0.42 };
function setEmotion(text) {
  if (!text) return;
  $('#b-emotion').textContent = text;
  const [first, ...rest] = text.split(' ');
  const strong = first in INTENSITY_ALPHA && rest.length;   // "moderately happy" - or an emotion on its own
  const emo = strong ? rest.join(' ') : text;
  const alpha = strong ? INTENSITY_ALPHA[first] : (/^neutral/.test(text) ? 0 : 0.2);
  const hit = EMOTION_COLORS.find(([re]) => re.test(emo));
  document.documentElement.style.setProperty('--glow', hit ? `rgba(${hit[1]}, ${alpha})` : 'rgba(0,0,0,0)');
}

function log(t) {
  const d = document.createElement('div');
  d.textContent = t;
  $('#b-log').prepend(d);
  while ($('#b-log').childElementCount > 40) $('#b-log').lastChild.remove();
}

// ---------------------------------------------------------------- audio out
let playCtx, speechGain, fillerGain, analyser, analyserData;
let sources = [];
let queueEnd = 0;
let speechComplete = false;
let fillerBuffers = [];
let fillerTexts = [];
let fillerGap = [1000, 1500];
let recentFillers = [];
let fillerSrc = null;
let fillerTimer = null;
let speechStarted = false;

async function initAudioOut() {
  playCtx = new AudioContext();
  analyser = playCtx.createAnalyser();
  analyser.fftSize = 1024;
  analyserData = new Float32Array(analyser.fftSize);
  speechGain = playCtx.createGain();
  fillerGain = playCtx.createGain();
  speechGain.connect(analyser);
  fillerGain.connect(analyser);
  analyser.connect(playCtx.destination);
  const { urls, texts, gap_min_ms, gap_max_ms } = await (await fetch('/api/fillers')).json();
  fillerTexts = texts || [];
  fillerGap = [gap_min_ms ?? 1000, gap_max_ms ?? 1500];
  fillerBuffers = await Promise.all(urls.map(async (u) =>
    playCtx.decodeAudioData(await (await fetch(u)).arrayBuffer())));
}

function pickFiller() {
  const choices = fillerBuffers.map((_, i) => i).filter((i) => !recentFillers.includes(i));
  const i = choices[Math.floor(Math.random() * choices.length)] ?? 0;
  recentFillers.push(i);
  if (recentFillers.length > Math.min(2, fillerBuffers.length - 1)) recentFillers.shift();
  send({ type: 'log', event: 'FILLER-PLAYED', detail: `#${i} ${fillerTexts[i] || ''}` });
  return i;
}

function startFiller(turn) {
  if (!fillerBuffers.length || turn !== currentTurn || speechStarted) return;
  clearTimeout(fillerTimer);
  const now = playCtx.currentTime;
  fillerGain.gain.cancelScheduledValues(now);
  fillerGain.gain.setValueAtTime(1, now);
  const src = playCtx.createBufferSource();
  const idx = pickFiller();
  src.buffer = fillerBuffers[idx];
  src.connect(fillerGain);
  // With lip-sync the "hmm" waits for its mouth frames too (a natural beat before thinking out loud).
  const at = lipOn() ? playCtx.currentTime + (lip.fillerLead ?? lipLead) : 0;
  src.start(at);
  if (lipOn()) lipRequestFiller(turn, idx, at);
  fillerSrc = src;
  // Keep "um"-ing and "ah"-ing, one sound every gap_min..gap_max ms, until the reply is ready.
  src.onended = () => {
    if (fillerSrc === src) fillerSrc = null;
    if (state === 'THINKING' && turn === currentTurn && !speechStarted) {
      const gap = fillerGap[0] + Math.random() * Math.max(0, fillerGap[1] - fillerGap[0]);
      fillerTimer = setTimeout(() => state === 'THINKING' && startFiller(turn), gap);
    }
  };
}

function fadeOutFiller(dur, at = null) {
  clearTimeout(fillerTimer);
  if (!fillerSrc) return;
  const now = Math.max(playCtx.currentTime, at ?? 0);
  fillerGain.gain.cancelScheduledValues(now);
  fillerGain.gain.setValueAtTime(fillerGain.gain.value, now);
  fillerGain.gain.linearRampToValueAtTime(0, now + dur);
  try { fillerSrc.stop(now + dur + 0.01); } catch (e) {}
  fillerSrc = null;
}

function b64ToInt16(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

function enqueueSpeech(m) {
  const pcm = b64ToInt16(m.pcm);
  const buf = playCtx.createBuffer(1, pcm.length, m.sample_rate);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
  const src = playCtx.createBufferSource();
  src.buffer = buf;
  src.connect(speechGain);
  const now = playCtx.currentTime;
  if (!speechStarted) {
    // Crossfade: filler out (~120 ms), response in (~80 ms), no silent gap.
    speechStarted = true;
    speechComplete = false;
    send({ type: 'log', event: 'SPEECH-PLAYBACK', detail: `turn ${m.turn_id} starts playing` +
          (fillerSrc ? ' (crossfading out of filler)' : ' (filler already finished)') +
          `; sound output ${playCtx.state}, device ${playCtx.sinkId || 'default'}` });
    // If the browser's audio clock doesn't move, nothing can be heard (lips may still move): say so in the trace.
    const t = playCtx.currentTime;
    setTimeout(() => {
      if (playCtx.currentTime - t < 0.5) send({ type: 'log', event: 'AUDIO-STALLED',
        detail: `the sound output isn't playing (state ${playCtx.state}, clock moved ${(playCtx.currentTime - t).toFixed(2)} s in 1 s)` });
    }, 1000);
    // With lip-sync, hold the voice until the first mouth frames can be ready (measured, adaptive).
    const lead = lipOn() ? lipLead : 0.04;
    fadeOutFiller(0.12, now + Math.max(0, lead - 0.12));
    const t0 = now + lead;
    speechGain.gain.cancelScheduledValues(now);
    speechGain.gain.setValueAtTime(0, now);
    speechGain.gain.setValueAtTime(0, t0);
    speechGain.gain.linearRampToValueAtTime(1, t0 + 0.08);
    queueEnd = t0;
  }
  // Every sentence gets at least lipLead of generation time before it plays: a late sentence means a
  // slightly longer pause, never lips out of sync.
  const start = Math.max(queueEnd, now + (lipOn() ? lipLead : 0));
  src.start(start);
  queueEnd = start + buf.duration;
  sources.push(src);
  if (lipOn()) lipRequest(m.turn_id, m.seq, start);
  const turn = m.turn_id;
  if (m.text) setTimeout(() => { if (turn === currentTurn) showReply(m.text); }, Math.max(0, (start - now) * 1000));
  src.onended = () => {
    sources = sources.filter((s) => s !== src);
    if (turn === currentTurn) checkDone();
  };
}

// The friend's caption: beside the video (full screen with room, body.side) the whole reply so far, newest at the
// bottom; over the video only the sentence being said, so it never covers her.
let replyShown = [];
function showReply(text) {
  replyShown.push(text);
  const cap = $('#cap-friend');
  cap.textContent = document.body.classList.contains('side') ? replyShown.join(' ') : text;
  cap.scrollTop = cap.scrollHeight;
  cap.classList.toggle('long', cap.scrollHeight > cap.clientHeight + 2);   // older lines fade out at the top
}

function checkDone() {
  if (speechComplete && sources.length === 0 && speechStarted) {
    speechStarted = false;
    speechComplete = false;
    logLipStats(currentTurn);
    send({ type: 'playback_done', turn_id: currentTurn });
  }
}

function stopSpeech(dur) {
  const now = playCtx.currentTime;
  speechGain.gain.cancelScheduledValues(now);
  speechGain.gain.setValueAtTime(speechGain.gain.value, now);
  speechGain.gain.linearRampToValueAtTime(0, now + dur);
  for (const s of sources) { try { s.stop(now + dur + 0.01); } catch (e) {} }
  sources = [];
  queueEnd = 0;
  speechStarted = false;
  speechComplete = false;
}

function outputLevel() {
  if (!analyser) return 0;
  analyser.getFloatTimeDomainData(analyserData);
  let sq = 0;
  for (let i = 0; i < analyserData.length; i++) sq += analyserData[i] * analyserData[i];
  return Math.sqrt(sq / analyserData.length);
}

// ---------------------------------------------------------------- mic in
let micCtx;
async function initMic() {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 } });
  window.micStream = stream;
  micCtx = new AudioContext({ sampleRate: 16000 });
  await micCtx.audioWorklet.addModule('/static/mic-worklet.js');
  const node = new AudioWorkletNode(micCtx, 'mic-capture');
  node.port.onmessage = (e) => {
    micLevel = micLevel * 0.7 + e.data.rms * 0.3;
    // Hidden or minimised without Allow Background Running: she hears silence (so a sentence still ends).
    if (!muted && ws && ws.readyState === 1) ws.send(away() ? new ArrayBuffer(e.data.pcm.byteLength) : e.data.pcm);
  };
  micCtx.createMediaStreamSource(stream).connect(node);
  const sink = micCtx.createGain();
  sink.gain.value = 0;
  node.connect(sink).connect(micCtx.destination);
  // A window opened without a click may keep audio contexts suspended (autoplay rules): no mic frames at all.
  if (micCtx.state !== 'running') { try { await micCtx.resume(); } catch (e) {} }
  micFrames = 0;
  node.port.addEventListener('message', () => { micFrames++; });
  send({ type: 'log', event: 'MIC', detail: `started, mic context ${micCtx.state}, output context ${playCtx.state}` });
  setTimeout(checkMic, 2500);
}

let micFrames = 0;
function audioBlocked() {
  return (playCtx && playCtx.state !== 'running') || (micCtx && micCtx.state !== 'running');
}
function checkMic() {
  const ok = !audioBlocked() && micFrames > 0;
  send({ type: 'log', event: 'MIC', detail: ok ? `listening (${micFrames} frames in 2.5 s)`
                                                : `NOT receiving audio (mic ${micCtx && micCtx.state}, frames ${micFrames})` });
  if (!ok) {
    $('#wake-btn').textContent = 'Click anywhere so I can hear you';
    $('#wake').hidden = false;
  }
}
// Any click or key press counts as the "user gesture" browsers want before running audio.
for (const ev of ['pointerdown', 'keydown']) {
  addEventListener(ev, async () => {
    if (!audioBlocked() && $('#wake').hidden) return;
    try { await playCtx.resume(); } catch (e) {}
    try { if (micCtx) await micCtx.resume(); } catch (e) {}
    if (!audioBlocked()) {
      $('#wake').hidden = true;
      send({ type: 'log', event: 'MIC', detail: 'audio resumed after a click' });
      micFrames = 0;
      setTimeout(checkMic, 2500);
    }
  }, { capture: true });
}

// ---------------------------------------------------------------- avatar
const pose = { x: 0, y: 0, rot: 0, scale: 1, bright: 1 };
let speakLevel = 0;
function animate(ms) {
  const t = ms / 1000;
  const TAU = Math.PI * 2;
  const out = outputLevel();
  speakLevel = speakLevel * 0.6 + Math.min(1, out * 6) * 0.4;
  const sleeping = state === 'SLEEPING';
  const breath = Math.sin(TAU * t / (sleeping ? 7 : 4.2));
  const calm = hasIdleVideo ? 0.25 : 1;       // the idle video already breathes and sways
  const g = { x: calm * 1.5 * Math.sin(TAU * t / 13), y: calm * -2 * breath, rot: calm * 0.6 * Math.sin(TAU * t / 11),
              scale: 1 + calm * 0.008 * breath, bright: 1 };
  if (state === 'LISTENING' || state === 'INTERRUPTED') {
    g.scale += 0.025; g.rot += 1.6; g.y -= 4 + Math.min(1, micLevel * 20) * 3;
  } else if (state === 'THINKING') {
    g.rot += -1.2 + 1.3 * Math.sin(TAU * t / 3.2); g.x += 5 * Math.sin(TAU * t / 5); g.y -= 2;
  } else if (state === 'SPEAKING') {
    g.scale += 0.01 + speakLevel * 0.03; g.y -= 2 + speakLevel * 9; g.rot += speakLevel * 2.2 * Math.sin(t * 7);
  } else if (sleeping) {
    g.rot += 3; g.y += 8 + 3 * breath; g.scale -= 0.01; g.bright = 0.55;
  }
  if (fillerSrc) g.y -= speakLevel * 4;
  const k = 0.08;
  for (const key in pose) pose[key] += (g[key] - pose[key]) * k;
  const transform =
    `translate(${pose.x.toFixed(2)}px, ${pose.y.toFixed(2)}px) rotate(${pose.rot.toFixed(3)}deg) scale(${pose.scale.toFixed(4)})`;
  drawLip();
  const still = document.body.classList.contains('full');   // full screen: the video as it is, no sway or tilt
  for (const el of [avatar, idleVideo, talk, ...clips.layers]) {
    el.style.transform = still ? 'none' : transform;
    el.style.filter = still ? 'none' : `brightness(${pose.bright.toFixed(3)})`;
  }
  if (clips.active >= 0) {                     // keep the clip exactly over the idle video
    const box = { left: `${idleVideo.offsetLeft}px`, top: `${idleVideo.offsetTop}px`,
                  width: `${idleVideo.offsetWidth}px`, height: `${idleVideo.offsetHeight}px` };
    clips.layers.forEach((el) => Object.assign(el.style, box));
  }
  requestAnimationFrame(animate);
}

// Layer 2 of the video avatar: MuseTalk mouth frames, timed against the audio clock, drawn over the idle video.
const talk = $('#talk-layer');
const tctx = talk.getContext('2d');
let lipLead = 0.5;            // seconds the voice waits for its first mouth frames (adapts to measured latency)
let lipLatency = null;        // smoothed time from request to first frame
let lip = { ready: false, frames: 0, fps: 24, offset: -0.15, engine: '', leadMin: 0.35, leadMax: 1.5, fillerLead: null };
const lipAsked = {};          // seq -> performance.now() of the request
let lipChunks = {};          // seq -> audio start time (AudioContext seconds)
let lipFrames = [];          // [{t, bmp}] sorted by t
let lipTurn = -1;
let lipShown = false;
let lipLastDraw = -1;
let lipStats = {};            // seq -> {got, late, shown, asked}: logged when the reply finishes
function lipStat(seq) { return (lipStats[seq] = lipStats[seq] || { got: 0, late: 0, shown: 0, asked: 0 }); }
function logLipStats(turn) {
  const rows = Object.entries(lipStats).filter(([s]) => +s < 1000)
    .map(([s, v]) => `#${s}: got ${v.got}, late ${v.late}, shown ${v.shown}`
                     + (v.got ? `, first after ${v.first}s` : ' (no frames arrived)'));
  if (rows.length) send({ type: 'log', event: 'LIP-STATS', detail: `turn ${turn} ` + rows.join(' | ') });
  lipStats = {};
}

// Not while the window is hidden: nobody sees the mouth, and the graphics card is left to the game or movie.
function lipOn() { return lip.ready && hasIdleVideo && lip.frames > 0 && !document.hidden; }

// Which idle frame will be on screen when a chunk's first mouth frame is SEEN? The mouth frames are shown at
// start + lip offset + the sound output's delay (onLipFrame), and the idle video runs on its own clock. The mouth
// layer is a whole picture of that idle frame: drawn for another moment, the eyes ghost when it fades in and out
// (and a blink shows twice). Before, the frame was picked for the sound's start, so the mouth layer ran behind
// the idle video by the sound output's delay: 1-2 frames here, more on speakers or a TV.
function idleFrameAt(start) {
  const outLat = playCtx.outputLatency || playCtx.baseLatency || 0;
  const vt = idleVideo.currentTime + (start + lip.offset + outLat - playCtx.currentTime);
  return ((Math.floor(vt * lip.fps) % lip.frames) + lip.frames) % lip.frames;
}
function lipRequest(turn, seq, start) {
  if (lipTurn !== turn) { lipStop(); lipTurn = turn; }
  const frame = idleFrameAt(start);
  lipChunks[seq] = start;
  lipStat(seq).asked = performance.now();
  if (seq === 0) {
    lipAsked[seq] = performance.now();
    fillerCutoff = start;                                    // speech takes over the mouth from here
    lipFrames = lipFrames.filter((f) => !(f.filler && f.t >= start - 0.05) || (f.bmp.close(), false));
  }   // later chunks queue behind earlier ones: don't time them
  send({ type: 'lip_request', turn_id: turn, seq, start_frame: frame });
}

async function onLipFrame(buf) {
  const n = new DataView(buf).getUint32(0);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
  if (head.turn !== currentTurn || !(head.seq in lipChunks)) return;       // stale (interrupted) frames
  const st = lipStat(head.seq);
  if (st.got++ === 0) st.first = ((performance.now() - st.asked) / 1000).toFixed(2);
  if (head.i === 0 && lipAsked[head.seq]) {                                 // adapt the lead to reality
    const got = (performance.now() - lipAsked[head.seq]) / 1000;
    lipLatency = lipLatency == null ? got : lipLatency * 0.7 + got * 0.3;
    lipLead = Math.min(lip.leadMax, Math.max(lip.leadMin, lipLatency + (lip.engine === 'meyoutalk' ? 0.6 : 0.25) - lip.offset));
    delete lipAsked[head.seq];
  }
  // When should this mouth frame be SEEN? audio start + frame time, shifted by the lip offset (MuseTalk's
  // mouth runs ~150 ms behind its audio) and by the audio output delay (sound reaches the ears later).
  const outLat = playCtx.outputLatency || playCtx.baseLatency || 0;
  const t = lipChunks[head.seq] + (head.t ?? head.i / lip.fps) + lip.offset + outLat;
  if (t + 0.12 < playCtx.currentTime) { st.late++; return; }             // too late to look in sync
  const isFiller = head.seq >= 1000;
  if (isFiller && t >= fillerCutoff - 0.05) return;                        // speech has started: skip
  const bmp = await createImageBitmap(new Blob([new Uint8Array(buf, 4 + n)], { type: 'image/jpeg' }));
  if (head.turn !== currentTurn) { bmp.close(); return; }
  lipFrames.push({ t, bmp, filler: isFiller, seq: head.seq, frame: head.frame });
  lipFrames.sort((a, b) => a.t - b.t);
}

let fillerSeq = 1000;          // filler chunks use seq >= 1000 (speech chunks count from 0)
let fillerCutoff = Infinity;   // once speech is scheduled, no filler mouth frames after it
function lipRequestFiller(turn, idx, start) {
  if (lipTurn !== turn) { lipStop(); lipTurn = turn; }
  const seq = fillerSeq++;
  const frame = idleFrameAt(start);
  lipChunks[seq] = start;
  send({ type: 'lip_filler', turn_id: turn, seq, filler: fillerTexts[idx], start_frame: frame });
}

function lipStop() {
  fillerCutoff = Infinity;
  lipFrames.forEach((f) => f.bmp.close());
  lipFrames = [];
  lipChunks = {};
  lipTurn = -1;
  setTalk(false);
}

function setTalk(on) {
  if (on === lipShown) return;
  lipShown = on;
  fwNote(on ? 'mouth layer on' : `mouth layer off (last mouth frame ${Math.round((playCtx.currentTime - lipLastDraw) * 1000)} ms ago)`);
  talk.style.opacity = on ? '1' : '0';                                     // CSS: 200 ms dissolve
}

function drawLip() {
  if (!lipOn()) { setTalk(false); return; }
  Object.assign(talk.style, { left: `${idleVideo.offsetLeft}px`, top: `${idleVideo.offsetTop}px`,
                              width: `${idleVideo.offsetWidth}px`, height: `${idleVideo.offsetHeight}px` });
  const t = playCtx.currentTime;
  let cur = null;
  while (lipFrames.length && lipFrames[0].t <= t) {
    if (cur) cur.bmp.close();
    cur = lipFrames.shift();
  }
  if (cur) {
    if (lipStats[cur.seq]) lipStats[cur.seq].shown++;
    fwMouthFrame(cur);
    tctx.drawImage(cur.bmp, 0, 0, talk.width, talk.height);
    cur.bmp.close();
    lipLastDraw = t;
    setTalk(true);
  } else if (lipShown && t - lipLastDraw > 0.15) {
    setTalk(false);                                                        // speech ended or frames fell behind
  }
}

// Layer 1 of the video avatar: a looping idle video that never restarts (falls back to the photo).
function startIdleVideo() {
  idleVideo.src = `/idle?t=${Date.now()}`;
  idleVideo.onloadeddata = () => {
    hasIdleVideo = true;
    idleVideo.hidden = false;
    avatar.hidden = true;
    idleVideo.play().catch(() => {});
    updateClip();            // already asleep (or listening) before the idle video loaded: show that clip now
  };
  idleVideo.onerror = () => {
    send({ type: 'log', event: 'VIDEO-ERROR', detail: `the idle video didn't load (media error ${idleVideo.error?.code})` });
    hasIdleVideo = false; idleVideo.hidden = true; avatar.hidden = false;
    if (!idleVideo.dataset.retried) { idleVideo.dataset.retried = '1'; setTimeout(startIdleVideo, 2000); }
  };
}

// ---- flash watch: a diagnostic for one-frame flashes. The window keeps a short note of what its layers did
// (the idle video's frames, the mouth layer coming and going, sudden brightness changes in the mouth frames);
// F9 ("I just saw it") writes the last 4 seconds to the trace log as FLASH-SEEN, and skipped or stalled idle
// frames and brightness jumps are written as FLASH-WATCH when they happen.
const fw = { notes: [], media: -1, wall: 0, idleFrame: -1, bright: null, sent: 0 };
const fwCanvas = document.createElement('canvas');
fwCanvas.width = fwCanvas.height = 8;
const fwCtx = fwCanvas.getContext('2d', { willReadFrequently: true });
function fwNote(what, urgent = false) {
  const now = performance.now();
  fw.notes.push([now, what]);
  while (fw.notes.length && now - fw.notes[0][0] > 10000) fw.notes.shift();
  if (urgent && now - fw.sent > 1000) { fw.sent = now; send({ type: 'log', event: 'FLASH-WATCH', detail: what }); }
}
function fwMouthFrame(f) {
  try {
    fwCtx.drawImage(f.bmp, 0, 0, 8, 8);
    const d = fwCtx.getImageData(0, 0, 8, 8).data;
    let sum = 0;
    for (let i = 0; i < d.length; i += 4) sum += d[i] + d[i + 1] + d[i + 2];
    const b = sum / 192;
    if (fw.bright != null && Math.abs(b - fw.bright) > 6)
      fwNote(`mouth frame brightness jumped ${fw.bright.toFixed(0)} -> ${b.toFixed(0)} (seq ${f.seq})`, true);
    fw.bright = b;
  } catch (e) { /* a closed bitmap: nothing to measure */ }
  if (f.frame != null && fw.idleFrame >= 0 && lip.frames) {
    const gap = Math.abs(((f.frame - fw.idleFrame) % lip.frames + lip.frames + lip.frames / 2) % lip.frames - lip.frames / 2);
    if (gap > 3) fwNote(`mouth frame made for idle frame ${f.frame}, idle video shows ${fw.idleFrame} (${gap} apart)`, gap > 12);
  }
}
if (idleVideo.requestVideoFrameCallback) {
  const onIdleFrame = (now, meta) => {
    const fps = lip.fps || 24;
    if (fw.media >= 0 && !document.hidden) {
      const dm = meta.mediaTime - fw.media, dw = now - fw.wall;
      if (dm < 0) fwNote(`idle video looped (${fw.media.toFixed(2)} s -> ${meta.mediaTime.toFixed(2)} s)`);
      else if (dm > 1.6 / fps) fwNote(`idle video skipped ${Math.round(dm * fps) - 1} frame(s) at ${meta.mediaTime.toFixed(2)} s`, dm > 2.6 / fps);   // one dropped frame is normal
      if (dw > 150) fwNote(`idle video stalled ${Math.round(dw)} ms at ${meta.mediaTime.toFixed(2)} s`, true);
    }
    fw.media = meta.mediaTime; fw.wall = now;
    fw.idleFrame = lip.frames ? Math.floor(meta.mediaTime * fps + 0.5) % lip.frames : -1;
    idleVideo.requestVideoFrameCallback(onIdleFrame);
  };
  idleVideo.requestVideoFrameCallback(onIdleFrame);
}
document.addEventListener('visibilitychange', () => fwNote(document.hidden ? 'window hidden' : 'window shown'));
document.addEventListener('keydown', (e) => {
  if (e.key !== 'F9') return;
  e.preventDefault();
  const now = performance.now();
  const recent = fw.notes.filter(([t]) => now - t <= 4000).map(([t, w]) => `${((t - now) / 1000).toFixed(2)}s ${w}`);
  send({ type: 'log', event: 'FLASH-SEEN', detail: `state ${state}, mouth layer ${lipShown ? 'on' : 'off'}, ${windowIsFull() ? 'full screen' : 'window'}; last 4 s: ` +
        (recent.join(' | ') || 'nothing unusual noted') });
  log('flash noted (F9)');
});

// ---------------------------------------------------------------- UI
$('#btn-mic').onclick = () => {
  muted = !muted;
  $('#btn-mic').classList.toggle('off', muted);
  try { localStorage.setItem('fa-mic-muted', muted ? '1' : '0'); } catch (e) { /* storage blocked: fine */ }
};
$('#btn-mic').classList.toggle('off', muted);
$('#btn-brain').onclick = () => { $('#brain').hidden = !$('#brain').hidden; };
// Typing: she reacts as if it were said out loud (listening, live emotion, emotion videos); Enter sends it.
let typingTimer = null, typingSent = 0, finishTimer = null;
function sendTyping() {
  typingSent = performance.now();
  send({ type: 'typing', text: $('#type-input').value });
}
$('#type-input').addEventListener('input', () => {
  typedAt = performance.now();
  if (state === 'LISTENING') setStatus('reading…');
  clearTimeout(typingTimer);
  // While typing: what's typed goes over at least twice a second (waiting for a pause made FriendAlly think you'd
  // stopped during steady typing, and she kept dropping back to idle), and once more when you pause.
  if (performance.now() - typingSent > 450) sendTyping();
  else typingTimer = setTimeout(sendTyping, 450);
  // Typing again: the emotion video keeps looping. 2.5 s after the last key it finishes its loop, then idle.
  stopFinishing();
  clearTimeout(finishTimer);
  finishTimer = setTimeout(startFinishing, 2500);
});
// After typing stops (message not sent): the emotion video plays to its end, then back to idle; with no video
// for that emotion, idle after 15 s.
function startFinishing() {
  if (state !== 'LISTENING' || !$('#type-input').value.trim()) return;
  clips.finishing = true;
  const el = clips.active >= 0 ? clips.layers[clips.active] : null;
  if (el && clips.file) el.loop = false;
  else clips.finishTimer = setTimeout(endReading, 15000);
}
function stopFinishing() {
  clips.finishing = false;
  clearTimeout(clips.finishTimer);
  clips.layers.forEach((el) => (el.loop = true));
}
function endReading() {
  if (!clips.finishing) return;
  stopFinishing();
  if (state === 'LISTENING') send({ type: 'typing', text: '' });     // FriendAlly: back to idle
}
// Enter sends; Shift+Enter starts a new line (the box is taller in full screen).
$('#type-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    $('#type-form').requestSubmit();
  }
});
$('#type-form').onsubmit = (e) => {
  e.preventDefault();
  const text = $('#type-input').value.trim();
  if (!text) return;
  clearTimeout(typingTimer);
  clearTimeout(finishTimer);
  stopFinishing();
  typedAt = 0;
  $('#type-input').value = '';
  if (playCtx.state !== 'running') playCtx.resume();
  send({ type: 'text', text });
};

async function start() {
  requestAnimationFrame(animate);
  try {
    const s = await (await fetch('/api/settings')).json();
    $('#name').textContent = s.config.character.name;
    applyPrefs({ fullscreen: !!(s.config.app || {}).fullscreen, theme: (s.config.app || {}).theme || '',
                 background: !!(s.config.app || {}).background });
    if (s.has_idle) startIdleVideo();
    document.title = s.config.character.name;
  } catch (e) {}
  await initAudioOut();
  connect();
  const begin = async () => {
    $('#wake').hidden = true;
    await playCtx.resume();
    try { await initMic(); } catch (e) {
      log(`mic error: ${e.message}`);
      setStatus('no microphone');
      send({ type: 'log', event: 'MIC', detail: `ERROR ${e.name}: ${e.message}` });
    }
  };
  if (playCtx.state === 'running') begin();
  else { $('#wake').hidden = false; $('#wake-btn').onclick = begin; }
}
start();

// ---- emotion clips: your friend's body language while the user is talking, and a sleeping clip ----
// Never while they think or speak: MuseTalk's mouth (thinking sounds and speech) is made on the idle video.
// Clips are fetched once into memory (RAM, not graphics memory); only the one on screen is decoded.
const clips = { map: {}, sleep: '', fadeMs: 50, holdS: 3, sound: false, volume: 0.6, urls: {}, layers: [$('#clip-a'), $('#clip-b')],
                active: -1, file: '', since: 0, emotion: '', token: 0, timer: null, after: false, afterTalk: false };
// typing stopped: the emotion video's last loop ends -> back to idle (see startFinishing); after talking: its one
// playthrough ends -> idle
clips.layers.forEach((el) => el.addEventListener('ended', () => {
  if (clips.afterTalk && el === clips.layers[clips.active]) { clips.afterTalk = false; updateClip(); }
  else if (clips.finishing) endReading();
}));
async function loadClips(cfg) {
  try {
    cfg = cfg || await (await fetch('/api/emotion_videos')).json();
  } catch { return; }
  Object.assign(clips, { map: cfg.map || {}, sleep: cfg.sleep || '', fadeMs: cfg.fade_ms ?? 50, holdS: cfg.hold_s ?? 3,
                         sound: !!cfg.sound, volume: cfg.volume ?? 0.6, intensities: cfg.intensities || [],
                         after: !!cfg.after_talk });
  document.documentElement.style.setProperty('--clip-fade', `${clips.fadeMs}ms`);
  const files = [...new Set([...Object.values(clips.map), clips.sleep].filter(Boolean))];
  let n = 0;
  for (const f of files) {
    if (clips.urls[f]) { n++; continue; }
    try {
      const r = await fetch(`/idle_videos/${encodeURIComponent(f)}`);
      if (r.ok) { clips.urls[f] = URL.createObjectURL(await r.blob()); n++; }
    } catch { /* missing file: that emotion just uses the idle video */ }
  }
  if (files.length) log(`emotion clips ready: ${n} of ${files.length}`);
  updateClip();
}
function clipWanted() {
  if (!hasIdleVideo) return '';
  if (state === 'SLEEPING') return clips.sleep;
  const after = state === 'IDLE' && clips.afterTalk;          // once, right after talking
  if ((state !== 'LISTENING' && !after) || !clips.emotion) return '';
  // "slight sad": the strength's own video, else the emotion's ("All strengths"). The friend's own strength words
  // (Settings > Emotions > Strengths), and the old defaults for friends made before they could be renamed.
  const full = clips.emotion.toLowerCase().trim();
  const words = [...(clips.intensities || []), 'slightly', 'moderately', 'strongly', 'intensely'];
  const strength = words.map((w) => String(w).toLowerCase().trim()).find((w) => w && full.startsWith(`${w} `));
  const base = strength ? full.slice(strength.length).trim() : full;
  const file = clips.map[full] || clips.map[base] || '';
  if (after && !file) clips.afterTalk = false;                // no video for it: just idle
  return file;
}
function updateClip() {
  const want = clipWanted();
  if (want && want === clips.file && clips.active >= 0) {   // the same video goes on: looping again if they listen
    clips.layers[clips.active].loop = !clips.finishing && !clips.afterTalk;
  }
  if (want === clips.file || (want && !clips.urls[want])) return;
  clearTimeout(clips.timer);
  // While they listen, each expression is held a moment so their face doesn't flicker between emotions;
  // anything else (thinking, talking) goes back to the idle video at once.
  const wait = clips.holdS * 1000 - (performance.now() - clips.since);
  if (state === 'LISTENING' && clips.since && wait > 0) {
    clips.timer = setTimeout(updateClip, wait + 20);
    return;
  }
  showClip(want);
}
function showClip(file) {
  const token = ++clips.token;
  const cur = clips.active >= 0 ? clips.layers[clips.active] : null;
  clips.file = file;
  clips.since = performance.now();
  if (!file) {
    clips.active = -1;
    if (cur) {
      fadeSound(cur, 0);
      cur.style.opacity = 0;
      setTimeout(() => { if (clips.token === token) cur.pause(); }, clips.fadeMs + 60);
    }
    return;
  }
  const idx = clips.active === 0 ? 1 : 0;
  const next = clips.layers[idx];
  clips.active = idx;
  if (next.dataset.file !== file) { next.src = clips.urls[file]; next.dataset.file = file; }
  next.loop = !clips.finishing && !clips.afterTalk;
  next.currentTime = 0;
  // an emotion clip's own sound (breathing, giggles), if Settings allows it: while the user talks, and when it plays
  // once after the friend talks ("After talking, show how they feel")
  const withSound = clips.sound && (state === 'LISTENING' || (state === 'IDLE' && clips.afterTalk)) &&
    file !== clips.sleep;
  next.volume = 0;
  next.muted = !withSound;
  next.play().catch(() => { next.muted = true; return next.play(); }).catch((err) => {
    // it didn't play (seen with the graphics memory full): say so in the trace, try it once more, else idle
    const why = (next.error && `media error ${next.error.code}`) || (err && err.name) || 'unknown';
    send({ type: 'log', event: 'VIDEO-ERROR', detail: `${file} didn't play (${why})` });
    if (clips.token !== token) throw err;
    clips.file = '';                              // so the next emotion (or the same one) is tried again
    if (!next.dataset.retried) {
      next.dataset.retried = '1';
      next.removeAttribute('src');
      next.dataset.file = '';
      setTimeout(() => { if (clips.token === token) updateClip(); }, 800);
    }
    throw err;
  }).then(() => {
    delete next.dataset.retried;
    if (clips.token !== token) return;
    next.style.opacity = 1;                       // crossfade: the new clip in, the old one out
    if (!next.muted) fadeSound(next, clips.volume);
    if (cur && cur !== next) {
      fadeSound(cur, 0);
      cur.style.opacity = 0;
      setTimeout(() => { if (clips.token === token) cur.pause(); }, clips.fadeMs + 60);
    }
  }).catch(() => {});
}
loadClips();
function fadeSound(el, to) {                      // volume follows the crossfade
  clearInterval(el._fade);
  const steps = Math.max(1, Math.round(Math.max(clips.fadeMs, 120) / 30)), from = el.volume;
  let i = 0;
  el._fade = setInterval(() => {
    i++;
    el.volume = Math.min(1, Math.max(0, from + (to - from) * i / steps));
    if (i >= steps) { clearInterval(el._fade); if (to === 0) el.muted = true; }
  }, 30);
}

// No friend at all (fresh install, or all removed): point to Settings instead of an empty stage.
fetch('/api/friend').then((r) => r.json()).then((f) => {
  if (!f.has_friend) $('#no-friend').hidden = false;
  if (f.has_friend && !f.hearing) $('#type-input').placeholder = 'Hearing is off: type here to talk';
})
  .catch(() => {});

// Daydreaming only happens while this window is on screen (not minimised or hidden behind Settings).
document.addEventListener('visibilitychange', () => send({ type: 'visibility', visible: !document.hidden }));

// Sound devices plugged in / removed while FriendAlly is open can stall the browser's audio for a while.
if (navigator.mediaDevices) navigator.mediaDevices.addEventListener('devicechange', () =>
  send({ type: 'log', event: 'AUDIO-DEVICES', detail: 'a sound device was added or removed' }));

// Close FriendAlly: click twice (the first click arms it for 3 seconds), then it saves and closes everything.
$('#btn-close').onclick = async () => {
  const b = $('#btn-close');
  if (!b.classList.contains('armed')) {
    b.classList.add('armed');
    b.title = 'Click again to close FriendAlly';
    setStatus('click ⏻ again to close');
    setTimeout(() => { b.classList.remove('armed'); b.title = 'Close FriendAlly (saves what you talked about first)'; }, 3000);
    return;
  }
  $('#closing').hidden = false;
  try { await fetch('/api/shutdown', { method: 'POST' }); } catch (e) { /* already closing */ }
};

// ---- Settings > App: dark mode and full screen ----
let background = false;      // Settings > App > Allow Background Running
function away() { return document.hidden && !background; }
function applyPrefs(p) {
  background = !!p.background;
  const root = document.documentElement;
  root.classList.toggle('dark', p.theme === 'dark');
  root.classList.toggle('light', p.theme === 'light');
  try { localStorage.setItem('fa-theme', p.theme || ''); } catch (e) { /* storage blocked: fine */ }
  document.body.classList.toggle('full', !!p.fullscreen);
  if (p.fullscreen) wakeUi(); else document.body.classList.remove('ui-hidden');
  layoutSide();
}
// Full screen on a wide window: the space beside the video holds the captions and the typing box.
function layoutSide() {
  const full = document.body.classList.contains('full');
  const shown = [idleVideo, avatar].find((el) => !el.hidden && el.offsetWidth) || avatar;
  const free = (innerWidth - (shown.offsetWidth || 0)) / 2 - 48;
  const side = full && free >= 200;             // (was 260: a big Windows scale / browser zoom left ~277 px)
  document.body.classList.toggle('side', side);
  if (side) document.documentElement.style.setProperty('--side-w', `${Math.min(free, 560)}px`);
}
addEventListener('resize', layoutSide);
setInterval(layoutSide, 1000);                  // the video's size settles after it loads
// Full screen: the buttons, name and typing box fade after 3 s without the mouse moving, and come back on a move,
// a key or a tap. They stay while you're typing or the brain panel is open.
let uiTimer = null;
function wakeUi() {
  document.body.classList.remove('ui-hidden');
  clearTimeout(uiTimer);
  if (!document.body.classList.contains('full')) return;
  uiTimer = setTimeout(() => {
    const busy = document.activeElement === $('#type-input') && $('#type-input').value.trim();
    if (!busy && $('#brain').hidden) document.body.classList.add('ui-hidden');
    else wakeUi();
  }, 3000);
}
['mousemove', 'mousedown', 'keydown', 'touchstart'].forEach((ev) => document.addEventListener(ev, wakeUi, { passive: true }));
// Just start typing: any normal key (a letter, number, space, punctuation; no Ctrl / Alt) brings the typing box
// back and lands in it, so no mouse is needed. Enter, Esc, F11, arrows keep their own jobs. Talking still comes
// first: while you speak, typed words wait in the box.
document.addEventListener('keydown', (e) => {
  const inp = $('#type-input');
  const t = e.target;
  if (e.ctrlKey || e.altKey || e.metaKey || e.isComposing || e.key.length !== 1 || !$('#closing').hidden) return;
  if (t === inp || (t && (/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName) || t.isContentEditable))) return;
  wakeUi();
  inp.focus();                                   // focus moves before the key is typed, so it lands in the box
});
// ---- full screen: FriendAlly's own minimise / window / close icons ----
// The window uses the browser's own full screen, as it comes (its exit button, bars and Esc). Full screen has no
// title bar, so three small icons sit at the top right whenever the window is full screen, dim until the mouse is
// on them: Minimise (FriendAlly asks Windows), Window (F11, which FriendAlly presses for its window: a page can't
// leave the browser's full screen; a double-click on your friend does the same) and Close (FriendAlly's close).
const windowIsFull = () => !!document.fullscreenElement || window.innerHeight >= screen.height - 2 ||
  matchMedia('(display-mode: fullscreen)').matches;
const windowedChosen = () => { try { return localStorage.getItem('fa-windowed') === '1'; } catch (e) { return false; } };
let wasFull = null;
function showWindowIcons() {
  const full = windowIsFull();
  $('#winbar').hidden = !full;
  windowTips(!full);
  document.body.classList.toggle('winicons', full);
  // Left full screen (the icons, the browser's exit button, Esc, F11) or went back: remembered, so the first-click
  // helper below doesn't put a window the user chose back into full screen.
  if (wasFull !== null && full !== wasFull) {
    try { localStorage.setItem('fa-windowed', full ? '0' : '1'); } catch (e) { /* storage blocked: fine */ }
  }
  wasFull = full;
}
// No pop-up windows over a full-screen friend: the browser's link-address bubble (a link under the mouse) and
// hover tooltips are separate windows, and each one appearing or going makes Windows switch how it puts a
// full-screen window on the screen, which some screens show as a one-frame black or white flash (seen with a
// window watcher: the bubble came and went as the buttons faded in and out under a resting mouse). So the links
// open by script (no address bubble) and in full screen the tooltips are kept as aria-labels instead.
document.querySelectorAll('a[data-href]').forEach((a) => {
  const go = () => { location.href = a.dataset.href; };
  a.addEventListener('click', (e) => { e.preventDefault(); go(); });
  a.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
});
function windowTips(on) {
  if (on) {
    document.querySelectorAll('[data-tip]').forEach((el) => { el.title = el.dataset.tip; delete el.dataset.tip; });
  } else {
    document.querySelectorAll('[title]').forEach((el) => {
      el.dataset.tip = el.title;
      if (!el.hasAttribute('aria-label')) el.setAttribute('aria-label', el.title);
      el.removeAttribute('title');
    });
  }
}
addEventListener('resize', showWindowIcons);
document.addEventListener('fullscreenchange', showWindowIcons);
setInterval(showWindowIcons, 1000);
showWindowIcons();
async function windowAction(action) {
  try { return (await fetch(`/api/window/${action}`, { method: 'POST' })).ok; } catch (e) { return false; }
}
// With full screen on (Settings > App) in a window that isn't (a normal browser tab, or full screen just switched
// on in Settings), the first click makes it full screen - unless the user chose a window.
document.addEventListener('pointerdown', () => {
  if (document.body.classList.contains('full') && !windowIsFull() && !windowedChosen()) {
    document.documentElement.requestFullscreen().catch(() => {});
  }
}, { once: true });
async function toggleWindowFull() {
  if (document.fullscreenElement) { document.exitFullscreen().catch(() => {}); return; }   // a normal tab's
  if (await windowAction('fullscreen')) return;                     // FriendAlly's window: F11
  if (!windowIsFull()) document.documentElement.requestFullscreen().catch(() => {});
}
$('#stage').addEventListener('dblclick', toggleWindowFull);          // double-click your friend
$('#win-min').onclick = () => windowAction('minimise');
$('#win-full').onclick = () => toggleWindowFull();
$('#win-close').onclick = async () => {                             // closes at once (the ⏻ button asks twice)
  $('#closing').hidden = false;
  try { await fetch('/api/shutdown', { method: 'POST' }); } catch (e) { /* already closing */ }
};
$('#close-now').onclick = async () => {                             // on the Shutting down screen: don't wait
  try {
    await fetch('/api/shutdown', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ now: true }) });
  } catch (e) { /* gone */ }
};
