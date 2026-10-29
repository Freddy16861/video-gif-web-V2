      const form = document.getElementById('main-form');
      const previewBtn = document.getElementById('preview-btn');
      const previewImg = document.getElementById('preview-image');
      const previewPlaceholder = document.getElementById('preview-placeholder');
      const previewBox = document.getElementById('preview-box');
      const previewOverlay = document.getElementById('preview-overlay');
      const previewMsg = document.getElementById('preview-msg');
      const componentListEl = document.getElementById('component-list');
      const clearComponentBtn = document.getElementById('clear-component');
      const componentInput = document.getElementById('component_bbox');
      const pointsInput = document.getElementById('subject_points');
      const clearPointsBtn = document.getElementById('clear-points');
      const pointsHint = document.getElementById('points-hint');
      const VIDEO_ENGINE = document.body.dataset.videoEngine;
      const cropInputs = {
        left: form.crop_left,
        right: form.crop_right,
        top: form.crop_top,
        bottom: form.crop_bottom,
      };

      let previewTimer = null;
      let lastSignature = '';
      let components = [];
      let imageSize = { width: 0, height: 0 };
      let selectedComponentId = null;
      let cropBox = null;
      let dragState = null;
      let pointerDown = null;  // where the current press started, to tell a click from a drag
      let subjectPoints = [];  // [[x, y, label]] on the preview image; label 1 keep, 0 remove
      let previewMsgValue = '';  // string or thunk, re-rendered on a language switch
      let previewBusy = false;
      const { t } = I18n;

      const setPreviewMsg = (value) => {
        previewMsgValue = value;
        previewMsg.textContent = I18n.text(value);
      };
      const renderPreviewBtn = () => {
        previewBtn.textContent = t(previewBusy ? 'preview.busy' : 'preview.refresh');
      };

      window.onerror = (message, source, lineno, colno, error) => {
        if (previewMsg) {
          setPreviewMsg(() => t('preview.script_error', { message }));
        }
        return false;
      };

      const PRESET_VALUE_FIELDS = ['fps','width','start','duration','threshold','feather','grow','colors','model','output_mode','workers','smooth','crop_left','crop_right','crop_top','crop_bottom'];
      const PRESET_CHECK_FIELDS = ['remove_bg','pingpong','optimize','legacy_flow'];

      const buildFormData = () => {
        const fd = new FormData();
        const fileInput = form.elements['video'];
        const file = fileInput && fileInput.files && fileInput.files[0];
        if (!file) return null;
        fd.append('video', file);
        PRESET_VALUE_FIELDS.forEach((name) => {
          const control = form.elements[name];
          if (control && control.value !== undefined) {
            fd.append(name, control.value);
          }
        });
        if (form.remove_bg.checked) fd.append('remove_bg', 'on');
        if (form.pingpong && form.pingpong.checked) fd.append('pingpong', 'on');
        if (form.optimize && form.optimize.checked) fd.append('optimize', 'on');
        if (form.legacy_flow && form.legacy_flow.checked) fd.append('legacy_flow', 'on');
        if (componentInput.value) fd.append('component_bbox', componentInput.value);
        if (pointsInput.value) fd.append('subject_points', pointsInput.value);
        return fd;
      };

      const videoMode = () => form.remove_bg.checked && form.model.value === VIDEO_ENGINE;

      const renderPoints = () => {
        pointsInput.value = subjectPoints.length ? JSON.stringify(subjectPoints.map((p) => p.map(Math.round))) : '';
        clearPointsBtn.style.display = subjectPoints.length ? 'inline-block' : 'none';
        const keep = subjectPoints.filter((p) => p[2] === 1).length;
        const drop = subjectPoints.length - keep;
        pointsHint.textContent = subjectPoints.length
          ? (drop ? t('points.picked_excluded', { keep, drop }) : t('points.picked', { keep }))
          : videoMode() ? t('points.hint_video')
            : !form.remove_bg.checked ? t('points.hint_remove_bg')
              : t('points.hint_model');
      };

      const clearPoints = (refresh = false) => {
        if (!subjectPoints.length) return;
        subjectPoints = [];
        renderPoints();
        drawOverlay();
        if (refresh) schedulePreview(true);
      };

      const addPoint = (event, pos) => {
        if (!videoMode() || !previewImg.src || !imageSize.width) return;
        const label = event.shiftKey || event.button === 2 ? 0 : 1;
        subjectPoints.push([clamp(pos.x, 0, imageSize.width - 1), clamp(pos.y, 0, imageSize.height - 1), label]);
        renderPoints();
        drawOverlay();
        schedulePreview(true);
      };

      const resetSelection = () => {
        selectedComponentId = null;
        componentInput.value = '';
        renderComponentList();
        drawOverlay(true);
      };

      const schedulePreview = (preserveSelection = false) => {
        if (!preserveSelection) {
          resetSelection();
        }
        if (previewTimer) clearTimeout(previewTimer);
        previewTimer = setTimeout(() => runPreview({ preserveSelection }), 600);
      };

      const clamp = (value, min, max) => Math.min(Math.max(value, min), max);

      const sanitizeMargin = (value) => {
        const num = Number(value);
        if (!Number.isFinite(num) || num < 0) return 0;
        return Math.floor(num);
      };

      const updateCropBoxFromInputs = () => {
        if (!imageSize.width || !imageSize.height) {
          cropBox = null;
          drawOverlay(true);
          return;
        }
        const left = sanitizeMargin(cropInputs.left.value);
        const right = sanitizeMargin(cropInputs.right.value);
        const top = sanitizeMargin(cropInputs.top.value);
        const bottom = sanitizeMargin(cropInputs.bottom.value);

        const maxX = imageSize.width;
        const maxY = imageSize.height;

        const x1 = clamp(left, 0, Math.max(0, maxX - 1));
        const y1 = clamp(top, 0, Math.max(0, maxY - 1));
        const maxRight = Math.max(0, maxX - x1 - 1);
        const maxBottom = Math.max(0, maxY - y1 - 1);
        const x2 = Math.max(x1 + 1, maxX - clamp(right, 0, maxRight));
        const y2 = Math.max(y1 + 1, maxY - clamp(bottom, 0, maxBottom));
        cropBox = { x1, y1, x2, y2 };
        drawOverlay();
      };

      const syncInputsFromCropBox = () => {
        if (!cropBox) return;
        cropInputs.left.value = Math.round(cropBox.x1);
        cropInputs.top.value = Math.round(cropBox.y1);
        cropInputs.right.value = Math.max(0, Math.round(imageSize.width - cropBox.x2));
        cropInputs.bottom.value = Math.max(0, Math.round(imageSize.height - cropBox.y2));
      };

      const toImageCoords = (event) => {
        const rect = previewOverlay.getBoundingClientRect();
        const x = ((event.clientX - rect.left) / rect.width) * imageSize.width;
        const y = ((event.clientY - rect.top) / rect.height) * imageSize.height;
        return { x, y };
      };

      const getHandleType = (pos) => {
        if (!cropBox) return null;
        const { x1, y1, x2, y2 } = cropBox;
        const tolerance = Math.max(10, Math.min(imageSize.width, imageSize.height) * 0.02);
        const nearLeft = Math.abs(pos.x - x1) <= tolerance;
        const nearRight = Math.abs(pos.x - x2) <= tolerance;
        const nearTop = Math.abs(pos.y - y1) <= tolerance;
        const nearBottom = Math.abs(pos.y - y2) <= tolerance;
        const inside = pos.x > x1 && pos.x < x2 && pos.y > y1 && pos.y < y2;

        if (nearLeft && nearTop) return 'tl';
        if (nearRight && nearTop) return 'tr';
        if (nearLeft && nearBottom) return 'bl';
        if (nearRight && nearBottom) return 'br';
        if (nearLeft) return 'left';
        if (nearRight) return 'right';
        if (nearTop) return 'top';
        if (nearBottom) return 'bottom';
        if (inside) return 'move';
        return null;
      };

      const cursorForHandle = (handle) => {
        switch (handle) {
          case 'tl':
          case 'br':
            return 'nwse-resize';
          case 'tr':
          case 'bl':
            return 'nesw-resize';
          case 'left':
          case 'right':
            return 'ew-resize';
          case 'top':
          case 'bottom':
            return 'ns-resize';
          case 'move':
            return 'move';
          default:
            return 'crosshair';
        }
      };

      const updateCursorStyle = (event) => {
        if (!cropBox || !previewImg.src) {
          previewOverlay.style.cursor = 'crosshair';
          return;
        }
        if (dragState) {
          previewOverlay.style.cursor = cursorForHandle(dragState.type);
          return;
        }
        const pos = toImageCoords(event);
        const handle = getHandleType(pos);
        previewOverlay.style.cursor = cursorForHandle(handle);
      };

      const beginDrag = (event) => {
        pointerDown = { x: event.clientX, y: event.clientY };
        if (!cropBox || !previewImg.src) return;
        const pos = toImageCoords(event);
        const handle = getHandleType(pos);
        if (!handle) return;
        event.preventDefault();
        dragState = {
          type: handle,
          pointerId: event.pointerId,
          start: pos,
          original: { ...cropBox },
        };
        previewOverlay.setPointerCapture(event.pointerId);
        previewOverlay.style.cursor = cursorForHandle(handle);
      };

      const applyDrag = (event) => {
        if (!dragState || !cropBox) {
          updateCursorStyle(event);
          return;
        }
        const pos = toImageCoords(event);
        const { type, start, original } = dragState;
        let { x1, y1, x2, y2 } = original;
        const minWidth = 1;
        const minHeight = 1;
        const dx = pos.x - start.x;
        const dy = pos.y - start.y;

        const limit = () => {
          x1 = clamp(x1, 0, imageSize.width - minWidth);
          y1 = clamp(y1, 0, imageSize.height - minHeight);
          x2 = clamp(x2, x1 + minWidth, imageSize.width);
          y2 = clamp(y2, y1 + minHeight, imageSize.height);
        };

        switch (type) {
          case 'move': {
            let moveX = clamp(dx, -original.x1, imageSize.width - original.x2);
            let moveY = clamp(dy, -original.y1, imageSize.height - original.y2);
            x1 = original.x1 + moveX;
            x2 = original.x2 + moveX;
            y1 = original.y1 + moveY;
            y2 = original.y2 + moveY;
            break;
          }
          case 'left':
          case 'tl':
          case 'bl':
            x1 = clamp(original.x1 + dx, 0, original.x2 - minWidth);
            if (type === 'tl') {
              y1 = clamp(original.y1 + dy, 0, original.y2 - minHeight);
            }
            if (type === 'bl') {
              y2 = clamp(original.y2 + dy, original.y1 + minHeight, imageSize.height);
            }
            break;
          case 'right':
          case 'tr':
          case 'br':
            x2 = clamp(original.x2 + dx, original.x1 + minWidth, imageSize.width);
            if (type === 'tr') {
              y1 = clamp(original.y1 + dy, 0, original.y2 - minHeight);
            }
            if (type === 'br') {
              y2 = clamp(original.y2 + dy, original.y1 + minHeight, imageSize.height);
            }
            break;
          case 'top':
            y1 = clamp(original.y1 + dy, 0, original.y2 - minHeight);
            break;
          case 'bottom':
            y2 = clamp(original.y2 + dy, original.y1 + minHeight, imageSize.height);
            break;
          default:
            break;
        }

        limit();
        cropBox = { x1, y1, x2, y2 };
        drawOverlay();
      };

      const finishDrag = (event) => {
        const isClick = pointerDown && event.type === 'pointerup'
          && Math.hypot(event.clientX - pointerDown.x, event.clientY - pointerDown.y) < 5;
        pointerDown = null;
        if (isClick && videoMode() && (!dragState || dragState.type === 'move')) {
          if (dragState) {
            cropBox = { ...dragState.original };
            dragState = null;
          }
          addPoint(event, toImageCoords(event));
          return;
        }
        if (!dragState) return;
        if (event.pointerId !== undefined && dragState.pointerId === event.pointerId) {
          previewOverlay.releasePointerCapture(event.pointerId);
        }
        syncInputsFromCropBox();
        schedulePreview(true);
        dragState = null;
        updateCursorStyle(event);
      };

      const runPreview = async (options = {}) => {
        const { preserveSelection = false } = options;
        if (!preserveSelection) {
          selectedComponentId = null;
          componentInput.value = '';
          renderComponentList();
          drawOverlay(true);
        }

        const data = buildFormData();
        if (!data) {
          setPreviewMsg(() => t('preview.need_file'));
          previewPlaceholder.style.display = 'flex';
          previewImg.src = '';
          drawOverlay(true);
          return;
        }

        const signature = Array.from(data.entries()).map(([k, v]) => `${k}:${v}`).join('|');
        if (signature === lastSignature) return;
        lastSignature = signature;

        previewBtn.disabled = true;
        previewBusy = true;
        renderPreviewBtn();
        setPreviewMsg(() => t('preview.preparing'));
        previewPlaceholder.style.display = 'flex';
        previewImg.src = '';
        components = [];
        renderComponentList();
        drawOverlay(true);

        try {
          const res = await fetch('/preview', { method: 'POST', body: data });
          const json = await res.json();
          if (!res.ok || json.error) throw new Error(json.error || t('preview.failed'));

          components = json.components || [];
          imageSize = { width: json.width, height: json.height };
          document.getElementById('preview-size').textContent = `${json.width} × ${json.height}`;
          renderComponentList();
          updateCropBoxFromInputs();
          previewImg.onload = () => {
            previewPlaceholder.style.display = 'none';
            drawOverlay();
          };
          previewImg.src = json.image;

          const msgKey = videoMode()
            ? (subjectPoints.length ? 'preview.points_used' : 'preview.auto_subject')
            : (components.length ? 'preview.found_subject' : 'preview.no_subject');
          setPreviewMsg(() => t(msgKey));
        } catch (err) {
          previewImg.src = '';
          setPreviewMsg(err.message);
          previewPlaceholder.style.display = 'flex';
          components = [];
          renderComponentList();
          lastSignature = '';
        } finally {
          previewBtn.disabled = false;
          previewBusy = false;
          renderPreviewBtn();
        }
      };

