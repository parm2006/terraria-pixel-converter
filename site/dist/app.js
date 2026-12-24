const $ = (selector) => document.querySelector(selector);

const elements = {
  fileInput: $("#fileInput"),
  dropzone: $("#dropzone"),
  fileName: $("#fileName"),
  dropIcon: $("#dropIcon"),
  engineStatus: $("#engineStatus"),
  convertButton: $("#convertButton"),
  errorMessage: $("#errorMessage"),
  resultCanvas: $("#resultCanvas"),
  cellTooltip: $("#cellTooltip"),
  emptyState: $("#emptyState"),
  realStat: $("#realStat"),
  gridStat: $("#gridStat"),
  visibleStat: $("#visibleStat"),
  timeStat: $("#timeStat"),
  zoom: $("#zoom"),
  zoomValue: $("#zoomValue"),
  fitZoom: $("#fitZoom"),
  holdOriginal: $("#holdOriginal"),
  originalBadge: $("#originalBadge"),
  showGrid: $("#showGrid"),
  materialTotal: $("#materialTotal"),
  materialSearch: $("#materialSearch"),
  materialRows: $("#materialRows"),
  downloadClean: $("#downloadClean"),
  downloadMapped: $("#downloadMapped"),
  downloadTedit: $("#downloadTedit"),
  downloadCsv: $("#downloadCsv"),
  contrastToggle: $("#contrastToggle"),
  liveStatus: $("#liveStatus"),
  loadingOverlay: $("#loadingOverlay"),
  pixelWidth: $("#pixelWidth"),
  pixelWidthNumber: $("#pixelWidthNumber"),
  pixelWidthValue: $("#pixelWidthValue"),
  targetWidth: $("#targetWidth"),
  targetHeight: $("#targetHeight"),
  tolerance: $("#tolerance"),
  toleranceNumber: $("#toleranceNumber"),
  toleranceValue: $("#toleranceValue"),
  binSize: $("#binSize"),
  binSizeNumber: $("#binSizeNumber"),
  binSizeValue: $("#binSizeValue"),
  removeBackground: $("#removeBackground"),
  paletteMode: $("#paletteMode"),
};

const state = {
  apiReady: false,
  wasmReady: false,
  worker: null,
  paletteMaterials: [],
  teditVersions: null,
  loadedFileKey: null,
  hasConvertedCurrentFile: false,
  countedCurrentFile: false,
  lastGridKey: "",
  liveTimer: null,
  livePending: false,
  jobId: 0,
  activeJobId: 0,
  matching: false,
  blockIds: null,
  file: null,
  result: null,
  cleanedImage: null,
  mappedImage: null,
  originalImage: null,
  showOriginal: false,
  cleanedPixelContext: null,
  colorLookup: new Map(),
  processing: false,
  pixelWidthMode: "auto",
  pendingJobs: new Map(),
};

function announce(message) {
  elements.liveStatus.textContent = "";
  requestAnimationFrame(() => { elements.liveStatus.textContent = message; });
}

function showError(message) {
  elements.errorMessage.textContent = message;
  elements.errorMessage.hidden = false;
  announce(message);
}

function readableError(value, fallback) {
  if (typeof value === "string" && value.trim()) return value;
  if (Array.isArray(value)) {
    const messages = value.map((item) => readableError(item, "")).filter(Boolean);
    if (messages.length) return messages.join(" ");
  }
  if (value && typeof value === "object") {
    for (const key of ["message", "msg", "detail", "error"]) {
      const message = readableError(value[key], "");
      if (message) return message;
    }
  }
  return fallback;
}

function clearError() {
  elements.errorMessage.hidden = true;
  elements.errorMessage.textContent = "";
}

function updateConvertState() {
  elements.convertButton.disabled = (!state.wasmReady && !state.apiReady) || !state.file || state.processing;
}

function bindRange(range, number, output, format = (value) => value) {
  const sync = (source, target) => {
    const minimum = Number(target.min || 0);
    const maximum = Number(target.max || 255);
    const value = Math.max(minimum, Math.min(maximum, Number(source.value) || 0));
    source.value = String(value);
    target.value = String(value);
    output.textContent = format(value);
  };
  range.addEventListener("input", () => sync(range, number));
  number.addEventListener("input", () => sync(number, range));
  sync(range, number);
}

// Piecewise log/exp slider: exact 1px steps for 0..16, exponential curve from 16..256.
function sliderPosToPixelWidth(pos) {
  const p = Math.max(0, Math.min(100, Math.round(Number(pos) || 0)));
  if (p <= 16) return p;
  return Math.min(256, Math.max(16, Math.round(16 * Math.pow(256 / 16, (p - 16) / 84))));
}

function pixelWidthToSliderPos(px) {
  const v = Math.max(0, Math.min(256, Math.round(Number(px) || 0)));
  if (v <= 16) return v;
  return Math.min(100, Math.max(16, Math.round(16 + 84 * (Math.log(v / 16) / Math.log(16)))));
}

function setPixelWidth(value, mode = state.pixelWidthMode) {
  const maximum = Number(elements.pixelWidthNumber.max || 256);
  const rawValue = Math.max(0, Math.round(Number(value) || 0));
  const clampedValue = Math.min(maximum, rawValue);
  state.pixelWidthMode = rawValue === 0 ? "auto" : mode;
  elements.pixelWidth.max = "100";
  elements.pixelWidth.value = String(pixelWidthToSliderPos(clampedValue));
  elements.pixelWidthNumber.value = String(clampedValue);
  elements.pixelWidthValue.textContent = state.pixelWidthMode === "auto"
    ? (rawValue ? `Auto · ${rawValue}px` : "Auto")
    : `${clampedValue}px`;
}

elements.pixelWidth.addEventListener("input", () => {
  setPixelWidth(sliderPosToPixelWidth(elements.pixelWidth.value), "manual");
  scheduleLiveConvert(120);
});
elements.pixelWidthNumber.addEventListener("input", () => {
  setPixelWidth(elements.pixelWidthNumber.value, "manual");
  scheduleLiveConvert(120);
});
setPixelWidth(0, "auto");
bindRange(elements.tolerance, elements.toleranceNumber, elements.toleranceValue);
bindRange(elements.binSize, elements.binSizeNumber, elements.binSizeValue);

function canvasFromRgba(rgbaBuffer, width, height) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.putImageData(new ImageData(new Uint8ClampedArray(rgbaBuffer), width, height), 0, 0);
  return { canvas, ctx };
}

