(function () {
  const forms = document.querySelectorAll('form.scan-form');
  if (!forms.length || !window.fetch || !window.TextDecoder) return;  // plain form post still works

  const STEP_GAP = 330;  // ms per step, so a fast analysis is still readable
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  forms.forEach(form => form.addEventListener('submit', e => {
    e.preventDefault();
    scan(form);
  }));

  async function scan(form) {
    const btn = form.querySelector('button[type=submit]');
    btn.disabled = true;
    const ui = openPanel();
    const queue = [];
    let draining = null;

    function show(event) {
      queue.push(event);
      if (!draining) draining = drain();
    }

    async function drain() {
      while (queue.length) {
        const event = queue.shift();
        ui.add(event);
        await sleep(STEP_GAP);
      }
      draining = null;
    }

    function stop(message) {
      Promise.resolve(draining).then(() => {
        ui.fail(message);
        btn.disabled = false;
      });
    }

    let res;
    try {
      res = await fetch(form.action + '?stream=1', { method: 'POST', body: new FormData(form) });
    } catch (err) {
      return stop('Could not reach the server. Check your connection and try again.');
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        let nl;
        while ((nl = buffer.indexOf('\n')) >= 0) {
          const line = buffer.slice(0, nl).trim();
          buffer = buffer.slice(nl + 1);
          if (!line) continue;

          const event = JSON.parse(line);
          if (event.type === 'ping') continue;
          if (event.type === 'error') return stop(event.message);
          if (event.type === 'done') {
            show({ type: 'step', text: 'Report ready' });
            while (draining) await draining;
            await sleep(450);
            document.open();
            document.write(event.html);
            document.close();
            window.scrollTo(0, 0);
            return;
          }
          show(event);
        }
      }
      stop('The connection closed before the report was ready. Please try again.');
    } catch (err) {
      stop('Something went wrong while reading the results. Please try again.');
    }
  }

  function openPanel() {
    const overlay = document.createElement('div');
    overlay.className = 'scan-overlay';
    overlay.innerHTML =
      '<div class="scan-card" role="status" aria-live="polite">' +
      '<h3>Analysing your resume</h3>' +
      '<ol class="scan-steps"></ol>' +
      '</div>';
    document.body.appendChild(overlay);

    const list = overlay.querySelector('.scan-steps');
    let waiting = null;  // a long step still spinning, e.g. "Writing your feedback"
    let timer = null;

    function startWaiting(li) {
      waiting = li;
      const clock = document.createElement('small');
      li.appendChild(clock);
      const start = Date.now();
      timer = setInterval(() => {
        clock.textContent = Math.round((Date.now() - start) / 1000) + 's';
      }, 1000);
    }

    function finishWaiting(state) {
      clearInterval(timer);  // the last count stays on screen
      if (waiting) waiting.classList.replace('running', state);
      waiting = timer = null;
    }

    function row(className, text) {
      const li = document.createElement('li');
      li.className = className;
      const label = document.createElement('span');
      label.textContent = text;
      li.appendChild(label);
      list.appendChild(li);
      li.scrollIntoView({ block: 'nearest' });
      return li;
    }

    return {
      add(event) {
        finishWaiting('done');
        if (event.type === 'section') {
          const li = row('section running', 'Analysing ' + event.text);
          const badge = document.createElement('b');
          const tone = event.score >= 75 ? 'good' : event.score >= 50 ? 'ok' : 'bad';
          badge.className = 'badge ' + tone;
          badge.textContent = event.present === false ? 'missing' : event.score + '/100';
          setTimeout(() => {
            li.appendChild(badge);
            li.classList.replace('running', 'done');
          }, STEP_GAP * 0.6);
        } else if (event.running) {
          startWaiting(row('running', event.text));
        } else {
          row('done', event.text);
        }
      },

      fail(message) {
        finishWaiting('error');
        row('error', message);
        const close = document.createElement('button');
        close.type = 'button';
        close.className = 'btn';
        close.textContent = 'Close';
        close.onclick = () => overlay.remove();
        overlay.querySelector('.scan-card').appendChild(close);
      },
    };
  }
})();
