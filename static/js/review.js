      const jobId = document.body.dataset.jobId;
      const state = { frames: [], job: null, loading: false, batchRunning: false };
      const elements = {
        grid: document.getElementById('frames-grid'),
        loading: document.getElementById('loading-indicator'),
        total: document.getElementById('frame-total'),
        keep: document.getElementById('frame-keep'),
        confirmed: document.getElementById('frame-confirmed'),
        globalForm: document.getElementById('global-params'),
        finalizeForm: document.getElementById('finalize-form'),
        batchBtn: document.getElementById('batch-reprocess'),
        finalizeBtn: document.getElementById('finalize-btn'),
        refreshBtn: document.getElementById('refresh-btn'),
        backBtn: document.getElementById('back-status'),
        modal: document.getElementById('viewer'),
        modalImage: document.getElementById('viewer-image'),
        modalClose: document.getElementById('viewer-close'),
        toast: document.getElementById('toast'),
        template: document.getElementById('frame-template'),
      };

      function showToast(message, type = 'info', duration = 3200) {
        if (!elements.toast) return;
        const toast = document.createElement('div');
        toast.className = `toast ${type}`;
        toast.textContent = message;
        elements.toast.appendChild(toast);
        setTimeout(() => {
          toast.style.opacity = '0';
          toast.style.transform = 'translateY(-8px)';
          setTimeout(() => toast.remove(), 260);
        }, duration);
      }

      function setLoading(flag) {
        state.loading = flag;
        if (flag) {
          elements.loading.classList.remove('hidden');
        } else {
          elements.loading.classList.add('hidden');
        }
      }

      function updateSummary(jobData) {
        const frames = jobData.frames || [];
        const deleted = frames.filter((frame) => frame.deleted).length;
        const confirmed = frames.filter((frame) => frame.confirmed).length;
        elements.total.textContent = frames.length;
        elements.keep.textContent = frames.length - deleted;
        elements.confirmed.textContent = confirmed;
        const dock = document.getElementById('dock-summary');
        if (dock) dock.textContent = `保留 ${frames.length - deleted} / ${frames.length} 帧，已确认 ${confirmed} 帧`;
      }

      function setGlobalFormDefaults(jobData) {
        if (!elements.globalForm) return;
        const lastParams = jobData.last_parameters || {};
        const gifSettings = jobData.gif_settings || {};
        elements.globalForm.threshold.value = lastParams.threshold ?? gifSettings.threshold ?? 128;
        elements.globalForm.feather.value = lastParams.feather ?? 0;
        elements.globalForm.grow.value = lastParams.grow ?? 0;
        elements.globalForm.model.value = lastParams.model || jobData.model_name || 'u2net';
        elements.globalForm.remove_bg.checked = Boolean(lastParams.remove_bg ?? jobData.remove_bg ?? true);
        if (elements.globalForm.remove_watermark) {
          const wmSettings = jobData.watermark_settings || {};
          elements.globalForm.remove_watermark.checked = Boolean(lastParams.remove_watermark ?? wmSettings.enabled ?? false);
          elements.globalForm.watermark_radius.value = lastParams.watermark_radius ?? wmSettings.radius ?? 4;
        }
        const finalize = elements.finalizeForm;
        finalize.fps.value = gifSettings.fps ?? 12;
        finalize.threshold.value = gifSettings.threshold ?? 128;
        finalize.colors.value = gifSettings.colors ?? 255;
        finalize.auto_reverse.checked = Boolean(jobData.reverse_appended || jobData.pingpong_default);
        finalize.optimize.checked = Boolean(gifSettings.optimize);
        if (finalize.output_mode && jobData.output_mode) finalize.output_mode.value = jobData.output_mode;
        if (jobData.file_type === 'image' && finalize.output_mode) finalize.output_mode.disabled = true;
      }

      async function loadFrames(showSpinner = true) {
        try {
          if (showSpinner) setLoading(true);
          const response = await fetch(`/frames/${jobId}`);
          if (!response.ok) {
            throw new Error('无法获取帧列表');
          }
          const data = await response.json();
          state.job = data;
          state.frames = (data.frames || []).map((frame) => ({ ...frame, watermarks: frame.watermarks || [] }));
          updateSummary(data);
          setGlobalFormDefaults(data);
          renderFrames();
        } catch (error) {
          showToast(error.message || '加载帧列表失败', 'error');
        } finally {
          setLoading(false);
        }
      }

      function renderFrames() {
        elements.grid.innerHTML = '';
        if (!state.frames.length) {
          const empty = document.createElement('div');
          empty.textContent = '暂无帧数据。可以点击左侧“刷新帧列表”，或返回首页重新上传。';
          empty.className = 'empty';
          elements.grid.appendChild(empty);
          return;
        }
        state.frames.forEach((frame) => {
          const card = buildFrameCard(frame);
          elements.grid.appendChild(card);
        });
      }

      function buildFrameCard(frame) {
        const node = elements.template.content.cloneNode(true);
        const card = node.querySelector('.frame-card');
        const thumb = node.querySelector('.frame-thumb');
        const badgeDeleted = node.querySelector('.badge-deleted');
        const badgeConfirmed = node.querySelector('.badge-confirmed');
        const indexLabel = node.querySelector('.frame-index');
        const updatedLabel = node.querySelector('.frame-updated');
        const actions = node.querySelector('.frame-actions');
        const deleteBtn = node.querySelector('.delete-btn');
        const confirmToggle = node.querySelector('.confirm-toggle');
        const viewBtn = node.querySelector('.view-btn');
        const applyBtn = node.querySelector('.apply-btn');
        const inputThreshold = node.querySelector('.input-threshold');
        const inputFeather = node.querySelector('.input-feather');
        const inputGrow = node.querySelector('.input-grow');
        const inputModel = node.querySelector('.input-model');
        const inputRemoveBg = node.querySelector('.input-remove-bg');
        const inputRemoveWatermark = node.querySelector('.input-remove-watermark');
        const inputWatermarkRadius = node.querySelector('.input-watermark-radius');

        indexLabel.textContent = `帧 ${frame.index}`;
        updatedLabel.textContent = frame.last_updated ? new Date(frame.last_updated).toLocaleTimeString('zh-CN', { hour12: false }) : '';
        badgeDeleted.classList.toggle('hidden', !frame.deleted);
        badgeConfirmed.classList.toggle('hidden', !frame.confirmed);
        confirmToggle.checked = Boolean(frame.confirmed);
        deleteBtn.textContent = frame.deleted ? '恢复此帧' : '删除此帧';
        card.classList.toggle('is-deleted', Boolean(frame.deleted));
        card.classList.toggle('is-confirmed', Boolean(frame.confirmed));
        const params = frame.params || {};
        inputThreshold.value = params.threshold ?? state.job?.gif_settings?.threshold ?? 128;
        inputFeather.value = params.feather ?? elements.globalForm.feather.value;
        inputGrow.value = params.grow ?? elements.globalForm.grow.value;
        inputModel.value = params.model || elements.globalForm.model.value;
        inputRemoveBg.checked = Boolean(params.remove_bg ?? elements.globalForm.remove_bg.checked);
        if (inputRemoveWatermark) inputRemoveWatermark.checked = Boolean(params.remove_watermark ?? state.job?.watermark_settings?.enabled ?? false);
        if (inputWatermarkRadius) inputWatermarkRadius.value = params.watermark_radius ?? state.job?.watermark_settings?.radius ?? 4;
        const frameWatermarks = Array.isArray(frame.watermarks) ? frame.watermarks : [];

        if (frame.thumbnail_url || frame.image_url) {
          thumb.src = frame.thumbnail_url || frame.image_url;
          thumb.alt = `帧 ${frame.index}`;
        } else {
          thumb.removeAttribute('src');
        }
        thumb.onerror = () => {
          if (thumb.src !== frame.image_url && frame.image_url) {
            thumb.src = frame.image_url;
          }
        };

        const watermarkBtn = document.createElement('button');
        watermarkBtn.type = 'button';
        watermarkBtn.textContent = '去水印';
        actions.insertBefore(watermarkBtn, actions.firstChild);

        bindFrameEvents({
          card,
          frame,
          watermarkBtn,
          deleteBtn,
          confirmToggle,
          viewBtn,
          applyBtn,
          watermarks: frameWatermarks,
          inputs: { threshold: inputThreshold, feather: inputFeather, grow: inputGrow, model: inputModel, removeBg: inputRemoveBg, removeWatermark: inputRemoveWatermark, watermarkRadius: inputWatermarkRadius },
        });
        return card;
      }

      function bindFrameEvents({ card, frame, watermarkBtn, deleteBtn, confirmToggle, viewBtn, applyBtn, watermarks, inputs }) {
        deleteBtn.addEventListener('click', async () => {
          if (frame.deleted) {
            await handleRestore(frame, card);
          } else {
            await handleDelete(frame, card);
          }
        });
        confirmToggle.addEventListener('change', async (event) => {
          await handleConfirm(frame, event.target.checked, card);
        });
        viewBtn.addEventListener('click', () => openViewer(frame.image_url));
        watermarkBtn.addEventListener('click', () => openViewer(frame.image_url, frame.index, true, watermarks));
        applyBtn.addEventListener('click', async () => {
          const params = {
            threshold: inputs.threshold.value,
            feather: inputs.feather.value,
            grow: inputs.grow.value,
            model: inputs.model.value,
            remove_bg: inputs.removeBg.checked,
            remove_watermark: inputs.removeWatermark ? inputs.removeWatermark.checked : undefined,
            watermark_radius: inputs.watermarkRadius ? inputs.watermarkRadius.value : undefined,
          };
          await handleReprocess(frame, params, card);
        });
      }

      function cardLoading(card, flag) {
        if (!card) return;
        card.classList.toggle('loading', flag);
      }

      async function handleReprocess(frame, params, card) {
        try {
          cardLoading(card, true);
          const response = await fetch(`/frames/${jobId}/${frame.index}/reprocess`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(params),
          });
          if (!response.ok) {
            throw new Error(await GifWeb.errorMessage(response, '重新抠图失败'));
          }
          showToast(`帧 ${frame.index} 已重新抠图`, 'success');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '重新抠图失败', 'error');
        } finally {
          cardLoading(card, false);
        }
      }

      async function handleDelete(frame, card) {
        try {
          cardLoading(card, true);
          const response = await fetch(`/frames/${jobId}/${frame.index}`, { method: 'DELETE' });
          if (!response.ok) {
            throw new Error(await GifWeb.errorMessage(response, '删除帧失败'));
          }
          showToast(`帧 ${frame.index} 已标记删除`, 'warn');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '删除帧失败', 'error');
        } finally {
          cardLoading(card, false);
        }
      }

      async function handleRestore(frame, card) {
        try {
          cardLoading(card, true);
          const response = await fetch(`/frames/${jobId}/${frame.index}/restore`, { method: 'POST' });
          if (!response.ok) {
            throw new Error('恢复帧失败');
          }
          showToast(`帧 ${frame.index} 已恢复`, 'success');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '恢复帧失败', 'error');
        } finally {
          cardLoading(card, false);
        }
      }

      async function handleConfirm(frame, confirmed, card) {
        try {
          cardLoading(card, true);
          const response = await fetch(`/frames/${jobId}/${frame.index}/confirm`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ confirmed }),
          });
          if (!response.ok) {
            throw new Error('更新确认状态失败');
          }
          showToast(`帧 ${frame.index} ${confirmed ? '已确认' : '已取消确认'}`, 'info');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '更新确认状态失败', 'error');
        } finally {
          cardLoading(card, false);
        }
      }

      function collectFinalizeParams() {
        const form = elements.finalizeForm;
        return {
          fps: form.fps.value,
          threshold: form.threshold.value,
          colors: form.colors.value,
          auto_reverse: form.auto_reverse.checked,
          optimize: form.optimize.checked,
          output_mode: form.output_mode ? form.output_mode.value : undefined,
        };
      }

      async function finalizeJob() {
        try {
          elements.finalizeBtn.disabled = true;
          const payload = collectFinalizeParams();
          const response = await fetch(`/frames/${jobId}/finalize`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          if (!response.ok) {
            throw new Error(await GifWeb.errorMessage(response, '生成文件失败'));
          }
          await response.json();
          showToast('文件已生成，正在跳转到下载页', 'success');
          setTimeout(() => {
            window.location.href = `/status/${jobId}`;
          }, 1200);
        } catch (error) {
          showToast(error.message || '生成文件失败', 'error');
        } finally {
          elements.finalizeBtn.disabled = false;
        }
      }

      function collectBatchParams() {
        const form = elements.globalForm;
        return {
          threshold: form.threshold.value,
          feather: form.feather.value,
          grow: form.grow.value,
          model: form.model.value,
          remove_bg: form.remove_bg.checked,
          remove_watermark: form.remove_watermark ? form.remove_watermark.checked : undefined,
          watermark_radius: form.watermark_radius ? form.watermark_radius.value : undefined,
        };
      }

      async function batchReprocess() {
        if (!state.frames.length) {
          showToast('当前没有帧可处理', 'warn');
          return;
        }
        const params = collectBatchParams();
        const targets = state.frames.filter((frame) => !frame.deleted);
        if (!targets.length) {
          showToast('所有帧都已删除，无法重新抠图', 'warn');
          return;
        }
        if (!window.confirm(`将对 ${targets.length} 帧应用当前抠图参数，确认继续？`)) {
          return;
        }
        state.batchRunning = true;
        elements.batchBtn.disabled = true;
        setLoading(true);
        try {
          for (const frame of targets) {
            const res = await fetch(`/frames/${jobId}/${frame.index}/reprocess`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(params),
            });
            if (!res.ok) {
              throw new Error(await GifWeb.errorMessage(res, `帧 ${frame.index} 重新抠图失败`));
            }
          }
          showToast('批量抠图完成', 'success');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '批量重新抠图失败', 'error');
        } finally {
          state.batchRunning = false;
          elements.batchBtn.disabled = false;
          setLoading(false);
        }
      }

      let wmState = { active: false, frameIndex: null, rects: [], imgWidth: 0, imgHeight: 0 };

      function openViewer(imageUrl, frameIndex = null, watermarkMode = false, presetWatermarks = []) {
        if (!elements.modal) return;
        const overlay = document.getElementById('wm-overlay');
        const toolbar = document.getElementById('wm-toolbar');
        wmState = {
          active: Boolean(watermarkMode),
          frameIndex: watermarkMode ? frameIndex : null,
          rects: [],
          imgWidth: 0,
          imgHeight: 0,
        };
        if (watermarkMode && Array.isArray(presetWatermarks)) {
          wmState.rects = presetWatermarks
            .map((wm) => wm && Array.isArray(wm.bbox) ? wm.bbox : wm)
            .filter(Boolean)
            .map((bbox) => ({
              x: Number(bbox[0]) || 0,
              y: Number(bbox[1]) || 0,
              w: Math.max(0, (Number(bbox[2]) || 0) - (Number(bbox[0]) || 0)),
              h: Math.max(0, (Number(bbox[3]) || 0) - (Number(bbox[1]) || 0)),
            }))
            .filter((rect) => rect.w > 0 && rect.h > 0);
        }
        if (overlay) overlay.style.display = watermarkMode ? 'block' : 'none';
        if (toolbar) toolbar.style.display = watermarkMode ? 'flex' : 'none';
        elements.modalImage.onload = () => {
          setupWmOverlay();
        };
        elements.modalImage.src = imageUrl;
        elements.modal.classList.remove('hidden');
        if (!watermarkMode) {
          elements.modalImage.removeAttribute('data-frame');
        } else {
          elements.modalImage.dataset.frame = String(frameIndex ?? '');
        }
      }

      function closeViewer() {
        const overlay = document.getElementById('wm-overlay');
        const toolbar = document.getElementById('wm-toolbar');
        if (overlay) overlay.style.display = 'none';
        if (toolbar) toolbar.style.display = 'none';
        elements.modal.classList.add('hidden');
        elements.modalImage.src = '';
        wmState = { active: false, frameIndex: null, rects: [], imgWidth: 0, imgHeight: 0 };
      }

      function setupWmOverlay() {
        const overlay = document.getElementById('wm-overlay');
        if (!overlay || !wmState.active) {
          drawWmOverlay();
          return;
        }
        const img = elements.modalImage;
        const parent = overlay.getBoundingClientRect();
        const view = overlay.parentElement?.getBoundingClientRect();
        if (!view) return;
        overlay.width = view.width;
        overlay.height = view.height;
        wmState.imgWidth = img.naturalWidth || 0;
        wmState.imgHeight = img.naturalHeight || 0;
        drawWmOverlay();
      }

      function drawWmOverlay() {
        const overlay = document.getElementById('wm-overlay');
        if (!overlay) return;
        const ctx = overlay.getContext('2d');
        ctx.clearRect(0, 0, overlay.width, overlay.height);
        if (!wmState.active || !elements.modalImage.src) {
          return;
        }
        const img = elements.modalImage;
        const imgRect = img.getBoundingClientRect();
        const overlayRect = overlay.getBoundingClientRect();
        const offsetX = imgRect.left - overlayRect.left;
        const offsetY = imgRect.top - overlayRect.top;
        const scaleX = imgRect.width / Math.max(1, wmState.imgWidth);
        const scaleY = imgRect.height / Math.max(1, wmState.imgHeight);

        ctx.save();
        ctx.translate(offsetX, offsetY);
        ctx.fillStyle = 'rgba(0,0,0,0.25)';
        ctx.fillRect(0, 0, imgRect.width, imgRect.height);
        ctx.strokeStyle = '#4ea1ff';
        ctx.fillStyle = 'rgba(78,161,255,0.35)';
        ctx.lineWidth = 2;
        wmState.rects.forEach((rect) => {
          const x = rect.x * scaleX;
          const y = rect.y * scaleY;
          const w = rect.w * scaleX;
          const h = rect.h * scaleY;
          ctx.fillRect(x, y, w, h);
          ctx.strokeRect(x, y, w, h);
        });
        ctx.restore();
      }

      (function initWmInteractions() {
        const overlay = document.getElementById('wm-overlay');
        if (!overlay) return;
        let dragging = false;
        let start = null;
        overlay.addEventListener('pointerdown', (event) => {
          if (!wmState.active) return;
          const imgRect = elements.modalImage.getBoundingClientRect();
          const overlayRect = overlay.getBoundingClientRect();
          const x = event.clientX - overlayRect.left;
          const y = event.clientY - overlayRect.top;
          if (x < imgRect.left - overlayRect.left || x > imgRect.right - overlayRect.left) return;
          if (y < imgRect.top - overlayRect.top || y > imgRect.bottom - overlayRect.top) return;
          dragging = true;
          start = { x, y };
          overlay.setPointerCapture(event.pointerId);
        });
        overlay.addEventListener('pointermove', (event) => {
          const ctx = overlay.getContext('2d');
          if (!ctx) return;
          drawWmOverlay();
          if (!wmState.active || !dragging || !start) return;
          const imgRect = elements.modalImage.getBoundingClientRect();
          const overlayRect = overlay.getBoundingClientRect();
          const x = Math.min(Math.max(event.clientX - overlayRect.left, imgRect.left - overlayRect.left), imgRect.right - overlayRect.left);
          const y = Math.min(Math.max(event.clientY - overlayRect.top, imgRect.top - overlayRect.top), imgRect.bottom - overlayRect.top);
          const rectX = Math.min(start.x, x);
          const rectY = Math.min(start.y, y);
          const rectW = Math.abs(x - start.x);
          const rectH = Math.abs(y - start.y);
          ctx.save();
          ctx.strokeStyle = '#ffc470';
          ctx.lineWidth = 2;
          ctx.strokeRect(rectX, rectY, rectW, rectH);
          ctx.restore();
        });
        const finish = (event) => {
          if (!wmState.active || !dragging || !start) return;
          const imgRect = elements.modalImage.getBoundingClientRect();
          const overlayRect = overlay.getBoundingClientRect();
          const x = Math.min(Math.max(event.clientX - overlayRect.left, imgRect.left - overlayRect.left), imgRect.right - overlayRect.left);
          const y = Math.min(Math.max(event.clientY - overlayRect.top, imgRect.top - overlayRect.top), imgRect.bottom - overlayRect.top);
          const rectX = Math.min(start.x, x) - (imgRect.left - overlayRect.left);
          const rectY = Math.min(start.y, y) - (imgRect.top - overlayRect.top);
          const rectW = Math.abs(x - start.x);
          const rectH = Math.abs(y - start.y);
          const scaleX = Math.max(1, wmState.imgWidth) / Math.max(1, imgRect.width);
          const scaleY = Math.max(1, wmState.imgHeight) / Math.max(1, imgRect.height);
          wmState.rects.push({
            x: rectX * scaleX,
            y: rectY * scaleY,
            w: rectW * scaleX,
            h: rectH * scaleY,
          });
          dragging = false;
          start = null;
          drawWmOverlay();
        };
        overlay.addEventListener('pointerup', finish);
        overlay.addEventListener('pointercancel', finish);
        overlay.addEventListener('pointerleave', () => {
          if (!dragging) drawWmOverlay();
        });
        window.addEventListener('resize', () => {
          if (!elements.modal.classList.contains('hidden')) {
            setupWmOverlay();
          }
        });
      })();

      async function applyWatermarkRemoval(applyAll = false) {
        if (!wmState.active || wmState.rects.length === 0 || wmState.frameIndex == null) {
          showToast('请先框选水印区域', 'warn');
          return;
        }
        const rectsPayload = wmState.rects.map((rect) => [
          Math.round(rect.x),
          Math.round(rect.y),
          Math.round(rect.x + rect.w),
          Math.round(rect.y + rect.h),
        ]);
        const radiusInput = document.getElementById('wm-radius');
        const radius = radiusInput ? Number(radiusInput.value) || 3 : 3;
        try {
          const response = await fetch(`/frames/${jobId}/${wmState.frameIndex}/inpaint`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ rects: rectsPayload, width: wmState.imgWidth, height: wmState.imgHeight, radius, apply_all: applyAll }),
          });
          const payload = await response.json().catch(() => ({}));
          if (!response.ok || payload.error) {
            throw new Error(payload.error || '去水印失败');
          }
          showToast(applyAll ? '已对全部保留帧去水印' : '已对当前帧去水印', 'success');
          closeViewer();
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '去水印失败', 'error');
        }
      }

      (function wireWmToolbar() {
        const btnOne = document.getElementById('wm-apply-one');
        const btnAll = document.getElementById('wm-apply-all');
        const btnReset = document.getElementById('wm-reset');
        const btnExit = document.getElementById('wm-exit');
        if (btnOne) btnOne.addEventListener('click', () => applyWatermarkRemoval(false));
        if (btnAll) btnAll.addEventListener('click', () => applyWatermarkRemoval(true));
        if (btnReset) btnReset.addEventListener('click', () => {
          wmState.rects = [];
          drawWmOverlay();
        });
        if (btnExit) btnExit.addEventListener('click', closeViewer);
      })();

      async function smoothAll() {
        const strength = Number(elements.globalForm.smooth.value);
        if (!Number.isFinite(strength) || strength <= 0) { showToast('请输入大于 0 的平滑强度', 'warn'); return; }
        const button = document.getElementById('smooth-btn');
        button.disabled = true;
        setLoading(true);
        try {
          await GifWeb.postJson(`/frames/${jobId}/smooth`, { strength });
          showToast('时序平滑完成', 'success');
          await loadFrames(false);
        } catch (error) {
          showToast(error.message || '时序平滑失败', 'error');
        } finally {
          button.disabled = false;
          setLoading(false);
        }
      }

      document.getElementById('smooth-btn').addEventListener('click', smoothAll);
      elements.finalizeBtn.addEventListener('click', finalizeJob);
      elements.batchBtn.addEventListener('click', batchReprocess);
      elements.refreshBtn.addEventListener('click', () => loadFrames(true));
      elements.backBtn.addEventListener('click', () => {
        window.location.href = document.body.dataset.indexUrl;
      });
      elements.modalClose.addEventListener('click', closeViewer);
      elements.modal.addEventListener('click', (event) => {
        if (event.target === elements.modal) {
          closeViewer();
        }
      });

      loadFrames(true);