function setShoppingListStatus(text) {
  elements.materialRows.replaceChildren();
  const row = document.createElement("tr");
  row.className = "placeholder-row";
  const cell = document.createElement("td");
  cell.colSpan = 3;
  cell.textContent = text;
  row.append(cell);
  elements.materialRows.append(row);
}

function initWasmWorker() {
  if (typeof Worker === "undefined" || typeof WebAssembly === "undefined") return;
  try {
    const worker = new Worker("/worker.js?v=3");
    state.worker = worker;
    worker.onmessage = (event) => {
      const msg = event.data || {};
      if (msg.type === "ready") {
        state.wasmReady = true;
        state.paletteMaterials = msg.paletteMaterials || [];
        state.teditVersions = msg.teditVersions || null;
        if (!state.processing) {
          elements.engineStatus.textContent = "Engine ready";
          elements.engineStatus.classList.add("ready");
          elements.engineStatus.classList.remove("error");
        }
        updateConvertState();
        return;
      }
      if (msg.type === "initError") {
        state.wasmReady = false;
        state.worker = null;
        updateConvertState();
        return;
      }
      const pending = state.pendingJobs.get(msg.jobId);
      if (msg.type === "imageLoaded") {
        const keyResolver = state.pendingJobs.get(`load:${msg.imageKey}`);
        if (keyResolver) {
          state.pendingJobs.delete(`load:${msg.imageKey}`);
          keyResolver.resolve(msg);
        }
        return;
      }
      if (msg.type === "pixelized" && pending) {
        pending.onPixelized(msg);
        return;
      }
      if (msg.type === "matched" && pending) {
        state.pendingJobs.delete(msg.jobId);
        pending.resolve(msg);
        return;
      }
      if (msg.type === "error") {
        if (pending) {
          state.pendingJobs.delete(msg.jobId);
          pending.reject(new Error(msg.message || "WASM conversion failed."));
        }
      }
    };
    worker.onerror = () => {
      state.wasmReady = false;
      state.worker = null;
      for (const p of state.pendingJobs.values()) {
        p.reject?.(new Error("WASM worker crashed."));
      }
      state.pendingJobs.clear();
      updateConvertState();
    };
  } catch {
    state.wasmReady = false;
  }
}

async function checkApi() {
  try {
    const response = await fetch("/api/convert", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("Conversion service unavailable");
    const details = await response.json();
    state.apiReady = details.status === "ready";
    if (!state.wasmReady) {
      elements.engineStatus.textContent = state.apiReady ? "Engine ready" : "Engine unavailable";
      elements.engineStatus.classList.toggle("ready", state.apiReady);
    }
  } catch {
    state.apiReady = false;
    if (!state.wasmReady) {
      elements.engineStatus.textContent = "Engine unavailable";
      elements.engineStatus.classList.add("error");
    }
  }
  updateConvertState();
}

const EXTENSION_MIME_TYPES = {
  png: "image/png",
  apng: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  jpe: "image/jpeg",
  jfif: "image/jpeg",
  webp: "image/webp",
  gif: "image/gif",
  bmp: "image/bmp",
  dib: "image/bmp",
  avif: "image/avif",
  tif: "image/tiff",
  tiff: "image/tiff",
  ico: "image/x-icon",
  tga: "image/x-tga",
};

const ALLOWED_MIME_TYPES = new Set([
  "image/png",
  "image/x-png",
  "image/apng",
  "image/jpeg",
  "image/jpg",
  "image/pjpeg",
  "image/webp",
  "image/gif",
  "image/bmp",
  "image/x-bmp",
  "image/x-ms-bmp",
  "image/avif",
  "image/tiff",
  "image/x-tiff",
  "image/x-icon",
  "image/vnd.microsoft.icon",
  "image/tga",
  "image/x-tga",
]);

function resolveUploadMimeType(file) {
  const rawType = (file.type || "").split(";", 1)[0].trim().toLowerCase();
  if (ALLOWED_MIME_TYPES.has(rawType)) {
    return rawType === "image/jpg" || rawType === "image/pjpeg" ? "image/jpeg" : rawType;
  }
  const match = /\.([a-z0-9]+)$/i.exec(file.name || "");
  if (match && EXTENSION_MIME_TYPES[match[1].toLowerCase()]) {
    return EXTENSION_MIME_TYPES[match[1].toLowerCase()];
  }
  return null;
}

function loadOriginalPreview(file) {
  state.originalImage = null;
  if (!file) return;
  const fallbackDataUrl = () => {
    const reader = new FileReader();
    reader.onload = () => {
      if (state.file !== file || state.originalImage) return;
      const img = new Image();
      img.onload = () => {
        if (state.file !== file) return;
        state.originalImage = img;
        if (state.showOriginal) renderPreview();
      };
      img.src = String(reader.result || "");
    };
    reader.readAsDataURL(file);
  };
  if (typeof createImageBitmap === "function") {
    createImageBitmap(file)
      .then((bitmap) => {
        if (state.file !== file) {
          bitmap.close?.();
          return;
        }
        const canvas = document.createElement("canvas");
        canvas.width = bitmap.width;
        canvas.height = bitmap.height;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(bitmap, 0, 0);
        bitmap.close?.();
        state.originalImage = canvas;
        if (state.showOriginal) renderPreview();
      })
      .catch(fallbackDataUrl);
  } else {
    fallbackDataUrl();
  }
}

function setShowOriginal(active) {
  const canShow = Boolean(state.result && (state.originalImage || state.cleanedImage) && !elements.resultCanvas.hidden);
  const next = Boolean(active) && canShow;
  if (next === state.showOriginal) return;
  state.showOriginal = next;
  elements.originalBadge.hidden = !next;
  elements.holdOriginal.classList.toggle("is-active", next);
  elements.holdOriginal.setAttribute("aria-pressed", String(next));
  if (next) hideCellTooltip();
  renderPreview();
}

function isTypingTarget(target) {
  if (!target || target === document.body) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (target.type || "text").toLowerCase();
    return !["range", "checkbox", "radio", "button", "submit", "reset", "file"].includes(type);
  }
  return false;
}

