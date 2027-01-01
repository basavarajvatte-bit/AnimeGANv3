/* Real2Anime Studio — frontend logic.
 *
 * Two real conversion modes, chosen automatically:
 *   - server mode : API_BASE_URL is set in config.js (or ?dev=1 and a saved URL)
 *                   → uploads to the FastAPI backend, polls GET /jobs/{id}
 *   - on-device   : no server configured → AnimeGANv3 runs in the browser
 *                   (onnxruntime-web + WebCodecs + mp4-muxer, see ondevice.js)
 * Progress in both modes is the real frame count; nothing is simulated.
 */
(function () {
  'use strict';

  var $ = function (sel) { return document.querySelector(sel); };

  var el = {
    file: $('#file'), drop: $('#drop'), preview: $('#preview'), info: $('#fileInfo'),
    convert: $('#convert'), status: $('#status'), progressBox: $('#progressBox'), bar: $('#bar'),
    result: $('#result'), resultVideo: $('#resultVideo'), resultMeta: $('#resultMeta'), download: $('#download'),
    serverPill: $('#serverPill'), apiUrl: $('#apiUrl'), apiSave: $('#apiSave'), apiState: $('#apiState'),
    quality: $('#quality'), styles: $('#styles'), serverBox: $('#serverBox'), dropLimit: $('#dropLimit'),
    howItWorks: $('#howItWorks'), audioNote: $('#audioNote')
  };

  var CFG = window.R2A_CONFIG || {};
  var DEV = /[?&]dev=1/.test(location.search);

  var state = {
    mode: 'ondevice',        // 'server' | 'ondevice'
    apiBase: '',
    serverReady: false,
    styles: {},
    limits: {},
    file: null,
    fileUrl: null,
    busy: false,
    jobId: null,
    pollTimer: null,
    cancelFlag: false,
    resultUrl: null
  };

  function normalize(url) { return String(url || '').trim().replace(/\/+$/, ''); }
  function setStatus(text) { el.status.textContent = text; }
  function setPill(text) { el.serverPill.textContent = text; }

  function selectedStyle() {
    var checked = document.querySelector('input[name="style"]:checked');
    return checked ? checked.value : 'hayao';
  }

  function refreshButton() {
    if (state.busy) {
      el.convert.disabled = false;
      el.convert.textContent = '✕  CANCEL';
      return;
    }
    el.convert.textContent = '✦   CREATE ANIME VIDEO';
    var style = selectedStyle();
    var styleOk = state.mode !== 'server' || state.styles[style] !== false;
    var ready = state.mode === 'server' ? state.serverReady : state.onDeviceReady !== false;
    el.convert.disabled = !(state.file && ready && styleOk);
  }

  // ------------------------------------------------------------ on-device
  function initOnDevice() {
    state.mode = 'ondevice';
    state.onDeviceReady = !!(window.R2AOnDevice && window.R2AOnDevice.isSupported());
    if (!state.onDeviceReady) {
      setPill('NOT SUPPORTED');
      setStatus('This browser cannot convert on-device (it needs Chrome on Android 94 or newer).');
      el.howItWorks.textContent = 'This browser has no WebCodecs video encoder, so on-device conversion is unavailable. Open the page in Chrome on Android.';
      refreshButton();
      return;
    }
    setPill('ON-DEVICE');
    el.dropLimit.textContent = 'MP4 · MOV · WEBM · On-device: up to 5 seconds';
    el.audioNote.textContent = 'The original audio is re-encoded into the MP4 when the browser can do it.';
    el.howItWorks.textContent = 'Every frame of your clip is redrawn by the AnimeGANv3 neural network — on this phone, inside the browser, with no upload. The percentage is the real number of frames finished. Keep this tab open while it converts.';
    // 1080p is a server-only option.
    var opt1080 = el.quality.querySelector('option[value="1080"]');
    if (opt1080) opt1080.hidden = true;
    el.quality.value = '480';
    setStatus('Select a video to begin. Conversion runs on this phone.');
    refreshButton();
  }

  function describeOnDevice(p) {
    if (p.stage === 'loading_model') return 'Loading the anime model on this phone…';
    if (p.stage === 'audio') return 'Preparing the original audio…';
    if (p.stage === 'muxing') return 'Finishing the MP4…';
    var extra = p.seconds_per_frame ? ' · ' + p.seconds_per_frame.toFixed(1) + ' s/frame' : '';
    return 'Converting on this phone · frame ' + p.frames_done + ' / ' + p.total_frames + ' · ' + p.progress + '%' + extra;
  }

  async function startOnDevice() {
    state.busy = true;
    state.cancelFlag = false;
    refreshButton();
    el.result.hidden = true;
    el.progressBox.hidden = false;
    el.bar.style.width = '0%';
    setStatus('Loading the anime model on this phone…');
    var started = Date.now();
    try {
      var out = await window.R2AOnDevice.convert(state.file, {
        style: selectedStyle(),
        maxEdge: Math.min(720, Number(el.quality.value) || 480),
        isCancelled: function () { return state.cancelFlag; },
        onProgress: function (p) {
          el.progressBox.hidden = false;
          el.bar.style.width = Math.max(0, Math.min(100, p.progress || 0)) + '%';
          setStatus(describeOnDevice(p));
        }
      });
      if (state.resultUrl) URL.revokeObjectURL(state.resultUrl);
      state.resultUrl = URL.createObjectURL(out.blob);
      el.resultVideo.src = state.resultUrl;
      el.download.href = state.resultUrl;
      el.download.setAttribute('download', 'real2anime_' + selectedStyle() + '.mp4');
      var audioText = out.audio ? 'audio kept (' + out.audio + ')' : 'no audio track (this browser could not encode audio)';
      el.resultMeta.textContent = out.width + '×' + out.height + ' · ' + out.duration.toFixed(1) + 's · ' +
        out.frames + ' frames · on this phone · ' + audioText;
      el.result.hidden = false;
      setStatus('Done · 100% · ' + (out.processing_fps || '') + ' fps on this phone (' + ((Date.now() - started) / 1000).toFixed(0) + 's)');
      el.result.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    } catch (err) {
      if (err && err.message === 'cancelled') {
        setStatus('Cancelled. Nothing was uploaded or saved.');
        el.progressBox.hidden = true;
      } else {
        setStatus('Conversion failed: ' + (err && err.message ? err.message : err));
        el.progressBox.hidden = true;
      }
    } finally {
      state.busy = false;
      refreshButton();
    }
  }

  // -------------------------------------------------------------- server
  function setApiState(text, ok) {
    if (!el.apiState) return;
    el.apiState.textContent = text;
    el.apiState.className = 'api-state ' + (ok ? 'ok' : 'bad');
  }

  async function checkServer() {
    state.serverReady = false;
    state.styles = {};
    refreshButton();
    setPill('CONNECTING');
    if (DEV && el.apiState) setApiState('Checking ' + state.apiBase + ' …', true);

    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, 10000);
    try {
      var res = await fetch(state.apiBase + '/health', { signal: controller.signal, cache: 'no-store' });
      if (!res.ok) throw new Error('health returned HTTP ' + res.status);
      var health = await res.json();
      state.limits = health.limits || {};
      var anyModel = Object.keys(health.models || {}).some(function (k) { return health.models[k].available; });
      if (!anyModel) throw new Error('server has no AnimeGANv3 model installed');
      state.serverReady = true;
      setPill('SERVER ONLINE');
      if (DEV && el.apiState) setApiState('Connected to ' + state.apiBase + ' · ' + health.status, true);

      var styleRes = await fetch(state.apiBase + '/styles', { cache: 'no-store' });
      if (styleRes.ok) {
        var data = await styleRes.json();
        (data.styles || []).forEach(function (s) { state.styles[s.id] = s.available; });
      }
      if (state.limits.max_upload_mb) {
        el.dropLimit.textContent = 'MP4 · MOV · WEBM · Up to ' + state.limits.max_upload_mb + ' MB and ' +
          Math.round(state.limits.max_duration_s || 30) + ' seconds';
      }
      var opt1080 = el.quality.querySelector('option[value="1080"]');
      if (opt1080) opt1080.hidden = !(state.limits.max_edge >= 1080);
      el.quality.value = '720';
      setStatus(state.file ? 'Ready. Tap CREATE ANIME VIDEO to convert on the server.' : 'Select a video to begin.');
    } catch (err) {
      state.serverReady = false;
      setPill('SERVER OFFLINE');
      if (DEV && el.apiState) setApiState('Could not reach the server: ' + (err && err.message ? err.message : err), false);
      setStatus('The conversion server is offline or unreachable. Try again in a minute.');
    } finally {
      clearTimeout(timer);
      refreshButton();
    }
  }

  function initServer() {
    state.mode = 'server';
    el.serverBox.hidden = !DEV;
    el.dropLimit.textContent = 'MP4 · MOV · WEBM · Checking server limits…';
    el.howItWorks.textContent = 'Your clip is uploaded to the conversion server, every frame is redrawn by the AnimeGANv3 neural network, and the result comes back as an MP4 with your original audio. The percentage is the server\'s real frame counter.';
    checkServer();
  }

  // ----------------------------------------------------------- file input
  function setFile(file) {
    if (!file) return;
    if (!file.type || file.type.indexOf('video/') !== 0) {
      setStatus('Please choose a video file (MP4, MOV or WEBM).');
      return;
    }
    if (state.fileUrl) URL.revokeObjectURL(state.fileUrl);
    state.file = file;
    state.fileUrl = URL.createObjectURL(file);
    el.preview.src = state.fileUrl;
    el.preview.hidden = false;
    el.info.hidden = false;
    el.info.textContent = file.name + ' · ' + (file.size / 1024 / 1024).toFixed(1) + ' MB';
    el.result.hidden = true;
    el.progressBox.hidden = true;
    el.bar.style.width = '0%';
    if (state.mode === 'server') {
      setStatus(state.serverReady ? 'Ready. Tap CREATE ANIME VIDEO to convert on the server.' : 'Video loaded, but the conversion server is offline.');
    } else {
      setStatus('Ready. Tap CREATE ANIME VIDEO to convert on this phone.');
    }
    refreshButton();
  }

  // --------------------------------------------------------- server jobs
  function showProgress(percent) {
    el.progressBox.hidden = false;
    el.bar.style.width = Math.max(0, Math.min(100, percent)) + '%';
  }

  function describeJob(job) {
    if (job.status === 'queued') return 'In queue…';
    if (job.stage === 'loading_model') return 'Loading the anime model…';
    if (job.status === 'processing') {
      var done = job.frames_done || 0, total = job.total_frames || 0;
      return 'Converting to anime · frame ' + done + (total ? ' / ' + total : '') + ' · ' + job.progress + '%';
    }
    if (job.status === 'done') return 'Done · ' + job.progress + '%';
    if (job.status === 'failed') return 'Conversion failed: ' + (job.error || 'unknown error');
    if (job.status === 'cancelled') return 'Cancelled.';
    return job.message || job.status;
  }

  function stopPolling() {
    if (state.pollTimer) { clearTimeout(state.pollTimer); state.pollTimer = null; }
  }

  async function pollJob(jobId) {
    try {
      var res = await fetch(state.apiBase + '/jobs/' + jobId, { cache: 'no-store' });
      if (!res.ok) throw new Error('job status returned HTTP ' + res.status);
      var job = await res.json();
      setStatus(describeJob(job));
      showProgress(job.progress || 0);

      if (job.status === 'done') {
        var url = state.apiBase + '/jobs/' + jobId + '/download';
        el.resultVideo.src = url;
        el.download.href = url;
        el.download.setAttribute('download', 'real2anime_' + job.style + '.mp4');
        var out = (job.output && job.output.output) || {};
        el.resultMeta.textContent = (out.width ? out.width + '×' + out.height : '') + ' · ' + (out.duration_s || 0) + 's · ' + job.style_name + ' · server';
        el.result.hidden = false;
        state.busy = false;
        state.jobId = null;
        refreshButton();
        el.result.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        return;
      }
      if (job.status === 'failed' || job.status === 'cancelled') {
        state.busy = false;
        state.jobId = null;
        refreshButton();
        return;
      }
      state.pollTimer = setTimeout(function () { pollJob(jobId); }, 800);
    } catch (err) {
      state.busy = false;
      state.jobId = null;
      stopPolling();
      refreshButton();
      setStatus('Lost contact with the server: ' + (err && err.message ? err.message : err));
    }
  }

  async function startJob() {
    state.busy = true;
    refreshButton();
    stopPolling();
    el.result.hidden = true;
    el.bar.style.width = '0%';
    el.progressBox.hidden = false;
    setStatus('Uploading your video…');

    var form = new FormData();
    form.append('file', state.file);
    form.append('style', selectedStyle());
    form.append('quality', el.quality.value);

    try {
      var res = await fetch(state.apiBase + '/jobs', { method: 'POST', body: form });
      var body = null;
      try { body = await res.json(); } catch (e) { body = null; }
      if (!res.ok) {
        var detail = body && body.detail ? (typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail)) : ('HTTP ' + res.status);
        throw new Error(detail);
      }
      state.jobId = body.id;
      setStatus('Uploaded. Starting conversion…');
      pollJob(body.id);
    } catch (err) {
      state.busy = false;
      refreshButton();
      el.progressBox.hidden = true;
      setStatus('Could not start the conversion: ' + (err && err.message ? err.message : err));
    }
  }

  async function cancelServerJob() {
    stopPolling();
    var id = state.jobId;
    state.busy = false;
    state.jobId = null;
    refreshButton();
    setStatus('Cancelling…');
    if (id) {
      try { await fetch(state.apiBase + '/jobs/' + id, { method: 'DELETE' }); } catch (e) { /* ignore */ }
    }
    setStatus('Cancelled.');
  }

  function onConvertClick() {
    if (state.busy) {
      if (state.mode === 'server') { cancelServerJob(); } else { state.cancelFlag = true; setStatus('Cancelling…'); }
      return;
    }
    if (!state.file) return;
    if (state.mode === 'server') { startJob(); } else { startOnDevice(); }
  }

  // ---------------------------------------------------------------- wiring
  el.file.addEventListener('change', function (e) { setFile(e.target.files[0]); });
  el.drop.addEventListener('dragover', function (e) { e.preventDefault(); el.drop.style.borderColor = '#b6a6ff'; });
  el.drop.addEventListener('dragleave', function () { el.drop.style.borderColor = ''; });
  el.drop.addEventListener('drop', function (e) { e.preventDefault(); el.drop.style.borderColor = ''; setFile(e.dataTransfer.files[0]); });

  el.styles.addEventListener('click', function (e) {
    var card = e.target.closest('.style');
    if (!card) return;
    document.querySelectorAll('.style').forEach(function (x) { x.classList.remove('selected'); });
    card.classList.add('selected');
    card.querySelector('input').checked = true;
    refreshButton();
  });

  el.convert.addEventListener('click', onConvertClick);

  if (el.apiSave) {
    el.apiSave.addEventListener('click', function () {
      var url = normalize(el.apiUrl.value);
      if (!url) { setApiState('Enter the conversion server URL first.', false); return; }
      if (url.indexOf('http') !== 0) url = 'https://' + url;
      state.apiBase = url;
      try { localStorage.setItem('r2a_api', url); } catch (e) { /* private mode */ }
      el.apiUrl.value = url;
      state.mode = 'server';
      checkServer();
    });
  }

  window.addEventListener('beforeunload', function () {
    if (state.fileUrl) URL.revokeObjectURL(state.fileUrl);
    if (state.resultUrl) URL.revokeObjectURL(state.resultUrl);
  });

  // ------------------------------------------------------------------ start
  var configured = normalize(CFG.API_BASE_URL);
  var saved = '';
  try { saved = normalize(localStorage.getItem('r2a_api') || ''); } catch (e) { saved = ''; }
  var useServer = configured || (DEV && saved);
  if (DEV) { el.serverBox.hidden = false; el.serverBox.open = true; }   // developer can point the page at a server

  if (useServer) {
    state.apiBase = configured || saved;
    if (el.apiUrl) el.apiUrl.value = state.apiBase;
    initServer();
  } else {
    initOnDevice();
  }
})();
