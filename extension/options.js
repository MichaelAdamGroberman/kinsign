const $ = (id) => document.getElementById(id);

function siteName(line) {
  const text = line.trim().toLowerCase();
  if (!text) return '';
  try {
    return new URL(text.includes('://') ? text : `http://${text}`).hostname.replace(/^www\./, '');
  } catch (_) {
    return '';
  }
}

async function showState() {
  const answer = await chrome.runtime.sendMessage({ type: 'status' });
  $('state').textContent = answer && answer.ok ? 'The guard is on and can reach the helper.'
    : answer && answer.why === 'token' ? 'The guard is off. The pairing code does not match.'
      : 'The guard is off. It cannot reach the helper. Check that the helper is running.';
}

chrome.storage.local.get({ port: 8377, token: '', trusted: [] }).then((saved) => {
  $('token').value = saved.token;
  $('port').value = saved.port;
  $('trusted').value = saved.trusted.join('\n');
  showState();
});

$('form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const trusted = [...new Set($('trusted').value.split('\n').map(siteName).filter(Boolean))].slice(0, 200);
  await chrome.storage.local.set({ token: $('token').value.trim(), port: Number($('port').value), trusted });
  $('trusted').value = trusted.join('\n');
  await showState();
  $('state').textContent = `Saved. ${$('state').textContent}`;
});
