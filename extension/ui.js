// The stop screen and the warning bar. Both live in a closed shadow root in the browser's top
// layer, so the page's styles and scripts cannot restyle or press them.
(() => {
  const guard = globalThis.kinsignGuard;
  const WAIT_SECONDS = 5;

  const CSS = `
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
    .back, .bar { font: 400 20px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif;
      color: #141414; text-align: left; letter-spacing: normal; }
    .back { position: fixed; inset: 0; background: #1b1210; display: flex; align-items: center;
      justify-content: center; padding: 16px; }
    .card { background: #fff; border-radius: 14px; border-top: 14px solid #a4161a; width: 100%;
      max-width: 700px; max-height: 100%; display: flex; flex-direction: column; overflow: hidden; }
    .body { overflow-y: auto; padding: 26px 36px 20px; min-height: 0; }
    .brand { font-size: 17px; font-weight: 700; color: #a4161a; margin-bottom: 8px; }
    h1 { font-size: 32px; line-height: 1.25; font-weight: 800; }
    h2 { font-size: 21px; font-weight: 700; margin-top: 22px; }
    ul { list-style: disc; padding-left: 26px; margin-top: 6px; }
    li { margin-top: 10px; overflow-wrap: anywhere; }
    .quote { display: block; margin-top: 6px; padding: 6px 12px; background: #f3f1ee;
      border-left: 5px solid #8a8580; font-size: 18px; }
    .where { margin-top: 14px; overflow-wrap: anywhere; }
    .actions { display: flex; flex-wrap: wrap; gap: 14px; padding: 18px 36px 24px;
      border-top: 2px solid #ddd8d2; }
    button { font: inherit; font-weight: 700; min-height: 58px; padding: 12px 24px; border-radius: 10px;
      cursor: pointer; border: 3px solid #141414; background: #fff; color: #141414; }
    button.primary { flex: 1 1 260px; background: #0a4d8c; border-color: #0a4d8c; color: #fff; font-size: 23px; }
    button.primary:hover { background: #073a6b; }
    button:disabled { cursor: default; color: #5c5853; border-color: #a9a49e; background: #f3f1ee; }
    button:focus-visible, .body:focus-visible { outline: 5px solid #ffb000; outline-offset: 2px; }
    .body:focus-visible { outline-offset: -5px; }
    .bar { position: fixed; top: 0; left: 0; right: 0; max-height: 50vh; overflow-y: auto;
      background: #fff1c2; border-bottom: 6px solid #8a5a00; padding: 16px 24px; display: flex;
      gap: 20px; align-items: flex-start; flex-wrap: wrap; }
    .bar .words { flex: 1 1 420px; min-width: 0; }
    .bar .brand { color: #6b4600; margin-bottom: 2px; }
    .bar strong { display: block; font-size: 24px; line-height: 1.3; }
    .bar ul { margin-top: 2px; }
    .bar li { margin-top: 4px; }
    .bar p { margin-top: 8px; font-weight: 600; }
    @media (max-width: 520px) {
      .body { padding: 18px 20px; }
      .actions { padding: 14px 16px 16px; gap: 10px; }
      h1 { font-size: 27px; }
      button { flex: 1 1 100%; min-height: 52px; padding: 8px 10px; font-size: 18px; }
      button.primary { flex-basis: 100%; }
      .bar { flex-direction: column; flex-wrap: nowrap; align-items: stretch; max-height: 75vh;
        overflow: hidden; gap: 12px; padding: 14px 18px; }
      .bar .words { flex: 0 1 auto; min-height: 0; overflow-y: auto; }
      .bar button { flex: none; }
    }
    @media (prefers-reduced-motion: no-preference) {
      .card { animation: rise 160ms ease-out; }
      @keyframes rise { from { transform: translateY(10px); opacity: 0; } to { transform: none; opacity: 1; } }
    }
  `;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = String(text);
    return node;
  }

  function makeHost(kind) {
    const host = document.createElement('kinsign-guard');
    host.setAttribute('data-kind', kind);
    host.setAttribute('popover', 'manual');
    const style = (name, value) => host.style.setProperty(name, value, 'important');
    style('all', 'initial');
    style('display', 'block');
    style('position', 'fixed');
    style('top', '0');
    style('left', '0');
    style('width', '100%');
    style('height', kind === 'stop' ? '100%' : 'auto');
    style('z-index', '2147483647');
    style('visibility', 'visible');
    style('opacity', '1');
    const root = host.attachShadow({ mode: 'closed' });
    const sheet = new CSSStyleSheet();
    sheet.replaceSync(CSS);
    root.adoptedStyleSheets = [sheet];
    return { host, root };
  }

  function attach(host) {
    if (!host.isConnected) document.documentElement.appendChild(host);
    try { if (!host.matches(':popover-open')) host.showPopover(); } catch (_) { /* z-index still applies */ }
  }

  function signList(signs, limit) {
    const list = el('ul');
    for (const sign of (signs || []).slice(0, limit)) {
      const item = el('li', '', (sign.source === 'gemini' ? 'Noticed by Gemini, an AI service: ' : '') + (sign.text || ''));
      if (sign.quote) item.appendChild(el('span', 'quote', `\u201c${String(sign.quote).slice(0, 220)}\u201d`));
      list.appendChild(item);
    }
    return list;
  }

  let stop = null;
  let bar = null;
  const actions_ = new WeakMap();

  // The guard's clicks and keys are taken at the window, before any listener of the page, so a
  // page cannot swallow them. Returns true when the event was the guard's own.
  function handle(event) {
    const open = [stop, bar].find((part) => part && part.host === event.target);
    if (!open) return false;
    event.stopImmediatePropagation();
    if (!event.isTrusted) return true;
    const { root } = open;
    const run = (button) => {
      const action = button && !button.disabled && actions_.get(button);
      if (action) action();
    };
    if (event.type === 'click') {
      event.preventDefault();
      const at = event.detail ? root.elementFromPoint(event.clientX, event.clientY) : root.activeElement;
      run(at && at.closest('button'));
    } else if (event.key === 'Enter' || event.key === ' ') {
      const button = root.activeElement;
      if (button && button.tagName === 'BUTTON') {
        event.preventDefault();
        if (event.type === 'keydown' && !event.repeat) run(button);
      }
    } else if (event.type === 'keydown' && open.key) {
      open.key(event);
    }
    return true;
  }

  // options: { kind, headline, where, signs, advice, leaveLabel, keepLabel, onLeave, onKeep, escapeLeaves }
  function showStop(options) {
    closeStop();
    closeBar();
    const { host, root } = makeHost('stop');
    const back = el('div', 'back');
    const card = el('div', 'card');
    card.setAttribute('role', 'alertdialog');
    card.setAttribute('aria-modal', 'true');
    card.setAttribute('aria-labelledby', 'kg-title');
    card.setAttribute('aria-describedby', 'kg-body');
    const body = el('div', 'body');
    body.id = 'kg-body';
    body.tabIndex = 0;
    body.appendChild(el('p', 'brand', 'Kinsign Guard stopped this'));
    const title = el('h1', '', options.headline);
    title.id = 'kg-title';
    body.appendChild(title);
    if (options.where) body.appendChild(el('p', 'where', options.where));
    if (options.signs && options.signs.length) {
      body.appendChild(el('h2', '', 'What we noticed'));
      body.appendChild(signList(options.signs, 6));
    }
    if (options.advice && options.advice.length) {
      body.appendChild(el('h2', '', 'What to do'));
      const list = el('ul');
      for (const line of options.advice.slice(0, 4)) list.appendChild(el('li', '', line));
      body.appendChild(list);
    }

    const actions = el('div', 'actions');
    const leave = el('button', 'primary', options.leaveLabel);
    leave.type = 'button';
    const keep = el('button', '');
    keep.type = 'button';
    keep.disabled = true;
    let left = WAIT_SECONDS;
    const count = () => {
      keep.disabled = left > 0;
      keep.textContent = left > 0 ? `${options.keepLabel} (wait ${left})` : options.keepLabel;
    };
    count();
    const timer = setInterval(() => {
      left -= 1;
      count();
      if (left <= 0) clearInterval(timer);
    }, 1000);

    actions_.set(leave, () => options.onLeave());
    actions_.set(keep, () => {
      if (left > 0) return;
      closeStop();
      if (options.onKeep) options.onKeep();
    });
    const key = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (options.escapeLeaves) options.onLeave();
      } else if (event.key === 'Tab') {
        const order = [body, leave, keep].filter((n) => !n.disabled);
        const at = order.indexOf(root.activeElement);
        const next = at < 0 ? 0 : (at + (event.shiftKey ? order.length - 1 : 1)) % order.length;
        event.preventDefault();
        order[next].focus();
      }
    };

    actions.append(leave, keep);
    card.append(body, actions);
    back.appendChild(card);
    root.appendChild(back);

    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
    const wasInert = document.body ? document.body.inert : false;
    if (document.body) document.body.inert = true;
    attach(host);
    leave.focus({ preventScroll: true });

    // Put the screen back if the page takes it away.
    const watch = new MutationObserver(() => {
      if (!host.isConnected) { attach(host); leave.focus({ preventScroll: true }); }
    });
    watch.observe(document.documentElement, { childList: true, subtree: true });

    stop = { host, root, key, kind: options.kind || 'page', close() {
      clearInterval(timer);
      watch.disconnect();
      if (document.body) document.body.inert = wasInert;
      host.remove();
    } };
  }

  function closeStop() {
    if (stop) { const s = stop; stop = null; s.close(); }
  }

  // options: { headline, signs, advice, onClose }
  function showBar(options) {
    if (stop) return;
    closeBar();
    const { host, root } = makeHost('bar');
    const box = el('div', 'bar');
    box.setAttribute('role', 'alert');
    const words = el('div', 'words');
    words.appendChild(el('p', 'brand', 'Kinsign Guard warning'));
    words.appendChild(el('strong', '', options.headline));
    if (options.signs && options.signs.length) words.appendChild(signList(options.signs.map((s) => ({ ...s, quote: '' })), 3));
    if (options.advice && options.advice[0]) words.appendChild(el('p', '', options.advice[0]));
    const close = el('button', '', 'Close this warning');
    close.type = 'button';
    actions_.set(close, () => {
      closeBar();
      if (options.onClose) options.onClose();
    });
    box.append(words, close);
    root.appendChild(box);
    attach(host);
    bar = { host, root };
  }

  function closeBar() {
    if (bar) { bar.host.remove(); bar = null; }
  }

  guard.ui = { showStop, showBar, closeStop, closeBar, handle, stopKind: () => (stop ? stop.kind : ''), owns: (node) => Boolean(stop && node === stop.host) };
})();
