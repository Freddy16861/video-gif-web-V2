/* Review page: play the matted frames as the final animation, then export. */
(() => {
  const jobId = document.body.dataset.jobId;
  const form = document.getElementById('finalize-form');
  const player = document.getElementById('player');
  const canvas = document.getElementById('player-canvas');
  const placeholder = document.getElementById('player-placeholder');
  const playBtn = document.getElementById('play-btn');
  const scrubber = document.getElementById('scrubber');
  const counter = document.getElementById('frame-counter');
  const finalizeBtn = document.getElementById('finalize-btn');
  const ctx = canvas.getContext('2d');

  let frames = [];      // decoded HTMLImageElement per frame, in order
  let position = 0;     // index into sequence()
  let playing = true;
  let timer = null;

  // Playback order follows the export: forward, then backwards when "auto reverse" is on.
  const sequence = () => {
    const forward = frames.map((_, i) => i);
    if (!form.auto_reverse.checked || frames.length < 3) return forward;
    return forward.concat(forward.slice(1, -1).reverse());
  };

  const fps = () => Math.min(60, Math.max(1, Number(form.fps.value) || 12));

  const draw = () => {
    const order = sequence();
    if (!order.length) return;
    position %= order.length;
    const image = frames[order[position]];
    if (canvas.width !== image.naturalWidth || canvas.height !== image.naturalHeight) {
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
    }
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0);
    scrubber.max = String(order.length - 1);
    scrubber.value = String(position);
    counter.textContent = `${order[position] + 1} / ${frames.length}`;
  };

  const schedule = () => {
    clearTimeout(timer);
    if (!playing || frames.length < 2) return;
    timer = setTimeout(() => {
      position += 1;
      draw();
      schedule();
    }, 1000 / fps());
  };

  const setPlaying = (flag) => {
    playing = flag;
    playBtn.textContent = flag ? '❚❚' : '▶';
    playBtn.setAttribute('aria-label', flag ? '暂停' : '播放');
    schedule();
  };

  const step = (delta) => {
    setPlaying(false);
    const length = sequence().length;
    position = (position + delta + length) % length;
    draw();
  };

  const loadImage = (url) => new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error('帧图片加载失败'));
    image.src = url;
  });

  // Where the chosen format can be used (PPT, editors, web), under the format picker.
  const modeHelp = document.getElementById('mode-help');
  const renderModeHelp = () => {
    const option = form.output_mode.selectedOptions[0];
    modeHelp.hidden = !option;
    if (!option) return;
    modeHelp.innerHTML = '';
    const name = document.createElement('b');
    name.textContent = option.textContent.trim();
    modeHelp.append(name, option.dataset.use || '');
  };
  form.output_mode.addEventListener('change', renderModeHelp);

  const applyDefaults = (data) => {
    const gif = data.gif_settings || {};
    form.fps.value = gif.fps ?? 12;
    form.threshold.value = gif.threshold ?? 128;
    form.colors.value = gif.colors ?? 255;
    form.optimize.checked = Boolean(gif.optimize);
    form.auto_reverse.checked = Boolean(data.pingpong_default);
    if (data.output_mode) form.output_mode.value = data.output_mode;
    if (data.file_type === 'image') {
      form.output_mode.value = 'png';
      form.output_mode.disabled = true;
    }
    renderModeHelp();
    if (data.source_name) document.getElementById('source-name').textContent = data.source_name;
    document.getElementById('intro-meta').textContent =
      `共 ${data.frame_count} 帧 · 约 ${(data.frame_count / fps()).toFixed(1)} 秒。透明部分显示为棋盘格。`;
  };

  const load = async () => {
    try {
      const res = await fetch(`/frames/${jobId}`);
      if (!res.ok) throw new Error(await GifWeb.errorMessage(res, '读取帧失败'));
      const data = await res.json();
      applyDefaults(data);
      frames = await Promise.all(data.frames.map(loadImage));
      if (!frames.length) throw new Error('没有可预览的帧');
      placeholder.hidden = true;
      draw();
      setPlaying(true);
    } catch (err) {
      placeholder.textContent = err.message;
      GifWeb.toast(err.message, 'error');
    }
  };

  const finalize = async () => {
    finalizeBtn.disabled = true;
    try {
      await GifWeb.postJson(`/frames/${jobId}/finalize`, {
        output_mode: form.output_mode.value,
        fps: form.fps.value,
        threshold: form.threshold.value,
        colors: form.colors.value,
        auto_reverse: form.auto_reverse.checked,
        optimize: form.optimize.checked,
      });
      GifWeb.toast('文件已生成，正在跳转到下载页', 'success');
      setTimeout(() => { window.location.href = `/status/${jobId}`; }, 900);
    } catch (err) {
      GifWeb.toast(err.message || '生成文件失败', 'error');
      finalizeBtn.disabled = false;
    }
  };

  playBtn.addEventListener('click', () => setPlaying(!playing));
  scrubber.addEventListener('input', () => {
    setPlaying(false);
    position = Number(scrubber.value);
    draw();
  });
  form.fps.addEventListener('input', schedule);
  form.auto_reverse.addEventListener('change', () => { position = 0; draw(); schedule(); });
  document.querySelectorAll('.bg-switch button').forEach((button) => {
    button.addEventListener('click', () => {
      player.dataset.bg = button.dataset.bg;
      document.querySelectorAll('.bg-switch button').forEach((b) => b.classList.toggle('active', b === button));
    });
  });
  document.addEventListener('keydown', (event) => {
    if (!frames.length || event.target.closest?.('input, select, textarea')) return;
    if (event.key === ' ') { event.preventDefault(); setPlaying(!playing); }
    if (event.key === 'ArrowLeft') step(-1);
    if (event.key === 'ArrowRight') step(1);
  });
  finalizeBtn.addEventListener('click', finalize);
  document.getElementById('back-home').addEventListener('click', () => {
    window.location.href = document.body.dataset.indexUrl;
  });

  load();
})();
