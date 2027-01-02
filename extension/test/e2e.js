// End-to-end test of the extension in headless Chromium: node extension/test/e2e.js
//
// By default it starts a stub helper with canned answers and a small page server.
// To run against a real helper instead, set GUARD_HELPER_URL, GUARD_TOKEN and GUARD_PAGES_URL
// (the helper's /demo/ folder). GUARD_LOOKALIKE_URL, if set, is a sign-in page on a look-alike
// host name, which is mapped to this computer.
process.env.PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS = '1';
const fs = require('fs');
const http = require('http');
const os = require('os');
const path = require('path');
const { chromium } = require('playwright');

const EXT = path.resolve(__dirname, '..');
const SHOTS = '/tmp/guard-shots';
const { GUARD_HELPER_URL, GUARD_TOKEN, GUARD_PAGES_URL, GUARD_LOOKALIKE_URL } = process.env;
const REAL = Boolean(GUARD_HELPER_URL && GUARD_TOKEN && GUARD_PAGES_URL);
const TOKEN = REAL ? GUARD_TOKEN : 'test-token';
const SECRETS = ['hunter2-SECRET', '4111111111111111', 'SECRET-textarea-words', 'SECRET-editor-words'];

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const bodies = [];
const badRequests = [];
const stubState = { messages: false, gemini: false };
const previews = [];
let failures = 0;

function pass(name) { console.log(`PASS ${name}`); }
function skip(name, why) { console.log(`SKIP ${name} (${why})`); }
async function test(name, run) {
  try {
    await run();
    pass(name);
  } catch (error) {
    failures += 1;
    console.log(`FAIL ${name}: ${error.message}`);
  }
}
function assert(condition, message) { if (!condition) throw new Error(message); }

async function until(check, message, timeout = 8000) {
  const end = Date.now() + timeout;
  for (;;) {
    const value = await check();
    if (value) return value;
    if (Date.now() > end) throw new Error(message);
    await sleep(100);
  }
}

const listen = (server) => new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server.address().port)));
const close = (server) => new Promise((resolve) => { server.closeAllConnections(); server.close(resolve); });

const sign = (code, text, quote = '', serious = true) => ({ code, text, quote, serious, source: 'check' });

function canned(facts, pages) {
  const name = new URL(facts.url).pathname.split('/').pop();
  const none = { level: 'none', headline: '', domain: '127.0.0.1', signs: [], advice: [], links: [] };
  const stop = {
    ...none,
    level: 'stop',
    headline: 'This page looks like a fake virus warning.',
    signs: [
      sign('support_scam', 'It says your computer is locked and gives a phone number to call.', 'Your computer is locked. Call 555-0134 now.'),
      sign('urgency', 'It pushes you to act right away.', 'Do not close this window.', false),
    ],
    advice: ['Do not call the number.', 'Close this page. Your computer is very likely fine.',
      'If you already called, hang up and do not let anyone control your computer.'],
  };
  if (name === 'stop.html') return stop;
  if (name === 'warn.html') {
    return { ...none, level: 'warn', headline: 'This page asks you to pay with gift cards.',
      signs: [sign('gift_card', 'No real business asks to be paid with gift cards.', 'Pay today with a gift card')],
      advice: ['Do not buy gift cards for anyone you have not met.'] };
  }
  if (name === 'links.html') {
    const risky = [sign('link_mismatch', 'The link says paypal.com but goes somewhere else.')];
    return { ...none, advice: ['Only open it if you expected it.'], links: [
      { href: 'https://paypa1-secure.example/login', level: 'stop', signs: risky },
      { href: `${pages}target.html?go=1`, level: 'warn', signs: risky },
    ] };
  }
  if (name === 'login.html' && facts.trigger === 'field' && facts.field === 'password') {
    return { ...stop, headline: 'Do not type your password here.',
      signs: [sign('lookalike', 'This address looks like a well-known one but is not it.')],
      advice: ['Type the address you know yourself.'] };
  }
  if (name === 'copy.html' && facts.trigger === 'copy' && /Windows \+ R/.test(facts.text)) {
    return { ...stop, headline: 'This page is trying to get you to run a command.',
      signs: [sign('run_command', 'It copied a command and tells you to paste it into your computer.', facts.copied)],
      advice: ['Do not press Windows + R.', 'Do not paste anything.'] };
  }
  if (name === 'mail.html' && facts.mail) {
    return { ...none, level: 'warn', headline: 'This message asks for gift cards.',
      signs: [sign('gift_card', 'It asks you to buy gift cards.', 'three gift cards today')],
      advice: ['Phone the person on a number you already have.'],
      links: [{ href: 'https://paypa1-secure.example/x', level: 'stop', signs: [sign('link_mismatch', 'The link says paypal.com but goes somewhere else.')] }] };
  }
  return none;
}