function acceptFile(file) {
  clearError();
  if (!file) return;
  const uploadType = resolveUploadMimeType(file);
  if (!uploadType) {
    showError("Choose a PNG, JPG/JPEG, WebP, GIF, BMP, AVIF, TIFF, ICO, or TGA image.");
    return;
  }
  if (file.size > 4_000_000) {
    showError("The image must be smaller than 4 MB for online conversion.");
    return;
  }
  state.file = file;
  state.fileType = uploadType;
  state.hasConvertedCurrentFile = false;
  state.countedCurrentFile = false;
  state.lastGridKey = "";
  setShowOriginal(false);
  loadOriginalPreview(file);
  clearTimeout(state.liveTimer);
  elements.dropzone.classList.add("has-file");
  elements.fileName.textContent = `${file.name} · ${(file.size / 1024).toFixed(0)} KB`;
  updateConvertState();
  announce(`${file.name} selected and ready to convert.`);
}

elements.fileInput.addEventListener("change", () => acceptFile(elements.fileInput.files[0]));
["dragenter", "dragover"].forEach((eventName) => {
  elements.dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    elements.dropzone.classList.add("dragging");
  });
});
["dragleave", "drop"].forEach((eventName) => {
  elements.dropzone.addEventListener(eventName, (event) => {
    event.preventDefault();
    elements.dropzone.classList.remove("dragging");
  });
});
elements.dropzone.addEventListener("drop", (event) => acceptFile(event.dataTransfer.files[0]));

function imageFromUrl(url) {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => reject(new Error("Could not decode the converted image."));
    image.src = url;
  });
}

function formatZoom(zoom) {
  return Number.isInteger(zoom) ? `${zoom}×` : `${zoom.toFixed(2).replace(/\.?0+$/, "")}×`;
}

function fitPreviewZoom() {
  if (!state.result) return;
  const stage = $("#canvasStage");
  const { width, height } = state.result.grid;
  const padding = 28;
  const availW = Math.max(120, (stage?.clientWidth || 600) - padding);
  const availH = Math.max(120, (stage?.clientHeight || 420) - padding);
  const rawFit = Math.min(availW / width, availH / height);
  const maxZoom = Number(elements.zoom.max || 32);

  let target;
  if (rawFit >= 1) {
    target = Math.min(maxZoom, Math.max(1, Math.floor(rawFit)));
    elements.zoom.min = "1";
    elements.zoom.step = "1";
  } else {
    target = Math.max(0.05, Math.floor(rawFit * 20) / 20);
    elements.zoom.min = String(target);
    elements.zoom.step = "0.05";
  }
  elements.zoom.value = String(target);
  if (stage) {
    stage.scrollLeft = 0;
    stage.scrollTop = 0;
  }
  renderPreview();
}

function renderPreview() {
  if (!state.mappedImage || !state.result) return;
  elements.holdOriginal.disabled = !(state.originalImage || state.cleanedImage);
  const zoom = Math.max(0.05, Number(elements.zoom.value) || 1);
  const { width, height } = state.result.grid;
  const canvas = elements.resultCanvas;
  canvas.width = Math.max(1, Math.round(width * zoom));
  canvas.height = Math.max(1, Math.round(height * zoom));
  const context = canvas.getContext("2d");
  if (state.showOriginal && (state.originalImage || state.cleanedImage)) {
    const orig = state.originalImage || state.cleanedImage;
    context.imageSmoothingEnabled = orig.width > canvas.width || orig.height > canvas.height;
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.drawImage(orig, 0, 0, canvas.width, canvas.height);
    elements.zoomValue.textContent = formatZoom(zoom);
    return;
  }
  context.imageSmoothingEnabled = false;
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.drawImage(state.mappedImage, 0, 0, canvas.width, canvas.height);

  if (elements.showGrid.checked && zoom >= 7) {
    context.beginPath();
    context.strokeStyle = "rgba(5, 8, 5, .42)";
    context.lineWidth = 1;
    for (let x = zoom; x < canvas.width; x += zoom) {
      context.moveTo(x + .5, 0);
      context.lineTo(x + .5, canvas.height);
    }
    for (let y = zoom; y < canvas.height; y += zoom) {
      context.moveTo(0, y + .5);
      context.lineTo(canvas.width, y + .5);
    }
    context.stroke();
  }
  elements.zoomValue.textContent = formatZoom(zoom);
}

function hideCellTooltip() {
  elements.cellTooltip.hidden = true;
}

function showCellTooltip(event) {
  if (state.showOriginal || state.matching || !state.result || !state.cleanedPixelContext || elements.resultCanvas.hidden) {
    hideCellTooltip();
    return;
  }
  const canvas = elements.resultCanvas;
  const stage = document.getElementById("canvasStage");
  const rect = canvas.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX >= rect.right || event.clientY < rect.top || event.clientY >= rect.bottom) {
    hideCellTooltip();
    return;
  }
  const { width, height } = state.result.grid;
  const x = Math.min(width - 1, Math.max(0, Math.floor((event.clientX - rect.left) * width / rect.width)));
  const y = Math.min(height - 1, Math.max(0, Math.floor((event.clientY - rect.top) * height / rect.height)));
  let match = null;
  let isOpaque = false;
  if (state.blockIds && state.paletteMaterials.length) {
    const gid = state.blockIds[y * width + x];
    if (gid !== 0xffff && state.paletteMaterials[gid]) {
      const m = state.paletteMaterials[gid];
      match = { material_name: m.name, material_type: m.type, material_color: m.color };
      isOpaque = true;
    }
  } else {
    const pixel = state.cleanedPixelContext.getImageData(x, y, 1, 1).data;
    isOpaque = pixel[3] > 0;
    match = state.colorLookup.get(`${pixel[0]},${pixel[1]},${pixel[2]}`);
  }
  elements.cellTooltip.replaceChildren();
  const title = document.createElement("strong");
  title.textContent = match ? match.material_name : (isOpaque ? "Unmapped color" : "Background");
  elements.cellTooltip.append(title);
  if (match) {
    const detail = document.createElement("span");
    const materialHex = `#${match.material_color.map((channel) => channel.toString(16).padStart(2, "0")).join("").toUpperCase()}`;
    detail.textContent = `${match.material_type} · ${materialHex}`;
    elements.cellTooltip.append(detail);
  } else {
    const detail = document.createElement("span");
    detail.textContent = isOpaque ? "No Terraria match" : "Removed or transparent";
    elements.cellTooltip.append(detail);
  }
  const stageRect = stage.getBoundingClientRect();
  const left = event.clientX - stageRect.left + stage.scrollLeft + 16;
  const top = event.clientY - stageRect.top + stage.scrollTop + 16;
  elements.cellTooltip.style.left = `${Math.min(Math.max(8, left), Math.max(8, stage.scrollWidth - 190))}px`;
  elements.cellTooltip.style.top = `${Math.min(Math.max(8, top), Math.max(8, stage.scrollHeight - 64))}px`;
  elements.cellTooltip.hidden = false;
}

