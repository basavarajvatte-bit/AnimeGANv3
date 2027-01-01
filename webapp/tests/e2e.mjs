#!/usr/bin/env node
/* End-to-end browser check: real backend + real frontend in headless Chromium.
 *
 *   node tests/e2e.mjs [--video path/to/clip.mp4]
 *
 * It starts uvicorn (backend) and a static file server (webapp), drives the
 * page like a phone user would, and prints what happened. Exit code 0 = pass.
 * Needs: puppeteer-core (or puppeteer), a Chromium binary, the ONNX models.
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
const backendDir = path.resolve(webappDir, '..', 'backend');

const args = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = args.indexOf(name);
  return i >= 0 && args[i + 1] ? args[i + 1] : fallback;
};

const API_PORT = Number(argOf('--api-port', 8765));
const WEB_PORT = Number(argOf('--web-port', 8766));
const VIDEO = argOf('--video', path.join(backendDir, 'data', 'e2e-sample.mp4'));
const CHROME = process.env.PUPPETEER_EXECUTABLE_PATH || '/usr/local/bin/chromium';
const API = `http://127.0.0.1:${API_PORT}`;
const WEB = `http://127.0.0.1:${WEB_PORT}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(url, timeoutMs = 60000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const res = await fetch(url);
      if (res.ok) return true;
    } catch (e) { /* not up yet */ }
    await sleep(300);
  }
  throw new Error(`server at ${url} did not answer in ${timeoutMs}ms`);
}

if (!fs.existsSync(VIDEO)) {
  console.error(`video not found: ${VIDEO} (pass --video)`);
  process.exit(2);
}

const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'r2a-e2e-'));
const api = spawn('python3', ['-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(API_PORT)], {
  cwd: backendDir,
  env: { ...process.env, R2A_DATA_DIR: dataDir, R2A_MAX_EDGE: '256', R2A_ALLOWED_ORIGINS: WEB },
  stdio: ['ignore', 'pipe', 'pipe'],
});
const web = spawn('python3', ['-m', 'http.server', String(WEB_PORT), '--bind', '127.0.0.1'], {
  cwd: webappDir,
  stdio: 'ignore',
});
api.stderr.on('data', (d) => process.stderr.write(`[api] ${d}`));

let failed = false;
const fail = (msg) => { failed = true; console.error('FAIL: ' + msg); };

let browser;
try {
  await waitFor(`${API}/health`);
  await waitFor(`${WEB}/index.html`);
  browser = await puppeteer.launch({
    executablePath: CHROME,
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage'],
  });
  const page = await browser.newPage();
  await page.setViewport({ width: 360, height: 800, deviceScaleFactor: 2 });
  const consoleErrors = [];
  page.on('console', (m) => { if (m.type() === 'error') consoleErrors.push(m.text()); });
  page.on('pageerror', (e) => consoleErrors.push(String(e)));

  await page.goto(`${WEB}/index.html?dev=1`, { waitUntil: 'networkidle0' });
  console.log('1. page loaded, server pill =', await page.$eval('#serverPill', (n) => n.textContent));
  const shown = await page.$eval('#serverBox', (n) => !n.hidden);
  if (!shown) fail('developer server box is not visible with ?dev=1');

  await page.type('#apiUrl', API);
  await page.click('#apiSave');
  await page.waitForFunction(() => document.querySelector('#serverPill').textContent.includes('ONLINE'), { timeout: 20000 });
  console.log('2. connected:', await page.$eval('#apiState', (n) => n.textContent));

  const input = await page.$('#file');
  await input.uploadFile(VIDEO);
  await page.waitForFunction(() => !document.querySelector('#fileInfo').hidden, { timeout: 15000 });
  console.log('3. file selected:', await page.$eval('#fileInfo', (n) => n.textContent));
  await page.waitForFunction(() => !document.querySelector('#convert').disabled, { timeout: 15000 });

  const observed = [];
  await page.click('#convert');
  const started = Date.now();
  let done = false;
  while (Date.now() - started < 180000) {
    const snapshot = await page.evaluate(() => ({
      status: document.querySelector('#status').textContent,
      width: document.querySelector('#bar').style.width,
      done: !document.querySelector('#result').hidden,
      failed: document.querySelector('#status').textContent.startsWith('Conversion failed'),
    }));
    if (observed[observed.length - 1] !== snapshot.status) observed.push(snapshot.status);
    if (snapshot.done) { done = true; break; }
    if (snapshot.failed) break;
    await sleep(250);
  }
  console.log('4. status messages seen:\n   - ' + observed.join('\n   - '));
  if (!done) fail('result panel never appeared');

  const meta = await page.$eval('#resultMeta', (n) => n.textContent);
  const src = await page.$eval('#resultVideo', (n) => n.src);
  const href = await page.$eval('#download', (n) => n.getAttribute('href'));
  console.log('5. result meta:', meta, '| video src:', src, '| download href:', href);
  if (!src.startsWith(API)) fail('result video src does not point at the backend');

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
  if (!played.width) fail('browser could not decode the returned MP4');

  const download = await page.evaluate(async (url) => {
    const res = await fetch(url);
    const buf = new Uint8Array(await res.arrayBuffer());
    return { status: res.status, bytes: buf.length, head: new TextDecoder().decode(buf.slice(4, 12)) };
  }, href);
  console.log('7. download endpoint:', JSON.stringify(download));
  if (![200, 206].includes(download.status) || download.bytes < 1000 || !download.head.includes('ftyp'))
    fail('download did not return an MP4');

  const shot = path.join(os.tmpdir(), 'r2a-e2e.png');
  await page.screenshot({ path: shot, fullPage: true });
  console.log('8. screenshot:', shot);
  if (consoleErrors.length) console.log('   browser console errors:', consoleErrors.join(' | '));
  else console.log('   no browser console errors');
} catch (err) {
  fail(err && err.stack ? err.stack : String(err));
} finally {
  if (browser) await browser.close().catch(() => {});
  api.kill('SIGKILL');
  web.kill('SIGKILL');
  fs.rmSync(dataDir, { recursive: true, force: true });
}

console.log(failed ? 'E2E: FAIL' : 'E2E: PASS');
process.exit(failed ? 1 : 0);