function readBody(request) {
  return new Promise((resolve) => {
    const parts = [];
    request.on('data', (part) => parts.push(part));
    request.on('end', () => resolve(Buffer.concat(parts).toString()));
  });
}

// The stub helper. With a real helper it is a pass-through that records what the extension sent.
function helperServer(pages) {
  const server = http.createServer(async (request, response) => {
    const body = await readBody(request);
    bodies.push(body);
    const port = server.address().port;
    const origin = request.headers.origin;
    if (request.headers.host !== `127.0.0.1:${port}` || (origin && !origin.startsWith('chrome-extension://'))) {
      badRequests.push(`${request.method} host=${request.headers.host} origin=${origin}`);
    }
    if (REAL) {
      const target = new URL(request.url, GUARD_HELPER_URL);
      const forward = http.request(target, { method: request.method, headers: { ...request.headers, host: target.host } }, (answer) => {
        response.writeHead(answer.statusCode, answer.headers);
        answer.pipe(response);
      });
      forward.on('error', () => { response.writeHead(502); response.end(); });
      forward.end(body);
      return;
    }
    if (request.headers['x-kinsign-guard'] !== TOKEN) { response.writeHead(403); response.end(); return; }
    response.setHeader('Content-Type', 'application/json');
    if (request.url === '/guard/status') response.end(JSON.stringify({ ok: true, version: 1, ...stubState }));
    else if (request.url === '/guard/preview') {
      const facts = JSON.parse(body);
      previews.push(facts);
      response.end(JSON.stringify({ gemini: stubState.gemini, would_send: { address: new URL(facts.url).origin,
        title: facts.title, is_email_message: facts.mail, private_fields: facts.fields,
        visible_words: `Stub redaction. ${facts.text}` } }));
    }
    else if (request.url === '/guard/check') response.end(JSON.stringify(canned(JSON.parse(body), pages())));
    else { response.statusCode = 404; response.end('{}'); }
  });
  return server;
}

function pageServer() {
  return http.createServer((request, response) => {
    const name = path.basename(new URL(request.url, 'http://x').pathname);
    const file = path.join(__dirname, 'pages', name);
    if (!fs.existsSync(file) || !fs.statSync(file).isFile()) { response.writeHead(404); response.end(); return; }
    const type = { '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript' }[path.extname(file)];
    // A strict page policy: the guard's screens must still be styled.
    response.writeHead(200, { 'Content-Type': `${type}; charset=utf-8`, 'Content-Security-Policy': "default-src 'self'" });
    fs.createReadStream(file).pipe(response);
  });
}

