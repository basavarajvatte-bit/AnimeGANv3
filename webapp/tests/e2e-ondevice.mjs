#!/usr/bin/env node
/* On-device (no server) end-to-end check in headless Chromium at 360x800.
 *
 *   node tests/e2e-ondevice.mjs [--video clip.mp4] [--out out.mp4]
 *
 * Serves ../webapp statically (models are fetched from the same origin,
 * onnxruntime-web and mp4-muxer from jsDelivr), then drives the page like a
 * phone user: choose a video, tap CREATE ANIME VIDEO, watch real progress,
 * preview and download the MP4. Prints E2E-ONDEVICE: PASS / FAIL.
 */
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import fs from 'node:fs';
import os from 'node:os';

const require = createRequire(import.meta.url);
const puppeteer = require('puppeteer-core');

const here = path.dirname(fileURLToPath(import.meta.url));
const webappDir = path.resolve(here, '..');
const args = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = args.indexOf(name);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
};

const PORT = Number(argOf('--port', 8794));
const VIDEO = argOf('--video', path.join(os.tmpdir(), 'sample.mp4'));
const OUT = argOf('--out', path.join(os.tmpdir(), 'ondevice-out.mp4'));
const CHROME = process.env.PUPPETEER_EXECUTABLE_PATH || '/usr/local/bin/chromium';
const PROXY = process.env.HTTPS_PROXY || process.env.HTTP_PROXY || '';
const TIMEOUT_MS = Number(argOf('--timeout', 420000));

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failed = false;
const fail = (m) => { failed = true; console.error('FAIL: ' + m); };

if (!fs.existsSync(VIDEO)) { console.error('video not found: ' + VIDEO); process.exit(2); }

const srv = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1'], { cwd: webappDir, stdio: 'ignore' });
let browser;
try {
  await sleep(1000);
  const launchArgs = ['--no-sandbox', '--disable-dev-shm-usage'];
  if (PROXY) {
    launchArgs.push('--proxy-server=' + PROXY, '--proxy-bypass-list=127.0.0.1;localhost');
  }
  browser = await puppeteer.launch({ executablePath: CHROME, headless: true, args: launchArgs });
  const page = await browser.newPage();
  await page.setViewport({ width: 360, height: 800, deviceScaleFactor: 2 });
  const consoleErrors = [];
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  page.on('pageerror', (e) => consoleErrors.push(String(e)));

  await page.goto(`http://127.0.0.1:${PORT}/index.html`, { waitUntil: 'domcontentloaded' });
  await sleep(500);
  const pill = await page.$eval('#serverPill', (n) => n.textContent.trim());
  console.log('1. mode pill =', pill);
  if (pill !== 'ON-DEVICE') fail('expected ON-DEVICE pill, got ' + pill);

  // invalid file must be refused with a clear message
  const txt = path.join(os.tmpdir(), 'not-a-video.txt');
  fs.writeFileSync(txt, 'hello');
  await (await page.$('#file')).uploadFile(txt);
  await sleep(300);
  const badStatus = await page.$eval('#status', (n) => n.textContent);
  console.log('2. invalid file →', badStatus);
  if (!/video/i.test(badStatus)) fail('invalid file was not refused');
  if (!(await page.$eval('#convert', (n) => n.disabled))) fail('convert button should stay disabled for a text file');

  // real video
  await (await page.$('#file')).uploadFile(VIDEO);
  await page.waitForFunction(() => !document.querySelector('#fileInfo').hidden, { timeout: 15000 });
  await page.waitForFunction(() => !document.querySelector('#convert').disabled, { timeout: 15000 });
  console.log('3. file selected:', await page.$eval('#fileInfo', (n) => n.textContent));

  const seen = [];
  await page.click('#convert');
  const started = Date.now();
  let done = false, lastStatus = '';
  while (Date.now() - started < TIMEOUT_MS) {
    const snap = await page.evaluate(() => ({
      status: document.querySelector('#status').textContent,
      width: document.querySelector('#bar').style.width,
      done: !document.querySelector('#result').hidden,
      failed: document.querySelector('#status').textContent.startsWith('Conversion failed')
    }));
    lastStatus = snap.status;
    if (seen[seen.length - 1] !== snap.status) seen.push(snap.status);
    if (snap.done) { done = true; break; }
    if (snap.failed) break;
    await sleep(400);
  }
  console.log('4. status messages (' + seen.length + '):\n   - ' + seen.slice(0, 12).join('\n   - '));
  if (!done) fail('conversion did not finish: ' + lastStatus);

  const meta = await page.$eval('#resultMeta', (n) => n.textContent);
  const href = await page.$eval('#download', (n) => n.getAttribute('href'));
  console.log('5. result meta:', meta, '| download href starts with', href.slice(0, 12));
  if (!href.startsWith('blob:')) fail('download link is not the on-device blob');

  const played = await page.evaluate(async () => {
    const v = document.querySelector('#resultVideo');
    await new Promise((resolve) => {
      if (v.readyState >= 1) return resolve();
      v.addEventListener('loadedmetadata', resolve, { once: true });
      setTimeout(resolve, 8000);
    });
    return { readyState: v.readyState, duration: v.duration, width: v.videoWidth, height: v.videoHeight };
  });
  console.log('6. preview video metadata:', JSON.stringify(played));
  if (!played.width) fail('browser could not decode the produced MP4');

  const b64 = await page.evaluate(async () => {
    const res = await fetch(document.querySelector('#download').href);
    const buf = new Uint8Array(await res.arrayBuffer());
    let bin = '';
    for (let i = 0; i < buf.length; i++) bin += String.fromCharCode(buf[i]);
    return btoa(bin);
  });
  fs.writeFileSync(OUT, Buffer.from(b64, 'base64'));
  console.log('7. saved', OUT, fs.statSync(OUT).size, 'bytes');

  const shot = path.join(os.tmpdir(), 'r2a-ondevice.png');
  await page.screenshot({ path: shot, fullPage: true });
  console.log('8. screenshot:', shot);
  console.log(consoleErrors.length ? '   console errors: ' + consoleErrors.join(' | ') : '   no console errors');
  if (consoleErrors.length) failed = true;
} catch (err) {
  fail(err && err.stack ? err.stack : String(err));
} finally {
  if (browser) await browser.close().catch(() => {});
  srv.kill('SIGKILL');
}

console.log(failed ? 'E2E-ONDEVICE: FAIL' : 'E2E-ONDEVICE: PASS');
process.exit(failed ? 1 : 0);