function renderComponentList() {
        componentListEl.innerHTML = '';
        if (!components.length) {
          clearComponentBtn.style.display = 'none';
          return;
        }
        components.forEach((comp, index) => {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.textContent = t('subject.item', { n: index + 1 });
          btn.className = comp.id === selectedComponentId ? 'active' : '';
          btn.addEventListener('click', () => selectComponent(comp));
          componentListEl.appendChild(btn);
        });
        clearComponentBtn.style.display = 'inline-block';
      }

      const selectComponent = (comp) => {
        selectedComponentId = comp.id;
        componentInput.value = JSON.stringify(comp.bbox);
        renderComponentList();
        drawOverlay();
        const { id } = comp;
        setPreviewMsg(() => t('subject.selected', { id }));
      };

      const clearComponent = () => {
        selectedComponentId = null;
        componentInput.value = '';
        renderComponentList();
        drawOverlay();
        setPreviewMsg(() => t('subject.cleared'));
      };

      const themeColor = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

      const drawOverlay = (clearOnly = false) => {
        const ctx = previewOverlay.getContext('2d');
        const accent = themeColor('--accent', '#206747');
        const muted = themeColor('--muted', '#707a74');
        const rect = previewBox.getBoundingClientRect();
        previewOverlay.width = rect.width;
        previewOverlay.height = rect.height;
        ctx.clearRect(0, 0, previewOverlay.width, previewOverlay.height);
        if (clearOnly || !previewImg.src || !imageSize.width || !imageSize.height) return;

        const scaleX = previewOverlay.width / imageSize.width;
        const scaleY = previewOverlay.height / imageSize.height;

        if (cropBox) {
          const x = cropBox.x1 * scaleX;
          const y = cropBox.y1 * scaleY;
          const w = (cropBox.x2 - cropBox.x1) * scaleX;
          const h = (cropBox.y2 - cropBox.y1) * scaleY;
          const fullCover = cropBox.x1 <= 0 && cropBox.y1 <= 0 && cropBox.x2 >= imageSize.width && cropBox.y2 >= imageSize.height;

          if (!fullCover) {
            ctx.fillStyle = 'rgba(10, 20, 15, 0.5)';
            ctx.fillRect(0, 0, previewOverlay.width, previewOverlay.height);
            ctx.clearRect(x, y, w, h);
          }

          ctx.save();
          ctx.lineWidth = 2;
          ctx.setLineDash([]);
          ctx.strokeStyle = accent;
          ctx.strokeRect(x, y, w, h);

          const handleSize = Math.max(8, Math.min(16, Math.min(w, h) * 0.12));
          const half = handleSize / 2;
          const handlePoints = [
            [x, y],
            [x + w / 2, y],
            [x + w, y],
            [x, y + h / 2],
            [x + w, y + h / 2],
            [x, y + h],
            [x + w / 2, y + h],
            [x + w, y + h],
          ];
          ctx.fillStyle = accent;
          handlePoints.forEach(([hx, hy]) => {
            ctx.fillRect(hx - half, hy - half, handleSize, handleSize);
          });
          ctx.restore();
        }

        if (components.length) {
          ctx.lineWidth = 1.5;
          ctx.setLineDash([6, 4]);
          components.forEach((comp) => {
            const [x1, y1, x2, y2] = comp.bbox;
            const x = x1 * scaleX;
            const y = y1 * scaleY;
            const w = (x2 - x1) * scaleX;
            const h = (y2 - y1) * scaleY;
            ctx.strokeStyle = comp.id === selectedComponentId ? accent : muted;
            ctx.strokeRect(x, y, w, h);
          });
        }
        subjectPoints.forEach(([px, py, label]) => {
          ctx.beginPath();
          ctx.arc(px * scaleX, py * scaleY, 7, 0, Math.PI * 2);
          ctx.fillStyle = label ? accent : themeColor('--error', '#b3261e');
          ctx.fill();
          ctx.lineWidth = 2;
          ctx.strokeStyle = '#ffffff';
          ctx.stroke();
        });
      };

      form.addEventListener('change', (e) => {
        if (['video', 'start', 'width'].includes(e.target.name)) clearPoints();
        if (['model', 'remove_bg'].includes(e.target.name)) renderPoints();
        if (e.target.name === 'video') {
          lastSignature = '';
          resetSelection();
          updateCropBoxFromInputs();
          schedulePreview();
          return;
        }
        if (['crop_left', 'crop_right', 'crop_top', 'crop_bottom'].includes(e.target.name)) {
          clearPoints();
          updateCropBoxFromInputs();
          schedulePreview(true);
          return;
        }
        schedulePreview();
      });

      form.addEventListener('input', (e) => {
        if (['crop_left', 'crop_right', 'crop_top', 'crop_bottom'].includes(e.target.name)) {
          updateCropBoxFromInputs();
        }
      });

      previewOverlay.addEventListener('pointerdown', beginDrag);
      previewOverlay.addEventListener('pointermove', (event) => {
        applyDrag(event);
      });
      previewOverlay.addEventListener('pointerup', finishDrag);
      previewOverlay.addEventListener('pointercancel', finishDrag);
      previewOverlay.addEventListener('contextmenu', (event) => {
        if (videoMode()) event.preventDefault();
      });
      previewOverlay.addEventListener('pointerleave', (event) => {
        if (!dragState) updateCursorStyle(event);
      });

      previewBtn.addEventListener('click', () => runPreview());
      clearComponentBtn.addEventListener('click', clearComponent);
      clearPointsBtn.addEventListener('click', () => clearPoints(true));
      window.addEventListener('resize', () => drawOverlay());

      updateCropBoxFromInputs();
      renderPoints();

      // Plain-language note under the model picker: what the selected model is for.
      const modelHelp = document.getElementById('model-help');
      const renderModelHelp = () => {
        const option = form.model.selectedOptions[0];
        modelHelp.hidden = !option;
        if (!option) return;
        modelHelp.innerHTML = '';
        const name = document.createElement('b');
        name.textContent = option.textContent.trim();
        modelHelp.append(name, I18n.tOr(`model.${option.value}.help`, option.dataset.help || ''));
      };
      form.model.addEventListener('change', renderModelHelp);
      renderModelHelp();

      // The same kind of note for the output format: where that file can be used.
      const modeHelp = document.getElementById('mode-help');
      const renderModeHelp = () => {
        const radio = form.querySelector('input[name="output_mode"]:checked');
        modeHelp.hidden = !radio;
        if (!radio) return;
        modeHelp.innerHTML = '';
        const name = document.createElement('b');
        name.textContent = radio.closest('label').textContent.trim();
        modeHelp.append(name, I18n.tOr(`mode.${radio.value}.use`, radio.dataset.use || ''));
      };
      form.querySelectorAll('input[name="output_mode"]').forEach((radio) => radio.addEventListener('change', renderModeHelp));
      renderModeHelp();
      renderPreviewBtn();

      I18n.onLanguageChange(() => {
        renderPoints();
        renderPreviewBtn();
        renderComponentList();
        setPreviewMsg(previewMsgValue);
        renderModelHelp();
        renderModeHelp();
      });

