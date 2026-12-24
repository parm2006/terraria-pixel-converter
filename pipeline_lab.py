"""Local-only Pipeline Lab & Stage Benchmark Inspector (serves on http://localhost:8000).

Lets you inspect every isolated Rust/WASM stage visually side-by-side, switch algorithms
per stage, measure exact milliseconds, and compare directly against the Python pipeline.

Never deployed to Vercel (excluded in .vercelignore).
"""
from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image, ImageFilter

from api.convert import BLOCKS, WALLS, _decode_upload, _png_data_url
from grid_cleanup import recover_grid
from pixel_art import (
    count_visible_colors,
    draw_material_reconstruction,
    match_materials,
    remove_edge_background,
)

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "site" / "dist"


def _make_native_sprite() -> Image.Image:
    rng = np.random.default_rng(120)
    pal = np.array(
        [[20, 30, 45], [180, 70, 35], [55, 130, 90], [210, 200, 140], [95, 60, 145]],
        dtype=np.uint8,
    )
    return Image.fromarray(pal[rng.integers(0, len(pal), (18, 20))]).convert("RGBA")


def build_presets() -> dict[str, tuple[str, bytes]]:
    presets: dict[str, tuple[str, bytes]] = {}
    native = _make_native_sprite()

    def pack_png(img: Image.Image) -> bytes:
        buf = BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    wiz = ROOT / "images" / "wizard.png"
    if wiz.is_file():
        presets["wizard"] = ("Wizard (real sprite, 82x82)", wiz.read_bytes())

    presets["clean_5x"] = (
        "Easy · Clean 5× sprite (20×18)",
        pack_png(native.resize((100, 90), Image.Resampling.NEAREST)),
    )

    jbuf = BytesIO()
    native.resize((100, 90), Image.Resampling.NEAREST).convert("RGB").save(jbuf, format="JPEG", quality=80)
    presets["jpeg_5x"] = ("Hard · JPEG 80% 5× sprite (20×18)", jbuf.getvalue())

    presets["blur_8.5x"] = (
        "Hard · Blurred 8.5× sprite (20×18)",
        pack_png(native.resize((170, 153), Image.Resampling.NEAREST).filter(ImageFilter.GaussianBlur(0.5))),
    )

    presets["nonsquare_7x8"] = (
        "Hard · Non-square 7×8 grid (20×18)",
        pack_png(native.resize((140, 144), Image.Resampling.NEAREST)),
    )

    rng = np.random.default_rng(7)
    photo = Image.fromarray(rng.integers(0, 255, (450, 600, 3), dtype=np.uint8))
    presets["photo_600x450"] = ("Hard · Noisy photo 600×450 (268k colors)", pack_png(photo))
    return presets


PRESETS = build_presets()

