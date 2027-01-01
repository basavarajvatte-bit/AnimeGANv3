/* Real2Anime Studio — frontend logic.
 * Talks to the FastAPI conversion backend (see ../backend). Progress shown on
 * screen is the job progress reported by the server; nothing is simulated.
 */
(function () {
  'use strict';

  var $ = function (sel) { return document.querySelector(sel); };

  var el = {
    file: $('#file'), drop: $('#drop'), preview: $('#preview'), info: $('#fileInfo'),
    convert: $('#convert'), status: $('#status'), progressBox: $('#progressBox'), bar: $('#bar'),
    result: $('#result'), resultVideo: $('#resultVideo'), resultMeta: $('#resultMeta'), download: $('#download'),
    serverPill: $('#serverPill'), apiUrl: $('#apiUrl'), apiSave: $('#apiSave'), apiState: $('#apiState'),
    quality: $('#quality'), styles: $('#styles')
  };

  var CFG = window.R2A_CONFIG || {};
  var state = {
    apiBase: '', serverReady: false, styles: {}, limits: {},
    file: null, fileUrl: null, busy: false, jobId: null, pollTimer: null
  };

  function normalize(url) { return String(url || '').trim().replace(/\/+$/, ''); }

  function setStatus(text) { el.status.textContent = text; }

  function setPill(text) { el.serverPill.textContent = text; }

  function selectedStyle() {
    var checked = document.querySelector('input[name="style"]:checked');
    return checked ? checked.value : 'hayao';
  }

  function refreshButton() {
    var style = selectedStyle();
    var styleOk = !state.serverReady || state.styles[style] !== false;
    el.convert.disabled = !(state.file && state.serverReady && styleOk && !state.busy);
  }

  function setApiState(text, ok) {
    el.apiState.textContent = text;
    el.apiState.className = 'api-state ' + (ok ? 'ok' : 'bad');
  }

  // ---------- server connection ----------
  function loadApiBase() {
    var saved = '';
    try { saved = localStorage.getItem('r2a_api') || ''; } catch (e) { saved = ''; }
    return normalize(saved || CFG.API_BASE_URL || '');
  }

  async function checkServer() {
    state.serverReady = false;
    state.styles = {};
    state.limits = {};
    refreshButton();

    if (!state.apiBase) {
      setPill('NO SERVER');
      setApiState('Not connected. Paste the conversion server URL above and tap Connect.', false);
      setStatus('Select a video, then connect the conversion server to start.');
      return;
    }
    setPill('CHECKING SERVER');
    setApiState('Checking ' + state.apiBase + ' …', true);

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
      setApiState('Connected to ' + state.apiBase + ' · ' + health.status, true);

      var styleRes = await fetch(state.apiBase + '/styles', { cache: 'no-store' });
      if (styleRes.ok) {
        var data = await styleRes.json();
        (data.styles || []).forEach(function (s) { state.styles[s.id] = s.available; });
      }
      if (state.limits.max_upload_mb) {
        el.drop.querySelector('small').textContent =
          'MP4 · MOV · WEBM · Up to ' + state.limits.max_upload_mb + ' MB and ' +
          Math.round(state.limits.max_duration_s || 30) + ' seconds';
      }
      setStatus(state.file ? 'Ready. Tap CREATE ANIME VIDEO to convert.' : 'Select a video to begin.');
    } catch (err) {
      setPill('NO SERVER');
      setApiState('Could not reach the server: ' + (err && err.message ? err.message : err), false);
      setStatus('The conversion server is not reachable. Check the URL and try again.');
    } finally {
      clearTimeout(timer);
      refreshButton();
    }
  }

  // ---------- file selection ----------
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
    setStatus(state.serverReady ? 'Ready. Tap CREATE ANIME VIDEO to convert.' : 'Video loaded. Connect the conversion server to convert.');
    refreshButton();
  }

  // ---------- job flow ----------
  function showProgress(percent) {
    el.progressBox.hidden = false;
    el.bar.style.width = Math.max(0, Math.min(100, percent)) + '%';
  }

  function describeJob(job) {
    if (job.status === 'queued') return 'In queue…';
    if (job.status === 'loading_model') return 'Loading the anime model…';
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
        el.resultMeta.textContent = out.width ? out.width + '×' + out.height + ' · ' + (out.duration_s || 0) + 's · ' + job.style_name : '';
        el.result.hidden = false;
        state.busy = false;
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
      stopPolling();
      refreshButton();
      setStatus('Lost contact with the server: ' + (err && err.message ? err.message : err));
    }
  }

  async function startJob() {
    if (state.busy || !state.file || !state.serverReady) return;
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

  // ---------- wiring ----------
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

  el.convert.addEventListener('click', startJob);

  el.apiSave.addEventListener('click', function () {
    var url = normalize(el.apiUrl.value);
    if (!url) { setApiState('Enter the conversion server URL first.', false); return; }
    if (url.indexOf('http') !== 0) url = 'https://' + url;
    state.apiBase = url;
    try { localStorage.setItem('r2a_api', url); } catch (e) { /* private mode */ }
    el.apiUrl.value = url;
    checkServer();
  });

  window.addEventListener('beforeunload', function () { if (state.fileUrl) URL.revokeObjectURL(state.fileUrl); });

  // ---------- start ----------
  state.apiBase = loadApiBase();
  el.apiUrl.value = state.apiBase;
  if (!state.apiBase) {
    document.getElementById('serverBox').open = true;
  }
  checkServer();
})();
