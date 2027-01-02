// Talks to the helper on this computer, and to nothing else.
const DEFAULTS = { port: 8377, token: '', trusted: [] };
const DAY = 24 * 60 * 60 * 1000;
const MAX_SEEN = 5000;

chrome.storage.local.setAccessLevel({ accessLevel: 'TRUSTED_CONTEXTS' });

async function settings() {
  return chrome.storage.local.get(DEFAULTS);
}

async function helper(path, body) {
  const { port, token } = await settings();
  const number = Number(port);
  if (!Number.isInteger(number) || number < 1 || number > 65535) return { ok: false, why: 'port' };
  try {
    const response = await fetch(`http://127.0.0.1:${number}${path}`, {
      method: body ? 'POST' : 'GET',
      headers: { 'X-Kinsign-Guard': String(token), ...(body && { 'Content-Type': 'application/json' }) },
      body: body ? JSON.stringify(body) : undefined,
      cache: 'no-store',
      credentials: 'omit',
      redirect: 'error',
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 403) return { ok: false, why: 'token' };
    if (!response.ok) return { ok: false, why: 'error' };
    return { ok: true, data: await response.json() };
  } catch (_) {
    return { ok: false, why: 'unreachable' };
  }
}

// One change to stored data at a time.
let queue = Promise.resolve();
function inTurn(job) {
  const next = queue.then(job);
  queue = next.catch(() => {});
  return next;
}

// A site counts as new until a day after it was first seen.
function firstVisit(host) {
  return inTurn(async () => {
    const { seen = {} } = await chrome.storage.local.get('seen');
    const now = Date.now();
    if (seen[host] !== undefined) return now - seen[host] < DAY;
    const names = Object.keys(seen);
    if (names.length >= MAX_SEEN) {
      names.sort((a, b) => seen[a] - seen[b]);
      for (const name of names.slice(0, MAX_SEEN / 10)) delete seen[name];
    }
    seen[host] = now;
    await chrome.storage.local.set({ seen });
    return true;
  });
}

async function badge(tabId, text) {
  try {
    await chrome.action.setBadgeBackgroundColor({ tabId, color: text === '!' ? '#a4161a' : '#55504a' });
    await chrome.action.setBadgeText({ tabId, text });
    await chrome.action.setTitle({ tabId, title: text === 'off'
      ? 'Kinsign Guard is off: it cannot reach the helper' : 'Kinsign Guard' });
  } catch (_) { /* the tab has gone */ }
}

const list = (value) => (Array.isArray(value) ? value : []);
const clean = (data) => ({
  level: ['stop', 'warn'].includes(data.level) ? data.level : 'none',
  headline: String(data.headline || ''),
  domain: String(data.domain || ''),
  signs: list(data.signs),
  advice: list(data.advice).map(String),
  links: list(data.links).filter((l) => l && typeof l.href === 'string'),
});

const hostOf = (url) => { try { return new URL(url).hostname; } catch (_) { return ''; } };
const keptKey = (tabId) => `kept:${tabId}`;

// What the helper would hand to Gemini for the page in a tab. Asked only from the pop-up.
async function preview(tabId) {
  let pages;
  try {
    pages = await chrome.tabs.sendMessage(tabId, { type: 'facts' });
  } catch (_) {
    return { ok: false, why: 'page' };
  }
  const { trusted } = await settings();
  const parts = [];
  let gemini = false;
  for (const facts of list(pages)) {
    facts.trusted = list(trusted).slice(0, 200);
    facts.first_visit = await firstVisit(hostOf(facts.url));
    const answer = await helper('/guard/preview', facts);
    if (!answer.ok) return answer;
    gemini = Boolean(answer.data.gemini);
    parts.push(answer.data.would_send || {});
  }
  return parts.length ? { ok: true, gemini, parts } : { ok: false, why: 'page' };
}

async function check(message, sender) {
  const tabId = sender.tab.id;
  const host = hostOf(sender.tab.url || sender.url);
  const facts = { ...message.facts };
  const { trusted } = await settings();
  facts.trusted = list(trusted).slice(0, 200);
  facts.first_visit = await firstVisit(hostOf(facts.url));
  const answer = await helper('/guard/check', facts);
  const load = facts.trigger === 'load';
  if (!answer.ok) {
    await badge(tabId, 'off');
    await chrome.storage.session.set({ [`tab:${tabId}`]: { off: answer.why } });
    return { ok: false };
  }
  const result = clean(answer.data);
  if (result.level !== 'none') await badge(tabId, '!');
  else if (load) await badge(tabId, '');
  if (load || result.level !== 'none') {
    const { level, headline, signs, advice } = result;
    await chrome.storage.session.set({ [`tab:${tabId}`]: { host, level, headline, signs, advice, links: result.links.length } });
  }
  const key = keptKey(tabId);
  const kept = list((await chrome.storage.session.get(key))[key]).includes(host);
  return { ok: true, result, kept };
}

async function handle(message, sender) {
  if (message.type === 'status') {
    const answer = await helper('/guard/status');
    return answer.ok
      ? { ok: true, gemini: Boolean(answer.data.gemini), messages: Boolean(answer.data.messages) } : answer;
  }
  // Only the extension's own pages may ask for a preview, never a content script.
  if (message.type === 'preview') {
    return sender.url && sender.url.startsWith(chrome.runtime.getURL('')) ? preview(message.tabId) : { ok: false };
  }
  if (!sender.tab) return { ok: false };
  const tabId = sender.tab.id;
  if (message.type === 'check') return check(message, sender);
  if (message.type === 'keep') {
    const key = keptKey(tabId);
    await inTurn(async () => {
      const hosts = list((await chrome.storage.session.get(key))[key]);
      await chrome.storage.session.set({ [key]: [...new Set([...hosts, hostOf(sender.tab.url || sender.url)])] });
    });
    return { ok: true };
  }
  if (message.type === 'leave') {
    await chrome.tabs.update(tabId, { url: chrome.runtime.getURL('left.html') });
    return { ok: true };
  }
  if (message.type === 'open' && /^https?:\/\//i.test(message.href)) {
    if (message.newTab) await chrome.tabs.create({ url: message.href, openerTabId: tabId });
    else await chrome.tabs.update(tabId, { url: message.href });
    return { ok: true };
  }
  return { ok: false };
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return false;
  handle(message, sender).then(reply, () => reply({ ok: false }));
  return true;
});

chrome.tabs.onRemoved.addListener((tabId) => {
  chrome.storage.session.remove([keptKey(tabId), `tab:${tabId}`]);
});

chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  if (reason === 'install' && !(await settings()).token) chrome.runtime.openOptionsPage();
});
