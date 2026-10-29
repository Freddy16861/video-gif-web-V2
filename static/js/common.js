/* Helpers shared by every page. */
(function () {
  'use strict';

  // Parse a failed fetch Response into a readable message (the API replies {"error": "..."}).
  async function errorMessage(response, fallback) {
    try {
      const text = await response.text();
      try {
        const data = JSON.parse(text);
        if (data && data.error) return data.error;
      } catch (_) { /* not JSON */ }
      if (text && text.length < 300 && !text.trim().startsWith('<')) return text;
    } catch (_) { /* ignore */ }
    return fallback;
  }

  async function postJson(url, body, method = 'POST') {
    const response = await fetch(url, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) throw new Error(await errorMessage(response, I18n.t('err.request', { status: response.status })));
    return response.json().catch(() => ({}));
  }

  function toast(message, type = 'info', duration = 3200) {
    const host = document.getElementById('toast');
    if (!host) return;
    const node = document.createElement('div');
    node.className = `toast ${type}`;
    node.textContent = message;
    host.appendChild(node);
    setTimeout(() => {
      node.style.opacity = '0';
      node.style.transform = 'translateY(8px)';
      setTimeout(() => node.remove(), 260);
    }, duration);
  }

  window.GifWeb = { errorMessage, postJson, toast };

  // ---- theme toggle (auto -> follows system until the user picks one) ----
  const root = document.documentElement;
  document.querySelectorAll('[data-theme-toggle]').forEach((themeBtn) => {
    themeBtn.addEventListener('click', () => {
      const current = root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      const next = current === 'dark' ? 'light' : 'dark';
      root.dataset.theme = next;
      try { localStorage.setItem('gifweb-theme', next); } catch (_) { /* private mode */ }
    });
  });

  // ---- service status text ----
  const status = document.getElementById('health-pill');
  if (status) {
    let online = true;
    const render = () => {
      status.className = online ? 'service-status online' : 'service-status';
      status.textContent = I18n.t(online ? 'health.online' : 'health.offline');
    };
    const check = async () => {
      try {
        const res = await fetch('/healthz', { cache: 'no-store' });
        online = res.ok;
      } catch (_) {
        online = false;
      }
      render();
    };
    render();
    I18n.onLanguageChange(render);
    setInterval(check, 15000);
  }

  // ---- preferences panel (header button toggles the settings card next to the main card) ----
  const settingsBtn = document.getElementById('settingsButton');
  const settingsPanel = document.getElementById('settingsPanel');
  if (settingsBtn && settingsPanel) {
    const setOpen = (open) => {
      settingsPanel.hidden = !open;
      settingsBtn.setAttribute('aria-expanded', String(open));
      settingsBtn.classList.toggle('is-open', open);
    };
    settingsBtn.addEventListener('click', () => setOpen(settingsPanel.hidden));
    const close = document.getElementById('closeSettings');
    if (close) close.addEventListener('click', () => { setOpen(false); settingsBtn.focus(); });
  }
})();