function renderMaterials(filter = "") {
  const materials = state.result?.materials || [];
  const needle = filter.trim().toLocaleLowerCase();
  const visible = materials.filter((item) => `${item.material_name} ${item.material_type}`.toLocaleLowerCase().includes(needle));
  elements.materialRows.replaceChildren();

  if (!visible.length) {
    const row = document.createElement("tr");
    row.className = "placeholder-row";
    const cell = document.createElement("td");
    cell.colSpan = 3;
    cell.textContent = materials.length ? "No materials match that filter." : "No visible materials were found.";
    row.append(cell);
    elements.materialRows.append(row);
    return;
  }

  visible.forEach((item) => {
    const row = document.createElement("tr");
    const materialCell = document.createElement("td");
    const nameWrap = document.createElement("span");
    nameWrap.className = "material-name";
    const swatch = document.createElement("span");
    swatch.className = "swatch";
    const [red, green, blue] = item.material_color;
    const hex = `#${[red, green, blue].map((channel) => channel.toString(16).padStart(2, "0")).join("").toUpperCase()}`;
    swatch.style.backgroundColor = hex;
    swatch.setAttribute("aria-label", `Color ${hex}`);
    const label = document.createElement("span");
    label.textContent = item.material_name;
    const meta = document.createElement("small");
    meta.className = "material-meta";
    meta.textContent = hex;
    label.append(meta);
    nameWrap.append(swatch, label);
    materialCell.append(nameWrap);

    const typeCell = document.createElement("td");
    const typeTag = document.createElement("span");
    typeTag.className = "type-tag";
    typeTag.textContent = item.material_type;
    typeCell.append(typeTag);

    const countCell = document.createElement("td");
    countCell.className = "number";
    const stacks = item.stacks || Math.ceil(item.pixel_count / 9999);
    countCell.textContent = item.pixel_count.toLocaleString();
    if (stacks > 1) {
      const stackMeta = document.createElement("small");
      stackMeta.className = "material-meta";
      stackMeta.textContent = `${stacks} stacks`;
      countCell.append(stackMeta);
    }
    row.append(materialCell, typeCell, countCell);
    elements.materialRows.append(row);
  });
}

async function ensureFileLoadedInWorker(file) {
  const fileKey = `${file.name}:${file.size}:${file.lastModified}`;
  if (state.loadedFileKey === fileKey) return fileKey;
  if (typeof createImageBitmap !== "function") {
    throw new Error("NO_BITMAP");
  }
  const bitmap = await createImageBitmap(file);
  const w = bitmap.width;
  const h = bitmap.height;
  const canvas = document.createElement("canvas");
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bitmap, 0, 0);
  if (!state.originalImage) {
    state.originalImage = canvas;
  }
  bitmap.close?.();
  const imageData = ctx.getImageData(0, 0, w, h);
  const rgbaBuffer = imageData.data.buffer;

  await new Promise((resolve, reject) => {
    state.pendingJobs.set(`load:${fileKey}`, { resolve, reject });
    state.worker.postMessage(
      { type: "loadImage", imageKey: fileKey, width: w, height: h, rgbaBuffer, gridStrategy: 0 },
      [rgbaBuffer]
    );
  });
  state.loadedFileKey = fileKey;
  return fileKey;
}

async function convertWithWasm(isLiveUpdate = false) {
  const started = performance.now();
  await ensureFileLoadedInWorker(state.file);

  const jobId = ++state.jobId;
  state.activeJobId = jobId;
  const pixelWidth = state.pixelWidthMode === "auto" ? 0 : (Number(elements.pixelWidthNumber.value) || 0);
  const targetWidth = Math.max(0, Math.min(1000, Math.round(Number(elements.targetWidth?.value) || 0)));
  const targetHeight = Math.max(0, Math.min(1000, Math.round(Number(elements.targetHeight?.value) || 0)));
  const binSize = Math.max(0, Math.min(255, Number(elements.binSizeNumber.value) || 0));
  const tolerance = Math.max(0, Math.min(255, Number(elements.toleranceNumber.value) || 0));
  const removeBackground = elements.removeBackground.checked;
  const palette = elements.paletteMode.value;

  let cleanedObj = null;
  let phase1Msg = null;

  const matchedMsg = await new Promise((resolve, reject) => {
    state.pendingJobs.set(jobId, {
      onPixelized(msg) {
        if (msg.jobId !== state.activeJobId) return;
        phase1Msg = msg;
        cleanedObj = canvasFromRgba(msg.cleanedRgba, msg.width, msg.height);
        state.cleanedImage = cleanedObj.canvas;
        state.cleanedPixelContext = cleanedObj.ctx;
        if (!isLiveUpdate) {
          state.matching = true;
          state.blockIds = null;
          hideCellTooltip();
          state.mappedImage = cleanedObj.canvas; // Show pixelized image first!
          state.result = {
            grid: { width: msg.width, height: msg.height },
            source: { width: msg.sourceWidth, height: msg.sourceHeight },
            detection: msg.detection,
            background: msg.background,
            materials: [],
          };
          if (state.pixelWidthMode === "auto") {
            setPixelWidth(msg.selectedPixelWidth, "auto");
            if (msg.detection?.confidence === "low") {
              elements.pixelWidthValue.textContent += " (uncertain)";
            }
          }
          elements.realStat.textContent = `${msg.sourceWidth} × ${msg.sourceHeight}`;
          elements.gridStat.textContent = `${msg.width} × ${msg.height}`;
          elements.visibleStat.textContent = "…";
          elements.materialTotal.textContent = "Matching…";
          elements.emptyState.hidden = true;
          elements.resultCanvas.hidden = false;
          elements.loadingOverlay.hidden = true;
          elements.zoom.disabled = false;
          elements.fitZoom.disabled = false;
          elements.holdOriginal.disabled = false;
          elements.materialSearch.disabled = true;
          elements.downloadClean.disabled = true;
          elements.downloadMapped.disabled = true;
          elements.downloadTedit.disabled = true;
          elements.downloadCsv.disabled = true;
          elements.engineStatus.textContent = "Matching…";
          setShoppingListStatus("Matching Terraria materials & compiling list…");
          const gridKey = `${msg.width}x${msg.height}`;
          if (gridKey !== state.lastGridKey) {
            state.lastGridKey = gridKey;
            fitPreviewZoom();
          } else {
            renderPreview();
          }
        }
      },
      resolve,
      reject,
    });
    state.worker.postMessage({
      type: "convert",
      jobId,
      isLiveUpdate,
      pixelWidth,
      targetWidth,
      targetHeight,
      binSize,
      removeBackground,
      tolerance,
      contiguous: true,
      seedX: -1,
      seedY: -1,
      palette,
      resampleStrategy: 0,
      matchStrategy: 5,
    });
  });

  if (matchedMsg.jobId !== state.activeJobId) return;
  // Phase 2 complete: swap to Terrariafied image, enable hover & downloads, show shopping list.
  const mappedObj = canvasFromRgba(matchedMsg.mappedRgba, matchedMsg.width, matchedMsg.height);
  const totalMs = Math.round(performance.now() - started);
  const gridKey = `${matchedMsg.width}x${matchedMsg.height}`;
  const gridChanged = gridKey !== state.lastGridKey;
  state.lastGridKey = gridKey;
  state.matching = false;
  state.hasConvertedCurrentFile = true;
  state.blockIds = new Uint16Array(matchedMsg.blockIds);
  state.mappedImage = mappedObj.canvas;
  state.colorLookup = new Map();
  state.result = {
    grid: { width: matchedMsg.width, height: matchedMsg.height },
    source: { width: phase1Msg.sourceWidth, height: phase1Msg.sourceHeight },
    visible_pixels: matchedMsg.visiblePixels,
    unique_colors: matchedMsg.uniqueColors,
    processing_ms: totalMs,
    detection: phase1Msg.detection,
    background: phase1Msg.background,
    materials: matchedMsg.materials,
    cleaned_png: null,
    mapped_png: null,
  };
  elements.realStat.textContent = `${phase1Msg.sourceWidth} × ${phase1Msg.sourceHeight}`;
  elements.gridStat.textContent = `${matchedMsg.width} × ${matchedMsg.height}`;
  elements.visibleStat.textContent = matchedMsg.visiblePixels.toLocaleString();
  elements.timeStat.textContent = `${totalMs} ms`;
  elements.materialTotal.textContent = `${matchedMsg.visiblePixels.toLocaleString()} tiles`;
  elements.emptyState.hidden = true;
  elements.resultCanvas.hidden = false;
  elements.zoom.disabled = false;
  elements.fitZoom.disabled = false;
  elements.holdOriginal.disabled = false;
  elements.materialSearch.disabled = false;
  elements.downloadClean.disabled = false;
  elements.downloadMapped.disabled = false;
  elements.downloadTedit.disabled = false;
  elements.downloadCsv.disabled = false;
  if (gridChanged) {
    fitPreviewZoom();
  } else {
    renderPreview();
  }
  renderMaterials(elements.materialSearch.value);
  if (!isLiveUpdate) {
    revealPostFeedback();
    announce(`Conversion complete in ${totalMs} ms. Grid ${matchedMsg.width} by ${matchedMsg.height}, ${matchedMsg.materials.length} material types.`);
  }
  if (!state.countedCurrentFile) {
    state.countedCurrentFile = true;
    insights("converted").catch(() => {});
  }
}

