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
    if (!response.ok) throw new Error(await errorMessage(response, `请求失败（${response.status}）`));
    return response.json().catch(() => ({}));
  }

  window.GifWeb = { errorMessage, postJson };
})();