HTML = r"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Terraria WASM Pipeline Lab (:8000)</title>
<style>
:root { color-scheme: dark; --bg:#0c130e; --panel:#162019; --border:#3f573f; --gold:#e2b85d; --green:#9ac578; --text:#f4f0dc; --muted:#b8c2ac; }
* { box-sizing:border-box }
body { margin:0; background:var(--bg); color:var(--text); font:14px/1.45 ui-monospace,Cascadia Mono,Consolas,monospace; }
header { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; padding:14px 20px; border-bottom:1px solid var(--border); background:#101912; }
h1 { margin:0; font-size:1.15rem; color:var(--gold); }
header a { color:var(--green); }
main { max-width:1380px; margin:auto; padding:16px 20px 36px; display:grid; gap:16px; }
.bar { display:flex; flex-wrap:wrap; gap:10px; align-items:end; padding:14px; background:var(--panel); border:1px solid var(--border); border-radius:6px; }
.field { display:flex; flex-direction:column; gap:4px; min-width:125px; }
.field label { font-size:.72rem; color:var(--muted); text-transform:uppercase; }
select, input, button { font:inherit; color:var(--text); background:#090f0a; border:1px solid #597654; border-radius:4px; padding:7px 9px; }
button { background:#223127; cursor:pointer; font-weight:700; }
button.primary { background:var(--green); color:#0c130e; border-color:var(--green); }
button:disabled { opacity:.5; cursor:wait; }
.grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(260px, 1fr)); gap:12px; }
.card { background:var(--panel); border:1px solid var(--border); border-radius:6px; padding:12px; display:flex; flex-direction:column; gap:8px; }
.card h2 { margin:0; font-size:.86rem; color:var(--gold); display:flex; justify-content:space-between; gap:8px; }
.card small { color:var(--muted); font-size:.74rem; }
.canvas-box { min-height:220px; background:#090e0a; border:1px solid #2b3f2c; border-radius:4px; display:grid; place-items:center; overflow:auto; padding:8px; }
canvas { image-rendering:pixelated; image-rendering:crisp-edges; max-width:100%; max-height:300px; cursor:crosshair; }
table { width:100%; border-collapse:collapse; font-size:.8rem; background:var(--panel); border:1px solid var(--border); }
th, td { padding:7px 9px; border-bottom:1px solid #293b2a; text-align:left; }
th { color:var(--gold); font-size:.72rem; text-transform:uppercase; }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; }
.status { color:var(--green); font-size:.82rem; }
.mono-dim { color:var(--muted); }
.gallery-head { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; }
.gallery-head h2 { margin:0; font-size:.95rem; color:var(--gold); }
.gallery-grid { display:grid; grid-template-columns:repeat(2, minmax(260px, 1fr)); gap:14px; margin-top:10px; }
@media (max-width: 680px) { .gallery-grid { grid-template-columns:1fr; } }
.gallery-tile { display:grid; place-items:center; padding:10px; min-height:240px; background:#090e0a; border:2px solid #2b3f2c; border-radius:6px; cursor:pointer; transition:border-color .12s ease, transform .12s ease; }
.gallery-tile:hover { border-color:var(--green); transform:translateY(-1px); }
.gallery-tile.is-selected { border-color:var(--gold); box-shadow:0 0 0 2px rgb(226 184 93 / 35%); }
.gallery-tile canvas, .gallery-tile img { display:block; width:100%; max-height:260px; object-fit:contain; image-rendering:pixelated; image-rendering:crisp-edges; pointer-events:none; }
.detail-panel { margin-top:12px; padding:16px 18px; background:var(--panel); border:1px solid var(--gold); border-radius:6px; }
.detail-panel h3 { margin:0 0 10px; font-size:1rem; color:var(--gold); }
.detail-grid { display:grid; grid-template-columns:repeat(auto-fit, minmax(145px, 1fr)); gap:10px; }
.detail-stat { padding:9px 11px; background:#0c140e; border:1px solid #2f4331; border-radius:4px; }
.detail-stat span { display:block; font-size:.7rem; color:var(--muted); text-transform:uppercase; }
.detail-stat strong { display:block; font-size:.96rem; color:var(--text); margin-top:2px; }
[hidden] { display:none !important; }
</style></head>
<body>
<header>
  <div><h1>Terraria WASM Pipeline Lab</h1><span class="status" id="status">Loading engine.wasm…</span></div>
  <div><a href="http://localhost:8001" target="_blank" rel="noopener">Open App on :8001 →</a></div>
</header>
<main>
  <section class="bar">
    <div class="field"><label for="preset">Preset</label><select id="preset"></select></div>
    <div class="field"><label for="file">Or upload image</label><input id="file" type="file" accept="image/*"></div>
    <div class="field"><label for="gridStrat">Stage 2 Grid</label><select id="gridStrat"><option value="0" selected>Autocorr 1D</option><option value="1">Consensus</option></select></div>
    <div class="field"><label for="resStrat">Stage 3 Resample</label><select id="resStrat"><option value="0">Inner-Core Median</option><option value="1">Dominant Pack</option></select></div>
    <div class="field"><label for="matchStrat">Stage 5 Match</label><select id="matchStrat"><option value="5" selected>Balanced CIE76-LUT6 (L=2.60)</option><option value="4">Balanced Oklab-LUT6 (L=0.28)</option><option value="0">Oklab-LUT6 (L=1.0)</option><option value="3">CIE76-LUT6 (L=1.0)</option><option value="1">Oklab-Exact</option><option value="2">CIE76-Exact</option></select></div>
    <div class="field" style="min-width:86px"><label for="lWeight">L Weight</label><input id="lWeight" type="number" min="0" max="10" step="0.05" value="0" title="0 = preset default; >0 overrides brightness weight for Oklab/CIE76 LUT6"></div>
    <div class="field"><label for="palette">Palette</label><select id="palette"><option value="0">Both</option><option value="1">Blocks</option><option value="2">Walls</option></select></div>
    <div class="field" style="min-width:78px"><label for="pw">Pixel W</label><input id="pw" type="number" min="0" max="256" value="0"></div>
    <div class="field" style="min-width:78px"><label for="tw">Max W</label><input id="tw" type="number" min="0" max="1000" value="0"></div>
    <div class="field" style="min-width:78px"><label for="th">Max H</label><input id="th" type="number" min="0" max="1000" value="0"></div>
    <div class="field" style="min-width:72px"><label for="tol">BG Tol</label><input id="tol" type="number" min="0" max="255" value="3"></div>
    <div class="field" style="min-width:78px"><label for="binSize">Noise Grp</label><input id="binSize" type="number" min="0" max="255" value="52"></div>
    <div class="field"><label for="bgMode">BG Mode</label><select id="bgMode"><option value="1">Contiguous BFS</option><option value="0">Global</option><option value="-1">Off</option></select></div>
    <button class="primary" id="runBtn" disabled>Run Isolated Stages</button>
    <button id="comparePipelinesBtn" disabled>Compare 4 Pipelines (Blind)</button>
    <button id="compareColorsBtn" disabled>Compare 4 Middle Matchers (Blind)</button>
  </section>

  <section id="isolatedSection" class="grid">
    <div class="card"><h2><span>Source (Stage 1 Mipmap)</span><span id="t1">—</span></h2><div class="canvas-box"><canvas id="cSrc"></canvas></div><small id="infoSrc">—</small></div>
    <div class="card"><h2><span>Stage 3 · Pixelized</span><span id="t3">—</span></h2><div class="canvas-box"><canvas id="cRes" title="Click a pixel to override background seed color"></canvas></div><small id="infoRes">Click any cell to pick BG seed</small></div>
    <div class="card"><h2><span>Stage 4 · BG Removed</span><span id="t4">—</span></h2><div class="canvas-box"><canvas id="cBg"></canvas></div><small id="infoBg">—</small></div>
    <div class="card"><h2><span>Stage 5 · Terraria (Noise Grp = 0)</span><span id="t5Raw">—</span></h2><div class="canvas-box"><canvas id="cMapRaw"></canvas></div><small id="infoMapRaw">—</small></div>
    <div class="card"><h2><span>Stage 5 · Terraria (With Noise Grp)</span><span id="t5">—</span></h2><div class="canvas-box"><canvas id="cMap"></canvas></div><small id="infoMap">—</small></div>
  </section>

  <section id="gallerySection" hidden>
    <div class="gallery-head">
      <h2>Blind Matrix Comparison — click any image to reveal its engine, times &amp; stats</h2>
      <button type="button" id="toggleTableBtn">Show full timing table</button>
    </div>
    <div id="galleryGrid" class="gallery-grid"></div>
    <div id="galleryDetail" class="detail-panel" hidden></div>
  </section>

  <section id="matrixSection">
    <table id="matrix">
      <thead><tr><th>Config / Engine</th><th>Detected Grid</th><th>Out</th><th class="num">S1 ms</th><th class="num">S2 ms</th><th class="num">S3 ms</th><th class="num">S4 ms</th><th class="num">S5+6 ms</th><th class="num">Total ms</th><th class="num">Misses / Unique</th></tr></thead>
      <tbody id="matrixBody"><tr><td colspan="10" class="mono-dim">Pick a preset or upload an image and run to see isolated stage timings.</td></tr></tbody>
    </table>
  </section>
</main>
<script>
const $ = id => document.getElementById(id);
const METHOD_NAMES = ["native_preserved", "autocorr_1d", "integer_consensus", "consensus_agreed", "photo_non_grid"];
const CONF_NAMES = ["low", "medium", "high"];
let wasm = null, rawPngBytes = null, imgW = 0, imgH = 0, seedX = -1, seedY = -1;

function drawRgba(canvas, rgba, w, h) {
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext("2d");
  ctx.putImageData(new ImageData(new Uint8ClampedArray(rgba), w, h), 0, 0);
}

async function init() {
  const [matRes, wasmRes, presetRes] = await Promise.all([
    fetch("/materials.json"), fetch("/engine.wasm"), fetch("/api/presets")
  ]);
  const [mats, wasmBuf, presets] = await Promise.all([matRes.json(), wasmRes.arrayBuffer(), presetRes.json()]);
  const { instance } = await WebAssembly.instantiate(wasmBuf, {});
  wasm = instance.exports;
  const total = mats.blocks.length + mats.walls.length;
  const packed = new Uint8Array(total * 4);
  let i = 0;
  for (const b of mats.blocks) { packed.set([...b.avg_color, 0], i++ * 4); }
  for (const w of mats.walls) { packed.set([...w.avg_color, 1], i++ * 4); }
  const ptr = wasm.alloc(packed.length);
  new Uint8Array(wasm.memory.buffer, ptr, packed.length).set(packed);
  const loaded = wasm.init_palette(ptr, mats.blocks.length, mats.walls.length);
  wasm.dealloc(ptr, packed.length);

  for (const p of presets) {
    const opt = document.createElement("option");
    opt.value = p.id; opt.textContent = p.label;
    $("preset").append(opt);
  }
  $("status").textContent = `Ready · ${loaded} materials · ${(wasmBuf.byteLength/1024).toFixed(1)} KB WASM`;
  $("runBtn").disabled = false;
  $("comparePipelinesBtn").disabled = false;
  $("compareColorsBtn").disabled = false;
  if (presets.length) await loadPreset(presets[0].id);
}

async function loadImageBlob(blob) {
  rawPngBytes = new Uint8Array(await blob.arrayBuffer());
  const bmp = await createImageBitmap(blob);
  imgW = bmp.width; imgH = bmp.height;
  const c = $("cSrc"); c.width = imgW; c.height = imgH;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(bmp, 0, 0);
  const data = ctx.getImageData(0, 0, imgW, imgH).data;
  const t0 = performance.now();
  const ptr = wasm.alloc(data.length);
  new Uint8Array(wasm.memory.buffer, ptr, data.length).set(data);
  const levels = wasm.stage1_load_image(ptr, imgW, imgH);
  wasm.dealloc(ptr, data.length);
  const s1Ms = performance.now() - t0;
  $("t1").textContent = `${s1Ms.toFixed(2)} ms`;
  $("infoSrc").textContent = `${imgW}×${imgH} · ${levels} mip level(s)`;
  seedX = -1; seedY = -1;
  runOnce(s1Ms);
}

async function loadPreset(id) {
  const res = await fetch("/api/preset?name=" + encodeURIComponent(id));
  await loadImageBlob(await res.blob());
}

function addRow(label, detText, outText, s1, s2, s3, s4, s5, extra) {
  const tr = document.createElement("tr");
  const total = s1 + s2 + s3 + s4 + s5;
  tr.innerHTML = `<td><b>${label}</b></td><td>${detText}</td><td>${outText}</td>` +
    `<td class="num">${s1.toFixed(2)}</td><td class="num">${s2.toFixed(2)}</td><td class="num">${s3.toFixed(2)}</td>` +
    `<td class="num">${s4.toFixed(2)}</td><td class="num">${s5.toFixed(2)}</td><td class="num"><b>${total.toFixed(2)}</b></td><td class="num">${extra}</td>`;
  $("matrixBody").append(tr);
}

function runMatchSelected(pal, ms, customL) {
  if (customL > 0 && (ms === 0 || ms === 3 || ms === 4 || ms === 5)) {
    const useOklab = (ms === 0 || ms === 4) ? 1 : 0;
    wasm.stage5_6_match_weighted(pal, useOklab, customL);
    return `${useOklab ? "Oklab" : "CIE76"}-LUT6 (L=${customL.toFixed(2)})`;
  }
  wasm.stage5_6_match(pal, ms);
  return {
    0: "Oklab-LUT6 (L=1.0)",
    1: "Oklab-Exact",
    2: "CIE76-Exact",
    3: "CIE76-LUT6 (L=1.0)",
    4: "Balanced Oklab-LUT6 (L=0.28)",
    5: "Balanced CIE76-LUT6 (L=2.60)",
  }[ms] || "Unknown";
}

function runOnce(s1Ms = 0, resetCache = false) {
  if (!wasm || !imgW) return;
  $("gallerySection").hidden = true;
  $("matrixSection").hidden = false;
  $("isolatedSection").hidden = false;
  if (resetCache) wasm.reset_palette_caches();
  const gs = Number($("gridStrat").value);
  const rs = Number($("resStrat").value);
  const ms = Number($("matchStrat").value);
  const customL = Math.max(0, Number($("lWeight").value) || 0);
  const pal = Number($("palette").value);
  const pw = Number($("pw").value) || 0;
  const tw = Number($("tw").value) || 0;
  const th = Number($("th").value) || 0;
  const tol = Number($("tol").value) || 0;
  const binSize = Math.max(0, Math.min(255, Number($("binSize").value) || 0));
  const bgMode = Number($("bgMode").value);

  const a2 = performance.now();
  wasm.stage2_detect_grid(gs);
  const s2Ms = performance.now() - a2;
  const det = `${wasm.get_det_is_pixel_art() ? "art" : "photo"} ${wasm.get_det_step_x().toFixed(2)}×${wasm.get_det_step_y().toFixed(2)} (${CONF_NAMES[wasm.get_det_confidence()]}, ${METHOD_NAMES[wasm.get_det_method()]})`;

  const a3 = performance.now();
  wasm.stage3_resample(rs, pw, tw, th, binSize || 52);
  const s3Ms = performance.now() - a3;
  const ow = wasm.get_out_w(), oh = wasm.get_out_h();
  const resPtr = wasm.get_resampled_ptr();
  drawRgba($("cRes"), new Uint8Array(wasm.memory.buffer, resPtr, ow * oh * 4).slice(), ow, oh);
  $("t3").textContent = `${s3Ms.toFixed(2)} ms`;
  $("infoRes").textContent = `${ow}×${oh} (S2: ${s2Ms.toFixed(2)}ms · ${det})` + (seedX >= 0 ? ` · seed=(${seedX},${seedY})` : "");

  const a4 = performance.now();
  const rem = wasm.stage4_remove_bg(bgMode >= 0 ? 1 : 0, tol, bgMode === 1 ? 1 : 0, seedX, seedY);
  const s4OnlyMs = performance.now() - a4;

  // Side-by-side comparison 1: Raw mapped (Noise Grp = 0)
  wasm.stage4b_consolidate(0);
  const a5r = performance.now();
  const matchLabel = runMatchSelected(pal, ms, customL);
  const s5RawMs = performance.now() - a5r;
  const rawIds = new Uint16Array(wasm.memory.buffer, wasm.get_block_ids_ptr(), ow * oh).slice();
  drawRgba($("cMapRaw"), new Uint8Array(wasm.memory.buffer, wasm.get_mapped_ptr(), ow * oh * 4).slice(), ow, oh);
  const rawMats = wasm.get_materials_len();
  const rawVis = wasm.get_visible_pixels();
  $("t5Raw").textContent = `${s5RawMs.toFixed(2)} ms`;
  $("infoMapRaw").textContent = `${matchLabel} · ${rawMats} mats · ${rawVis} tiles · ${wasm.get_lut_misses()} misses / ${wasm.get_unique_colors()} unique`;

  // Side-by-side comparison 2: Mapped with Noise Grp = binSize
  const a4b = performance.now();
  const groupedColors = wasm.stage4b_consolidate(binSize);
  const s4bMs = performance.now() - a4b;
  const s4Ms = s4OnlyMs + s4bMs;
  drawRgba($("cBg"), new Uint8Array(wasm.memory.buffer, wasm.get_denoised_ptr(), ow * oh * 4).slice(), ow, oh);
  $("t4").textContent = `${s4Ms.toFixed(2)} ms`;
  $("infoBg").textContent = `${rem} removed` + (binSize > 0 ? ` · ${groupedColors} color groups` : " · noise grp off");

  const a5 = performance.now();
  runMatchSelected(pal, ms, customL);
  const s5Ms = performance.now() - a5;
  const groupedIds = new Uint16Array(wasm.memory.buffer, wasm.get_block_ids_ptr(), ow * oh).slice();
  drawRgba($("cMap"), new Uint8Array(wasm.memory.buffer, wasm.get_mapped_ptr(), ow * oh * 4).slice(), ow, oh);
  let diffPx = 0;
  for (let i = 0; i < rawIds.length; i++) {
    if (rawIds[i] !== 0xffff && rawIds[i] !== groupedIds[i]) diffPx++;
  }
  const diffPct = rawVis > 0 ? ((diffPx / rawVis) * 100).toFixed(2) : "0.00";
  $("t5").textContent = `${s5Ms.toFixed(2)} ms`;
  $("infoMap").textContent = `${wasm.get_materials_len()} mats · ${diffPx} px (${diffPct}%) changed vs raw · ${wasm.get_lut_misses()} misses / ${wasm.get_unique_colors()} unique`;

  $("matrixBody").replaceChildren();
  addRow(`Selected · ${matchLabel}`, det, `${ow}×${oh}`, s1Ms, s2Ms, s3Ms, s4Ms, s5Ms, `${wasm.get_lut_misses()} / ${wasm.get_unique_colors()}`);
}

function showTileDetail(entry, tileBtn) {
  for (const el of $("galleryGrid").querySelectorAll(".gallery-tile")) {
    el.classList.remove("is-selected");
  }
  tileBtn.classList.add("is-selected");
  const panel = $("galleryDetail");
  panel.replaceChildren();

  const title = document.createElement("h3");
  title.textContent = entry.title;
  panel.append(title);

  const grid = document.createElement("div");
  grid.className = "detail-grid";
  for (const [k, v] of entry.stats) {
    const box = document.createElement("div");
    box.className = "detail-stat";
    const lbl = document.createElement("span");
    lbl.textContent = k;
    const val = document.createElement("strong");
    val.textContent = v;
    box.append(lbl, val);
    grid.append(box);
  }
  panel.append(grid);
  panel.hidden = false;
  panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function appendGalleryTile(visualEl, entry) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "gallery-tile";
  btn.setAttribute("aria-label", "Inspect matrix result");
  btn.append(visualEl);
  btn.onclick = () => showTileDetail(entry, btn);
  $("galleryGrid").append(btn);
}

function prepareGallery() {
  $("matrixBody").replaceChildren();
  $("galleryGrid").replaceChildren();
  $("galleryDetail").replaceChildren();
  $("galleryDetail").hidden = true;
  $("gallerySection").hidden = false;
  $("matrixSection").hidden = true;
  $("toggleTableBtn").textContent = "Show full timing table";
  $("isolatedSection").hidden = true;
}

function compareFourPipelines() {
  if (!wasm || !rawPngBytes) return;
  prepareGallery();
  const ms = Number($("matchStrat").value);
  const customL = Math.max(0, Number($("lWeight").value) || 0);
  const pw = Number($("pw").value) || 0;
  const tw = Number($("tw").value) || 0;
  const th = Number($("th").value) || 0;
  const tol = Number($("tol").value) || 0;
  const binSize = Math.max(0, Math.min(255, Number($("binSize").value) || 0));
  const pal = Number($("palette").value);
  const palLabel = ["Both", "Blocks", "Walls"][pal] || "Both";
  const bgMode = Number($("bgMode").value);

  const combos = [
    { gs: 0, rs: 0, name: "Autocorr1D + Inner-Core Median" },
    { gs: 0, rs: 1, name: "Autocorr1D + Dominant Pack" },
    { gs: 1, rs: 0, name: "Consensus + Inner-Core Median" },
    { gs: 1, rs: 1, name: "Consensus + Dominant Pack" },
  ];

  for (const combo of combos) {
    const a2 = performance.now();
    wasm.stage2_detect_grid(combo.gs);
    const s2 = performance.now() - a2;
    const det = `${wasm.get_det_is_pixel_art() ? "art" : "photo"} ${wasm.get_det_step_x().toFixed(2)}×${wasm.get_det_step_y().toFixed(2)} (${METHOD_NAMES[wasm.get_det_method()]})`;

    const a3 = performance.now();
    wasm.stage3_resample(combo.rs, pw, tw, th, binSize || 52);
    const s3 = performance.now() - a3;
    const ow = wasm.get_out_w(), oh = wasm.get_out_h();

    const a4 = performance.now();
    const rem = wasm.stage4_remove_bg(bgMode >= 0 ? 1 : 0, tol, bgMode === 1 ? 1 : 0, seedX, seedY);
    const groupedColors = wasm.stage4b_consolidate(binSize);
    const s4 = performance.now() - a4;

    wasm.reset_palette_caches();
    const a5 = performance.now();
    const matchLabel = runMatchSelected(pal, ms, customL);
    const s5Cold = performance.now() - a5;
    const misses = wasm.get_lut_misses();
    const unique = wasm.get_unique_colors();
    const matsLen = wasm.get_materials_len();
    const visPx = wasm.get_visible_pixels();

    const c = document.createElement("canvas");
    drawRgba(c, new Uint8Array(wasm.memory.buffer, wasm.get_mapped_ptr(), ow * oh * 4).slice(), ow, oh);

    const aw = performance.now();
    runMatchSelected(pal, ms, customL);
    const s5Warm = performance.now() - aw;

    const totalCold = s2 + s3 + s4 + s5Cold;
    const stats = [
      ["Matcher", matchLabel],
      ["Total (cold)", `${totalCold.toFixed(2)} ms`],
      ["S2 Grid Detect", `${s2.toFixed(2)} ms`],
      ["S3 Resample", `${s3.toFixed(2)} ms`],
      ["S4 BG + Noise", `${s4.toFixed(2)} ms (${rem} rm)`],
      ["S5+6 Cold / Warm", `${s5Cold.toFixed(2)} ms / ${s5Warm.toFixed(2)} ms`],
      ["Detected / Out", `${det} → ${ow}×${oh}`],
      ["Materials / Tiles", `${matsLen} mats · ${visPx.toLocaleString()} px`],
      ["Misses / Unique", `${misses} / ${unique}`],
      ["Palette / Noise Grp", `${palLabel} · ${binSize} (${groupedColors} grp)`],
    ];
    appendGalleryTile(c, { title: combo.name, stats });
    addRow(`${combo.name} · ${matchLabel} (cold)`, det, `${ow}×${oh}`, 0, s2, s3, s4, s5Cold, `${misses} / ${unique}`);
    addRow(`${combo.name} · ${matchLabel} (WARM)`, det, `${ow}×${oh}`, 0, s2, s3, s4, s5Warm, `0 / ${unique}`);
  }
}

function compareFourMiddleMatchers() {
  if (!wasm || !rawPngBytes) return;
  prepareGallery();
  const gs = Number($("gridStrat").value);
  const rs = Number($("resStrat").value);
  const pw = Number($("pw").value) || 0;
  const tw = Number($("tw").value) || 0;
  const th = Number($("th").value) || 0;
  const tol = Number($("tol").value) || 0;
  const binSize = Math.max(0, Math.min(255, Number($("binSize").value) || 0));
  const pal = Number($("palette").value);
  const palLabel = ["Both", "Blocks", "Walls"][pal] || "Both";
  const bgMode = Number($("bgMode").value);

  const gLabel = ["Autocorr1D", "Consensus"][gs] || "Autocorr1D";
  const rLabel = ["Inner-Core Median", "Dominant Pack"][rs] || "Inner-Core Median";

  const a2 = performance.now();
  wasm.stage2_detect_grid(gs);
  const s2 = performance.now() - a2;
  const det = `${wasm.get_det_is_pixel_art() ? "art" : "photo"} ${wasm.get_det_step_x().toFixed(2)}×${wasm.get_det_step_y().toFixed(2)} (${METHOD_NAMES[wasm.get_det_method()]})`;

  const a3 = performance.now();
  wasm.stage3_resample(rs, pw, tw, th, binSize || 52);
  const s3 = performance.now() - a3;
  const ow = wasm.get_out_w(), oh = wasm.get_out_h();

  const a4 = performance.now();
  const rem = wasm.stage4_remove_bg(bgMode >= 0 ? 1 : 0, tol, bgMode === 1 ? 1 : 0, seedX, seedY);
  const groupedColors = wasm.stage4b_consolidate(binSize);
  const s4 = performance.now() - a4;

  const matchers = [
    { oklab: 1, lw: 0.28, name: "Oklab-LUT6 (L = 0.28)", note: "Tight middle · Oklab shifted halfway toward CIE76 hues" },
    { oklab: 1, lw: 0.16, name: "Oklab-LUT6 (L = 0.16)", note: "Tight middle · Oklab strong hue loyalty" },
    { oklab: 0, lw: 2.60, name: "CIE76-LUT6 (L = 2.60)", note: "Tight middle · CIE76 boosted toward Oklab brightness" },
    { oklab: 0, lw: 3.80, name: "CIE76-LUT6 (L = 3.80)", note: "Tight middle · CIE76 strong brightness balance" },
  ];

  for (const m of matchers) {
    const a5 = performance.now();
    wasm.stage5_6_match_weighted(pal, m.oklab, m.lw);
    const s5Cold = performance.now() - a5;
    const misses = wasm.get_lut_misses();
    const unique = wasm.get_unique_colors();
    const matsLen = wasm.get_materials_len();
    const visPx = wasm.get_visible_pixels();

    const c = document.createElement("canvas");
    drawRgba(c, new Uint8Array(wasm.memory.buffer, wasm.get_mapped_ptr(), ow * oh * 4).slice(), ow, oh);

    const aw = performance.now();
    wasm.stage5_6_match_weighted(pal, m.oklab, m.lw);
    const s5Warm = performance.now() - aw;

    const totalCold = s2 + s3 + s4 + s5Cold;
    const stats = [
      ["Balance", m.note],
      ["Total (cold)", `${totalCold.toFixed(2)} ms`],
      ["S5+6 Cold / Warm", `${s5Cold.toFixed(2)} ms / ${s5Warm.toFixed(2)} ms`],
      ["Output Grid", `${ow}×${oh}`],
      ["Pipeline", `${gLabel} + ${rLabel}`],
      ["S2 / S3 / S4", `${s2.toFixed(2)} / ${s3.toFixed(2)} / ${s4.toFixed(2)} ms (${rem} rm)`],
      ["Materials / Tiles", `${matsLen} mats · ${visPx.toLocaleString()} px`],
      ["Misses / Unique", `${misses} / ${unique}`],
      ["Palette / Noise Grp", `${palLabel} · ${binSize} (${groupedColors} grp)`],
    ];
    appendGalleryTile(c, { title: m.name, stats });
    addRow(`${m.name} (cold)`, det, `${ow}×${oh}`, 0, s2, s3, s4, s5Cold, `${misses} / ${unique}`);
    addRow(`${m.name} (WARM)`, det, `${ow}×${oh}`, 0, s2, s3, s4, s5Warm, `0 / ${unique}`);
  }
}

$("toggleTableBtn").onclick = () => {
  const sec = $("matrixSection");
  sec.hidden = !sec.hidden;
  $("toggleTableBtn").textContent = sec.hidden ? "Show full timing table" : "Hide full timing table";
};

$("preset").onchange = () => loadPreset($("preset").value);
$("file").onchange = () => { const f = $("file").files[0]; if (f) loadImageBlob(f); };
$("runBtn").onclick = () => runOnce(0, true);
$("comparePipelinesBtn").onclick = compareFourPipelines;
$("compareColorsBtn").onclick = compareFourMiddleMatchers;
$("cRes").onclick = (ev) => {
  const c = $("cRes"); const r = c.getBoundingClientRect();
  seedX = Math.max(0, Math.min(c.width - 1, Math.floor((ev.clientX - r.left) * c.width / r.width)));
  seedY = Math.max(0, Math.min(c.height - 1, Math.floor((ev.clientY - r.top) * c.height / r.height)));
  runOnce(0, false);
};
init();
</script></body></html>"""


class LabHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self._send(200, HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if parsed.path == "/engine.wasm":
            self._send(200, (DIST / "engine.wasm").read_bytes(), "application/wasm")
            return
        if parsed.path == "/materials.json":
            self._send(200, (DIST / "materials.json").read_bytes(), "application/json; charset=utf-8")
            return
        if parsed.path == "/api/presets":
            items = [{"id": k, "label": v[0]} for k, v in PRESETS.items()]
            self._send(200, json.dumps(items).encode("utf-8"), "application/json; charset=utf-8")
            return
        if parsed.path == "/api/preset":
            name = parse_qs(parsed.query).get("name", [""])[0]
            if name in PRESETS:
                self._send(200, PRESETS[name][1], "image/png")
                return
        self._send(404, b'{"error":"Not found"}', "application/json; charset=utf-8")

    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != "/api/python-compare":
            self._send(404, b'{"error":"Not found"}', "application/json; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        params = parse_qs(parsed.query)
        pw = int(params.get("pixel_width", ["0"])[0])
        tol = int(params.get("tolerance", ["3"])[0])
        rem_bg = params.get("remove_background", ["1"])[0] == "1"

        t0 = time.perf_counter()
        src = _decode_upload(body)
        t1 = time.perf_counter()
        cleaned, det = recover_grid(src, pixel_width=pw, bin_size=52)
        t2 = time.perf_counter()
        if rem_bg:
            cleaned, _, _ = remove_edge_background(cleaned, tolerance=tol)
        t3 = time.perf_counter()
        counts = count_visible_colors(cleaned)
        matches, summary = match_materials(counts, BLOCKS, WALLS)
        mapped = draw_material_reconstruction(cleaned, matches, cleaned.size)
        t4 = time.perf_counter()
        payload = {
            "grid": f"{cleaned.width}x{cleaned.height}",
            "method": det.get("method", "unknown"),
            "unique_colors": len(counts),
            "visible_pixels": int(sum(counts.values())),
            "material_count": len(summary),
            "decode_ms": round((t1 - t0) * 1000, 2),
            "grid_ms": round((t2 - t1) * 1000, 2),
            "bg_ms": round((t3 - t2) * 1000, 2),
            "match_ms": round((t4 - t3) * 1000, 2),
            "total_ms": round((t4 - t0) * 1000, 2),
            "mapped_png": _png_data_url(mapped),
        }
        self._send(200, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    srv = ThreadingHTTPServer((args.host, args.port), LabHandler)
    print(f"Pipeline Lab listening on http://{args.host}:{args.port} (and http://localhost:{args.port})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()


if __name__ == "__main__":
    main()