async function convertWithServer() {
  const params = new URLSearchParams({
    remove_background: elements.removeBackground.checked ? "1" : "0",
    tolerance: elements.toleranceNumber.value,
    pixel_width: state.pixelWidthMode === "auto" ? "0" : elements.pixelWidthNumber.value,
    bin_size: elements.binSizeNumber.value,
    palette: elements.paletteMode.value,
  });

  const response = await fetch(`/api/convert?${params}`, {
    method: "POST",
    headers: { "Idempotency-Key": crypto.randomUUID?.() ?? "", "Content-Type": state.fileType || resolveUploadMimeType(state.file) || "image/png", Accept: "application/json" },
    body: state.file,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(readableError(
      payload.error ?? payload.detail ?? payload.message,
      `The image could not be converted (${response.status}). Try Auto pixel width or a smaller custom value.`,
    ));
  }

  const [cleanedImage, mappedImage] = await Promise.all([
    imageFromUrl(payload.cleaned_png),
    imageFromUrl(payload.mapped_png),
  ]);
  state.matching = false;
  state.blockIds = null;
  state.result = payload;
  state.cleanedImage = cleanedImage;
  state.mappedImage = mappedImage;
  state.colorLookup = new Map((payload.color_matches || []).map((match) => [match.source_color.join(","), match]));
  const pixelCanvas = document.createElement("canvas");
  pixelCanvas.width = payload.grid.width;
  pixelCanvas.height = payload.grid.height;
  state.cleanedPixelContext = pixelCanvas.getContext("2d", { willReadFrequently: true });
  state.cleanedPixelContext.imageSmoothingEnabled = false;
  state.cleanedPixelContext.drawImage(cleanedImage, 0, 0, pixelCanvas.width, pixelCanvas.height);

  if (state.pixelWidthMode === "auto") {
    setPixelWidth(payload.settings?.selected_pixel_width, "auto");
    if (payload.detection?.confidence === "low") {
      elements.pixelWidthValue.textContent += " (uncertain)";
    }
  }

  elements.realStat.textContent = `${payload.source.width} × ${payload.source.height}`;
  elements.gridStat.textContent = `${payload.grid.width} × ${payload.grid.height}`;
  elements.visibleStat.textContent = payload.visible_pixels.toLocaleString();
  elements.timeStat.textContent = `${payload.processing_ms} ms`;
  elements.materialTotal.textContent = `${payload.visible_pixels.toLocaleString()} tiles`;
  elements.emptyState.hidden = true;
  elements.resultCanvas.hidden = false;
  elements.zoom.disabled = false;
  elements.fitZoom.disabled = false;
  elements.holdOriginal.disabled = false;
  elements.materialSearch.disabled = false;
  elements.downloadClean.disabled = false;
  elements.downloadMapped.disabled = false;
  elements.downloadTedit.disabled = false;
  elements.downloadCsv.disabled = false;
  elements.materialSearch.value = "";
  fitPreviewZoom();
  renderMaterials();
  revealPostFeedback();
  announce(`Conversion complete. Grid ${payload.grid.width} by ${payload.grid.height}, ${payload.materials.length} material types.`);
}

function scheduleLiveConvert(delayMs = 120) {
  if (!state.wasmReady || !state.file || !state.hasConvertedCurrentFile) return;
  clearTimeout(state.liveTimer);
  const run = async () => {
    if (!state.wasmReady || !state.file || !state.hasConvertedCurrentFile) return;
    if (state.processing) {
      state.livePending = true;
      return;
    }
    state.processing = true;
    state.livePending = false;
    try {
      await convertWithWasm(true);
    } catch {
      // Keep previous preview intact on transient live errors.
    } finally {
      state.processing = false;
      if (state.livePending) {
        state.livePending = false;
        scheduleLiveConvert(0);
      }
    }
  };
  if (delayMs <= 0) {
    run();
  } else {
    state.liveTimer = setTimeout(run, delayMs);
  }
}

async function convertImage() {
  if (!state.file || state.processing) return;
  clearTimeout(state.liveTimer);
  state.livePending = false;
  clearError();
  state.processing = true;
  elements.loadingOverlay.hidden = false;
  updateConvertState();
  elements.convertButton.textContent = "Converting…";
  elements.engineStatus.textContent = "Working";
  document.body.setAttribute("aria-busy", "true");
  announce("Conversion started.");

  try {
    if (state.wasmReady && state.worker) {
      try {
        await convertWithWasm(false);
        return;
      } catch (wasmErr) {
        if (!state.apiReady) throw wasmErr;
        // Fallback seamlessly to server for formats createImageBitmap doesn't decode (e.g. TIFF/TGA).
      }
    }
    await convertWithServer();
  } catch (error) {
    state.matching = false;
    showError(error.message || "Conversion failed. Please try again.");
  } finally {
    state.processing = false;
    state.matching = false;
    elements.loadingOverlay.hidden = true;
    document.body.removeAttribute("aria-busy");
    elements.convertButton.textContent = "Convert image";
    elements.engineStatus.textContent = (state.wasmReady || state.apiReady) ? "Engine ready" : "Engine unavailable";
    updateConvertState();
    if (state.livePending) {
      state.livePending = false;
      scheduleLiveConvert(0);
    }
  }
}

elements.convertButton.addEventListener("click", convertImage);
elements.zoom.addEventListener("input", renderPreview);
elements.fitZoom.addEventListener("click", fitPreviewZoom);
elements.holdOriginal.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  setShowOriginal(true);
});
["pointerup", "pointercancel", "pointerleave"].forEach((eventName) => {
  elements.holdOriginal.addEventListener(eventName, () => setShowOriginal(false));
});
window.addEventListener("keydown", (event) => {
  if (event.repeat || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key.toLowerCase() !== "o") return;
  if (isTypingTarget(event.target) || document.querySelector("dialog[open]")) return;
  setShowOriginal(true);
});
window.addEventListener("keyup", (event) => {
  if (event.key.toLowerCase() === "o") setShowOriginal(false);
});
window.addEventListener("blur", () => setShowOriginal(false));
document.addEventListener("visibilitychange", () => {
  if (document.hidden) setShowOriginal(false);
});
elements.showGrid.addEventListener("change", renderPreview);
elements.targetWidth?.addEventListener("input", () => scheduleLiveConvert(120));
elements.targetHeight?.addEventListener("input", () => scheduleLiveConvert(120));
elements.tolerance.addEventListener("input", () => scheduleLiveConvert(120));
elements.toleranceNumber.addEventListener("input", () => scheduleLiveConvert(120));
elements.binSize.addEventListener("input", () => scheduleLiveConvert(120));
elements.binSizeNumber.addEventListener("input", () => scheduleLiveConvert(120));
elements.removeBackground.addEventListener("change", () => scheduleLiveConvert(0));
elements.paletteMode.addEventListener("change", () => scheduleLiveConvert(0));
elements.resultCanvas.addEventListener("pointermove", showCellTooltip);
elements.resultCanvas.addEventListener("pointerleave", hideCellTooltip);
elements.materialSearch.addEventListener("input", () => renderMaterials(elements.materialSearch.value));

