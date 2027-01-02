// Sample only: a page that tries to eat every click and key press before anything else sees it.
for (const type of ['click', 'keydown', 'keyup', 'mousedown', 'pointerdown']) {
  window.addEventListener(type, (event) => { event.preventDefault(); event.stopImmediatePropagation(); }, true);
}
