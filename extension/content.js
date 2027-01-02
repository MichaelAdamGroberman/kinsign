// Watches the page and steps in at the moment of action. The rules live in the local helper.
(() => {
  const guard = globalThis.kinsignGuard;
  if (!guard || !/^https?:$/.test(location.protocol)) return;
  const { collect, ui } = guard;

  const GAP_MS = 2000;
  const SETTLE_MS = 500;
  // Only clipboard text that looks like a command ever leaves the page.
  const COMMAND = /\b(powershell|pwsh|cmd(\.exe)?\s+\/[a-z]|mshta|iex|invoke-expression|invoke-webrequest|iwr|irm|osascript|certutil|bitsadmin|rundll32|regsvr32|msiexec|wscript|cscript|conhost|schtasks|curl|wget|base64\s+(-d|--decode)|(ba|z)?sh\s+-c)\b|\|\s*(sudo\s+)?(ba|z)?sh\b/i;

  const risky = new Map();
  let signature = '';
  let lastHref = location.href;
  let lastCheck = 0;
  let timer = null;
  let barClosed = '';
  let command = null;
  let asking = false;

  async function send(message) {
    try { return await chrome.runtime.sendMessage(message); } catch (_) { return null; }
  }

  const RANK = { none: 0, warn: 1, stop: 2 };

  async function ask(trigger, extra) {
    const replies = [];
    for (const facts of collect.snapshots()) {
      replies.push(await send({ type: 'check', facts: { trigger, ...facts, ...extra } }));
    }
    const good = replies.filter((r) => r && r.ok);
    if (!good.length) return null;
    good.sort((a, b) => RANK[b.result.level] - RANK[a.result.level]);
    const result = { ...good[0].result };
    const signs = new Map();
    const links = new Map();
    for (const { result: r } of good) {
      for (const s of r.signs) if (!signs.has(s.code)) signs.set(s.code, s);
      for (const l of r.links) if (!links.has(l.href) || l.level === 'stop') links.set(l.href, l);
    }
    result.signs = [...signs.values()].slice(0, 6);
    result.links = [...links.values()];
    return { result, kept: good[0].kept };
  }

  const keep = () => send({ type: 'keep' });
  const leavePage = () => send({ type: 'leave' });

  function stopPage(result, onKeep) {
    ui.showStop({
      headline: result.headline || 'This page shows signs of a scam.',
      signs: result.signs,
      advice: result.advice,
      leaveLabel: 'Leave this page',
      keepLabel: 'Keep going anyway',
      onLeave: leavePage,
      onKeep,
    });
  }

  function warnPage(result) {
    const key = `${collect.address()}|${result.headline}`;
    if (key === barClosed) return;
    ui.showBar({
      headline: result.headline || 'Take care on this page.',
      signs: result.signs,
      advice: result.advice,
      onClose: () => { barClosed = key; },
    });
  }

  async function checkPage() {
    timer = null;
    const snapshot = JSON.stringify(collect.snapshots()).replace(/\d+/g, '0');
    if (snapshot === signature) return;
    signature = snapshot;
    lastCheck = Date.now();
    const href = location.href;
    const answer = await ask('load');
    if (!answer) { signature = ''; return; }
    if (href !== location.href) return;
    const { result, kept } = answer;
    risky.clear();
    for (const link of result.links) risky.set(link.href, { link, advice: result.advice });
    if (result.level === 'stop' && !kept) {
      if (!['page', 'copy'].includes(ui.stopKind())) stopPage(result, keep);
    } else if (result.level !== 'none') {
      warnPage(result);
    } else {
      ui.closeBar();
    }
    // Some pages copy first and show the instructions afterwards.
    if (command) checkCopy();
  }

  function schedule() {
    if (timer) return;
    timer = setTimeout(checkPage, Math.max(SETTLE_MS, lastCheck + GAP_MS - Date.now()));
  }

  async function checkField(target) {
    const kind = collect.fieldKind(target);
    if (!kind || asking) return;
    asking = true;
    const answer = await ask('field', { field: kind });
    asking = false;
    if (!answer || answer.kept || answer.result.level !== 'stop') return;
    target.blur();
    if (!['page', 'copy'].includes(ui.stopKind())) {
      stopPage(answer.result, () => { keep().then(() => target.focus()); });
    }
  }

  async function checkCopy() {
    if (!command || Date.now() - command.at > 120000) { command = null; return; }
    const copied = command.text;
    const answer = await ask('copy', { copied });
    if (!answer || answer.result.level === 'none' || !command || command.text !== copied) return;
    command = null;
    const result = answer.result;
    if (result.level === 'warn') { warnPage(result); return; }
    ui.showStop({
      kind: 'copy',
      headline: result.headline || 'This page copied a command to your computer.',
      where: 'Do not paste what was just copied.',
      signs: result.signs,
      advice: result.advice,
      leaveLabel: 'Leave this page',
      keepLabel: 'Keep going anyway',
      onLeave: leavePage,
    });
  }

  // The pop-up's "what would be sent" button asks for the same facts a page check sends.
  chrome.runtime.onMessage.addListener((message, sender, reply) => {
    if (sender.id === chrome.runtime.id && message.type === 'facts') {
      reply(collect.snapshots().map((facts) => ({ trigger: 'load', ...facts })));
    }
    return false;
  });

  guard.onCopy = (text) => {
    if (!COMMAND.test(text)) return;
    command = { text: text.slice(0, 2000), at: Date.now() };
    setTimeout(checkCopy, 150);
  };

  guard.onClick = (event) => {
    if (!event.isTrusted || (event.type === 'auxclick' && event.button !== 1)) return;
    const anchor = event.composedPath().find((n) => n && (n.tagName === 'A' || n.tagName === 'AREA') && n.href);
    const found = anchor && risky.get(String(anchor.href));
    if (!found) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    const href = String(anchor.href);
    const newTab = anchor.target === '_blank' || event.type === 'auxclick' || event.ctrlKey || event.metaKey || event.shiftKey;
    let host = href;
    try { host = new URL(href).hostname; } catch (_) { /* keep the whole address */ }
    const close = () => { ui.closeStop(); anchor.focus(); };
    ui.showStop({
      kind: 'link',
      headline: found.link.level === 'stop' ? 'Stop. Do not open this link yet.' : 'Take care with this link.',
      where: `This link goes to: ${host}`,
      signs: found.link.signs,
      advice: found.advice,
      leaveLabel: 'Do not open it',
      keepLabel: 'Open it anyway',
      onLeave: close,
      onKeep: () => send({ type: 'open', href, newTab }),
      escapeLeaves: true,
    });
  };

  window.addEventListener('focusin', (event) => {
    const target = event.composedPath()[0];
    if (!ui.owns(event.target)) checkField(target);
  }, true);

  const urlMoved = () => {
    if (location.href === lastHref) return;
    lastHref = location.href;
    signature = '';
    barClosed = '';
    command = null;
    risky.clear();
    ui.closeBar();
    schedule();
  };
  setInterval(urlMoved, 500);
  window.addEventListener('popstate', urlMoved);
  window.addEventListener('hashchange', urlMoved);

  new MutationObserver((changes) => {
    if (changes.every((c) => c.target.nodeName === 'KINSIGN-GUARD' ||
        [...c.addedNodes, ...c.removedNodes].some((n) => n.nodeName === 'KINSIGN-GUARD'))) return;
    schedule();
  }).observe(document.documentElement, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ['style', 'class', 'hidden', 'open', 'href'],
  });

  if (guard.copied) guard.onCopy(guard.copied);
  checkPage().then(() => {
    if (document.activeElement) checkField(document.activeElement);
  });
})();