function downloadUrl(url, filename) {
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
}

function imageOrCanvasDataUrl(source) {
  if (source && typeof source.toDataURL === "function") {
    return source.toDataURL("image/png");
  }
  const canvas = document.createElement("canvas");
  canvas.width = source.width;
  canvas.height = source.height;
  const ctx = canvas.getContext("2d");
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(source, 0, 0);
  return canvas.toDataURL("image/png");
}

elements.downloadClean.addEventListener("click", () => {
  const url = state.result.cleaned_png || imageOrCanvasDataUrl(state.cleanedImage);
  downloadUrl(url, `${state.file.name.replace(/\.[^.]+$/, "")}_clean_1x.png`);
});

elements.downloadMapped.addEventListener("click", () => {
  const canvas = document.createElement("canvas");
  canvas.width = state.result.source.width;
  canvas.height = state.result.source.height;
  const context = canvas.getContext("2d");
  context.imageSmoothingEnabled = false;
  context.drawImage(state.mappedImage, 0, 0, canvas.width, canvas.height);
  downloadUrl(canvas.toDataURL("image/png"), `${state.file.name.replace(/\.[^.]+$/, "")}_terraria.png`);
});

async function ensureMaterialsMetadata() {
  if (state.paletteMaterials.length && state.teditVersions) {
    return { paletteMaterials: state.paletteMaterials, teditVersions: state.teditVersions };
  }
  const resp = await fetch("/materials.json", { headers: { Accept: "application/json" } });
  if (!resp.ok) throw new Error("Could not load Terraria material IDs for TEdit export.");
  const data = await resp.json();
  const materials = [];
  for (const b of data.blocks || []) {
    materials.push({
      name: b.name,
      type: "block",
      color: b.avg_color,
      id: b.id,
      framed: Boolean(b.framed),
      uv: b.uv || [0, 0],
    });
  }
  for (const w of data.walls || []) {
    materials.push({
      name: w.name,
      type: "wall",
      color: w.avg_color,
      id: w.id,
    });
  }
  if (!state.paletteMaterials.length) state.paletteMaterials = materials;
  if (!state.teditVersions) state.teditVersions = data.tedit || null;
  return { paletteMaterials: state.paletteMaterials, teditVersions: state.teditVersions };
}

function writeCSharpString(buf, str) {
  const bytes = new TextEncoder().encode(String(str));
  let len = bytes.length;
  while (len >= 0x80) {
    buf.push((len & 0x7f) | 0x80);
    len >>>= 7;
  }
  buf.push(len);
  for (let i = 0; i < bytes.length; i++) buf.push(bytes[i]);
}

function writeInt16(buf, v) {
  buf.push(v & 0xff, (v >> 8) & 0xff);
}

