//! Stage 4: Oklab solid-color background removal with 5-bit border mode (>30% gate),
//! contiguous BFS vs global mode, and optional click-to-pick seed pixel.

use crate::stage0_palette::rgb_to_oklab;
use std::collections::VecDeque;

#[derive(Clone, Copy, Debug, Default)]
pub struct BgResult {
    pub bg_rgb: [u8; 3],
    pub removed_pixels: u32,
}

#[inline]
fn oklab_dist_sq(a: (f32, f32, f32), b: (f32, f32, f32)) -> f32 {
    let dl = a.0 - b.0;
    let da = a.1 - b.1;
    let db = a.2 - b.2;
    dl * dl + da * da + db * db
}

/// Maps UI tolerance `0..=255` onto an intuitive Oklab radius.
#[inline]
pub fn tolerance_to_oklab(tolerance: u8) -> f32 {
    if tolerance == 0 {
        0.008
    } else {
        0.015 + (tolerance as f32 / 255.0) * 0.45
    }
}

pub fn remove_background(
    src_rgba: &[u8],
    out_rgba: &mut Vec<u8>,
    w: u32,
    h: u32,
    enabled: bool,
    tolerance: u8,
    contiguous: bool,
    seed_x: i32,
    seed_y: i32,
    lin: &[f32; 256],
) -> BgResult {
    out_rgba.clear();
    out_rgba.extend_from_slice(src_rgba);
    if !enabled || w == 0 || h == 0 {
        return BgResult::default();
    }

    let wi = w as usize;
    let hi = h as usize;
    let n = wi * hi;
    let has_manual_seed = seed_x >= 0 && seed_y >= 0 && seed_x < w as i32 && seed_y < h as i32;

    let bg_rgb = if has_manual_seed {
        let i = ((seed_y as usize) * wi + (seed_x as usize)) * 4;
        if out_rgba[i + 3] == 0 {
            return BgResult::default();
        }
        [out_rgba[i], out_rgba[i + 1], out_rgba[i + 2]]
    } else {
        // 5-bit RGB histogram over opaque border pixels (32,768 buckets).
        let mut counts = vec![0u32; 32_768];
        let mut border_opaque = 0u32;
        let mut sample_bucket = |x: usize, y: usize| {
            let i = (y * wi + x) * 4;
            if out_rgba[i + 3] > 0 {
                let bucket = ((out_rgba[i] as usize >> 3) << 10)
                    | ((out_rgba[i + 1] as usize >> 3) << 5)
                    | (out_rgba[i + 2] as usize >> 3);
                counts[bucket] += 1;
                border_opaque += 1;
            }
        };
        for x in 0..wi {
            sample_bucket(x, 0);
            if hi > 1 {
                sample_bucket(x, hi - 1);
            }
        }
        for y in 1..hi.saturating_sub(1) {
            sample_bucket(0, y);
            if wi > 1 {
                sample_bucket(wi - 1, y);
            }
        }
        if border_opaque == 0 {
            return BgResult::default();
        }
        let mut best_bucket = 0usize;
        let mut best_count = 0u32;
        for (bucket, &c) in counts.iter().enumerate() {
            if c > best_count {
                best_count = c;
                best_bucket = bucket;
            }
        }
        // 30% border coverage gate protects full-bleed photos from getting eaten.
        if best_count * 100 < border_opaque * 30 {
            return BgResult::default();
        }
        // Mean RGB of border pixels in winning 5-bit bucket.
        let mut sr = 0u64;
        let mut sg = 0u64;
        let mut sb = 0u64;
        let mut sc = 0u64;
        let mut accum = |x: usize, y: usize| {
            let i = (y * wi + x) * 4;
            if out_rgba[i + 3] > 0 {
                let bucket = ((out_rgba[i] as usize >> 3) << 10)
                    | ((out_rgba[i + 1] as usize >> 3) << 5)
                    | (out_rgba[i + 2] as usize >> 3);
                if bucket == best_bucket {
                    sr += out_rgba[i] as u64;
                    sg += out_rgba[i + 1] as u64;
                    sb += out_rgba[i + 2] as u64;
                    sc += 1;
                }
            }
        };
        for x in 0..wi {
            accum(x, 0);
            if hi > 1 {
                accum(x, hi - 1);
            }
        }
        for y in 1..hi.saturating_sub(1) {
            accum(0, y);
            if wi > 1 {
                accum(wi - 1, y);
            }
        }
        [(sr / sc) as u8, (sg / sc) as u8, (sb / sc) as u8]
    };

    let bg_lab = rgb_to_oklab(bg_rgb[0], bg_rgb[1], bg_rgb[2], lin);
    let tol = tolerance_to_oklab(tolerance);
    let tol_sq = tol * tol;

    let mut removed = 0u32;
    if !contiguous {
        for idx in 0..n {
            let i = idx * 4;
            if out_rgba[i + 3] == 0 {
                continue;
            }
            let lab = rgb_to_oklab(out_rgba[i], out_rgba[i + 1], out_rgba[i + 2], lin);
            if oklab_dist_sq(lab, bg_lab) <= tol_sq {
                out_rgba[i] = 0;
                out_rgba[i + 1] = 0;
                out_rgba[i + 2] = 0;
                out_rgba[i + 3] = 0;
                removed += 1;
            }
        }
        return BgResult {
            bg_rgb,
            removed_pixels: removed,
        };
    }

    let mut visited = vec![false; n];
    let mut queue = VecDeque::new();
    let matches = |rgba: &[u8], idx: usize| -> bool {
        let i = idx * 4;
        if rgba[i + 3] == 0 {
            return false;
        }
        let lab = rgb_to_oklab(rgba[i], rgba[i + 1], rgba[i + 2], lin);
        oklab_dist_sq(lab, bg_lab) <= tol_sq
    };

    if has_manual_seed {
        let sidx = (seed_y as usize) * wi + (seed_x as usize);
        if matches(out_rgba, sidx) {
            visited[sidx] = true;
            queue.push_back(sidx);
        }
    } else {
        for x in 0..wi {
            let top = x;
            if !visited[top] && matches(out_rgba, top) {
                visited[top] = true;
                queue.push_back(top);
            }
            let bot = (hi - 1) * wi + x;
            if !visited[bot] && matches(out_rgba, bot) {
                visited[bot] = true;
                queue.push_back(bot);
            }
        }
        for y in 1..hi.saturating_sub(1) {
            let left = y * wi;
            if !visited[left] && matches(out_rgba, left) {
                visited[left] = true;
                queue.push_back(left);
            }
            let right = y * wi + (wi - 1);
            if !visited[right] && matches(out_rgba, right) {
                visited[right] = true;
                queue.push_back(right);
            }
        }
    }

    while let Some(idx) = queue.pop_front() {
        let x = idx % wi;
        let y = idx / wi;
        let i = idx * 4;
        out_rgba[i] = 0;
        out_rgba[i + 1] = 0;
        out_rgba[i + 2] = 0;
        out_rgba[i + 3] = 0;
        removed += 1;

        if x > 0 {
            let nb = idx - 1;
            if !visited[nb] && matches(out_rgba, nb) {
                visited[nb] = true;
                queue.push_back(nb);
            }
        }
        if x + 1 < wi {
            let nb = idx + 1;
            if !visited[nb] && matches(out_rgba, nb) {
                visited[nb] = true;
                queue.push_back(nb);
            }
        }
        if y > 0 {
            let nb = idx - wi;
            if !visited[nb] && matches(out_rgba, nb) {
                visited[nb] = true;
                queue.push_back(nb);
            }
        }
        if y + 1 < hi {
            let nb = idx + wi;
            if !visited[nb] && matches(out_rgba, nb) {
                visited[nb] = true;
                queue.push_back(nb);
            }
        }
    }

    BgResult {
        bg_rgb,
        removed_pixels: removed,
    }
}