/* ---- parameter presets (stored server-side in data/presets.json) ---- */
(() => {
  const select = document.getElementById('preset-select');
  const loadBtn = document.getElementById('preset-load');
  const saveBtn = document.getElementById('preset-save');
  const deleteBtn = document.getElementById('preset-delete');
  let presets = {};

  const collectValues = () => {
    const values = {};
    PRESET_VALUE_FIELDS.forEach((name) => {
      const control = form.elements[name];
      if (control && control.value !== '') values[name] = control.value;
    });
    PRESET_CHECK_FIELDS.forEach((name) => {
      if (form.elements[name]) values[name] = form.elements[name].checked;
    });
    return values;
  };

  const applyValues = (values) => {
    PRESET_VALUE_FIELDS.forEach((name) => {
      const control = form.elements[name];
      if (control) control.value = values[name] ?? (name === 'output_mode' ? 'gif' : control.defaultValue);
    });
    PRESET_CHECK_FIELDS.forEach((name) => {
      if (form.elements[name]) form.elements[name].checked = Boolean(values[name]);
    });
    if (form.model.selectedIndex < 0) form.model.selectedIndex = 0;  // preset saved with a removed model
    renderModelHelp();
    renderModeHelp();
    renderPoints();
    updateCropBoxFromInputs();
    form.start.dispatchEvent(new Event('input', { bubbles: true }));  // let the trim timeline pick up start/duration
    schedulePreview();
  };

  const renderPresets = (selected) => {
    select.replaceChildren(new Option(t('preset.group'), ''));
    select.options[0].dataset.i18n = 'preset.group';
    Object.keys(presets).sort().forEach((name) => {
      const option = document.createElement('option');
      option.value = name;
      option.textContent = name;
      select.appendChild(option);
    });
    if (selected && presets[selected]) select.value = selected;
  };

  const refresh = async (selected) => {
    try {
      const res = await fetch('/api/presets');
      presets = res.ok ? await res.json() : {};
    } catch (_) {
      presets = {};
    }
    renderPresets(selected);
  };

  loadBtn.addEventListener('click', () => {
    const values = presets[select.value];
    if (!values) { setPreviewMsg(() => t('preset.pick_first')); return; }
    applyValues(values);
    const name = select.value;
    setPreviewMsg(() => t('preset.loaded', { name }));
  });

  saveBtn.addEventListener('click', async () => {
    const name = window.prompt(t('preset.name_prompt'), select.value || '');
    if (!name || !name.trim()) return;
    try {
      const result = await GifWeb.postJson('/api/presets', { name: name.trim(), values: collectValues() });
      await refresh(result.name);
      setPreviewMsg(() => t('preset.saved', { name: result.name }));
    } catch (err) {
      setPreviewMsg(err.message);
    }
  });

  deleteBtn.addEventListener('click', async () => {
    const name = select.value;
    if (!name || !window.confirm(t('preset.confirm_delete', { name }))) return;
    try {
      await GifWeb.postJson(`/api/presets?name=${encodeURIComponent(name)}`, undefined, 'DELETE');
      await refresh();
      setPreviewMsg(() => t('preset.deleted', { name }));
    } catch (err) {
      setPreviewMsg(err.message);
    }
  });

  refresh();
})();