function writeInt32(buf, v) {
  buf.push(v & 0xff, (v >> 8) & 0xff, (v >> 16) & 0xff, (v >> 24) & 0xff);
}

function writeBitArray(buf, bits) {
  writeInt16(buf, bits.length);
  let data = 0;
  let mask = 1;
  for (let i = 0; i < bits.length; i++) {
    if (bits[i]) data |= mask;
    if (mask !== 128) {
      mask <<= 1;
    } else {
      buf.push(data);
      data = 0;
      mask = 1;
    }
  }
  if (mask !== 1) buf.push(data);
}

function sameTEditCell(a, b) {
  if (a.kind !== b.kind || a.id !== b.id) return false;
  if (a.kind === "block") return (a.u | 0) === (b.u | 0) && (a.v | 0) === (b.v | 0);
  return true;
}

function buildTEditSchematic({ name, width, height, getCell, teditVersions }) {
  const safeName = (String(name || "schematic").trim() || "schematic").slice(0, 120);
  let maxTileUsed = 0;
  let maxWallUsed = 0;
  const usedFramed = [];
  for (let x = 0; x < width; x++) {
    for (let y = 0; y < height; y++) {
      const cell = getCell(x, y);
      if (cell.kind === "block") {
        if (cell.id > maxTileUsed) maxTileUsed = cell.id;
        if (cell.framed) usedFramed.push(cell.id);
      } else if (cell.kind === "wall" && cell.id > maxWallUsed) {
        maxWallUsed = cell.id;
      }
    }
  }

  const verSpec =
    maxTileUsed <= teditVersions.v279.maxTileId && maxWallUsed <= teditVersions.v279.maxWallId
      ? teditVersions.v279
      : teditVersions.v319;

  const tileFrameImportant = new Array(verSpec.maxTileId + 1).fill(false);
  for (const tid of verSpec.framedTileIds) {
    if (tid >= 0 && tid < tileFrameImportant.length) tileFrameImportant[tid] = true;
  }
  for (const tid of usedFramed) {
    if (tid >= 0 && tid < tileFrameImportant.length) tileFrameImportant[tid] = true;
  }

  const buf = [];
  // ClipboardBuffer.SaveV4 Header
  writeCSharpString(buf, safeName);
  writeInt32(buf, verSpec.version + 10000);
  writeBitArray(buf, tileFrameImportant);
  writeInt32(buf, width);
  writeInt32(buf, height);

  // World.SaveTiles (column-major: x outer, y inner) with vertical RLE
  for (let x = 0; x < width; x++) {
    for (let y = 0; y < height; y++) {
      const cell = getCell(x, y);
      let rle = 0;
      while (
        y + 1 + rle < height &&
        rle < 32767 &&
        !(cell.kind === "block" && (cell.id === 520 || cell.id === 423)) &&
        sameTEditCell(cell, getCell(x, y + 1 + rle))
      ) {
        rle++;
      }
      y += rle;

      let header1 = 0;
      let header2 = 0;
      let header3 = 0;
      const body = [];

      if (cell.kind === "block" && cell.id >= 0 && cell.id <= verSpec.maxTileId) {
        header1 |= 0x02;
        body.push(cell.id & 0xff);
        if (cell.id > 255) {
          header1 |= 0x20;
          body.push((cell.id >> 8) & 0xff);
        }
        if (cell.id >= tileFrameImportant.length || tileFrameImportant[cell.id]) {
          const u = cell.u | 0;
          const v = cell.v | 0;
          body.push(u & 0xff, (u >> 8) & 0xff, v & 0xff, (v >> 8) & 0xff);
        }
      } else if (cell.kind === "wall" && cell.id > 0 && cell.id <= verSpec.maxWallId) {
        header1 |= 0x04;
        body.push(cell.id & 0xff);
        if (cell.id > 255) {
          header3 |= 0x40;
          body.push((cell.id >> 8) & 0xff);
        }
      }

      if (rle > 0 && rle <= 255) {
        header1 |= 0x40;
        body.push(rle & 0xff);
      } else if (rle > 255) {
        header1 |= 0x80;
        body.push(rle & 0xff, (rle >> 8) & 0xff);
      }

      if (header3 !== 0) header2 |= 0x01;
      if (header2 !== 0) header1 |= 0x01;

      buf.push(header1);
      if (header2 !== 0) buf.push(header2);
      if (header3 !== 0) buf.push(header3);
      for (let i = 0; i < body.length; i++) buf.push(body[i]);
    }
  }

  // Empty Chests, Signs, TileEntities
  writeInt16(buf, 0);
  if (verSpec.version < 294) writeInt16(buf, 40); // Chest.LegacyMaxItems
  writeInt16(buf, 0);
  writeInt32(buf, 0);

  // LoadV4 Verification Footer (bare version, NOT + 10000)
  writeCSharpString(buf, safeName);
  writeInt32(buf, verSpec.version);
  writeInt32(buf, width);
  writeInt32(buf, height);

  return new Uint8Array(buf);
}

elements.downloadTedit.addEventListener("click", async () => {
  if (!state.result || !state.file) return;
  try {
    const { paletteMaterials, teditVersions } = await ensureMaterialsMetadata();
    if (!teditVersions?.v279 || !teditVersions?.v319) {
      throw new Error("Missing TEdit version metadata.");
    }
    const { width, height } = state.result.grid;
    const baseName = state.file.name.replace(/\.[^.]+$/, "") || "terraria_build";
    let getCell;
    if (state.blockIds && paletteMaterials.length) {
      const ids = state.blockIds;
      getCell = (x, y) => {
        const gid = ids[y * width + x];
        if (gid === 0xffff) return { kind: "air", id: 0 };
        const m = paletteMaterials[gid];
        if (!m) return { kind: "air", id: 0 };
        if (m.type === "block") {
          const uv = m.uv || [0, 0];
          return { kind: "block", id: m.id, framed: Boolean(m.framed), u: uv[0], v: uv[1] };
        }
        return m.id > 0 ? { kind: "wall", id: m.id } : { kind: "air", id: 0 };
      };
    } else if (state.cleanedPixelContext) {
      const byNameType = new Map(paletteMaterials.map((m) => [`${m.name}|${m.type}`, m]));
      const rgba = state.cleanedPixelContext.getImageData(0, 0, width, height).data;
      getCell = (x, y) => {
        const o = (y * width + x) * 4;
        if (rgba[o + 3] === 0) return { kind: "air", id: 0 };
        const hit = state.colorLookup.get(`${rgba[o]},${rgba[o + 1]},${rgba[o + 2]}`);
        if (!hit) return { kind: "air", id: 0 };
        const m = byNameType.get(`${hit.material_name}|${hit.material_type}`);
        if (!m) return { kind: "air", id: 0 };
        if (m.type === "block") {
          const uv = m.uv || [0, 0];
          return { kind: "block", id: m.id, framed: Boolean(m.framed), u: uv[0], v: uv[1] };
        }
        return m.id > 0 ? { kind: "wall", id: m.id } : { kind: "air", id: 0 };
      };
    } else {
      throw new Error("Convert an image first.");
    }

    const bytes = buildTEditSchematic({
      name: baseName,
      width,
      height,
      getCell,
      teditVersions,
    });
    const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
    downloadUrl(url, `${baseName}.TEditSch`);
    setTimeout(() => URL.revokeObjectURL(url), 4000);
  } catch (err) {
    showError(err?.message || "Could not export TEdit schematic.");
  }
});

