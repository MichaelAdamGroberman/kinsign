const $ = (id) => document.getElementById(id);

function add(tag, text, parent = $('found')) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  parent.appendChild(node);
  return node;
}

let tabId = null;

function preview(answer) {
  const box = $('sent');
  box.replaceChildren();
  if (!answer || !answer.ok) {
    add('p', answer && answer.why === 'page'
      ? 'The guard does not read this page, so there is nothing to send.'
      : 'The helper could not answer. Check that it is running.', box);
    return;
  }
  add('h2', answer.gemini ? 'Gemini is on. For some pages this is what is sent to Google.'
    : 'Gemini is off. Nothing is sent anywhere.', box);
  for (const part of answer.parts) {
    const fields = Array.isArray(part.private_fields) ? part.private_fields : [];
    add('p', `Address: ${part.address || 'none'}`, box);
    add('p', `Page title: ${part.title || 'none'}`, box);
    add('p', `Is this an email message: ${part.is_email_message ? 'yes' : 'no'}`, box);
    add('p', `Kinds of private boxes on the page: ${fields.join(', ') || 'none'}`, box);
    add('p', 'Words from the page:', box);
    const words = add('p', part.visible_words || 'none', box);
    words.className = 'words';
    words.tabIndex = 0;
  }
}

$('preview').addEventListener('click', async () => {
  $('preview').disabled = true;
  preview(await chrome.runtime.sendMessage({ type: 'preview', tabId }));
  $('preview').disabled = false;
});

async function show() {
  const status = await chrome.runtime.sendMessage({ type: 'status' });
  if (!status || !status.ok) {
    $('state').textContent = 'The guard is off';
    add('p', status && status.why === 'token'
      ? 'The pairing code does not match. Open Settings and paste it again.'
      : 'It cannot reach the helper. Start the helper on this computer.');
    return;
  }
  $('state').textContent = 'The guard is on';
  const on = (value) => (value ? 'on' : 'off');
  $('messages').textContent = `Messages watching: ${on(status.messages)}`;
  $('watching').textContent = `Mail watching: ${on(status.mail)}. Screen reading: ${on(status.screen)}.`;
  $('watching').hidden = false;
  $('messages').hidden = false;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  tabId = tab && tab.id;
  $('preview').hidden = false;
  const key = `tab:${tabId}`;
  const found = (await chrome.storage.session.get(key))[key];
  if (!found || found.off) {
    add('p', 'This tab has not been checked.');
  } else if (found.level === 'none') {
    add('p', found.links ? 'Some links on this page look risky. The guard will stop you before they open.'
      : 'No common scam signs were found on this tab. That is not a promise. Still take care.');
  } else {
    add('h2', found.headline);
    const signs = add('ul');
    for (const sign of found.signs) add('li', sign.text, signs);
    for (const line of found.advice) add('p', line);
  }
}

$('settings').addEventListener('click', () => chrome.runtime.openOptionsPage());
show();
