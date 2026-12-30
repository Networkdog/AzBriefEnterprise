// Layout check of the web pages and the digest email in a real browser.
//
//   python -m scripts.preview_web --port 8765            (in another terminal)
//   python -m scripts.preview_email                       (optional, for the email)
//   node tests/browser/check_layout.mjs [http://127.0.0.1:8765] [out/email-preview/digest.html]
//
// Opens every page at five widths, fails on horizontal overflow, script errors, blocked
// resources, images without a description, and links that lead nowhere in the page, and writes
// screenshots to out/layout for review.
// Needs Node 22 or later and an installed Edge or Chrome (BROWSER overrides the path).
import {spawn} from 'node:child_process';
import {existsSync, mkdirSync, mkdtempSync, writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const base = (process.argv[2] ?? 'http://127.0.0.1:8765').replace(/\/$/, '');
if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(base)) {
  throw new Error('Use the synthetic loopback preview, never a live tenant.');
}
const email = process.argv[3];
const widths = [1440, 900, 600, 390, 320];
const output = 'out/layout';
const executable = [
  process.env.BROWSER,
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  '/usr/bin/microsoft-edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
].find(path => path && existsSync(path));
if (!executable) throw new Error('Set BROWSER to an Edge or Chrome executable.');

const sleep = ms => new Promise(done => setTimeout(done, ms));
const port = 9300 + Math.floor(Math.random() * 500);
const browser = spawn(executable, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--hide-scrollbars',
  `--remote-debugging-port=${port}`,
  `--user-data-dir=${mkdtempSync(join(tmpdir(), 'azbrief-layout-'))}`, 'about:blank',
], {stdio: 'ignore'});

let target;
for (let attempt = 0; attempt < 60 && !target; attempt += 1) {
  await sleep(200);
  try {
    const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    target = targets.find(item => item.type === 'page');
  } catch { /* the browser is still starting */ }
}
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(done => socket.addEventListener('open', done));
const waiting = new Map();
let problems = [];
let nextId = 0;
socket.addEventListener('message', event => {
  const message = JSON.parse(event.data);
  if (waiting.has(message.id)) {
    waiting.get(message.id)(message.result ?? {error: message.error});
    waiting.delete(message.id);
  } else if (message.method === 'Runtime.exceptionThrown') {
    problems.push(`script error: ${message.params.exceptionDetails.text}`);
  } else if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') {
    problems.push(`${message.params.entry.source}: ${message.params.entry.text}`);
  }
});
const send = (method, params = {}) => new Promise(done => {
  nextId += 1;
  waiting.set(nextId, done);
  socket.send(JSON.stringify({id: nextId, method, params}));
});
for (const domain of ['Page', 'Runtime', 'Log']) await send(`${domain}.enable`);

// 가로로 넘친 요소 가운데 스스로 스크롤하는 상자 안에 있는 것은 정상이다.
const inspect = `JSON.stringify((() => {
  const scrolls = node => {
    for (let box = node.parentElement; box; box = box.parentElement) {
      if (box !== document.documentElement && box !== document.body
          && getComputedStyle(box).overflowX !== 'visible') return true;
    }
    return false;
  };
  return {
    height: document.documentElement.scrollHeight,
    overflow: document.documentElement.scrollWidth > innerWidth,
    outside: [...document.querySelectorAll('body *')].filter(node => {
      const box = node.getBoundingClientRect();
      return box.width && box.right > innerWidth + 1 && !scrolls(node);
    }).slice(0, 5).map(node => node.tagName.toLowerCase() + '.' + node.className),
    undescribed: [...document.images].filter(image => !image.alt).map(image => image.src),
    lost: [...document.querySelectorAll('a[href^="#"]:not([data-section])')]  // scripts handle those
      .map(link => link.hash.slice(1))
      .filter(name => !document.getElementById(name)),
  };
})())`;

const listing = await (await fetch(`${base}/api/archive/analyses?limit=20`)).json();
const articles = new Map(listing.items.map(item => [item.update_id, item.archive_id]));
const pages = [
  ['archive', `${base}/archive`],
  ...[...articles].map(([update, id]) => [`article-${update}`, `${base}/archive/${id}`]),
  ['admin', `${base}/admin`],
  ...(email ? [['email', pathToFileURL(resolve(email)).href]] : []),
];

mkdirSync(output, {recursive: true});
let failed = 0;
for (const [name, url] of pages) {
  for (const width of widths) {
    problems = [];
    await send('Emulation.setDeviceMetricsOverride', {
      width, height: 900, deviceScaleFactor: 1, mobile: width < 600,
    });
    await send('Page.navigate', {url});
    await sleep(1200);
    const reply = await send('Runtime.evaluate', {expression: inspect, returnByValue: true});
    const page = JSON.parse(reply.result.value);
    if (page.overflow) problems.push('the page scrolls sideways');
    if (page.outside.length) problems.push(`outside the page: ${page.outside.join(', ')}`);
    if (page.undescribed.length) problems.push(`images without alt: ${page.undescribed.length}`);
    if (page.lost.length) problems.push(`links without a target: ${page.lost.join(', ')}`);
    const shot = await send('Page.captureScreenshot', {
      format: 'png', captureBeyondViewport: true,
      clip: {x: 0, y: 0, width, height: Math.min(page.height, 8000), scale: 1},
    });
    writeFileSync(join(output, `${name}-${width}.png`), Buffer.from(shot.data, 'base64'));
    console.log(`${problems.length ? 'FAIL' : 'ok  '} ${name} ${width}px`);
    for (const problem of new Set(problems)) console.log(`       ${problem}`);
    failed += problems.length ? 1 : 0;
  }
}
await send('Browser.close');
browser.kill();
console.log(failed ? `${failed} layouts failed` : `${pages.length * widths.length} layouts passed`);
process.exit(failed ? 1 : 0);
