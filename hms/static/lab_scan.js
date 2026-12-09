// Sample Dispatch / Acceptance: scanning a sample label (the scanner types the number and Enter) ticks that sample.
(function () {
  const box = document.querySelector('[data-scan-pick]');
  if (!box) return;
  const msg = document.getElementById('scan-msg');
  box.focus();
  box.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Enter') return;
    ev.preventDefault();
    const no = box.value.trim().toUpperCase();
    box.value = '';
    if (!no) return;
    const cb = [...document.querySelectorAll('input[data-sample-no]')].find(c => c.dataset.sampleNo.toUpperCase() === no);
    if (!cb) { msg.textContent = `${no} is not in this list.`; msg.className = 'small danger-text'; return; }
    cb.checked = true;
    const row = cb.closest('tr');
    row.classList.add('scanned');
    row.scrollIntoView({ block: 'nearest' });
    const n = document.querySelectorAll('input[data-sample-no]:checked').length;
    msg.textContent = `${no} ticked · ${n} ticked in all.`;
    msg.className = 'small';
  });
})();
