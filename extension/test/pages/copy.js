// Sample only: puts a harmless command on the clipboard, then shows instructions.
document.getElementById('go').addEventListener('click', () => {
  navigator.clipboard.writeText('powershell -w hidden -c "echo demo"').catch(() => {});
  document.getElementById('steps').textContent = 'Press Windows + R, paste, then press Enter.';
});
