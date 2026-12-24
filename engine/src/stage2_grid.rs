//! Stage 2: Noisy grid detection with two pluggable strategies:
//! - `Autocorr1D`: single-cue 1D L1 edge projections + autocorrelation + harmonic filter + phase.
//! - `Consensus`: integer boundary voting + small-image guard + autocorr + run-length agreement.

use crate::stage1_mipmap::MipPyramid;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum GridStrategy {
    Autocorr1D = 0,
    Consensus = 1,
}

impl GridStrategy {
    pub fn from_u8(v: u8) -> Self {
        match v {
            0 => Self::Autocorr1D,
            _ => Self::Consensus,
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct GridDetection {
    pub is_pixel_art: bool,
    pub step_x: f32,
    pub step_y: f32,
    pub phase_x: f32,
    pub phase_y: f32,
    /// 0 = low, 1 = medium, 2 = high
    pub confidence: u8,
    /// 0 = native_preserved, 1 = autocorr_1d, 2 = integer_consensus, 3 = consensus_agreed, 4 = photo_non_grid
    pub method: u8,
}

impl Default for GridDetection {
    fn default() -> Self {
        Self {
            is_pixel_art: false,
            step_x: 1.0,
            step_y: 1.0,
            phase_x: 0.0,
            phase_y: 0.0,
            confidence: 0,
            method: 4,
        }
    }
}

#[inline]
fn premul_diff_l1(src: &[u8], i0: usize, i1: usize) -> f32 {
    let a0 = src[i0 + 3] as f32 * (1.0 / 255.0);
    let a1 = src[i1 + 3] as f32 * (1.0 / 255.0);
    let r = (src[i0] as f32 * a0 - src[i1] as f32 * a1).abs();
    let g = (src[i0 + 1] as f32 * a0 - src[i1 + 1] as f32 * a1).abs();
    let b = (src[i0 + 2] as f32 * a0 - src[i1 + 2] as f32 * a1).abs();
    let a = (src[i0 + 3] as f32 - src[i1 + 3] as f32).abs();
    r + g + b + a
}

#[inline]
fn premul_diff_linf(src: &[u8], i0: usize, i1: usize) -> f32 {
    let a0 = src[i0 + 3] as f32 * (1.0 / 255.0);
    let a1 = src[i1 + 3] as f32 * (1.0 / 255.0);
    let r = (src[i0] as f32 * a0 - src[i1] as f32 * a1).abs();
    let g = (src[i0 + 1] as f32 * a0 - src[i1 + 1] as f32 * a1).abs();
    let b = (src[i0 + 2] as f32 * a0 - src[i1 + 2] as f32 * a1).abs();
    r.max(g).max(b)
}

fn edge_projections(rgba: &[u8], w: usize, h: usize) -> (Vec<f32>, Vec<f32>) {
    let mut px = vec![0.0f32; w.saturating_sub(1)];
    let mut py = vec![0.0f32; h.saturating_sub(1)];

    for y in 0..h {
        let row = y * w;
        for x in 0..w.saturating_sub(1) {
            let i0 = (row + x) * 4;
            px[x] += premul_diff_l1(rgba, i0, i0 + 4);
        }
    }
    for y in 0..h.saturating_sub(1) {
        let row0 = y * w;
        let row1 = (y + 1) * w;
        let mut sum = 0.0f32;
        for x in 0..w {
            sum += premul_diff_l1(rgba, (row0 + x) * 4, (row1 + x) * 4);
        }
        py[y] = sum;
    }
    (px, py)
}

fn median_f32(vals: &mut [f32]) -> f32 {
    if vals.is_empty() {
        return 0.0;
    }
    vals.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
    let mid = vals.len() / 2;
    if vals.len() % 2 == 1 {
        vals[mid]
    } else {
        0.5 * (vals[mid - 1] + vals[mid])
    }
}

fn comb_score(proj: &[f32], step: f32, mean: f32) -> (f32, f32) {
    if mean <= 1e-6 || step < 1.5 || proj.len() < 4 {
        return (0.0, 0.0);
    }
    let n = proj.len();
    let max_idx = (n - 1) as f32;
    let steps = ((step * 4.0).round() as usize).max(4);
    let is_fractional = (step - step.round()).abs() >= 0.05;
    let mut best_phase = 0.0f32;
    let mut best_ratio = 0.0f32;

    for s in 0..steps {
        let phase = (s as f32 / steps as f32) * step;
        let mut pos = phase;
        let mut sum = 0.0f32;
        let mut count = 0u32;
        while pos <= max_idx {
            let val = if is_fractional {
                let lo = pos.floor() as usize;
                let hi = (pos.ceil() as usize).min(n - 1);
                proj[lo].max(proj[hi])
            } else {
                let idx = (pos.round() as usize).min(n - 1);
                proj[idx]
            };
            sum += val;
            count += 1;
            pos += step;
        }
        if count > 0 {
            let ratio = (sum / count as f32) / mean;
            if ratio > best_ratio {
                best_ratio = ratio;
                best_phase = phase;
            }
        }
    }
    // Convert boundary index `k` (between pixel k and k+1) into pixel-start offset `(k + 1) mod step`.
    let start_phase = (best_phase + 1.0) % step;
    (start_phase, best_ratio)
}

/// Returns `(step, phase, pnr, comb_ratio)` if a periodic grid is found.
fn autocorr_axis(proj: &[f32]) -> Option<(f32, f32, f32, f32)> {
    let n = proj.len();
    let max_lag = 64.min(n / 4);
    if max_lag < 2 {
        return None;
    }

    let mean = proj.iter().sum::<f32>() / n as f32;
    if mean <= 1e-4 {
        return None;
    }

    let mut centered = vec![0.0f32; n];
    let mut var = 0.0f32;
    for i in 0..n {
        let v = proj[i] - mean;
        centered[i] = v;
        var += v * v;
    }
    if var <= 1e-4 {
        return None;
    }

    let mut ac = vec![0.0f32; max_lag + 1];
    for lag in 1..=max_lag {
        let mut sum = 0.0f32;
        for i in 0..(n - lag) {
            sum += centered[i] * centered[i + lag];
        }
        ac[lag] = sum / var;
    }

    // Find positive local maxima and compute the noise floor over non-peak lags so
    // crisp alternating 2x square waves don't inflate the median onto their own peaks.
    let mut best_lag = 0usize;
    let mut best_val = 0.0f32;
    let mut peaks: Vec<(usize, f32)> = Vec::new();
    let mut non_peak_vals: Vec<f32> = Vec::with_capacity(max_lag);
    for lag in 2..=max_lag {
        let v = ac[lag];
        let left = ac[lag - 1];
        let right = if lag + 1 <= max_lag { ac[lag + 1] } else { -1.0 };
        if v > 0.0 && v >= left && v >= right {
            peaks.push((lag, v));
            if v > best_val {
                best_val = v;
                best_lag = lag;
            }
        } else {
            non_peak_vals.push(v.max(0.0));
        }
    }
    if best_lag == 0 || best_val < 0.14 {
        return None;
    }
    let noise_floor = if non_peak_vals.is_empty() {
        0.03
    } else {
        median_f32(&mut non_peak_vals).max(0.03)
    };
    let pnr = best_val / noise_floor;
    if pnr < 1.8 {
        return None;
    }

    // Harmonic filter: choose the smallest peak that clears threshold and is strong relative to global peak.
    let mut chosen_lag = best_lag;
    let mut chosen_val = best_val;
    for &(lag, val) in &peaks {
        if val >= best_val * 0.62 && val >= 0.16 {
            // Confirm it's not a spurious sub-multiple by checking that its comb ratio is competitive.
            let (_, ratio) = comb_score(proj, lag as f32, mean);
            let (_, best_ratio) = comb_score(proj, best_lag as f32, mean);
            // Extra guard against weak JPEG 8x8 peaks unless strongly supported.
            let jpeg_guard = if lag == 8 && best_lag != 8 {
                ratio >= best_ratio * 0.96
            } else {
                ratio >= best_ratio * 0.85
            };
            if jpeg_guard {
                chosen_lag = lag;
                chosen_val = val;
                break;
            }
        }
    }

    // Sub-pixel step refinement around `chosen_lag` using comb contrast.
    let mut best_step = chosen_lag as f32;
    let (mut best_phase, mut best_comb) = comb_score(proj, best_step, mean);
    let min_step = (chosen_lag as f32 - 0.5).max(1.8);
    let max_step = (chosen_lag as f32 + 0.5).min(max_lag as f32);
    let mut s = min_step;
    while s <= max_step + 1e-4 {
        let (ph, ratio) = comb_score(proj, s, mean);
        if ratio > best_comb {
            best_comb = ratio;
            best_step = s;
            best_phase = ph;
        }
        s += 0.1;
    }

    // Harmonic halving: catch half-integer scales like 8.5x where lag=17 splits 8px/9px energy.
    while best_step >= 4.0 {
        let half = best_step * 0.5;
        let mut h_best_step = half;
        let (mut h_best_phase, mut h_best_comb) = comb_score(proj, half, mean);
        let h_min = (half - 0.2).max(1.8);
        let h_max = half + 0.2;
        let mut hs = h_min;
        while hs <= h_max + 1e-4 {
            let (ph, ratio) = comb_score(proj, hs, mean);
            if ratio > h_best_comb {
                h_best_comb = ratio;
                h_best_step = hs;
                h_best_phase = ph;
            }
            hs += 0.05;
        }
        if h_best_comb >= best_comb * 0.80 {
            best_step = h_best_step;
            best_phase = h_best_phase;
            best_comb = h_best_comb;
        } else {
            break;
        }
    }

    let final_pnr = (chosen_val / noise_floor).max(pnr * 0.62);
    Some((best_step, best_phase, final_pnr, best_comb))
}

/// Port of `grid_cleanup.integer_grid`: checks if strong edges concentrate at phase 0 on both axes.
fn integer_grid(rgba: &[u8], w: usize, h: usize) -> Option<u32> {
    let mut diffs_x: Vec<f32> = Vec::with_capacity((w.saturating_sub(1)) * h);
    let mut diffs_y: Vec<f32> = Vec::with_capacity(w * (h.saturating_sub(1)));

    // Compute per-axis sample differences for noise threshold.
    for y in 0..h {
        let row = y * w;
        for x in 0..w.saturating_sub(1) {
            let i0 = (row + x) * 4;
            diffs_x.push(premul_diff_linf(rgba, i0, i0 + 4));
        }
    }
    for y in 0..h.saturating_sub(1) {
        let r0 = y * w;
        let r1 = (y + 1) * w;
        for x in 0..w {
            diffs_y.push(premul_diff_linf(rgba, (r0 + x) * 4, (r1 + x) * 4));
        }
    }
    if diffs_x.is_empty() || diffs_y.is_empty() {
        return None;
    }

    let accept_axis = |diffs: &mut Vec<f32>, len_a: usize, len_b: usize, axis_is_x: bool| -> Vec<u32> {
        let med = median_f32(&mut diffs.clone());
        let thresh = (med * 3.0).min(24.0).max(6.0);
        let profile_len = if axis_is_x { len_a } else { len_b };
        let mut profile = vec![0.0f32; profile_len];
        let mut total = 0.0f32;
        if axis_is_x {
            for y in 0..len_b {
                let base = y * len_a;
                for x in 0..len_a {
                    let s = (diffs[base + x] - thresh).max(0.0);
                    profile[x] += s;
                    total += s;
                }
            }
        } else {
            for y in 0..len_b {
                let base = y * len_a;
                let mut row_sum = 0.0f32;
                for x in 0..len_a {
                    row_sum += (diffs[base + x] - thresh).max(0.0);
                }
                profile[y] = row_sum;
                total += row_sum;
            }
        }
        if total <= 0.0 {
            return Vec::new();
        }
        let max_step = 64.min(profile_len / 4);
        let mut ok = Vec::new();
        for step in 2..=max_step {
            let mut v0 = 0.0f32;
            let mut coord = step;
            while coord <= profile_len {
                v0 += profile[coord - 1];
                coord += step;
            }
            if v0 / total >= 0.80 {
                ok.push(step as u32);
            }
        }
        ok
    };

    let ax = accept_axis(&mut diffs_x, w - 1, h, true);
    let ay = accept_axis(&mut diffs_y, w, h - 1, false);
    let mut best: Option<u32> = None;
    for s in ax {
        if ay.contains(&s) {
            best = Some(best.map_or(s, |b| b.max(s)));
        }
    }
    best
}

/// Fast run-length base step estimator across sampled scanlines.
fn runlength_axis(rgba: &[u8], w: usize, h: usize, horizontal: bool) -> Option<f32> {
    let mut hist = [0u32; 65];
    let outer = if horizontal { h } else { w };
    let inner = if horizontal { w } else { h };
    if inner < 8 {
        return None;
    }
    let stride = (outer / 64).max(1);
    let mut total_runs = 0u32;

    let mut o = 0usize;
    while o < outer {
        let mut run = 1usize;
        let idx = |k: usize| -> usize {
            if horizontal {
                (o * w + k) * 4
            } else {
                (k * w + o) * 4
            }
        };
        let mut prev = idx(0);
        for k in 1..inner {
            let cur = idx(k);
            if premul_diff_l1(rgba, prev, cur) <= 28.0 {
                run += 1;
            } else {
                if (2..=64).contains(&run) {
                    hist[run] += 1;
                    total_runs += 1;
                }
                run = 1;
                prev = cur;
            }
        }
        if (2..=64).contains(&run) {
            hist[run] += 1;
            total_runs += 1;
        }
        o += stride;
    }
    if total_runs < 6 {
        return None;
    }
    let mut best_step = 0usize;
    let mut best_count = 0u32;
    for step in 2..=64 {
        let c = hist[step];
        if c > best_count {
            best_count = c;
            best_step = step;
        }
    }
    if best_step >= 2 && best_count * 10 >= total_runs {
        Some(best_step as f32)
    } else {
        None
    }
}

#[inline]
fn steps_agree(a: f32, b: f32) -> bool {
    let ratio = if a >= b { a / b } else { b / a };
    if (ratio - 1.0).abs() <= 0.16 {
        return true;
    }
    let nearest = ratio.round();
    nearest >= 2.0 && nearest <= 4.0 && (ratio - nearest).abs() <= 0.14
}

pub fn detect(pyramid: &MipPyramid, strategy: GridStrategy) -> GridDetection {
    let Some(base) = pyramid.base() else {
        return GridDetection::default();
    };
    let work = pyramid.pick_max_side(1024);
    let sx = base.w as f32 / work.w as f32;
    let sy = base.h as f32 / work.h as f32;
    let w = work.w as usize;
    let h = work.h as usize;

    // Small-image check (on base level if tiny).
    if base.w.min(base.h) <= 32 {
        if let Some(step) = integer_grid(&base.rgba, base.w as usize, base.h as usize) {
            return GridDetection {
                is_pixel_art: true,
                step_x: step as f32,
                step_y: step as f32,
                phase_x: 0.0,
                phase_y: 0.0,
                confidence: 2,
                method: 2,
            };
        }
        return GridDetection {
            is_pixel_art: true,
            step_x: 1.0,
            step_y: 1.0,
            phase_x: 0.0,
            phase_y: 0.0,
            confidence: 0,
            method: 0,
        };
    }

    if strategy == GridStrategy::Consensus {
        if let Some(step) = integer_grid(&work.rgba, w, h) {
            let (px, py) = edge_projections(&work.rgba, w, h);
            let mean_x = px.iter().sum::<f32>() / px.len().max(1) as f32;
            let mean_y = py.iter().sum::<f32>() / py.len().max(1) as f32;
            let mut cur = step as f32;
            // Guard against fractional half-integer scales like 8.5x masquerading as 17px integer grids.
            while cur >= 4.0 {
                let half = cur * 0.5;
                let (_, cx_cur) = comb_score(&px, cur, mean_x);
                let (_, cy_cur) = comb_score(&py, cur, mean_y);
                let (_, cx_half) = comb_score(&px, half, mean_x);
                let (_, cy_half) = comb_score(&py, half, mean_y);
                if cx_half >= cx_cur * 0.88 && cy_half >= cy_cur * 0.88 {
                    cur = half;
                } else {
                    break;
                }
            }
            return GridDetection {
                is_pixel_art: true,
                step_x: cur * sx,
                step_y: cur * sy,
                phase_x: 0.0,
                phase_y: 0.0,
                confidence: 2,
                method: 2,
            };
        }
    }

    let (px, py) = edge_projections(&work.rgba, w, h);
    let ax = autocorr_axis(&px);
    let ay = autocorr_axis(&py);

    match strategy {
        GridStrategy::Autocorr1D => {
            if let (Some((stx, phx, pnr_x, cx)), Some((sty, phy, pnr_y, cy))) = (ax, ay) {
                if pnr_x >= 2.2 && pnr_y >= 2.2 && cx >= 1.5 && cy >= 1.5 {
                    let conf = if pnr_x >= 3.2 && pnr_y >= 3.2 && cx >= 1.9 && cy >= 1.9 {
                        2
                    } else {
                        1
                    };
                    return GridDetection {
                        is_pixel_art: true,
                        step_x: stx * sx,
                        step_y: sty * sy,
                        phase_x: phx * sx,
                        phase_y: phy * sy,
                        confidence: conf,
                        method: 1,
                    };
                }
            }
            GridDetection {
                is_pixel_art: false,
                step_x: 1.0,
                step_y: 1.0,
                phase_x: 0.0,
                phase_y: 0.0,
                confidence: 0,
                method: 4,
            }
        }
        GridStrategy::Consensus => {
            let rx = runlength_axis(&work.rgba, w, h, true);
            let ry = runlength_axis(&work.rgba, w, h, false);
            if let (Some((stx, phx, pnr_x, cx)), Some((sty, phy, pnr_y, cy))) = (ax, ay) {
                let agrees_x = rx.map_or(false, |r| steps_agree(stx, r));
                let agrees_y = ry.map_or(false, |r| steps_agree(sty, r));
                if agrees_x && agrees_y && pnr_x >= 1.8 && pnr_y >= 1.8 && cx >= 1.4 && cy >= 1.4 {
                    return GridDetection {
                        is_pixel_art: true,
                        step_x: stx * sx,
                        step_y: sty * sy,
                        phase_x: phx * sx,
                        phase_y: phy * sy,
                        confidence: 2,
                        method: 3,
                    };
                }
                if cx >= 2.0 && cy >= 2.0 && pnr_x >= 2.3 && pnr_y >= 2.3 {
                    return GridDetection {
                        is_pixel_art: true,
                        step_x: stx * sx,
                        step_y: sty * sy,
                        phase_x: phx * sx,
                        phase_y: phy * sy,
                        confidence: 1,
                        method: 1,
                    };
                }
            }
            if let (Some(r_x), Some(r_y)) = (rx, ry) {
                if (r_x - r_y).abs() <= 0.5 && r_x >= 2.0 {
                    let (_, cx) = comb_score(&px, r_x, px.iter().sum::<f32>() / px.len().max(1) as f32);
                    let (_, cy) = comb_score(&py, r_y, py.iter().sum::<f32>() / py.len().max(1) as f32);
                    if cx >= 1.85 && cy >= 1.85 {
                        let mean_x = px.iter().sum::<f32>() / px.len().max(1) as f32;
                        let mean_y = py.iter().sum::<f32>() / py.len().max(1) as f32;
                        let (phx, _) = comb_score(&px, r_x, mean_x);
                        let (phy, _) = comb_score(&py, r_y, mean_y);
                        return GridDetection {
                            is_pixel_art: true,
                            step_x: r_x * sx,
                            step_y: r_y * sy,
                            phase_x: phx * sx,
                            phase_y: phy * sy,
                            confidence: 1,
                            method: 3,
                        };
                    }
                }
            }
            GridDetection {
                is_pixel_art: false,
                step_x: 1.0,
                step_y: 1.0,
                phase_x: 0.0,
                phase_y: 0.0,
                confidence: 0,
                method: 4,
            }
        }
    }
}