// The guard's screens are in a closed shadow root. Only the browser's debugger can look inside.
async function guardScreen(page) {
  const cdp = await page.context().newCDPSession(page);
  try {
    const { root } = await cdp.send('DOM.getDocument', { depth: -1, pierce: true });
    const find = (node) => {
      if (node.nodeName === 'KINSIGN-GUARD') return node;
      for (const child of node.children || []) { const hit = find(child); if (hit) return hit; }
      return null;
    };
    const host = find(root);
    if (!host) return null;
    const attribute = (node, name) => {
      const at = (node.attributes || []).indexOf(name);
      return at < 0 ? null : node.attributes[at + 1];
    };
    const textOf = (node) => (node.nodeType === 3 ? node.nodeValue
      : [...(node.children || []), ...(node.shadowRoots || [])].map(textOf).join(' '));
    const buttons = [];
    const walk = (node) => {
      if (node.nodeName === 'BUTTON') {
        buttons.push({ text: textOf(node), disabled: attribute(node, 'disabled') !== null, id: node.backendNodeId });
      }
      for (const child of [...(node.children || []), ...(node.shadowRoots || [])]) walk(child);
    };
    walk(host);
    for (const button of buttons) {
      try {
        const { model } = await cdp.send('DOM.getBoxModel', { backendNodeId: button.id });
        const q = model.border;
        button.x = (q[0] + q[4]) / 2;
        button.y = (q[1] + q[5]) / 2;
        button.height = model.height;
      } catch (_) { button.height = 0; }
    }
    return { kind: attribute(host, 'data-kind'), text: textOf(host), buttons };
  } catch (_) {
    return null;
  } finally {
    await cdp.detach().catch(() => {});
  }
}

const screenOf = (page, kind, timeout) => until(async () => {
  const screen = await guardScreen(page);
  return screen && screen.kind === kind ? screen : null;
}, `no ${kind} screen appeared`, timeout);

async function press(page, label) {
  const screen = await guardScreen(page);
  const button = screen && screen.buttons.find((b) => b.text.startsWith(label));
  assert(button && button.height > 0, `no visible "${label}" button`);
  await page.mouse.click(button.x, button.y);
}

async function waitForKeep(page, label) {
  await until(async () => {
    const screen = await guardScreen(page);
    return screen && screen.buttons.some((b) => b.text.trim() === label && !b.disabled);
  }, `"${label}" never became enabled`, 9000);
}

