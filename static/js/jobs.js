/* Recent jobs list on the upload page (queue section). */
(() => {
  'use strict';
  const list = document.getElementById('queueList');
  const empty = document.getElementById('queueEmpty');
  const count = document.getElementById('queueCount');
  const clearBtn = document.getElementById('clearFinished');
  const ACTIVE = new Set(['queued', 'running', 'finalizing']);
  const CANCELLABLE = new Set(['queued', 'running']);
  const { t } = I18n;
  const statusLabel = (status) => I18n.tOr(`job.status.${status}`, status);
  const MODE = { gif: 'GIF', webp: 'WebP', apng: 'APNG', png: 'PNG' };
  let timer = null;

  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const link = (href, label, className) => {
    const a = el('a', className, label);
    a.href = href;
    return a;
  };

  const timeLabel = (iso) => {
    if (!iso) return '';
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? '' : date.toLocaleString(I18n.getLanguage(), { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
  };

  function render(jobs) {
    list.replaceChildren();
    count.textContent = String(jobs.length);
    empty.hidden = jobs.length > 0;
    jobs.forEach((job) => {
      const item = el('div', `queue-item${job.status === 'failed' ? ' failed' : ''}`);
      item.append(el('h3', '', job.source_name));
      const kind = job.file_type ? I18n.tOr(`job.kind.${job.file_type}`, '') : '';
      const meta = [kind, MODE[job.output_mode], job.frame_count ? t('job.frames', { n: job.frame_count }) : '', timeLabel(job.created_at)].filter(Boolean).join(' · ');
      item.append(el('div', 'queue-meta', meta));
      const label = statusLabel(job.status);
      const statusText = job.status === 'failed' ? (job.error || label) : `${label}${job.message && job.message !== label ? ' · ' + job.message : ''}`;
      item.append(el('div', 'queue-status', statusText));
      if (ACTIVE.has(job.status)) {
        const track = el('div', 'progress-track');
        const fill = el('div', 'progress-fill');
        fill.style.width = `${job.progress || 0}%`;
        track.append(fill);
        item.append(track);
      }
      const actions = el('div', 'queue-actions');
      if (ACTIVE.has(job.status)) actions.append(link(`/status/${job.id}`, t('job.view_progress'), 'text-button'));
      if (CANCELLABLE.has(job.status)) {
        const stop = el('button', 'text-button danger-text', t('job.cancel'));
        stop.type = 'button';
        stop.addEventListener('click', () => cancel(job));
        actions.append(stop);
      }
      if (job.review_url) actions.append(link(job.review_url, t('job.open_review'), 'text-button'));
      if (job.status === 'completed' && job.download_url) actions.append(link(job.download_url, t('job.download'), 'quiet-button'));
      if (!ACTIVE.has(job.status)) {
        const del = el('button', 'text-button danger-text', t('job.delete'));
        del.type = 'button';
        del.addEventListener('click', () => remove(job));
        actions.append(del);
      }
      item.append(actions);
      list.append(item);
    });
  }

  async function load() {
    clearTimeout(timer);
    try {
      const res = await fetch('/api/jobs', { cache: 'no-store' });
      if (!res.ok) throw new Error();
      const jobs = await res.json();
      render(jobs);
      timer = setTimeout(load, jobs.some((job) => ACTIVE.has(job.status)) ? 2000 : 12000);
    } catch (_) {
      timer = setTimeout(load, 15000);
    }
  }

  async function cancel(job) {
    if (!window.confirm(t('job.confirm_cancel', { name: job.source_name }))) return;
    try {
      await GifWeb.postJson(`/api/jobs/${job.id}/cancel`, {});
      GifWeb.toast(t('job.cancelling'), 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  }

  async function remove(job) {
    if (!window.confirm(t('job.confirm_delete', { name: job.source_name }))) return;
    try {
      await GifWeb.postJson(`/api/jobs/${job.id}`, undefined, 'DELETE');
      GifWeb.toast(t('job.deleted'), 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  }

  clearBtn.addEventListener('click', async () => {
    if (!window.confirm(t('job.confirm_clear'))) return;
    try {
      const result = await GifWeb.postJson('/api/jobs/clear-finished', {});
      GifWeb.toast(result.removed ? t('job.cleared', { n: result.removed }) : t('job.nothing_to_clear'), 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  });

  // Progress lines come from the server in the chosen language, so fetch again on a switch.
  I18n.onLanguageChange(load);
  load();
})();
