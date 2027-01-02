// Runs in the page's own world. Tells the guard when the page itself puts text on the clipboard.
// It never reports text from a field or box the person has typed into.
(() => {
  const NAME = 'kinsign-guard-copy';
  const Event_ = window.CustomEvent;
  const dispatch = window.dispatchEvent.bind(window);
  const listen = window.addEventListener.bind(window);
  const unlisten = window.removeEventListener.bind(window);
  const typed = new WeakSet();

  listen('input', (event) => {
    if (!event.isTrusted) return;
    const target = event.composedPath()[0];
    if (target) typed.add(target);
  }, true);

  function report(text) {
    if (typeof text === 'string' && text) {
      dispatch(new Event_(NAME, { detail: text.slice(0, 2000) }));
    }
  }

  function wasTyped(node) {
    for (; node; node = node.parentNode) if (typed.has(node)) return true;
    return false;
  }

  function selectedText() {
    const active = document.activeElement;
    if (active && (active.tagName === 'TEXTAREA' || active.tagName === 'INPUT')) {
      if (active.type === 'password' || typed.has(active)) return '';
      // A box the page filled itself (the usual "copy" button trick).
      return String(active.value).slice(active.selectionStart || 0, active.selectionEnd || 0);
    }
    const selection = document.getSelection();
    if (!selection || wasTyped(selection.anchorNode)) return '';
    return selection.toString();
  }

  const clipboard = window.Clipboard && window.Clipboard.prototype;
  if (clipboard && clipboard.writeText) {
    const writeText = clipboard.writeText;
    clipboard.writeText = function (text) {
      try { report(String(text)); } catch (_) { /* never break the page */ }
      return writeText.apply(this, arguments);
    };
  }

  const execCommand = Document.prototype.execCommand;
  Document.prototype.execCommand = function (command) {
    if (String(command).toLowerCase() !== 'copy') return execCommand.apply(this, arguments);
    let text = '';
    let replaced = '';
    const grab = (event) => {
      if (event.defaultPrevented && event.clipboardData) {
        replaced = event.clipboardData.getData('text/plain');
      }
    };
    try { text = selectedText(); } catch (_) { /* ignore */ }
    listen('copy', grab);
    try {
      return execCommand.apply(this, arguments);
    } finally {
      unlisten('copy', grab);
      report(replaced || text);
    }
  };
})();
