      const form = document.getElementById('main-form');
      const previewBtn = document.getElementById('preview-btn');
      const detectWatermarkBtn = document.getElementById('detect-watermark');
      const applyWatermarkBtn = document.getElementById('apply-watermark');
      const removeWatermarkCheckbox = form.remove_watermark;
      const watermarkRadiusInput = form.watermark_radius;
      const previewImg = document.getElementById('preview-image');
      const previewPlaceholder = document.getElementById('preview-placeholder');
      const previewBox = document.getElementById('preview-box');
      const previewOverlay = document.getElementById('preview-overlay');
      const previewMsg = document.getElementById('preview-msg');
      const componentListEl = document.getElementById('component-list');
      const clearComponentBtn = document.getElementById('clear-component');
      const componentInput = document.getElementById('component_bbox');
      const watermarkListEl = document.getElementById('watermark-list');
      const clearWatermarkBtn = document.getElementById('clear-watermark');
      const watermarkInput = document.getElementById('watermark_boxes');
      const cropInputs = {
        left: form.crop_left,
        right: form.crop_right,
        top: form.crop_top,
        bottom: form.crop_bottom,
      };

      let previewTimer = null;
      let lastSignature = '';
      let components = [];
      let watermarks = [];
      let imageSize = { width: 0, height: 0 };
      let selectedComponentId = null;
      let cropBox = null;
      let dragState = null;

      window.onerror = (message, source, lineno, colno, error) => {
        if (previewMsg) {
          previewMsg.textContent = `脚本错误: ${message}`;
        }
        return false;
      };

      const PRESET_VALUE_FIELDS = ['fps','width','threshold','feather','grow','colors','model','output_mode','workers','smooth','crop_left','crop_right','crop_top','crop_bottom','watermark_radius'];
      const PRESET_CHECK_FIELDS = ['remove_bg','remove_watermark','pingpong','optimize','legacy_flow'];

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
        if (removeWatermarkCheckbox && removeWatermarkCheckbox.checked) fd.append('remove_watermark', 'on');
        if (form.pingpong && form.pingpong.checked) fd.append('pingpong', 'on');
        if (form.optimize && form.optimize.checked) fd.append('optimize', 'on');
        if (form.legacy_flow && form.legacy_flow.checked) fd.append('legacy_flow', 'on');
        if (componentInput.value) fd.append('component_bbox', componentInput.value);
        if (watermarkInput.value) fd.append('watermark_boxes', watermarkInput.value);
        return fd;
      };

      const resetSelection = () => {
        selectedComponentId = null;
        componentInput.value = '';
        renderComponentList();
        watermarks = [];
        watermarkInput.value = '';
        renderWatermarkList();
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
        const { detectWatermark = false, preserveSelection = false } = options;
        const previousSelections = new Map();
        if (preserveSelection && watermarks.length) {
          watermarks.forEach((wm) => {
            const bbox = getWatermarkBbox(wm);
            if (!bbox) return;
            previousSelections.set(watermarkKey(bbox.map((value) => Math.round(Number(value)))), wm.selected !== false);
          });
        } else {
          selectedComponentId = null;
          componentInput.value = '';
          renderComponentList();
          watermarks = [];
          watermarkInput.value = '';
          renderWatermarkList();
          drawOverlay(true);
        }

        const data = buildFormData();
        if (!data) {
          previewMsg.textContent = '请先选择文件才能预览';
          previewPlaceholder.style.display = 'flex';
          previewImg.src = '';
          drawOverlay(true);
          return;
        }

        const hasSelection = Boolean(watermarkInput.value && watermarkInput.value.length);
        const detectNow = detectWatermark || ((removeWatermarkCheckbox && removeWatermarkCheckbox.checked) && !hasSelection);
        if (detectWatermark) {
          lastSignature = '';
        }
        if (detectNow) {
          if (typeof data.delete === 'function') data.delete('detect_watermark');
          data.append('detect_watermark', 'on');
        }

        const signature = Array.from(data.entries()).map(([k, v]) => `${k}:${v}`).join('|');
        if (signature === lastSignature && !detectWatermark) return;
        lastSignature = signature;

        previewBtn.disabled = true;
        previewBtn.textContent = '生成中...';
        previewMsg.textContent = '正在准备预览...';
        previewPlaceholder.style.display = 'flex';
        previewImg.src = '';
        components = [];
        renderComponentList();
        drawOverlay(true);

        try {
          const res = await fetch('/preview', { method: 'POST', body: data });
          const json = await res.json();
          if (!res.ok || json.error) throw new Error(json.error || '预览失败');

          components = json.components || [];
          imageSize = { width: json.width, height: json.height };
          document.getElementById('preview-size').textContent = `${json.width} × ${json.height}`;
          const rawWatermarks = json.watermarks || [];
          watermarks = rawWatermarks
            .map((wm, index) => {
              const bboxRaw = getWatermarkBbox(wm);
              if (!Array.isArray(bboxRaw) || bboxRaw.length !== 4) return null;
              const bbox = bboxRaw.map((value) => Math.round(Number(value)));
              const key = watermarkKey(bbox);
              const selected = previousSelections.has(key) ? previousSelections.get(key) : true;
              const base = Array.isArray(wm) ? {} : { ...wm };
              const area = base.area && Number(base.area) > 0 ? Number(base.area) : Math.max(1, (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]));
              const score = typeof base.score === 'number' ? base.score : 1.0;
              return { ...base, id: base.id ?? index + 1, bbox, area, score, selected };
            })
            .filter(Boolean);

          renderComponentList();
          renderWatermarkList();
          updateCropBoxFromInputs();
          previewImg.onload = () => {
            previewPlaceholder.style.display = 'none';
            drawOverlay();
          };
          previewImg.src = json.image;

          const componentMsg = components.length
            ? '检测到主体，可点击下方按钮仅保留该区域。'
            : '未检测到明显主体，可调整阈值或模型后重试。';
          let watermarkMsg = '';
          if (detectNow) {
            watermarkMsg = watermarks.length
              ? ` 检测到 ${watermarks.length} 处疑似水印，可在下方勾选需要去除的区域。`
              : ' 未检测到明显水印，可尝试手动框选。';
          } else if (removeWatermarkCheckbox && removeWatermarkCheckbox.checked) {
            const selectedCount = watermarks.filter((wm) => wm.selected !== false).length;
            watermarkMsg = selectedCount
              ? ` 已选择 ${selectedCount} 处水印，将在处理时统一去除。`
              : ' 当前未选择水印，将跳过自动去除。';
          }
          previewMsg.textContent = componentMsg + watermarkMsg;
        } catch (err) {
          previewImg.src = '';
          previewMsg.textContent = err.message;
          previewPlaceholder.style.display = 'flex';
          components = [];
          renderComponentList();
          watermarks = [];
          renderWatermarkList();
          lastSignature = '';
        } finally {
          previewBtn.disabled = false;
          previewBtn.textContent = '刷新预览 ↻';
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
          btn.textContent = `主体 ${index + 1}`;
          btn.className = comp.id === selectedComponentId ? 'active' : '';
          btn.addEventListener('click', () => selectComponent(comp));
          componentListEl.appendChild(btn);
        });
        clearComponentBtn.style.display = 'inline-block';
      }

      function watermarkKey(bbox) {
        return bbox.map((value) => Math.round(Number(value))).join(',');
      }

      function getWatermarkBbox(wm) {
        if (Array.isArray(wm)) return wm;
        if (wm && Array.isArray(wm.bbox)) return wm.bbox;
        return null;
      }

      function updateWatermarkInput() {
        if (!watermarkInput) return;
        const selected = watermarks
          .filter((wm) => wm && wm.selected !== false)
          .map((wm) => {
            const bbox = getWatermarkBbox(wm);
            return bbox ? bbox.map((value) => Math.round(Number(value))) : null;
          })
          .filter(Boolean);
        watermarkInput.value = selected.length ? JSON.stringify(selected) : '';
        if (clearWatermarkBtn) {
          clearWatermarkBtn.style.display = watermarks.length ? 'inline-block' : 'none';
        }
      }

      function renderWatermarkList() {
        if (!watermarkListEl) return;
        watermarkListEl.innerHTML = '';
        if (!watermarks.length) {
          if (clearWatermarkBtn) clearWatermarkBtn.style.display = 'none';
          updateWatermarkInput();
          return;
        }
        watermarks.forEach((wm, index) => {
          const bbox = getWatermarkBbox(wm);
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.textContent = `水印 ${index + 1}`;
          btn.className = wm && wm.selected === false ? '' : 'active';
          btn.addEventListener('click', () => {
            if (wm) wm.selected = wm.selected === false;
            renderWatermarkList();
            drawOverlay();
          });
          watermarkListEl.appendChild(btn);
        });
        if (clearWatermarkBtn) clearWatermarkBtn.style.display = 'inline-block';
        updateWatermarkInput();
      }

      function clearWatermarkSelection() {
        watermarks.forEach((wm) => {
          if (wm) wm.selected = false;
        });
        renderWatermarkList();
        drawOverlay();
      }

      const selectComponent = (comp) => {
        selectedComponentId = comp.id;
        componentInput.value = JSON.stringify(comp.bbox);
        renderComponentList();
        drawOverlay();
        previewMsg.textContent = `已选择主体 ${comp.id}，将仅保留该区域。`;
      };

      const clearComponent = () => {
        selectedComponentId = null;
        componentInput.value = '';
        renderComponentList();
        drawOverlay();
        previewMsg.textContent = '已清除主体选区。';
      };

      const themeColor = (name, fallback) => getComputedStyle(document.documentElement).getPropertyValue(name).trim() || fallback;

      const drawOverlay = (clearOnly = false) => {
        const ctx = previewOverlay.getContext('2d');
        const accent = themeColor('--accent', '#206747');
        const muted = themeColor('--muted', '#707a74');
        const warn = themeColor('--warn', '#916114');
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
        if (watermarks.length) {
          watermarks.forEach((wm) => {
            const bbox = getWatermarkBbox(wm);
            if (!Array.isArray(bbox) || bbox.length !== 4) return;
            const [x1, y1, x2, y2] = bbox;
            const x = x1 * scaleX;
            const y = y1 * scaleY;
            const w = (x2 - x1) * scaleX;
            const h = (y2 - y1) * scaleY;
            if (w <= 0 || h <= 0) return;
            const isSelected = wm && wm.selected !== false;
            ctx.setLineDash(isSelected ? [] : [4, 4]);
            ctx.lineWidth = isSelected ? 2 : 1.5;
            ctx.strokeStyle = isSelected ? warn : muted;
            ctx.fillStyle = isSelected ? 'rgba(200, 140, 30, 0.28)' : 'rgba(120, 130, 125, 0.16)';
            ctx.fillRect(x, y, w, h);
            ctx.strokeRect(x, y, w, h);
          });
          ctx.setLineDash([]);
        }
      };

      form.addEventListener('change', (e) => {
        if (e.target.name === 'video') {
          lastSignature = '';
          resetSelection();
          updateCropBoxFromInputs();
          schedulePreview();
          return;
        }
        if (['crop_left', 'crop_right', 'crop_top', 'crop_bottom'].includes(e.target.name)) {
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
      previewOverlay.addEventListener('pointerleave', (event) => {
        if (!dragState) updateCursorStyle(event);
      });

      previewBtn.addEventListener('click', () => runPreview());
      clearComponentBtn.addEventListener('click', clearComponent);
      if (detectWatermarkBtn) detectWatermarkBtn.addEventListener('click', () => runPreview({ detectWatermark: true, preserveSelection: true }));
      if (applyWatermarkBtn) applyWatermarkBtn.addEventListener('click', () => {
        if (removeWatermarkCheckbox) removeWatermarkCheckbox.checked = true;
        runPreview({ preserveSelection: true });
      });
      if (clearWatermarkBtn) clearWatermarkBtn.addEventListener('click', clearWatermarkSelection);
      if (removeWatermarkCheckbox) removeWatermarkCheckbox.addEventListener('change', (event) => {
        if (!event.target.checked) {
          clearWatermarkSelection();
          watermarkInput.value = '';
        }
      });
      window.addEventListener('resize', () => drawOverlay());

      updateCropBoxFromInputs();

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
    updateCropBoxFromInputs();
    schedulePreview();
  };

  const renderPresets = (selected) => {
    select.innerHTML = '<option value="">参数预设</option>';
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
    if (!values) { previewMsg.textContent = '请先选择一个预设'; return; }
    applyValues(values);
    previewMsg.textContent = `已载入预设「${select.value}」`;
  });

  saveBtn.addEventListener('click', async () => {
    const name = window.prompt('预设名称', select.value || '');
    if (!name || !name.trim()) return;
    try {
      const result = await GifWeb.postJson('/api/presets', { name: name.trim(), values: collectValues() });
      await refresh(result.name);
      previewMsg.textContent = `预设「${result.name}」已保存`;
    } catch (err) {
      previewMsg.textContent = err.message;
    }
  });

  deleteBtn.addEventListener('click', async () => {
    const name = select.value;
    if (!name || !window.confirm(`删除预设「${name}」？`)) return;
    try {
      await GifWeb.postJson(`/api/presets?name=${encodeURIComponent(name)}`, undefined, 'DELETE');
      await refresh();
      previewMsg.textContent = `预设「${name}」已删除`;
    } catch (err) {
      previewMsg.textContent = err.message;
    }
  });

  refresh();
})();

/* ---- main card: drop zone, file status, preview card visibility, shortcuts ---- */
(() => {
  const zone = document.getElementById('dropzone');
  const title = document.getElementById('dz-title');
  const fileStatus = document.getElementById('file-status');
  const inputCount = document.getElementById('input-count');
  const resultCard = document.getElementById('resultCard');
  const input = form.elements['video'];
  const idleTitle = title.textContent;
  const idleStatus = fileStatus.textContent;
  const idleCount = inputCount.textContent;

  const sync = () => {
    const file = input.files && input.files[0];
    zone.classList.toggle('has-file', Boolean(file));
    title.textContent = file ? file.name : idleTitle;
    fileStatus.textContent = file ? (file.type.startsWith('image/') && file.type !== 'image/gif' ? '已选择图片' : '已选择视频') : idleStatus;
    inputCount.textContent = file ? (file.size < 1048576 ? `${Math.max(1, Math.round(file.size / 1024))} KB` : `${(file.size / 1048576).toFixed(file.size > 10485760 ? 0 : 1)} MB`) : idleCount;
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
  sync();
})();