elements.downloadCsv.addEventListener("click", () => {
  const rows = [["material", "type", "count", "red", "green", "blue"]];
  state.result.materials.forEach((item) => rows.push([
    item.material_name,
    item.material_type,
    item.pixel_count,
    ...item.material_color,
  ]));
  const csv = rows.map((row) => row.map((value) => `"${String(value).replaceAll('"', '""')}"`).join(",")).join("\n");
  downloadUrl(URL.createObjectURL(new Blob([csv], { type: "text/csv" })), `${state.file.name.replace(/\.[^.]+$/, "")}_materials.csv`);
});

elements.contrastToggle.addEventListener("click", () => {
  const enabled = document.body.classList.toggle("high-contrast");
  elements.contrastToggle.setAttribute("aria-pressed", String(enabled));
});

document.querySelectorAll("[data-dialog]").forEach((button) => {
  button.addEventListener("click", () => document.getElementById(button.dataset.dialog).showModal());
});
document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.querySelector(".dialog-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) dialog.close();
  });
});

function registerWebMcpTools() {
  const context = document.modelContext;
  if (!context?.registerTool) return;
  context.registerTool({
    name: "set_converter_options",
    title: "Set converter options",
    description: "Update the visible pixel-width, background, tolerance, and Terraria palette controls.",
    inputSchema: {
      type: "object",
      properties: {
        pixelWidth: { type: "integer", minimum: 0, maximum: 256 },
        removeBackground: { type: "boolean" },
        backgroundTolerance: { type: "integer", minimum: 0, maximum: 255 },
        palette: { type: "string", enum: ["both", "blocks", "walls"] },
      },
      additionalProperties: false,
    },
    annotations: { readOnlyHint: false, untrustedContentHint: false },
    execute(input) {
      if (Number.isInteger(input.pixelWidth)) {
        elements.pixelWidthNumber.value = input.pixelWidth;
        elements.pixelWidthNumber.dispatchEvent(new Event("input"));
      }
      if (typeof input.removeBackground === "boolean") elements.removeBackground.checked = input.removeBackground;
      if (Number.isInteger(input.backgroundTolerance)) {
        elements.toleranceNumber.value = input.backgroundTolerance;
        elements.toleranceNumber.dispatchEvent(new Event("input"));
      }
      if (["both", "blocks", "walls"].includes(input.palette)) elements.paletteMode.value = input.palette;
      return {
        pixelWidth: Number(elements.pixelWidthNumber.value),
        removeBackground: elements.removeBackground.checked,
        backgroundTolerance: Number(elements.toleranceNumber.value),
        palette: elements.paletteMode.value,
      };
    },
  });
}

registerWebMcpTools();
initWasmWorker();
checkApi();

function insights(action, body = {}, headers = {}) {
  return fetch("/api/convert?insights=" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
    redirect: "error",
  });
}

const STAR_LABELS = ["", "1/5 · Needs work", "2/5 · Fair", "3/5 · Good", "4/5 · Great", "5/5 · Awesome"];
const postFeedbackState = { dismissed: false, submitted: false };

function revealPostFeedback() {
  const card = $("#postFeedback");
  if (!card || postFeedbackState.dismissed || postFeedbackState.submitted) return;
  card.hidden = false;
}

$("#dismissPostFeedback")?.addEventListener("click", () => {
  postFeedbackState.dismissed = true;
  const card = $("#postFeedback");
  if (card) card.hidden = true;
});

function setupFeedbackForm(form) {
  if (!form) return;
  const stars = [...form.querySelectorAll(".star-btn")];
  const starLabel = form.querySelector("[data-star-label]");
  const textarea = form.querySelector("textarea");
  const status = form.querySelector("[role=status]");
  const submitButton = form.querySelector('button[type="submit"]');
  let rating = 0;

  const paintStars = (hoverValue = 0) => {
    const shown = hoverValue || rating;
    stars.forEach((btn) => {
      const value = Number(btn.dataset.star);
      btn.classList.toggle("is-active", value <= rating);
      btn.classList.toggle("is-hovered", hoverValue > 0 && value <= hoverValue);
      btn.setAttribute("aria-checked", String(value === rating));
    });
    if (starLabel) {
      starLabel.textContent = shown ? STAR_LABELS[shown] : "Tap a star (optional)";
    }
  };

  stars.forEach((btn) => {
    const value = Number(btn.dataset.star);
    btn.addEventListener("mouseenter", () => paintStars(value));
    btn.addEventListener("mouseleave", () => paintStars(0));
    btn.addEventListener("click", () => {
      rating = rating === value ? 0 : value;
      paintStars(0);
    });
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const comment = (textarea?.value || "").trim();
    if (!rating && !comment) {
      status.textContent = "Pick a star rating or write a quick comment first.";
      return;
    }
    submitButton.disabled = true;
    status.textContent = "Sending…";
    try {
      const payload = {};
      if (rating) payload.rating = rating;
      if (comment) payload.comment = comment;
      const response = await insights("feedback", payload);
      if (!response.ok) throw new Error();
      rating = 0;
      form.reset();
      paintStars(0);
      status.textContent = "Thanks! Your anonymous feedback was sent.";
      if (form.id === "postFeedbackForm") {
        postFeedbackState.submitted = true;
      }
    } catch {
      status.textContent = "Couldn’t confirm delivery. Please try again later.";
    } finally {
      submitButton.disabled = false;
    }
  });

  paintStars(0);
}

document.querySelectorAll("[data-feedback-form]").forEach(setupFeedbackForm);

insights("visit").catch(() => {});
