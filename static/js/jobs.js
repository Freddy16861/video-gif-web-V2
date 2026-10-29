/* Recent jobs list on the upload page (queue section). */
(() => {
  'use strict';
  const list = document.getElementById('queueList');
  const empty = document.getElementById('queueEmpty');
  const count = document.getElementById('queueCount');
  const clearBtn = document.getElementById('clearFinished');
  const ACTIVE = new Set(['queued', 'running', 'finalizing']);
  const CANCELLABLE = new Set(['queued', 'running']);
  const STATUS = { queued: '排队中', running: '处理中', finalizing: '生成文件中', review: '等待预览', completed: '已完成', failed: '处理失败', cancelled: '已取消' };
  const KIND = { video: '视频', image: '图片' };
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
    return Number.isNaN(date.getTime()) ? '' : date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
  };

  function render(jobs) {
    list.replaceChildren();
    count.textContent = String(jobs.length);
    empty.hidden = jobs.length > 0;
    jobs.forEach((job) => {
      const item = el('div', `queue-item${job.status === 'failed' ? ' failed' : ''}`);
      item.append(el('h3', '', job.source_name));
      const meta = [KIND[job.file_type], MODE[job.output_mode], job.frame_count ? `${job.frame_count} 帧` : '', timeLabel(job.created_at)].filter(Boolean).join(' · ');
      item.append(el('div', 'queue-meta', meta));
      const statusText = job.status === 'failed' ? (job.error || '处理失败') : `${STATUS[job.status] || job.status}${job.message && job.message !== STATUS[job.status] ? ' · ' + job.message : ''}`;
      item.append(el('div', 'queue-status', statusText));
      if (ACTIVE.has(job.status)) {
        const track = el('div', 'progress-track');
        const fill = el('div', 'progress-fill');
        fill.style.width = `${job.progress || 0}%`;
        track.append(fill);
        item.append(track);
      }
      const actions = el('div', 'queue-actions');
      if (ACTIVE.has(job.status)) actions.append(link(`/status/${job.id}`, '查看进度', 'text-button'));
      if (CANCELLABLE.has(job.status)) {
        const stop = el('button', 'text-button danger-text', '取消');
        stop.type = 'button';
        stop.addEventListener('click', () => cancel(job));
        actions.append(stop);
      }
      if (job.review_url) actions.append(link(job.review_url, '打开预览', 'text-button'));
      if (job.status === 'completed' && job.download_url) actions.append(link(job.download_url, '下载', 'quiet-button'));
      if (!ACTIVE.has(job.status)) {
        const del = el('button', 'text-button danger-text', '删除');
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
    if (!window.confirm(`取消任务「${job.source_name}」？已处理的帧会被删除。`)) return;
    try {
      await GifWeb.postJson(`/api/jobs/${job.id}/cancel`, {});
      GifWeb.toast('正在取消任务', 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  }

  async function remove(job) {
    if (!window.confirm(`删除任务「${job.source_name}」及其帧文件？`)) return;
    try {
      await GifWeb.postJson(`/api/jobs/${job.id}`, undefined, 'DELETE');
      GifWeb.toast('任务已删除', 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  }

  clearBtn.addEventListener('click', async () => {
    if (!window.confirm('清除所有已完成和失败的任务？它们的帧文件也会一并删除。')) return;
    try {
      const result = await GifWeb.postJson('/api/jobs/clear-finished', {});
      GifWeb.toast(result.removed ? `已清除 ${result.removed} 个任务` : '没有需要清除的任务', 'success');
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    load();
  });

  load();
})();