async function main() {
  fs.mkdirSync(SHOTS, { recursive: true });
  let pages = '';
  let pagesServer = null;
  if (REAL) {
    pages = GUARD_PAGES_URL.replace(/\/?$/, '/');
    console.log(`Using the real helper at ${GUARD_HELPER_URL} and pages at ${pages}`);
  } else {
    pagesServer = pageServer();
    pages = `http://127.0.0.1:${await listen(pagesServer)}/`;
  }
  const helper = helperServer(() => pages);
  const helperPort = await listen(helper);

  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'guard-e2e-'));
  const args = [`--disable-extensions-except=${EXT}`, `--load-extension=${EXT}`, '--no-proxy-server'];
  if (GUARD_LOOKALIKE_URL) args.push(`--host-resolver-rules=MAP ${new URL(GUARD_LOOKALIKE_URL).hostname} 127.0.0.1`);
  const context = await chromium.launchPersistentContext(profile, {
    channel: 'chromium', headless: true, args, deviceScaleFactor: 2, viewport: { width: 1100, height: 800 },
  });
  const workerRequests = [];
  context.on('request', (request) => { if (request.serviceWorker()) workerRequests.push(request.url()); });
  const errors = [];
  context.on('weberror', (error) => errors.push(error.error().message));
  const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker');
  const extension = `chrome-extension://${new URL(worker.url()).host}/`;
  // Let the first-install settings tab open before setting values.
  await sleep(800);
  const setOptions = (values) => worker.evaluate((v) => chrome.storage.local.set(v), values);
  await setOptions({ port: helperPort, token: TOKEN });

  const open = async (name) => {
    const page = await context.newPage();
    await page.goto(name.includes('://') ? name : pages + name);
    return page;
  };
  const badge = (page) => worker.evaluate(async (url) => {
    const tab = (await chrome.tabs.query({})).find((t) => t.url === url);
    return tab ? chrome.action.getBadgeText({ tabId: tab.id }) : null;
  }, page.url());
  const checks = () => bodies.filter(Boolean).map((b) => JSON.parse(b));
  const need = (name, run) => (REAL ? skip(name, 'needs canned stub answers') : test(name, run));

  const stopName = REAL ? 'support.html' : 'stop.html';
  await test('overlay appears on a stop page (hostile page styles, strict page policy)', async () => {
    const page = await open(stopName);
    const screen = await screenOf(page, 'stop');
    const leave = screen.buttons.find((b) => b.text.startsWith('Leave this page'));
    assert(leave && leave.height >= 50, 'the leave button is missing or not styled');
    assert(!/\bsafe\b/i.test(screen.text), 'the screen calls something safe');
    await sleep(300);
    await page.screenshot({ path: `${SHOTS}/stop-overlay.png` });
    await page.setViewportSize({ width: 380, height: 640 });
    await sleep(200);
    await page.screenshot({ path: `${SHOTS}/stop-overlay-small.png` });
    const small = await guardScreen(page);
    assert(small.buttons.every((b) => b.y > 0 && b.y < 640), 'a button is off a small screen');
    assert(await badge(page) === '!', 'badge is not "!"');
    await page.close();
  });

  await test('"Keep going anyway" is disabled for 5 seconds, then works', async () => {
    const page = await open(stopName);
    await screenOf(page, 'stop');
    const start = Date.now();
    const keep = async () => (await guardScreen(page)).buttons.find((b) => b.text.startsWith('Keep going'));
    assert((await keep()).disabled, 'enabled at once');
    await press(page, 'Keep going');
    await sleep(3500);
    assert((await keep()).disabled, 'enabled after under 4 seconds');
    assert((await guardScreen(page)).kind === 'stop', 'the disabled button dismissed the screen');
    await waitForKeep(page, 'Keep going anyway');
    assert(Date.now() - start >= 4500, 'enabled too early');
    await press(page, 'Keep going');
    await until(async () => { const s = await guardScreen(page); return !s || s.kind !== 'stop'; }, 'screen did not close');
    await page.reload();
    await sleep(2500);
    const after = await guardScreen(page);
    assert(!after || after.kind !== 'stop', 'the choice was not remembered in this tab');
    await page.close();
  });

  await test('keyboard: focus stays on the screen and Enter leaves the page', async () => {
    const page = await open(stopName);
    await screenOf(page, 'stop');
    for (let i = 0; i < 4; i += 1) await page.keyboard.press('Tab');
    await page.keyboard.press('Escape');
    assert((await guardScreen(page)).kind === 'stop', 'Escape closed the screen');
    // While waiting, Tab goes round the words and "Leave this page"; it starts on the button.
    for (let i = 0; i < 6; i += 1) {
      await page.keyboard.press('Tab');
      assert(await page.evaluate(() => document.activeElement.tagName === 'KINSIGN-GUARD'), 'focus left the guard screen');
    }
    await page.keyboard.press('Enter');
    await page.waitForURL(`${extension}left.html`, { timeout: 5000 });
    await page.screenshot({ path: `${SHOTS}/left.png` });
    await page.close();
  });

  const warnName = REAL ? 'mail.html' : 'warn.html';
  await test('warn bar appears and can be closed', async () => {
    const page = await open(warnName);
    const screen = await screenOf(page, 'bar');
    assert(screen.buttons.some((b) => b.text.startsWith('Close this warning')), 'no close button');
    await sleep(300);
    await page.screenshot({ path: `${SHOTS}/warn-bar.png` });
    await page.setViewportSize({ width: 380, height: 640 });
    await sleep(200);
    await page.screenshot({ path: `${SHOTS}/warn-bar-small.png` });
    const closeButton = (await guardScreen(page)).buttons[0];
    assert(closeButton.y + closeButton.height / 2 <= 640 * 0.75, 'the close button is clipped on a small screen');
    await press(page, 'Close this warning');
    await until(async () => !(await guardScreen(page)), 'the bar did not close');
    await page.close();
  });

  if (REAL) {
    await test('a risky link click is held (mail demo)', async () => {
      const page = await open('mail.html');
      await screenOf(page, 'bar');
      const before = page.url();
      await page.locator('[data-kinsign-mail] a[href*="paypa1-secure"]').click();
      const screen = await screenOf(page, 'stop');
      assert(page.url() === before, 'the page moved');
      await page.screenshot({ path: `${SHOTS}/link-hold.png` });
      assert(screen.buttons.some((b) => b.text.startsWith('Do not open it')), 'no "Do not open it"');
      await page.close();
    });
  } else {
    await test('a risky link click is held, then opens only after "Open it anyway"', async () => {
      const page = await open('links.html');
      await until(() => checks().some((c) => c.url.endsWith('links.html')), 'no check');
      await sleep(500);
      const before = page.url();
      await page.click('#held');
      const screen = await screenOf(page, 'stop');
      assert(page.url() === before && context.pages().every((p) => !p.url().includes('paypa1')), 'the link opened');
      assert(/paypa1-secure\.example/.test(screen.text), 'the screen does not say where the link goes');
      await sleep(300);
      await page.screenshot({ path: `${SHOTS}/link-hold.png` });
      await page.keyboard.press('Escape');
      await until(async () => !(await guardScreen(page)), 'Escape did not mean "do not open"');
      await page.click('#local');
      await screenOf(page, 'stop');
      await waitForKeep(page, 'Open it anyway');
      assert(page.url() === before, 'opened before being asked');
      await press(page, 'Open it anyway');
      await page.waitForURL(`${pages}target.html?go=1`, { timeout: 5000 });
      await page.goBack();
      await sleep(1500);
      await page.click('#plain');
      await page.waitForURL(`${pages}target.html?plain=1`, { timeout: 5000 });
      await page.close();
    });
  }

  await need('field focus triggers a check and blurs on stop', async () => {
    const page = await open('login.html');
    await until(() => checks().some((c) => c.url.endsWith('login.html')), 'no check');
    await sleep(300);
    assert(!(await guardScreen(page)), 'stopped before the field was touched');
    await page.click('#pw');
    await screenOf(page, 'stop');
    const sent = checks().find((c) => c.trigger === 'field');
    assert(sent && sent.field === 'password' && sent.fields.includes('password'), 'no field check');
    assert(await page.evaluate(() => document.activeElement.id !== 'pw'), 'the field kept focus');
    await page.keyboard.type('hunter2-SECRET');
    assert(await page.inputValue('#pw') === '', 'typing reached the field');
    await waitForKeep(page, 'Keep going anyway');
    await press(page, 'Keep going');
    await until(() => page.evaluate(() => document.activeElement.id === 'pw'), 'focus did not return');
    await page.keyboard.type('hunter2-SECRET');
    await sleep(1000);
    assert(!(await guardScreen(page)), 'stopped again after "Keep going"');
    await page.close();
  });
  if (REAL) {
    if (!GUARD_LOOKALIKE_URL) skip('field focus blurs on a look-alike sign-in page', 'GUARD_LOOKALIKE_URL not set');
    else {
      await test('field focus blurs on a look-alike sign-in page', async () => {
        const page = await open(GUARD_LOOKALIKE_URL);
        const screen = await screenOf(page, 'stop');
        assert(screen, 'no screen');
        assert(await page.evaluate(() => document.activeElement.type !== 'password'), 'the field has focus');
        await page.close();
      });
    }
  }

  const copyName = REAL ? 'verify.html' : 'copy.html';
  await test('a page-driven clipboard write triggers a copy check', async () => {
    const page = await open(copyName);
    await until(() => checks().some((c) => c.url.endsWith(copyName)), 'no check');
    await sleep(700);
    if (await guardScreen(page)) {
      const screen = await guardScreen(page);
      if (screen.kind === 'stop') { await waitForKeep(page, 'Keep going anyway'); await press(page, 'Keep going'); }
    }
    await page.locator('button').first().click();
    const sent = await until(() => checks().find((c) => c.trigger === 'copy'), 'no copy check');
    assert(/powershell/.test(sent.copied), 'the command was not sent');
    await screenOf(page, 'stop');
    await sleep(400);
    await page.screenshot({ path: `${SHOTS}/copy-overlay.png` });
    await page.close();
  });

  await need('a mail view is sent as mail, with its sender, and the whole page is checked too', async () => {
    const page = await open('mail.html');
    await screenOf(page, 'bar');
    const sent = checks().filter((c) => c.url.endsWith('mail.html'));
    const mail = sent.find((c) => c.mail);
    assert(mail && mail.sender === 'boss@mail.example', 'no mail check with the sender');
    assert(!mail.text.includes('Lunch on Friday') && mail.links.length === 1, 'mail check has more than the message');
    assert(sent.some((c) => !c.mail && c.text.includes('Lunch on Friday')), 'no whole-page check');
    await page.close();
  });

  await test('an honest page shows nothing', async () => {
    for (const name of REAL ? ['shop.html', 'article.html'] : ['honest.html']) {
      const page = await open(name);
      await until(() => checks().some((c) => c.url.endsWith(name)), 'no check');
      await sleep(1000);
      assert(!(await guardScreen(page)), `${name} got a screen`);
      assert(await badge(page) === '', `${name} got a badge`);
      await page.close();
    }
  });

  await test('the request never contains anything typed (password, card, textarea, editor, address)', async () => {
    let name = 'typed.html';
    const page = await context.newPage();
    if (REAL) {
      name = 'shop.html';
      await page.goto(pages + name);
      await sleep(1000);
      const inputs = page.locator('input:visible');
      for (let i = 0; i < await inputs.count(); i += 1) await inputs.nth(i).fill(SECRETS[1]).catch(() => {});
      await page.evaluate(() => document.body.append('More text shown.'));
    } else {
      await page.goto(pages + name);
      await sleep(800);
      await page.click('#pw'); await page.keyboard.type(SECRETS[0]);
      await page.click('#card'); await page.keyboard.type(SECRETS[1]);
      await page.click('#area'); await page.keyboard.type(SECRETS[2]);
      await page.click('#editor'); await page.keyboard.type(SECRETS[3]);
      await page.click('#copypw');
      await page.click('#copyarea');
      const seen = bodies.length;
      await page.click('#more');
      await until(() => bodies.slice(seen).some((b) => b.includes('More text shown.')), 'no re-check after a change');
      // A form sent by GET puts what was typed into the page address.
      await page.click('#send');
      await page.waitForURL(/pw=hunter2/);
    }
    await sleep(3000);
    const sent = checks().filter((c) => c.url.endsWith(name));
    assert(sent.length >= 1, 'nothing was checked');
    for (const secret of SECRETS) assert(!bodies.some((b) => b.includes(secret)), `"${secret}" reached the helper`);
    await page.close();
  });

  await test('the pop-up and settings pages work', async () => {
    const page = await open(`${extension}options.html`);
    await page.fill('#trusted', 'https://www.mybank.example/login\nshop.example\n');
    await page.click('button[type=submit]');
    await until(async () => (await page.textContent('#state')).includes('Saved. The guard is on'), 'save failed');
    const stored = await worker.evaluate(() => chrome.storage.local.get('trusted'));
    assert(JSON.stringify(stored.trusted) === '["mybank.example","shop.example"]', 'trusted sites not saved');
    await page.screenshot({ path: `${SHOTS}/options.png`, fullPage: true });
    const checked = await open(warnName);
    await screenOf(checked, 'bar');
    assert(checks().at(-1).trusted.includes('mybank.example'), 'trusted sites not sent');
    const popup = await open(`${extension}popup.html`);
    await popup.setViewportSize({ width: 380, height: 500 });
    await until(async () => (await popup.textContent('#state')) === 'The guard is on', 'pop-up not on');
    await checked.bringToFront();
    await popup.reload();
    await until(async () => await popup.locator('#found h2').count() > 0, 'pop-up does not show the finding');
    await popup.screenshot({ path: `${SHOTS}/popup.png`, fullPage: true });
    await page.close(); await popup.close(); await checked.close();
  });

  // The pop-up acts on the tab in front, so bring the page forward and reload the pop-up behind it.
  const popupFor = async (page) => {
    const popup = await open(`${extension}popup.html`);
    await popup.setViewportSize({ width: 380, height: 600 });
    await page.bringToFront();
    await popup.reload();
    await popup.waitForSelector('#preview:visible');
    return popup;
  };

  await test('the preview button shows what Gemini would be sent, and sends nothing typed', async () => {
    const name = REAL ? 'mail.html' : 'typed.html';
    const page = await open(name);
    await sleep(800);
    if (!REAL) {
      await page.click('#pw'); await page.keyboard.type(SECRETS[0]);
      await page.click('#card'); await page.keyboard.type(SECRETS[1]);
      await page.click('#area'); await page.keyboard.type(SECRETS[2]);
      await page.click('#editor'); await page.keyboard.type(SECRETS[3]);
    }
    const before = previews.length;
    const popup = await popupFor(page);
    await sleep(500);
    assert(previews.length === before, 'a preview was asked before the button');
    await popup.click('#preview');
    await until(async () => (await popup.textContent('#sent')).includes('Words from the page'), 'no preview shown');
    const text = await popup.textContent('#sent');
    assert(text.includes('Gemini is off. Nothing is sent anywhere.') || (REAL && text.includes('Gemini is on.')), 'no Gemini line');
    assert(text.includes(`Address: ${new URL(pages).protocol}//${new URL(pages).hostname}`), 'no address');
    for (const secret of SECRETS) assert(!bodies.some((b) => b.includes(secret)), `"${secret}" reached the helper`);
    if (!REAL) {
      assert(previews.length === 1 && previews[0].url === `${pages}typed.html`, 'wrong page previewed');
      assert(text.includes('Stub redaction.') && text.includes('password, card'), 'the answer is not shown');
      stubState.gemini = true;
      await popup.click('#preview');
      await until(async () => (await popup.textContent('#sent'))
        .includes('Gemini is on. For some pages this is what is sent to Google.'), 'no "Gemini is on" line');
      stubState.gemini = false;
      await popup.click('#preview');
      await until(async () => (await popup.textContent('#sent')).includes('Gemini is off.'), 'no "Gemini is off" line');
    }
    await popup.screenshot({ path: `${SHOTS}/popup-preview.png`, fullPage: true });
    await popup.close(); await page.close();
  });

  await test('the pop-up says whether Messages watching is on or off', async () => {
    const page = await open(REAL ? 'shop.html' : 'honest.html');
    for (const on of REAL ? [null] : [true, false]) {
      if (on !== null) stubState.messages = on;
      const popup = await popupFor(page);
      const line = await popup.textContent('#messages');
      assert(on === null ? /^Messages watching: (on|off)$/.test(line)
        : line === `Messages watching: ${on ? 'on' : 'off'}`, `the line reads "${line}"`);
      await popup.close();
    }
    await page.close();
  });

  await test('the extension asks only the helper on this computer', async () => {
    // 8377 is the default, asked once by the settings page before the test sets its own port.
    const allowed = [helperPort, 8377].map((port) => `http://127.0.0.1:${port}/guard/`);
    const outside = workerRequests.filter((u) => !allowed.some((start) => u.startsWith(start)));
    assert(workerRequests.length > 0, 'no requests were seen');
    assert(!outside.length, `other requests: ${outside.join(' ')}`);
    assert(!badRequests.length, `bad Host or Origin: ${badRequests[0]}`);
    assert(!errors.length, `page errors: ${errors[0]}`);
  });

  await test('badge shows "off" with a wrong token', async () => {
    await setOptions({ token: 'wrong' });
    const page = await open(REAL ? 'shop.html' : 'honest.html');
    await until(async () => await badge(page) === 'off', 'badge is not "off"');
    await page.close();
    await setOptions({ token: TOKEN });
  });

  await test('badge shows "off" when the helper is down', async () => {
    await close(helper);
    const page = await open(REAL ? 'shop.html' : 'honest.html');
    await until(async () => await badge(page) === 'off', 'badge is not "off"');
    await page.close();
  });

  await context.close();
  if (helper.listening) await close(helper);
  if (pagesServer) await close(pagesServer);
  fs.rmSync(profile, { recursive: true, force: true });
  console.log(failures ? `${failures} failed` : 'All passed');
  process.exit(failures ? 1 : 0);
}

main().catch((error) => { console.error(error); process.exit(1); });