/// Stage 4b: Frequency-ordered Oklab noise grouping (anti-speckle pass).
///
/// Flat regions often retain ±1–4 RGB compression jitter that looks invisible in Stage 4
/// but straddles Voronoi boundaries between visibly different Terraria blocks in Stage 5.
/// Sorting unique colors most-frequent-first keeps large surfaces as cluster centers.
pub fn consolidate_colors(
    src_rgba: &[u8],
    out_rgba: &mut Vec<u8>,
    bin_size: u8,
    lin: &[f32; 256],
) -> u32 {
    out_rgba.clear();
    out_rgba.extend_from_slice(src_rgba);
    if bin_size == 0 || src_rgba.is_empty() {
        return 0;
    }

    let mut counts: std::collections::HashMap<u32, u32> = std::collections::HashMap::with_capacity(256);
    for px in src_rgba.chunks_exact(4) {
        if px[3] > 0 {
            let key = ((px[0] as u32) << 16) | ((px[1] as u32) << 8) | (px[2] as u32);
            *counts.entry(key).or_insert(0) += 1;
            if counts.len() > 16_384 {
                return counts.len() as u32;
            }
        }
    }
    let unique_count = counts.len();
    if unique_count <= 1 {
        return unique_count as u32;
    }

    // For massive photo-like images (tens of thousands of unique colors), cap clustering
    // to top frequent centers so this stays fast while still suppressing flat-region speckle.
    let cap_centers = if unique_count > 4096 { 256 } else { usize::MAX };
    let mut sorted: Vec<(u32, u32)> = counts.into_iter().collect();
    sorted.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    let radius = (bin_size as f32 / 255.0) * 0.085;
    let radius_sq = radius * radius;

    let mut c_l: Vec<f32> = Vec::with_capacity(sorted.len().min(512));
    let mut c_a: Vec<f32> = Vec::with_capacity(sorted.len().min(512));
    let mut c_b: Vec<f32> = Vec::with_capacity(sorted.len().min(512));
    let mut c_rgb: Vec<[u8; 3]> = Vec::with_capacity(sorted.len().min(512));
    let mut remap: std::collections::HashMap<u32, [u8; 3]> =
        std::collections::HashMap::with_capacity(sorted.len());

    for (key, _cnt) in &sorted {
        let r = ((*key >> 16) & 255) as u8;
        let g = ((*key >> 8) & 255) as u8;
        let b = (*key & 255) as u8;
        let lab = rgb_to_oklab(r, g, b, lin);

        let mut matched: Option<[u8; 3]> = None;
        let len = c_l.len();
        for i in 0..len {
            let dl = c_l[i] - lab.0;
            let da = c_a[i] - lab.1;
            let db = c_b[i] - lab.2;
            if dl * dl + da * da + db * db <= radius_sq {
                matched = Some(c_rgb[i]);
                break;
            }
        }
        if let Some(rgb) = matched {
            remap.insert(*key, rgb);
        } else {
            let rgb = [r, g, b];
            remap.insert(*key, rgb);
            if c_l.len() < cap_centers {
                c_l.push(lab.0);
                c_a.push(lab.1);
                c_b.push(lab.2);
                c_rgb.push(rgb);
            }
        }
    }

    for px in out_rgba.chunks_exact_mut(4) {
        if px[3] > 0 {
            let key = ((px[0] as u32) << 16) | ((px[1] as u32) << 8) | (px[2] as u32);
            if let Some(&rgb) = remap.get(&key) {
                px[0] = rgb[0];
                px[1] = rgb[1];
                px[2] = rgb[2];
            }
        }
    }

    c_l.len() as u32
}
