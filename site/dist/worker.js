// Web Worker hosting the zero-dependency Rust -> WASM 6-stage converter engine.
// Runs Stage 1-2 once per image, then emits two progressive phases per conversion:
//   Phase 1 ("pixelized"): cleaned/resampled image after Stage 3-4
//   Phase 2 ("matched"):   Terraria-mapped image + blockIds + sorted shopping list after Stage 5-6

let wasm = null;
let paletteMaterials = []; // [{ name, type, color: [r, g, b] }]
let blockCount = 0;
let wallCount = 0;
let loadedImageMeta = null; // { imageKey, width, height, detection, stage1Ms, stage2Ms }
let lastS3Key = null;
let lastS4Key = null;
let lastS4bKey = null;

const METHOD_NAMES = [
  "native_preserved",
  "autocorr_1d",
  "integer_boundary_consensus",
  "consensus_agreed",
  "photo_non_grid",
];
const CONF_NAMES = ["low", "medium", "high"];

function packPalette(data) {
  const blocks = data.blocks || [];
  const walls = data.walls || [];
  blockCount = blocks.length;
  wallCount = walls.length;
  paletteMaterials = [];
  const bytes = new Uint8Array((blockCount + wallCount) * 4);
  let i = 0;
  for (const b of blocks) {
    bytes[i * 4] = b.avg_color[0];
    bytes[i * 4 + 1] = b.avg_color[1];
    bytes[i * 4 + 2] = b.avg_color[2];
    bytes[i * 4 + 3] = 0;
    paletteMaterials.push({
      name: b.name,
      type: "block",
      color: b.avg_color,
      id: b.id,
      framed: Boolean(b.framed),
      uv: b.uv || [0, 0],
    });
    i++;
  }
  for (const w of walls) {
    bytes[i * 4] = w.avg_color[0];
    bytes[i * 4 + 1] = w.avg_color[1];
    bytes[i * 4 + 2] = w.avg_color[2];
    bytes[i * 4 + 3] = 1;
    paletteMaterials.push({
      name: w.name,
      type: "wall",
      color: w.avg_color,
      id: w.id,
    });
    i++;
  }
  return bytes;
}

function readDetection() {
  const methodIdx = wasm.get_det_method();
  const confIdx = wasm.get_det_confidence();
  return {
    is_pixel_art: wasm.get_det_is_pixel_art() === 1,
    step_x: Number(wasm.get_det_step_x().toFixed(4)),
    step_y: Number(wasm.get_det_step_y().toFixed(4)),
    phase_x: Number(wasm.get_det_phase_x().toFixed(4)),
    phase_y: Number(wasm.get_det_phase_y().toFixed(4)),
    confidence: CONF_NAMES[confIdx] || "low",
    method: METHOD_NAMES[methodIdx] || "unknown",
  };
}

function paletteModeToCode(mode) {
  if (mode === "blocks") return 1;
  if (mode === "walls") return 2;
  return 0;
}

async function init() {
  try {
    const [matRes, wasmRes] = await Promise.all([
      fetch("/materials.json"),
      fetch("/engine.wasm"),
    ]);
    if (!matRes.ok || !wasmRes.ok) {
      throw new Error("Failed to load WASM engine assets");
    }
    const [materialsData, wasmBytes] = await Promise.all([
      matRes.json(),
      wasmRes.arrayBuffer(),
    ]);
    const { instance } = await WebAssembly.instantiate(wasmBytes, {});
    wasm = instance.exports;

    const palBytes = packPalette(materialsData);
    const palPtr = wasm.alloc(palBytes.length);
    new Uint8Array(wasm.memory.buffer, palPtr, palBytes.length).set(palBytes);
    const loaded = wasm.init_palette(palPtr, blockCount, wallCount);
    wasm.dealloc(palPtr, palBytes.length);

    self.postMessage({
      type: "ready",
      materials: loaded,
      paletteMaterials,
      teditVersions: materialsData.tedit || null,
    });
  } catch (err) {
    self.postMessage({ type: "initError", message: String(err?.message || err) });
  }
}

