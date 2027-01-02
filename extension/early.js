// Listens before the page's own scripts can, and hands events on once the rest of the guard is ready.
(() => {
  const guard = (globalThis.kinsignGuard = { onClick: null, onCopy: null, ui: null, copied: '' });
  const pointer = (event) => {
    if (guard.ui && guard.ui.handle(event)) return;
    if (guard.onClick) guard.onClick(event);
  };
  window.addEventListener('click', pointer, true);
  window.addEventListener('auxclick', pointer, true);
  const keys = (event) => { if (guard.ui) guard.ui.handle(event); };
  window.addEventListener('keydown', keys, true);
  window.addEventListener('keyup', keys, true);
  window.addEventListener('kinsign-guard-copy', (event) => {
    if (typeof event.detail !== 'string') return;
    if (guard.onCopy) guard.onCopy(event.detail);
    else guard.copied = event.detail;
  }, true);
})();
