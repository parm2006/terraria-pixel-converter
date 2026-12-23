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
  file: null,
  result: null,
  cleanedImage: null,
  mappedImage: null,
  cleanedPixelContext: null,
  colorLookup: new Map(),
  processing: false,
  pixelWidthMode: "auto",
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
  elements.convertButton.disabled = !state.apiReady || !state.file || state.processing;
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

function setPixelWidth(value, mode = state.pixelWidthMode) {
  const minimum = Number(elements.pixelWidth.min || 0);
  const maximum = Number(elements.pixelWidthNumber.max || 256);
  const rawValue = Math.max(minimum, Math.round(Number(value) || 0));
  const clampedValue = Math.min(maximum, rawValue);
  state.pixelWidthMode = rawValue === 0 ? "auto" : mode;
  elements.pixelWidth.max = String(maximum);
  elements.pixelWidth.value = String(clampedValue);
  elements.pixelWidthNumber.value = String(clampedValue);
  elements.pixelWidthValue.textContent = state.pixelWidthMode === "auto"
    ? (rawValue ? `Auto · ${rawValue}px` : "Auto")
    : `${clampedValue}px`;
}

elements.pixelWidth.addEventListener("input", () => {
  setPixelWidth(elements.pixelWidth.value, "manual");
});
elements.pixelWidthNumber.addEventListener("input", () => {
  setPixelWidth(elements.pixelWidthNumber.value, "manual");
});
setPixelWidth(0, "auto");
bindRange(elements.tolerance, elements.toleranceNumber, elements.toleranceValue);
bindRange(elements.binSize, elements.binSizeNumber, elements.binSizeValue);

async function checkApi() {
  try {
    const response = await fetch("/api/convert", { headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error("Conversion service unavailable");
    const details = await response.json();
    state.apiReady = details.status === "ready";
    elements.engineStatus.textContent = state.apiReady ? "Engine ready" : "Engine unavailable";
    elements.engineStatus.classList.toggle("ready", state.apiReady);
  } catch {
    state.apiReady = false;
    elements.engineStatus.textContent = "Engine unavailable";
    elements.engineStatus.classList.add("error");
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
  const zoom = Math.max(0.05, Number(elements.zoom.value) || 1);
  const { width, height } = state.result.grid;
  const canvas = elements.resultCanvas;
  canvas.width = Math.max(1, Math.round(width * zoom));
  canvas.height = Math.max(1, Math.round(height * zoom));
  const context = canvas.getContext("2d");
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
  if (!state.result || !state.cleanedPixelContext || elements.resultCanvas.hidden) {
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
  const pixel = state.cleanedPixelContext.getImageData(x, y, 1, 1).data;
  const match = state.colorLookup.get(`${pixel[0]},${pixel[1]},${pixel[2]}`);
  elements.cellTooltip.replaceChildren();
  const title = document.createElement("strong");
  title.textContent = match ? match.material_name : (pixel[3] ? "Unmapped color" : "Background");
  elements.cellTooltip.append(title);
  if (match) {
    const detail = document.createElement("span");
    const materialHex = `#${match.material_color.map((channel) => channel.toString(16).padStart(2, "0")).join("").toUpperCase()}`;
    detail.textContent = `${match.material_type} · ${materialHex}`;
    elements.cellTooltip.append(detail);
  } else {
    const detail = document.createElement("span");
    detail.textContent = pixel[3] ? "No Terraria match" : "Removed or transparent";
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
    countCell.textContent = item.pixel_count.toLocaleString();
    row.append(materialCell, typeCell, countCell);
    elements.materialRows.append(row);
  });
}

async function convertImage() {
  if (!state.file || state.processing) return;
  clearError();
  state.processing = true;
  elements.loadingOverlay.hidden = false;
  updateConvertState();
  elements.convertButton.textContent = "Converting…";
  elements.engineStatus.textContent = "Working";
  document.body.setAttribute("aria-busy", "true");
  announce("Conversion started.");

  const params = new URLSearchParams({
    remove_background: elements.removeBackground.checked ? "1" : "0",
    tolerance: elements.toleranceNumber.value,
    pixel_width: state.pixelWidthMode === "auto" ? "0" : elements.pixelWidthNumber.value,
    bin_size: elements.binSizeNumber.value,
    palette: elements.paletteMode.value,
  });

  try {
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
  } catch (error) {
    showError(error.message || "Conversion failed. Please try again.");
  } finally {
    state.processing = false;
    elements.loadingOverlay.hidden = true;
    document.body.removeAttribute("aria-busy");
    elements.convertButton.textContent = "Convert image";
    elements.engineStatus.textContent = state.apiReady ? "Engine ready" : "Engine unavailable";
    updateConvertState();
  }
}

elements.convertButton.addEventListener("click", convertImage);
elements.zoom.addEventListener("input", renderPreview);
elements.fitZoom.addEventListener("click", fitPreviewZoom);
elements.showGrid.addEventListener("change", renderPreview);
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

elements.downloadClean.addEventListener("click", () => {
  downloadUrl(state.result.cleaned_png, `${state.file.name.replace(/\.[^.]+$/, "")}_clean_1x.png`);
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

elements.downloadTedit.addEventListener("click", () => {
  downloadUrl(state.result.mapped_png, `${state.file.name.replace(/\.[^.]+$/, "")}_tedit_1tile_per_pixel.png`);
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