self.onmessage = (event) => {
  const msg = event.data || {};
  if (!wasm) {
    self.postMessage({ type: "error", jobId: msg.jobId, message: "WASM engine is not ready yet." });
    return;
  }

  try {
    if (msg.type === "loadImage") {
      const { imageKey, width, height, rgbaBuffer } = msg;
      const src = new Uint8Array(rgbaBuffer);
      const t0 = performance.now();
      const ptr = wasm.alloc(src.length);
      new Uint8Array(wasm.memory.buffer, ptr, src.length).set(src);
      wasm.stage1_load_image(ptr, width, height);
      wasm.dealloc(ptr, src.length);
      const stage1Ms = performance.now() - t0;

      const t1 = performance.now();
      wasm.stage2_detect_grid(msg.gridStrategy ?? 0); // Default: Autocorr1D (0)
      const stage2Ms = performance.now() - t1;
      const detection = readDetection();
      loadedImageMeta = { imageKey, width, height, detection, stage1Ms, stage2Ms };
      lastS3Key = null;
      lastS4Key = null;
      lastS4bKey = null;

      self.postMessage({
        type: "imageLoaded",
        imageKey,
        width,
        height,
        detection,
        stage1Ms,
        stage2Ms,
      });
      return;
    }

    if (msg.type === "convert") {
      if (!loadedImageMeta) {
        self.postMessage({ type: "error", jobId: msg.jobId, message: "No image loaded in worker." });
        return;
      }
      const {
        jobId,
        pixelWidth = 0,
        targetWidth = 0,
        targetHeight = 0,
        binSize = 52,
        removeBackground = true,
        tolerance = 3,
        contiguous = true,
        seedX = -1,
        seedY = -1,
        palette = "both",
        resampleStrategy = 0, // InnerCoreMedian (0)
        matchStrategy = 5,    // BalancedCie76Lut6 (5, L=2.60)
        isLiveUpdate = false,
      } = msg;

      const s3Key = `${loadedImageMeta.imageKey}|${resampleStrategy}|${pixelWidth}|${targetWidth}|${targetHeight}`;
      let stage3Ms = 0;
      let ranS3 = false;
      if (s3Key !== lastS3Key) {
        const s3Start = performance.now();
        wasm.stage3_resample(resampleStrategy, pixelWidth, targetWidth, targetHeight, binSize);
        stage3Ms = performance.now() - s3Start;
        lastS3Key = s3Key;
        ranS3 = true;
      }

      const outW = wasm.get_out_w();
      const outH = wasm.get_out_h();
      const baseW = wasm.get_base_w();
      const baseH = wasm.get_base_h();

      const s4Key = `${s3Key}|${removeBackground ? 1 : 0}|${tolerance}|${contiguous ? 1 : 0}|${seedX}|${seedY}`;
      let stage4Ms = 0;
      let ranS4 = false;
      if (ranS3 || s4Key !== lastS4Key) {
        const s4Start = performance.now();
        wasm.stage4_remove_bg(
          removeBackground ? 1 : 0,
          tolerance,
          contiguous ? 1 : 0,
          seedX,
          seedY
        );
        stage4Ms = performance.now() - s4Start;
        lastS4Key = s4Key;
        ranS4 = true;
      }

      const s4bKey = `${s4Key}|${binSize}`;
      let stage4bMs = 0;
      if (ranS4 || s4bKey !== lastS4bKey) {
        const s4bStart = performance.now();
        wasm.stage4b_consolidate(binSize);
        stage4bMs = performance.now() - s4bStart;
        lastS4bKey = s4bKey;
      }

      const cleanedLen = outW * outH * 4;
      const cleanedPtr = wasm.get_denoised_ptr();
      const cleanedCopy = new Uint8Array(cleanedLen);
      cleanedCopy.set(new Uint8Array(wasm.memory.buffer, cleanedPtr, cleanedLen));

      const packedBg = wasm.get_bg_color_packed();
      const bgRemoved = wasm.get_bg_removed();
      const background = removeBackground
        ? {
            color: [(packedBg >> 16) & 255, (packedBg >> 8) & 255, packedBg & 255],
            removed_pixels: bgRemoved,
            tolerance,
          }
        : null;

      const det = loadedImageMeta.detection;
      const selectedPixelWidth = pixelWidth || Math.max(1, Math.round(det.step_x));

      // Phase 1: Immediately show the pixelized/cleaned image while matching runs.
      self.postMessage(
        {
          type: "pixelized",
          jobId,
          isLiveUpdate,
          width: outW,
          height: outH,
          baseWidth: baseW,
          baseHeight: baseH,
          sourceWidth: loadedImageMeta.width,
          sourceHeight: loadedImageMeta.height,
          cleanedRgba: cleanedCopy.buffer,
          detection: det,
          background,
          selectedPixelWidth,
          pixelWidth,
          stage1Ms: loadedImageMeta.stage1Ms,
          stage2Ms: loadedImageMeta.stage2Ms,
          stage3Ms,
          stage4Ms: stage4Ms + stage4bMs,
        },
        [cleanedCopy.buffer]
      );

      // Phase 2: Stage 5 (match) + Stage 6 (inline counts & sorted shopping list).
      const s5Start = performance.now();
      wasm.stage5_6_match(paletteModeToCode(palette), matchStrategy);
      const stage5Ms = performance.now() - s5Start;

      const mappedPtr = wasm.get_mapped_ptr();
      const mappedCopy = new Uint8Array(cleanedLen);
      mappedCopy.set(new Uint8Array(wasm.memory.buffer, mappedPtr, cleanedLen));

      const idsLen = outW * outH;
      const idsPtr = wasm.get_block_ids_ptr();
      const idsCopy = new Uint16Array(idsLen);
      idsCopy.set(new Uint16Array(wasm.memory.buffer, idsPtr, idsLen));

      const matCount = wasm.get_materials_len();
      const matPtr = wasm.get_materials_ptr();
      const flat = new Uint32Array(wasm.memory.buffer, matPtr, matCount * 2);
      const materials = new Array(matCount);
      for (let i = 0; i < matCount; i++) {
        const gid = flat[i * 2];
        const count = flat[i * 2 + 1];
        const meta = paletteMaterials[gid];
        materials[i] = {
          id: gid,
          material_name: meta.name,
          material_type: meta.type,
          material_color: meta.color,
          pixel_count: count,
          stacks: Math.ceil(count / 9999),
        };
      }

      self.postMessage(
        {
          type: "matched",
          jobId,
          width: outW,
          height: outH,
          mappedRgba: mappedCopy.buffer,
          blockIds: idsCopy.buffer,
          materials,
          visiblePixels: wasm.get_visible_pixels(),
          uniqueColors: wasm.get_unique_colors(),
          lutMisses: wasm.get_lut_misses(),
          stage5Ms,
        },
        [mappedCopy.buffer, idsCopy.buffer]
      );
    }
  } catch (err) {
    self.postMessage({ type: "error", jobId: msg.jobId, message: String(err?.message || err) });
  }
};

init();
