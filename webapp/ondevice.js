/* Real2Anime Studio — on-device conversion (no server needed).
 *
 * Runs the same official AnimeGANv3 ONNX model inside the browser with
 * onnxruntime-web (WebAssembly), frame by frame:
 *
 *   <video> seek → canvas → ONNX model → WebCodecs H.264 encoder
 *   → mp4-muxer → MP4 Blob (original audio re-encoded to AAC/Opus when the
 *   browser can do it)
 *
 * Everything is real inference. Progress is the number of frames actually
 * processed. Needs a browser with WebCodecs (Chrome / Android Chrome 94+).
 */
(function () {
  'use strict';

  var ORT_VERSION = '1.31.1';
  var MUXER_VERSION = '5.2.2';
  var ORT_CDN = 'https://cdn.jsdelivr.net/npm/onnxruntime-web@' + ORT_VERSION + '/dist/';
  var MUXER_CDN = 'https://cdn.jsdelivr.net/npm/mp4-muxer@' + MUXER_VERSION + '/build/mp4-muxer.js';

  // Model files live next to this script (webapp/models/), so the page works
  // from any sub-folder too.
  var SCRIPT_BASE = (function () {
    var s = document.currentScript;
    if (s && s.src) return s.src.replace(/[^/]*$/, '');
    return './';
  })();

  var MODELS = {
    hayao: { file: 'models/AnimeGANv3_Hayao_36.onnx', label: 'Dreamy Anime (Hayao)' },
    shinkai: { file: 'models/AnimeGANv3_Shinkai_37.onnx', label: 'Vivid Anime (Shinkai)' }
  };

  var MAX_FRAMES = 120;          // ~4 s at 30 fps — a phone CPU is slow
  var DEFAULT_MAX_EDGE = 480;

  var ortPromise = null;
  var muxerPromise = null;
  var sessions = {};

  function loadScript(src) {
    return new Promise(function (resolve, reject) {
      var s = document.createElement('script');
      s.src = src;
      s.async = true;
      s.onload = function () { resolve(); };
      s.onerror = function () { reject(new Error('Could not load ' + src + ' — check the internet connection.')); };
      document.head.appendChild(s);
    });
  }

  function loadOrt() {
    if (!ortPromise) {
      ortPromise = loadScript(ORT_CDN + 'ort.min.js').then(function () {
        var ort = window.ort;
        if (!ort) throw new Error('onnxruntime-web did not load');
        ort.env.wasm.wasmPaths = ORT_CDN;
        ort.env.wasm.numThreads = 1;   // no SharedArrayBuffer on static hosts
        ort.env.wasm.simd = true;
        return ort;
      });
    }
    return ortPromise;
  }

  function loadMuxer() {
    if (!muxerPromise) {
      muxerPromise = loadScript(MUXER_CDN).then(function () {
        if (!window.Mp4Muxer) throw new Error('mp4-muxer did not load');
        return window.Mp4Muxer;
      });
    }
    return muxerPromise;
  }

  function getSession(style) {
    if (sessions[style]) return Promise.resolve(sessions[style]);
    var meta = MODELS[style];
    if (!meta) return Promise.reject(new Error('Unknown style: ' + style));
    return loadOrt().then(function (ort) {
      return fetch(SCRIPT_BASE + meta.file).then(function (res) {
        if (!res.ok) throw new Error('Model ' + meta.file + ' not found on this site (HTTP ' + res.status + ').');
        return res.arrayBuffer();
      }).then(function (buf) {
        return ort.InferenceSession.create(new Uint8Array(buf), {
          executionProviders: ['wasm'],
          graphOptimizationLevel: 'all'
        });
      }).then(function (session) {
        sessions[style] = session;
        return session;
      });
    });
  }

  function isSupported() {
    return typeof VideoEncoder !== 'undefined' && typeof VideoFrame !== 'undefined';
  }

  function loadVideo(file) {
    return new Promise(function (resolve, reject) {
      var v = document.createElement('video');
      v.muted = true;
      v.playsInline = true;
      v.preload = 'auto';
      v.src = URL.createObjectURL(file);
      v.addEventListener('loadedmetadata', function () { resolve(v); }, { once: true });
      v.addEventListener('error', function () {
        reject(new Error('This browser cannot decode that video file. Try an MP4 (H.264).'));
      }, { once: true });
    });
  }

  function seek(video, time) {
    return new Promise(function (resolve) {
      var done = false;
      function finish() { if (!done) { done = true; video.removeEventListener('seeked', finish); resolve(); } }
      video.addEventListener('seeked', finish);
      setTimeout(finish, 2000);   // never hang forever on a stubborn decoder
      video.currentTime = time;
    });
  }

  // Frames per second of the source clip, measured from real presented frames.
  function estimateFps(video) {
    if (typeof video.requestVideoFrameCallback !== 'function') return Promise.resolve(24);
    return new Promise(function (resolve) {
      var times = [];
      var finished = false;
      function finish() {
        if (finished) return;
        finished = true;
        try { video.pause(); } catch (e) { /* ignore */ }
        var fps = 24;
        if (times.length >= 4) {
          var deltas = [];
          for (var i = 1; i < times.length; i++) {
            var d = times[i] - times[i - 1];
            if (d > 0.001 && d < 0.5) deltas.push(d);
          }
          if (deltas.length) {
            deltas.sort(function (a, b) { return a - b; });
            fps = 1 / deltas[Math.floor(deltas.length / 2)];
          }
        }
        fps = Math.max(5, Math.min(60, Math.round(fps * 100) / 100));
        resolve(fps);
      }
      function onFrame(now, meta) {
        times.push(meta.mediaTime);
        if (times.length >= 14) { finish(); return; }
        video.requestVideoFrameCallback(onFrame);
      }
      video.currentTime = 0;
      video.requestVideoFrameCallback(onFrame);
      var p = video.play();
      if (p && p.catch) p.catch(function () { finish(); });
      setTimeout(finish, 900);
    });
  }

  function pickVideoCodec(width, height) {
    var candidates = ['avc1.42001f', 'avc1.4d002a', 'avc1.640028'];
    var chain = Promise.resolve(null);
    candidates.forEach(function (codec) {
      chain = chain.then(function (found) {
        if (found) return found;
        return VideoEncoder.isConfigSupported({
          codec: codec, width: width, height: height, bitrate: 1000000, framerate: 30
        }).then(function (s) { return s.supported ? codec : null; }).catch(function () { return null; });
      });
    });
    return chain;
  }

  function pickAudioCodec(sampleRate, channels) {
    var candidates = ['mp4a.40.2', 'opus'];
    var chain = Promise.resolve(null);
    candidates.forEach(function (codec) {
      chain = chain.then(function (found) {
        if (found) return found;
        return AudioEncoder.isConfigSupported({
          codec: codec, sampleRate: sampleRate, numberOfChannels: channels, bitrate: 96000
        }).then(function (s) { return s.supported ? codec : null; }).catch(function () { return null; });
      });
    });
    return chain;
  }

  function decodeAudio(file) {
    if (typeof AudioContext === 'undefined' || typeof AudioEncoder === 'undefined') return Promise.resolve(null);
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return Promise.resolve(null);
    return file.arrayBuffer().then(function (buf) {
      var ctx = new Ctx();
      return ctx.decodeAudioData(buf).then(function (audio) {
        try { ctx.close(); } catch (e) { /* ignore */ }
        return audio;
      });
    }).catch(function () { return null; });   // no audio track / undecodable → silent output
  }

  function encodeAudioTrack(muxer, audioBuffer, codec) {
    return new Promise(function (resolve, reject) {
      var channels = Math.min(2, audioBuffer.numberOfChannels);
      var sampleRate = audioBuffer.sampleRate;
      var encoder = new AudioEncoder({
        output: function (chunk, meta) { muxer.addAudioChunk(chunk, meta); },
        error: function (e) { reject(e); }
      });
      encoder.configure({ codec: codec, sampleRate: sampleRate, numberOfChannels: channels, bitrate: 96000 });
      var total = audioBuffer.length;
      var step = Math.round(sampleRate / 2);   // half-second AudioData blocks
      for (var offset = 0; offset < total; offset += step) {
        var frames = Math.min(step, total - offset);
        var planar = new Float32Array(frames * channels);
        for (var c = 0; c < channels; c++) {
          planar.set(audioBuffer.getChannelData(c).subarray(offset, offset + frames), c * frames);
        }
        var data = new AudioData({
          format: 'f32-planar', sampleRate: sampleRate, numberOfFrames: frames,
          numberOfChannels: channels, timestamp: Math.round(offset * 1e6 / sampleRate), data: planar
        });
        encoder.encode(data);
        data.close();
      }
      encoder.flush().then(function () { encoder.close(); resolve(); }).catch(reject);
    });
  }

  /**
   * Convert a video file entirely in the browser.
   * @returns Promise<{blob, width, height, fps, frames, duration, audio}>
   */
  async function convert(file, options) {
    var opts = options || {};
    var style = opts.style || 'hayao';
    var maxEdge = opts.maxEdge || DEFAULT_MAX_EDGE;
    var onProgress = opts.onProgress || function () {};
    var isCancelled = opts.isCancelled || function () { return false; };

    if (typeof VideoEncoder === 'undefined') {
      throw new Error('This browser has no WebCodecs (VideoEncoder). Use Chrome on Android, or connect a conversion server.');
    }
    var Mux = await loadMuxer();
    onProgress({ stage: 'loading_model', progress: 0, message: 'Loading the anime model' });
    var session = await getSession(style);
    var inputName = session.inputNames[0];
    var outputName = session.outputNames[0];

    var video = await loadVideo(file);
    var duration = video.duration;
    if (!isFinite(duration) || duration <= 0) throw new Error('Could not read the video duration.');
    var fps = await estimateFps(video);
    var totalFrames = Math.max(1, Math.round(duration * fps));
    if (totalFrames > MAX_FRAMES) {
      throw new Error('This clip is ' + duration.toFixed(1) + 's (' + totalFrames + ' frames). On-device conversion handles up to ' +
        Math.floor(MAX_FRAMES / fps) + ' seconds at this frame rate — trim the clip or connect a conversion server.');
    }

    var vw = video.videoWidth, vh = video.videoHeight;
    var scale = Math.min(1, maxEdge / Math.max(vw, vh));
    var tw = Math.max(8, Math.round(vw * scale)); tw -= tw % 8;
    var th = Math.max(8, Math.round(vh * scale)); th -= th % 8;

    // ---- audio first: it decides whether the MP4 gets an audio track ----
    onProgress({ stage: 'audio', progress: 0, message: 'Preparing audio' });
    var audioBuffer = await decodeAudio(file);
    var audioCodec = null;
    if (audioBuffer) {
      audioCodec = await pickAudioCodec(audioBuffer.sampleRate, Math.min(2, audioBuffer.numberOfChannels));
    }

    // ---- encoder + muxer ----
    var videoCodec = await pickVideoCodec(tw, th);
    if (!videoCodec) throw new Error('This browser cannot encode H.264 video.');

    var target = new Mux.ArrayBufferTarget();
    var muxerOptions = {
      target: target,
      video: { codec: 'avc', width: tw, height: th, frameRate: fps },
      fastStart: 'in-memory'
    };
    if (audioCodec) {
      muxerOptions.audio = {
        codec: audioCodec === 'opus' ? 'opus' : 'aac',
        numberOfChannels: Math.min(2, audioBuffer.numberOfChannels),
        sampleRate: audioBuffer.sampleRate
      };
    }
    var muxer = new Mux.Muxer(muxerOptions);

    var encoderError = null;
    var encoder = new VideoEncoder({
      output: function (chunk, meta) { muxer.addVideoChunk(chunk, meta); },
      error: function (e) { encoderError = e; }
    });
    encoder.configure({
      codec: videoCodec, width: tw, height: th, framerate: fps,
      bitrate: Math.max(300000, Math.round(tw * th * fps * 0.12)),
      avc: { format: 'avc' }
    });

    var canvas = document.createElement('canvas');
    canvas.width = tw;
    canvas.height = th;
    var ctx = canvas.getContext('2d', { willReadFrequently: true });

    var started = Date.now();
    for (var i = 0; i < totalFrames; i++) {
      if (isCancelled()) {
        try { encoder.close(); } catch (e) { /* ignore */ }
        throw new Error('cancelled');
      }
      await seek(video, Math.min(i / fps, Math.max(0, duration - 0.001)));
      ctx.drawImage(video, 0, 0, tw, th);
      var pixels = ctx.getImageData(0, 0, tw, th).data;

      var input = new Float32Array(tw * th * 3);
      for (var p = 0, q = 0; p < pixels.length; p += 4, q += 3) {
        input[q] = pixels[p] / 127.5 - 1;
        input[q + 1] = pixels[p + 1] / 127.5 - 1;
        input[q + 2] = pixels[p + 2] / 127.5 - 1;
      }

      var feeds = {};
      feeds[inputName] = new window.ort.Tensor('float32', input, [1, th, tw, 3]);
      var results = await session.run(feeds);
      var out = results[outputName].data;

      var outImage = new ImageData(tw, th);
      var dst = outImage.data;
      for (var a = 0, b = 0; a < out.length; a += 3, b += 4) {
        dst[b] = Math.max(0, Math.min(255, (out[a] + 1) * 127.5));
        dst[b + 1] = Math.max(0, Math.min(255, (out[a + 1] + 1) * 127.5));
        dst[b + 2] = Math.max(0, Math.min(255, (out[a + 2] + 1) * 127.5));
        dst[b + 3] = 255;
      }
      ctx.putImageData(outImage, 0, 0);

      var frame = new VideoFrame(canvas, {
        timestamp: Math.round(i * 1e6 / fps),
        duration: Math.round(1e6 / fps)
      });
      encoder.encode(frame, { keyFrame: i % Math.max(1, Math.round(fps * 2)) === 0 });
      frame.close();

      if (encoderError) throw encoderError;
      onProgress({
        stage: 'converting',
        frames_done: i + 1,
        total_frames: totalFrames,
        progress: Math.min(99, Math.round((i + 1) * 100 / totalFrames)),
        seconds_per_frame: (Date.now() - started) / 1000 / (i + 1)
      });
      if (encoder.encodeQueueSize > 4) await new Promise(function (r) { setTimeout(r, 20); });
      if (i % 4 === 3) await new Promise(function (r) { setTimeout(r, 0); });
    }

    onProgress({ stage: 'muxing', progress: 99, message: 'Finishing the MP4' });
    await encoder.flush();
    encoder.close();
    if (audioCodec) {
      try {
        await encodeAudioTrack(muxer, audioBuffer, audioCodec);
      } catch (e) {
        audioCodec = null;   // video-only fallback is handled by the caller's message
      }
    }
    muxer.finalize();

    var blob = new Blob([target.buffer], { type: 'video/mp4' });
    return {
      blob: blob,
      width: tw,
      height: th,
      fps: fps,
      frames: totalFrames,
      duration: duration,
      audio: audioCodec,
      processing_fps: Math.round(totalFrames / ((Date.now() - started) / 1000) * 100) / 100
    };
  }

  window.R2AOnDevice = {
    convert: convert,
    isSupported: isSupported,
    MAX_FRAMES: MAX_FRAMES,
    DEFAULT_MAX_EDGE: DEFAULT_MAX_EDGE
  };
})();