/* ---- trim timeline: pick start/end on the video itself; writes the start/duration fields ---- */
(() => {
  const trim = document.getElementById('trim');
  const video = document.getElementById('trim-video');
  const startRange = document.getElementById('trim-start');
  const endRange = document.getElementById('trim-end');
  const fill = document.getElementById('trim-fill');
  const readout = document.getElementById('trim-readout');
  const note = document.getElementById('trim-note');
  const startLabel = document.getElementById('trim-start-label');
  const endLabel = document.getElementById('trim-end-label');
  const playBtn = document.getElementById('trim-play');
  const resetBtn = document.getElementById('trim-reset');
  const input = form.elements['video'];
  const maxFrames = Number(trim.dataset.maxFrames) || 0;
  const MIN_LEN = 0.1;
  let total = 0;
  let objectUrl = null;

  const fmt = (s) => {
    const m = Math.floor(s / 60);
    return `${m}:${(s - m * 60).toFixed(1).padStart(4, '0')}`;
  };
  const values = () => [Number(startRange.value), Number(endRange.value)];

  const renderPlayBtn = () => {
    playBtn.textContent = t(video.paused ? 'trim.play' : 'trim.stop');
  };

  const render = () => {
    if (!total) return;
    const [s, e] = values();
    fill.style.left = `${(s / total) * 100}%`;
    fill.style.width = `${((e - s) / total) * 100}%`;
    // When both thumbs sit at the right end, the start thumb must stay grabbable.
    startRange.style.zIndex = s > total - 1 ? 2 : '';
    startLabel.textContent = fmt(s);
    endLabel.textContent = fmt(e);
    const fps = Number(form.fps.value) || 12;
    const frames = Math.round((e - s) * fps);
    const over = maxFrames && frames > maxFrames;
    readout.textContent = t('trim.readout', { from: fmt(s), to: fmt(e), seconds: (e - s).toFixed(1), frames });
    readout.classList.toggle('is-warn', Boolean(over));
    note.textContent = over ? t('trim.over', { max: maxFrames, seconds: (maxFrames / fps).toFixed(1) }) : t('trim.note');
  };

  // start/duration fields -> timeline (panel edits, presets, a new video)
  const readFields = () => {
    if (!total) return;
    const s = clamp(Number(form.start.value) || 0, 0, total - MIN_LEN);
    const d = Number(form.duration.value) || 0;
    startRange.value = s;
    endRange.value = d > 0 ? Math.min(total, s + d) : total;
    render();
  };

  // timeline -> start/duration fields; only a new start changes the preview frame
  const writeFields = () => {
    const [s, e] = values();
    const prevStart = Number(form.start.value) || 0;
    form.start.value = String(s);
    form.duration.value = e >= total - MIN_LEN ? '0' : (e - s).toFixed(1);
    if (Math.abs(prevStart - s) > 1e-6) form.start.dispatchEvent(new Event('change', { bubbles: true }));
  };

  const seek = (t) => {
    video.pause();
    renderPlayBtn();
    if (Number.isFinite(t)) video.currentTime = t;
  };

  startRange.addEventListener('input', () => {
    const [s, e] = values();
    if (s > e - MIN_LEN) startRange.value = Math.max(0, e - MIN_LEN);
    seek(Number(startRange.value));
    render();
  });
  endRange.addEventListener('input', () => {
    const [s, e] = values();
    if (e < s + MIN_LEN) endRange.value = Math.min(total, s + MIN_LEN);
    seek(Number(endRange.value));
    render();
  });
  startRange.addEventListener('change', writeFields);
  endRange.addEventListener('change', writeFields);

  resetBtn.addEventListener('click', () => {
    startRange.value = 0;
    endRange.value = total;
    seek(0);
    render();
    writeFields();
  });

  playBtn.addEventListener('click', () => {
    if (!video.paused) { seek(Number(startRange.value)); return; }
    const [s, e] = values();
    if (video.currentTime < s || video.currentTime >= e - 0.05) video.currentTime = s;
    video.play().then(renderPlayBtn).catch(() => {});
  });
  video.addEventListener('timeupdate', () => {
    if (!video.paused && video.currentTime >= Number(endRange.value)) seek(Number(startRange.value));
  });

  video.addEventListener('loadedmetadata', () => {
    total = Number.isFinite(video.duration) ? Math.floor(video.duration * 10) / 10 : 0;
    trim.hidden = total < MIN_LEN * 2;
    if (trim.hidden) return;
    startRange.max = total;
    endRange.max = total;
    readFields();
    if ((Number(form.start.value) || 0) !== Number(startRange.value)) writeFields();  // start was past the end
    seek(Number(startRange.value));
  });
  video.addEventListener('error', () => { total = 0; trim.hidden = true; });

  input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    if (objectUrl) URL.revokeObjectURL(objectUrl);
    objectUrl = null;
    total = 0;
    trim.hidden = true;
    if (file && file.type.startsWith('video/')) {
      objectUrl = URL.createObjectURL(file);
      video.src = objectUrl;
    } else {
      video.removeAttribute('src');
      video.load();
    }
  });

  form.addEventListener('input', (e) => { if (['start', 'duration', 'fps'].includes(e.target.name)) readFields(); });
  form.addEventListener('change', (e) => { if (['start', 'duration', 'fps'].includes(e.target.name)) readFields(); });
  note.textContent = t('trim.note');
  renderPlayBtn();
  I18n.onLanguageChange(() => { renderPlayBtn(); if (total) render(); else note.textContent = t('trim.note'); });
})();

