(function () {
  'use strict';
  const jobId = document.body.dataset.jobId;
  const { t } = I18n;
  const downloadLabels = { '.zip': 'status.download.zip', '.png': 'status.download.png', '.webp': 'status.download.webp', '.gif': 'status.download.gif' };
  const statusEl = document.getElementById('status');
  const messageEl = document.getElementById('message');
  const barEl = document.getElementById('bar');
  const downloadEl = document.getElementById('download');
  const errorEl = document.getElementById('error');
  const reviewLink = document.getElementById('review-link');
  const headline = document.getElementById('headline');
  const percentEl = document.getElementById('percent');
  const hintEl = document.getElementById('hint');
  const downloadLabel = document.getElementById('download-label');
  const cancelBtn = document.getElementById('cancel');
  const CANCELLABLE = new Set(['queued', 'running']);
  const KNOWN = new Set(['queued', 'running', 'finalizing', 'review', 'completed', 'failed', 'cancelled']);
  const phase = (status) => (KNOWN.has(status) ? status : 'running');

  function labelFor(url) {
    const name = (new URL(url, location.href).searchParams.get('filename') || '').toLowerCase();
    const ext = name.slice(name.lastIndexOf('.'));
    return t(downloadLabels[ext] || 'status.download.result');
  }

  function showError(text) {
    errorEl.style.display = 'block';
    errorEl.textContent = text;
  }

  async function poll() {
    try {
      const res = await fetch(`/status/${jobId}/data`);
      if (res.status === 404) {
        showError(t('status.missing'));
        clearInterval(timer);
        return;
      }
      if (!res.ok) throw new Error(t('status.fetch_failed'));
      const data = await res.json();
      statusEl.textContent = I18n.tOr(`job.status.${data.status}`, data.status);
      headline.textContent = t(`status.headline.${phase(data.status)}`);
      percentEl.textContent = `${data.progress || 0}%`;
      hintEl.textContent = t(`status.hint.${phase(data.status)}`);
      messageEl.textContent = data.message || '';
      barEl.style.width = `${data.progress || 0}%`;
      cancelBtn.style.display = CANCELLABLE.has(data.status) ? 'inline-flex' : 'none';

      if (data.status === 'review' && data.review_url) {
        clearInterval(timer);
        window.location.href = data.review_url;
        return;
      }
      if (data.status === 'completed' && data.download_url) {
        downloadEl.href = data.download_url;
        downloadLabel.textContent = labelFor(data.download_url);
        downloadEl.style.display = 'inline-flex';
        if (data.review_url) reviewLink.style.display = 'inline-flex';
        clearInterval(timer);
      }
      if (data.status === 'failed') {
        showError(data.error || t('status.failed_retry'));
        clearInterval(timer);
      }
      if (data.status === 'cancelled') clearInterval(timer);
    } catch (err) {
      showError(err.message);
      clearInterval(timer);
    }
  }

  cancelBtn.addEventListener('click', async () => {
    if (!window.confirm(t('status.confirm_cancel'))) return;
    cancelBtn.disabled = true;
    try {
      await GifWeb.postJson(`/api/jobs/${jobId}/cancel`, {});
      messageEl.textContent = t('status.cancelling');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    cancelBtn.disabled = false;
    poll();
  });

  headline.textContent = t('status.headline.running');
  hintEl.textContent = t('status.hint.running');
  statusEl.textContent = t('job.status.queued');
  messageEl.textContent = t('status.waiting');
  const timer = setInterval(poll, 1500);
  // The progress line is translated by the server, so a switch polls again right away.
  I18n.onLanguageChange(poll);
  poll();
})();
