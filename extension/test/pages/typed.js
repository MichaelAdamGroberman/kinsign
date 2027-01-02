// Sample only: buttons that copy typed text, to show the guard does not pick it up.
const on = (id, run) => document.getElementById(id).addEventListener('click', run);
on('copypw', () => navigator.clipboard.writeText(document.getElementById('pw').value).catch(() => {}));
on('copyarea', () => { document.getElementById('area').select(); document.execCommand('copy'); });
on('more', () => { document.getElementById('echo').textContent = 'More text shown.'; });
