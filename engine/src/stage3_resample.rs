//! Stage 3: Grid extraction (`InnerCoreMedian` / `DominantPack`) & linear-light mipmap resampling.

use crate::stage0_palette::linear_to_srgb_u8;
use crate::stage1_mipmap::MipPyramid;
use crate::stage2_grid::GridDetection;
use std::collections::HashMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum ResampleStrategy {
    InnerCoreMedian = 0,
    DominantPack = 1,
}

impl ResampleStrategy {
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::DominantPack,
            _ => Self::InnerCoreMedian,
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct ResamplePlan {
    pub base_w: u32,
    pub base_h: u32,
    pub out_w: u32,
    pub out_h: u32,
    pub use_grid: bool,
    pub step_x: f32,
    pub step_y: f32,
    pub phase_x: f32,
    pub phase_y: f32,
}

pub fn compute_dimensions(
    src_w: u32,
    src_h: u32,
    det: GridDetection,
    pixel_width: u32,
    target_w: u32,
    target_h: u32,
) -> ResamplePlan {
    let (use_grid, step_x, step_y, phase_x, phase_y, base_w, base_h) = if pixel_width > 0 {
        let s = pixel_width as f32;
        let bw = ((src_w as f32 / s).round() as u32).clamp(1, src_w);
        let bh = ((src_h as f32 / s).round() as u32).clamp(1, src_h);
        (pixel_width > 1, s, s, 0.0, 0.0, bw, bh)
    } else if det.is_pixel_art && (det.step_x > 1.05 || det.step_y > 1.05) {
        let sx = det.step_x.max(1.0);
        let sy = det.step_y.max(1.0);
        let mut px = det.phase_x.rem_euclid(sx);
        let mut py = det.phase_y.rem_euclid(sy);
        // When comb phase wraps near the end of a cell (e.g. 8.4 out of 8.5), anchor
        // cell 0 near column 0 instead of dropping the first cell.
        if px > sx * 0.5 {
            px -= sx;
        }
        if py > sy * 0.5 {
            py -= sy;
        }
        let bw = ((src_w as f32 / sx).round() as u32).clamp(1, src_w);
        let bh = ((src_h as f32 / sy).round() as u32).clamp(1, src_h);
        (true, sx, sy, px, py, bw, bh)
    } else {
        (false, 1.0, 1.0, 0.0, 0.0, src_w, src_h)
    };

    let (out_w, out_h) = if target_w > 0 && target_h > 0 {
        let scale = (target_w as f32 / base_w as f32).min(target_h as f32 / base_h as f32);
        let ow = (base_w as f32 * scale).round().clamp(1.0, target_w as f32) as u32;
        let oh = (base_h as f32 * scale).round().clamp(1.0, target_h as f32) as u32;
        (ow, oh)
    } else if target_w > 0 {
        let ow = target_w;
        let oh = ((base_h as f32 * target_w as f32) / base_w as f32)
            .round()
            .max(1.0) as u32;
        (ow, oh)
    } else if target_h > 0 {
        let oh = target_h;
        let ow = ((base_w as f32 * target_h as f32) / base_h as f32)
            .round()
            .max(1.0) as u32;
        (ow, oh)
    } else {
        (base_w, base_h)
    };

    ResamplePlan {
        base_w,
        base_h,
        out_w,
        out_h,
        use_grid,
        step_x,
        step_y,
        phase_x,
        phase_y,
    }
}

#[inline]
fn median_u8(buf: &mut [u8]) -> u8 {
    let mid = buf.len() / 2;
    buf.sort_unstable();
    buf[mid]
}

fn extract_inner_core_median(
    src: &[u8],
    sw: u32,
    sh: u32,
    cols: u32,
    rows: u32,
    step_x: f32,
    step_y: f32,
    phase_x: f32,
    phase_y: f32,
) -> Vec<u8> {
    let mut out = vec![0u8; (cols as usize) * (rows as usize) * 4];
    let mut rs = Vec::with_capacity(64);
    let mut gs = Vec::with_capacity(64);
    let mut bs = Vec::with_capacity(64);
    let mut as_ = Vec::with_capacity(64);
    let sw_i = sw as i32;
    let sh_i = sh as i32;

    for gy in 0..rows {
        let fy0 = phase_y + gy as f32 * step_y;
        let fy1 = fy0 + step_y;
        let mut y0 = fy0.round() as i32;
        let mut y1 = fy1.round() as i32;
        if y1 <= y0 {
            y1 = y0 + 1;
        }
        let margin_y = ((y1 - y0) as f32 * 0.25).floor() as i32;
        if y1 - y0 > margin_y * 2 {
            y0 += margin_y;
            y1 -= margin_y;
        }
        y0 = y0.clamp(0, sh_i - 1);
        y1 = y1.clamp(y0 + 1, sh_i);

        for gx in 0..cols {
            let fx0 = phase_x + gx as f32 * step_x;
            let fx1 = fx0 + step_x;
            let mut x0 = fx0.round() as i32;
            let mut x1 = fx1.round() as i32;
            if x1 <= x0 {
                x1 = x0 + 1;
            }
            let margin_x = ((x1 - x0) as f32 * 0.25).floor() as i32;
            if x1 - x0 > margin_x * 2 {
                x0 += margin_x;
                x1 -= margin_x;
            }
            x0 = x0.clamp(0, sw_i - 1);
            x1 = x1.clamp(x0 + 1, sw_i);

            rs.clear();
            gs.clear();
            bs.clear();
            as_.clear();
            for y in y0..y1 {
                let row = y as usize * sw as usize;
                for x in x0..x1 {
                    let i = (row + x as usize) * 4;
                    let a = src[i + 3];
                    as_.push(a);
                    if a > 0 {
                        rs.push(src[i]);
                        gs.push(src[i + 1]);
                        bs.push(src[i + 2]);
                    }
                }
            }
            let di = ((gy as usize) * (cols as usize) + (gx as usize)) * 4;
            let ma = median_u8(&mut as_);
            if ma < 128 || rs.is_empty() {
                out[di..di + 4].copy_from_slice(&[0, 0, 0, 0]);
            } else {
                out[di] = median_u8(&mut rs);
                out[di + 1] = median_u8(&mut gs);
                out[di + 2] = median_u8(&mut bs);
                out[di + 3] = 255;
            }
        }
    }
    out
}

fn extract_dominant_pack(
    src: &[u8],
    sw: u32,
    sh: u32,
    cols: u32,
    rows: u32,
    step_x: f32,
    step_y: f32,
    phase_x: f32,
    phase_y: f32,
    bin_size: u8,
) -> Vec<u8> {
    let mut out = vec![0u8; (cols as usize) * (rows as usize) * 4];
    let bin = (bin_size.max(1)) as u32;
    let mut buckets: HashMap<u32, (f32, f32, f32, f32)> = HashMap::with_capacity(16);
    let sw_i = sw as i32;
    let sh_i = sh as i32;

    for gy in 0..rows {
        let fy0 = phase_y + gy as f32 * step_y;
        let fy1 = fy0 + step_y;
        let y0 = (fy0.round() as i32).clamp(0, sh_i - 1);
        let y1 = (fy1.round() as i32).clamp(y0 + 1, sh_i);
        let cy = 0.5 * (y0 + y1 - 1) as f32;
        let hy = (0.5 * (y1 - y0) as f32).max(0.5);

        for gx in 0..cols {
            let fx0 = phase_x + gx as f32 * step_x;
            let fx1 = fx0 + step_x;
            let x0 = (fx0.round() as i32).clamp(0, sw_i - 1);
            let x1 = (fx1.round() as i32).clamp(x0 + 1, sw_i);
            let cx = 0.5 * (x0 + x1 - 1) as f32;
            let hx = (0.5 * (x1 - x0) as f32).max(0.5);

            buckets.clear();
            let mut total_w = 0.0f32;
            let mut opaque_w = 0.0f32;

            for y in y0..y1 {
                let wy = (1.0 - ((y as f32 - cy).abs() / (hy + 0.5))).max(0.15);
                let row = y as usize * sw as usize;
                for x in x0..x1 {
                    let wx = (1.0 - ((x as f32 - cx).abs() / (hx + 0.5))).max(0.15);
                    let w = wx * wy;
                    let i = (row + x as usize) * 4;
                    let a = src[i + 3];
                    total_w += w;
                    if a >= 128 {
                        opaque_w += w;
                        let r = src[i];
                        let g = src[i + 1];
                        let b = src[i + 2];
                        let key = ((r as u32 / bin) << 16)
                            | ((g as u32 / bin) << 8)
                            | (b as u32 / bin);
                        let entry = buckets.entry(key).or_insert((0.0, 0.0, 0.0, 0.0));
                        entry.0 += w;
                        entry.1 += r as f32 * w;
                        entry.2 += g as f32 * w;
                        entry.3 += b as f32 * w;
                    }
                }
            }

            let di = ((gy as usize) * (cols as usize) + (gx as usize)) * 4;
            if opaque_w * 2.0 < total_w || buckets.is_empty() {
                out[di..di + 4].copy_from_slice(&[0, 0, 0, 0]);
            } else {
                let mut best = (0.0f32, 0.0f32, 0.0f32, 0.0f32);
                for &val in buckets.values() {
                    if val.0 > best.0 {
                        best = val;
                    }
                }
                let inv = 1.0 / best.0;
                out[di] = (best.1 * inv + 0.5).clamp(0.0, 255.0) as u8;
                out[di + 1] = (best.2 * inv + 0.5).clamp(0.0, 255.0) as u8;
                out[di + 2] = (best.3 * inv + 0.5).clamp(0.0, 255.0) as u8;
                out[di + 3] = 255;
            }
        }
    }
    out
}

fn nearest_resize(src: &[u8], sw: u32, sh: u32, dw: u32, dh: u32) -> Vec<u8> {
    let mut out = vec![0u8; (dw as usize) * (dh as usize) * 4];
    for dy in 0..dh {
        let sy = ((dy as u64 * sh as u64) / dh as u64).min(sh as u64 - 1) as usize;
        for dx in 0..dw {
            let sx = ((dx as u64 * sw as u64) / dw as u64).min(sw as u64 - 1) as usize;
            let si = (sy * sw as usize + sx) * 4;
            let di = (dy as usize * dw as usize + dx as usize) * 4;
            if src[si + 3] < 128 {
                out[di..di + 4].copy_from_slice(&[0, 0, 0, 0]);
            } else {
                out[di] = src[si];
                out[di + 1] = src[si + 1];
                out[di + 2] = src[si + 2];
                out[di + 3] = 255;
            }
        }
    }
    out
}

/// Premultiplied linear-light area/box resampling (handles arbitrary scale factors accurately).
pub fn linear_box_resample(
    src: &[u8],
    sw: u32,
    sh: u32,
    dw: u32,
    dh: u32,
    lin: &[f32; 256],
) -> Vec<u8> {
    let mut out = vec![0u8; (dw as usize) * (dh as usize) * 4];
    let sx_scale = sw as f32 / dw as f32;
    let sy_scale = sh as f32 / dh as f32;

    for dy in 0..dh {
        let fy0 = dy as f32 * sy_scale;
        let fy1 = ((dy + 1) as f32 * sy_scale).min(sh as f32);
        let y_start = (fy0.floor() as u32).min(sh - 1);
        let y_end = (fy1.ceil() as u32).clamp(y_start + 1, sh);

        for dx in 0..dw {
            let fx0 = dx as f32 * sx_scale;
            let fx1 = ((dx + 1) as f32 * sx_scale).min(sw as f32);
            let x_start = (fx0.floor() as u32).min(sw - 1);
            let x_end = (fx1.ceil() as u32).clamp(x_start + 1, sw);

            let mut sum_r = 0.0f32;
            let mut sum_g = 0.0f32;
            let mut sum_b = 0.0f32;
            let mut sum_a = 0.0f32;
            let mut sum_w = 0.0f32;

            for y in y_start..y_end {
                let oy = (fy1.min((y + 1) as f32) - fy0.max(y as f32)).max(0.0);
                if oy <= 0.0 {
                    continue;
                }
                let row = y as usize * sw as usize;
                for x in x_start..x_end {
                    let ox = (fx1.min((x + 1) as f32) - fx0.max(x as f32)).max(0.0);
                    let w = ox * oy;
                    if w <= 0.0 {
                        continue;
                    }
                    let i = (row + x as usize) * 4;
                    let a = src[i + 3] as f32 * (1.0 / 255.0);
                    let wa = w * a;
                    sum_r += lin[src[i] as usize] * wa;
                    sum_g += lin[src[i + 1] as usize] * wa;
                    sum_b += lin[src[i + 2] as usize] * wa;
                    sum_a += wa;
                    sum_w += w;
                }
            }

            let di = (dy as usize * dw as usize + dx as usize) * 4;
            let avg_a = if sum_w > 0.0 { sum_a / sum_w } else { 0.0 };
            if avg_a < 0.5 || sum_a <= 1e-6 {
                out[di..di + 4].copy_from_slice(&[0, 0, 0, 0]);
            } else {
                let inv_a = 1.0 / sum_a;
                out[di] = linear_to_srgb_u8(sum_r * inv_a);
                out[di + 1] = linear_to_srgb_u8(sum_g * inv_a);
                out[di + 2] = linear_to_srgb_u8(sum_b * inv_a);
                out[di + 3] = 255;
            }
        }
    }
    out
}

pub fn resample(
    pyramid: &MipPyramid,
    det: GridDetection,
    strategy: ResampleStrategy,
    pixel_width: u32,
    target_w: u32,
    target_h: u32,
    bin_size: u8,
    lin: &[f32; 256],
) -> (Vec<u8>, ResamplePlan) {
    let base = pyramid.base().expect("image must be loaded");
    let plan = compute_dimensions(base.w, base.h, det, pixel_width, target_w, target_h);

    let pixels = if plan.use_grid {
        let extracted = match strategy {
            ResampleStrategy::InnerCoreMedian => extract_inner_core_median(
                &base.rgba,
                base.w,
                base.h,
                plan.base_w,
                plan.base_h,
                plan.step_x,
                plan.step_y,
                plan.phase_x,
                plan.phase_y,
            ),
            ResampleStrategy::DominantPack => extract_dominant_pack(
                &base.rgba,
                base.w,
                base.h,
                plan.base_w,
                plan.base_h,
                plan.step_x,
                plan.step_y,
                plan.phase_x,
                plan.phase_y,
                bin_size,
            ),
        };
        if plan.out_w == plan.base_w && plan.out_h == plan.base_h {
            extracted
        } else if plan.out_w >= plan.base_w && plan.out_h >= plan.base_h {
            nearest_resize(&extracted, plan.base_w, plan.base_h, plan.out_w, plan.out_h)
        } else {
            linear_box_resample(&extracted, plan.base_w, plan.base_h, plan.out_w, plan.out_h, lin)
        }
    } else if plan.out_w == base.w && plan.out_h == base.h {
        let mut copy = base.rgba.clone();
        for px in copy.chunks_exact_mut(4) {
            if px[3] < 128 {
                px[0] = 0;
                px[1] = 0;
                px[2] = 0;
                px[3] = 0;
            } else {
                px[3] = 255;
            }
        }
        copy
    } else if plan.out_w > base.w || plan.out_h > base.h {
        nearest_resize(&base.rgba, base.w, base.h, plan.out_w, plan.out_h)
    } else {
        let level = pyramid.pick_for(plan.out_w, plan.out_h);
        linear_box_resample(&level.rgba, level.w, level.h, plan.out_w, plan.out_h, lin)
    };

    (pixels, plan)
}
