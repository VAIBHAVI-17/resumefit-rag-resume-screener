(function () {
  const tracker = document.getElementById('tracker');
  const boxes = [...document.querySelectorAll('input.fix')];
  const base = Number(tracker.dataset.base);
  const readyAt = Number(tracker.dataset.ready);
  const banner = document.getElementById('ready-banner');
  const alreadyReady = !banner.classList.contains('hidden');

  document.getElementById('total').textContent = boxes.length;

  function update() {
    const done = boxes.filter(b => b.checked);
    const gained = done.reduce((sum, b) => sum + Number(b.dataset.gain), 0);
    const projected = Math.min(100, Math.round(base + gained));

    document.getElementById('proj').textContent = projected;
    document.getElementById('done').textContent = done.length;
    document.getElementById('proj-fill').style.width = projected + '%';
    boxes.forEach(b => b.closest('li').classList.toggle('done', b.checked));

    const fixed = projected >= readyAt || (boxes.length && done.length === boxes.length);
    banner.classList.toggle('hidden', !(fixed || alreadyReady));
    if (fixed && !alreadyReady) {
      document.getElementById('ready-note').textContent =
        `Projected score ${projected}/100. Upload the updated resume below to confirm it, then go apply!`;
    }
  }

  boxes.forEach(b => b.addEventListener('change', update));

  document.querySelectorAll('button.copy').forEach(btn => {
    btn.addEventListener('click', () => {
      navigator.clipboard.writeText(btn.dataset.text);
      btn.textContent = 'copied';
      setTimeout(() => (btn.textContent = 'copy'), 1200);
    });
  });

  // Re-scan: grey out the button, jump to the top and show a spinner there.
  // The form is sent with fetch and the new page is swapped into this one,
  // so no extra history entry is made and Back always goes to the home page.
  const rescan = document.querySelector('form.rescan');
  const rescanBtn = rescan.querySelector('.btn');
  const status = document.getElementById('rescan-status');

  rescan.addEventListener('submit', async e => {
    e.preventDefault();
    rescanBtn.disabled = true;
    status.classList.remove('hidden');
    window.scrollTo({ top: 0, behavior: 'smooth' });

    try {
      const res = await fetch(rescan.action, { method: 'POST', body: new FormData(rescan) });
      const html = await res.text();
      // bad file etc. -> server redirects home with an error message
      if (res.redirected) history.replaceState(null, '', res.url);
      document.open();
      document.write(html);
      document.close();
      window.scrollTo(0, 0);
    } catch {
      rescanBtn.disabled = false;
      status.classList.add('hidden');
      alert('Could not reach the server. Please try again.');
    }
  });

  // coming back here via the Back button shouldn't leave it stuck in "loading"
  window.addEventListener('pageshow', e => {
    if (!e.persisted) return;
    rescanBtn.disabled = false;
    status.classList.add('hidden');
  });

  update();
})();
