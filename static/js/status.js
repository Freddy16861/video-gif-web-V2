(function () {
  'use strict';
  const jobId = document.body.dataset.jobId;
  const statusMap = { queued: '排队中', running: '处理中', review: '待检查', finalizing: '生成中', completed: '完成', failed: '失败' };
  const downloadLabels = { '.zip': '下载 PNG 压缩包', '.png': '下载 PNG', '.webp': '下载 WebP', '.gif': '下载 GIF' };
  const statusEl = document.getElementById('status');
  const messageEl = document.getElementById('message');
  const barEl = document.getElementById('bar');
  const downloadEl = document.getElementById('download');
  const errorEl = document.getElementById('error');
  const reviewLink = document.getElementById('review-link');
  const headline = document.getElementById('headline');
  const pillTone = { queued: 'info', running: 'info', finalizing: 'info', review: 'warn', completed: '', failed: 'error' };
  const headlines = { queued: '排队中', running: '正在处理', finalizing: '正在生成文件', review: '处理完成，进入检查', completed: '已完成', failed: '处理失败' };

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
      statusEl.className = `pill ${pillTone[data.status] ?? 'info'}`.trim();
      headline.textContent = headlines[data.status] || '正在处理';
      messageEl.textContent = data.message || '';
      barEl.style.width = `${data.progress || 0}%`;

      if (data.status === 'review' && data.review_url) {
        clearInterval(timer);
        window.location.href = data.review_url;
        return;
      }
      if (data.status === 'completed' && data.download_url) {
        downloadEl.href = data.download_url;
        downloadEl.textContent = labelFor(data.download_url);
        downloadEl.style.display = 'inline-flex';
        if (data.review_url) reviewLink.style.display = 'inline-flex';
        clearInterval(timer);
      }
      if (data.status === 'failed') {
        showError(data.error || '处理失败，请重试。');
        clearInterval(timer);
      }
    } catch (err) {
      showError(err.message);
      clearInterval(timer);
    }
  }

  const timer = setInterval(poll, 1500);
  poll();
})();
