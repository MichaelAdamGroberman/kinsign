// Reads what can be seen on the page. It never reads the value of any input, textarea or
// editable box: those elements are skipped whole.
(() => {
  const guard = globalThis.kinsignGuard;
  const MAX_TEXT = 20000;
  const MAX_LINKS = 200;
  const SKIP = new Set(['HEAD', 'SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'INPUT', 'TEXTAREA',
    'SELECT', 'OPTION', 'DATALIST', 'IFRAME', 'KINSIGN-GUARD']);

  // Known webmail sites: where an opened message and its sender sit.
  const WEBMAIL = {
    'mail.google.com': { body: '.a3s', sender: '.gD[email]', attr: 'email' },
    'outlook.live.com': { body: '[aria-label="Message body"]', sender: '', attr: '' },
    'outlook.office.com': { body: '[aria-label="Message body"]', sender: '', attr: '' },
    'outlook.office365.com': { body: '[aria-label="Message body"]', sender: '', attr: '' },
  };

  const editable = (el) => el.isContentEditable || el.getAttribute('role') === 'textbox';

  function visibleText(root, max) {
    if (document.designMode === 'on') return '';
    const parts = [];
    let length = 0;
    const push = (s) => { parts.push(s); length += s.length; };
    const walk = (node, hidden) => {
      if (length > max * 1.5) return;
      if (node.nodeType === Node.TEXT_NODE) {
        if (!hidden) push(node.nodeValue.replace(/\s+/g, ' '));
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;
      if (SKIP.has(node.tagName.toUpperCase()) || editable(node)) return;
      if (node.tagName === 'BR') { push('\n'); return; }
      const style = getComputedStyle(node);
      if (style.display === 'none' || style.opacity === '0') return;
      const block = !/^(inline|contents)/.test(style.display);
      const unseen = style.visibility !== 'visible';
      // Buttons and other inline boxes stand apart on screen even with no space between them.
      const edge = block ? '\n' : /^inline-/.test(style.display) ? ' ' : '';
      if (edge) push(edge);
      const children = node.shadowRoot ? node.shadowRoot.childNodes : node.childNodes;
      for (const child of children) walk(child, unseen);
      if (edge) push(edge);
    };
    if (root) {
      // A root that sits inside an editable area is the person's own writing.
      for (let el = root; el; el = el.parentElement) if (editable(el)) return '';
      walk(root, false);
    }
    return parts.join('').replace(/[ \t]*\n\s*/g, '\n').replace(/ {2,}/g, ' ').trim().slice(0, max);
  }

  function fieldKind(el) {
    if (!el || (el.tagName !== 'INPUT' && el.tagName !== 'TEXTAREA')) return '';
    const type = (el.getAttribute('type') || 'text').toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'checkbox', 'radio', 'file', 'image', 'range',
      'color', 'search'].includes(type)) return '';
    const auto = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (type === 'password') return 'password';
    if (/\bcc-(number|csc|exp)/.test(auto)) return 'card';
    if (auto.includes('one-time-code')) return 'code';
    const label = el.labels && el.labels[0] ? el.labels[0].textContent : '';
    const words = [el.getAttribute('name'), el.id, el.getAttribute('aria-label'),
      el.getAttribute('placeholder'), label].join(' ').toLowerCase().replace(/[_-]+/g, ' ');
    if (/passw|\bpin\b/.test(words)) return 'password';
    if (/card ?(number|num|no\b)|cardnumber|cc ?num|\bcvv|\bcvc|credit card|debit card/.test(words)) return 'card';
    if (/\bssn\b|social security|national insurance/.test(words)) return 'ssn';
    if (/\biban\b|routing|sort ?code|account ?(number|num|no\b)|bank account/.test(words)) return 'bank';
    if (/\botp\b|one ?time|verification ?code|security ?code|\b2fa\b|auth(entication)? ?code/.test(words)) return 'code';
    return '';
  }

  const shown = (el) => el.checkVisibility({ visibilityProperty: true, opacityProperty: true });

  function fields() {
    const kinds = new Set();
    for (const el of document.querySelectorAll('input, textarea')) {
      const kind = fieldKind(el);
      if (kind && shown(el)) kinds.add(kind);
    }
    return [...kinds];
  }

  function links(roots) {
    const found = new Map();
    for (const root of roots) {
      for (const a of root.querySelectorAll('a[href], area[href]')) {
        if (found.size >= MAX_LINKS) break;
        const href = String(a.href);
        if (!/^https?:/i.test(href) || href.length > 2000 || found.has(href) || a.isContentEditable) continue;
        const image = a.querySelector('img[alt]');
        const text = visibleText(a, 200) || a.getAttribute('aria-label') || (image && image.alt) || a.alt || '';
        found.set(href, { href, text: String(text).slice(0, 200) });
      }
    }
    return [...found.values()];
  }

  // The page address without its query or fragment, which can carry what was typed into a form.
  const address = () => (location.origin + location.pathname).slice(0, 2000);

  function base() {
    return { url: address(), title: document.title.slice(0, 300), fields: fields() };
  }

  function pageFacts() {
    return { ...base(), text: visibleText(document.documentElement, MAX_TEXT), mail: false,
      links: links([document]) };
  }

  // Returns null when there is no mail view on this page.
  function mailFacts() {
    const known = WEBMAIL[location.hostname];
    const selector = known ? `[data-kinsign-mail], ${known.body}` : '[data-kinsign-mail]';
    const bodies = [...document.querySelectorAll(selector)].filter(shown);
    if (!known && !bodies.length) return null;
    const senders = [...document.querySelectorAll(
      known && known.sender ? `[data-kinsign-sender], ${known.sender}` : '[data-kinsign-sender]')];
    const last = senders[senders.length - 1];
    let sender = '';
    if (last) {
      sender = (last.getAttribute('data-kinsign-sender') || (known && known.attr && last.getAttribute(known.attr)) || '').trim();
      if (!sender.includes('@')) sender = visibleText(last, 320);
    }
    return { ...base(), mail: true, sender: sender.slice(0, 320),
      text: bodies.map((b) => visibleText(b, MAX_TEXT)).join('\n\n').slice(0, MAX_TEXT),
      links: links(bodies) };
  }

  // What to send: the mail view on webmail; on a page that only marks itself as mail, both the
  // message and the whole page, so that the mark can never hide anything from the check.
  function snapshots() {
    const mail = mailFacts();
    if (!mail) return [pageFacts()];
    return WEBMAIL[location.hostname] ? [mail] : [pageFacts(), mail];
  }

  guard.collect = { snapshots, fieldKind, address };
})();
