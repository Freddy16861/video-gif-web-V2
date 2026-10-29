(function () {
  'use strict';
  const jobId = document.body.dataset.jobId;
  const statusMap = { queued: '排队中', running: '处理中', review: '等待预览', finalizing: '生成文件中', completed: '已完成', failed: '处理失败', cancelled: '已取消' };
  const downloadLabels = { '.zip': '下载 PNG 压缩包', '.png': '下载 PNG', '.webp': '下载 WebP', '.gif': '下载 GIF' };
  const statusEl = document.getElementById('status');
  const messageEl = document.getElementById('message');
  const barEl = document.getElementById('bar');
  const downloadEl = document.getElementById('download');
  const errorEl = document.getElementById('error');
  const reviewLink = document.getElementById('review-link');
  const headline = document.getElementById('headline');
  const percentEl = document.getElementById('percent');
  const hintEl = document.getElementById('hint');
  const hints = { queued: '前面还有任务，马上轮到。', running: '处理完成后会自动进入下一步。', finalizing: '正在写出文件，请稍候。', review: '正在打开预览。', completed: '文件已生成，可以下载了。', failed: '出错了，可以返回重新上传。', cancelled: '任务已取消，显存和临时文件已释放。' };
  const downloadLabel = document.getElementById('download-label');
  const cancelBtn = document.getElementById('cancel');
  const CANCELLABLE = new Set(['queued', 'running']);
  const headlines = { queued: '排队中。', running: '正在处理。', finalizing: '正在生成文件。', review: '处理完成。', completed: '已完成。', failed: '处理失败。', cancelled: '已取消。' };

  function labelFor(url) {
    const name = (new URL(url, location.href).searchParams.get('filename') || '').toLowerCase();
    const ext = name.slice(name.lastIndexOf('.'));
    return downloadLabels[ext] || '下载结果';
  }

  function showError(text) {
    errorEl.style.display = 'block';
    errorEl.textContent = text;
  }

  async function poll() {
    try {
      const res = await fetch(`/status/${jobId}/data`);
      if (res.status === 404) {
        showError('任务不存在或已过期，请重新上传。');
        clearInterval(timer);
        return;
      }
      if (!res.ok) throw new Error('无法获取任务状态');
      const data = await res.json();
      statusEl.textContent = statusMap[data.status] || data.status;
      headline.textContent = headlines[data.status] || '正在处理。';
      percentEl.textContent = `${data.progress || 0}%`;
      hintEl.textContent = hints[data.status] || hints.running;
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
        showError(data.error || '处理失败，请重试。');
        clearInterval(timer);
      }
      if (data.status === 'cancelled') clearInterval(timer);
    } catch (err) {
      showError(err.message);
      clearInterval(timer);
    }
  }

  cancelBtn.addEventListener('click', async () => {
    if (!window.confirm('取消这个任务？已处理的帧会被删除。')) return;
    cancelBtn.disabled = true;
    try {
      await GifWeb.postJson(`/api/jobs/${jobId}/cancel`, {});
      messageEl.textContent = '正在取消…';
    } catch (err) {
      GifWeb.toast(err.message, 'error');
    }
    cancelBtn.disabled = false;
    poll();
  });

  const timer = setInterval(poll, 1500);
  poll();
})();