/* ---- main card: drop zone, file status, preview card visibility, shortcuts ---- */
(() => {
  const zone = document.getElementById('dropzone');
  const title = document.getElementById('dz-title');
  const fileStatus = document.getElementById('file-status');
  const inputCount = document.getElementById('input-count');
  const resultCard = document.getElementById('resultCard');
  const input = form.elements['video'];

  const sync = () => {
    const file = input.files && input.files[0];
    zone.classList.toggle('has-file', Boolean(file));
    title.textContent = file ? file.name : t('home.drop');
    fileStatus.textContent = t(file ? (file.type.startsWith('image/') && file.type !== 'image/gif' ? 'home.image_selected' : 'home.video_selected') : 'home.choose');
    inputCount.textContent = file ? (file.size < 1048576 ? `${Math.max(1, Math.round(file.size / 1024))} KB` : `${(file.size / 1048576).toFixed(file.size > 10485760 ? 0 : 1)} MB`) : t('home.supported');
    resultCard.hidden = !file;
  };
  input.addEventListener('change', sync);
  ['dragenter', 'dragover'].forEach((type) => zone.addEventListener(type, () => zone.classList.add('is-over')));
  ['dragleave', 'drop'].forEach((type) => zone.addEventListener(type, () => zone.classList.remove('is-over')));

  document.getElementById('btn-clear').addEventListener('click', () => {
    input.value = '';
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
  form.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      if (form.reportValidity()) form.requestSubmit();
    }
  });
  new MutationObserver(() => drawOverlay()).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  I18n.onLanguageChange(sync);
  sync();
})();
