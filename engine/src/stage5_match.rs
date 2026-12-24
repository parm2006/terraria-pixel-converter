//! Stage 5 & 6: Perceptual material matching (`OklabLazyLut6`, `OklabExact`, `Cie76Exact`)
//! with inline Terraria shopping-list counting and descending sort.

use crate::stage0_palette::{rgb_to_cie76, rgb_to_oklab, PaletteSoA, PaletteState, UNCOMPUTED};
use std::collections::HashSet;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum MatchStrategy {
    OklabLazyLut6 = 0,
    OklabExact = 1,
    Cie76Exact = 2,
    Cie76LazyLut6 = 3,
    BalancedOklabLut6 = 4,
    BalancedCie76Lut6 = 5,
}

impl MatchStrategy {
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::OklabExact,
            2 => Self::Cie76Exact,
            3 => Self::Cie76LazyLut6,
            4 => Self::BalancedOklabLut6,
            5 => Self::BalancedCie76Lut6,
            _ => Self::OklabLazyLut6,
        }
    }
}

#[derive(Clone, Copy, Debug, Default)]
pub struct MatchStats {
    pub visible_pixels: u32,
    pub unique_colors: u32,
    pub lut_misses: u32,
    pub material_entries: u32,
}

#[inline]
fn nearest_in_soa(
    target: (f32, f32, f32),
    ls: &[f32],
    a_s: &[f32],
    bs: &[f32],
    gids: &[u16],
    l_weight: f32,
) -> u16 {
    let tl = target.0;
    let ta = target.1;
    let tb = target.2;
    let mut best_dist = f32::INFINITY;
    let mut best_id = gids[0];
    let len = gids.len();
    for i in 0..len {
        let dl = ls[i] - tl;
        let da = a_s[i] - ta;
        let db = bs[i] - tb;
        let dist = l_weight * dl * dl + da * da + db * db;
        if dist < best_dist {
            best_dist = dist;
            best_id = gids[i];
        }
    }
    best_id
}

#[inline]
fn find_nearest(pal: &PaletteSoA, target: (f32, f32, f32), use_oklab: bool, l_weight: f32) -> u16 {
    if use_oklab {
        nearest_in_soa(target, &pal.ok_l, &pal.ok_a, &pal.ok_b, &pal.global_id, l_weight)
    } else {
        nearest_in_soa(target, &pal.lab_l, &pal.lab_a, &pal.lab_b, &pal.global_id, l_weight)
    }
}

pub fn match_and_count(
    rgba: &[u8],
    w: u32,
    h: u32,
    palette: &mut PaletteState,
    palette_mode: u8,
    strategy: MatchStrategy,
    block_ids_out: &mut Vec<u16>,
    mapped_rgba_out: &mut Vec<u8>,
    counts_scratch: &mut Vec<u32>,
    materials_out: &mut Vec<u32>,
) -> MatchStats {
    let total_mats = palette.all_rgb.len();
    let n = (w as usize) * (h as usize);
    block_ids_out.clear();
    block_ids_out.resize(n, UNCOMPUTED);
    mapped_rgba_out.clear();
    mapped_rgba_out.resize(n * 4, 0);
    materials_out.clear();
    if total_mats == 0 || n == 0 {
        return MatchStats::default();
    }
    if palette.active(palette_mode).is_empty() {
        return MatchStats::default();
    }

    palette.ensure_caches(palette_mode, strategy as u8);
    counts_scratch.clear();
    counts_scratch.resize(total_mats, 0);

    let mut visible_pixels = 0u32;
    let mut lut_misses = 0u32;
    let mut unique_rgb = HashSet::with_capacity(256);

    let PaletteState {
        lin,
        all_rgb,
        both,
        blocks,
        walls,
        lazy_lut6,
        exact_cache,
        ..
    } = palette;

    let active: &PaletteSoA = match palette_mode {
        1 => blocks,
        2 => walls,
        _ => both,
    };

    for i in 0..n {
        let base = i * 4;
        if rgba[base + 3] == 0 {
            continue;
        }
        let r = rgba[base];
        let g = rgba[base + 1];
        let b = rgba[base + 2];
        let rgb_key = ((r as u32) << 16) | ((g as u32) << 8) | (b as u32);
        unique_rgb.insert(rgb_key);

        let gid = match strategy {
            MatchStrategy::OklabLazyLut6
            | MatchStrategy::Cie76LazyLut6
            | MatchStrategy::BalancedOklabLut6
            | MatchStrategy::BalancedCie76Lut6 => {
                let idx = ((r as usize >> 2) << 12) | ((g as usize >> 2) << 6) | (b as usize >> 2);
                let cached = lazy_lut6[idx];
                if cached != UNCOMPUTED {
                    cached
                } else {
                    lut_misses += 1;
                    let (use_oklab, l_weight) = match strategy {
                        MatchStrategy::OklabLazyLut6 => (true, 1.0f32),
                        MatchStrategy::BalancedOklabLut6 => (true, 0.28f32),
                        MatchStrategy::BalancedCie76Lut6 => (false, 2.60f32),
                        MatchStrategy::Cie76LazyLut6 => (false, 1.0f32),
                        _ => unreachable!(),
                    };
                    let target = if use_oklab {
                        rgb_to_oklab(r, g, b, lin)
                    } else {
                        rgb_to_cie76(r, g, b, lin)
                    };
                    let id = find_nearest(active, target, use_oklab, l_weight);
                    lazy_lut6[idx] = id;
                    id
                }
            }
            MatchStrategy::OklabExact => {
                if let Some(&cached) = exact_cache.get(&rgb_key) {
                    cached
                } else {
                    lut_misses += 1;
                    let target = rgb_to_oklab(r, g, b, lin);
                    let id = find_nearest(active, target, true, 1.0);
                    exact_cache.insert(rgb_key, id);
                    id
                }
            }
            MatchStrategy::Cie76Exact => {
                if let Some(&cached) = exact_cache.get(&rgb_key) {
                    cached
                } else {
                    lut_misses += 1;
                    let target = rgb_to_cie76(r, g, b, lin);
                    let id = find_nearest(active, target, false, 1.0);
                    exact_cache.insert(rgb_key, id);
                    id
                }
            }
        };

        block_ids_out[i] = gid;
        let rgb = all_rgb[gid as usize];
        mapped_rgba_out[base] = rgb[0];
        mapped_rgba_out[base + 1] = rgb[1];
        mapped_rgba_out[base + 2] = rgb[2];
        mapped_rgba_out[base + 3] = 255;
        counts_scratch[gid as usize] += 1;
        visible_pixels += 1;
    }

    // Stage 6: Aggregate & sort descending by count (ties broken by ascending material ID).
    let mut entries: Vec<(u16, u32)> = counts_scratch
        .iter()
        .enumerate()
        .filter_map(|(id, &c)| if c > 0 { Some((id as u16, c)) } else { None })
        .collect();
    entries.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    materials_out.reserve(entries.len() * 2);
    for (id, c) in &entries {
        materials_out.push(*id as u32);
        materials_out.push(*c);
    }

    MatchStats {
        visible_pixels,
        unique_colors: unique_rgb.len() as u32,
        lut_misses,
        material_entries: entries.len() as u32,
    }
}

/// Parameterized Lazy 6-bit LUT matcher allowing arbitrary brightness (`L`) weighting
/// in either Oklab (`use_oklab = true`) or CIE76 Lab (`use_oklab = false`).
pub fn match_and_count_weighted(
    rgba: &[u8],
    w: u32,
    h: u32,
    palette: &mut PaletteState,
    palette_mode: u8,
    use_oklab: bool,
    l_weight: f32,
    block_ids_out: &mut Vec<u16>,
    mapped_rgba_out: &mut Vec<u8>,
    counts_scratch: &mut Vec<u32>,
    materials_out: &mut Vec<u32>,
) -> MatchStats {
    let total_mats = palette.all_rgb.len();
    let n = (w as usize) * (h as usize);
    block_ids_out.clear();
    block_ids_out.resize(n, UNCOMPUTED);
    mapped_rgba_out.clear();
    mapped_rgba_out.resize(n * 4, 0);
    materials_out.clear();
    if total_mats == 0 || n == 0 || palette.active(palette_mode).is_empty() {
        return MatchStats::default();
    }

    let safe_w = if l_weight.is_finite() && l_weight > 0.0 { l_weight } else { 1.0 };
    palette.ensure_lut_weighted(palette_mode, if use_oklab { 10 } else { 11 }, safe_w);
    counts_scratch.clear();
    counts_scratch.resize(total_mats, 0);

    let mut visible_pixels = 0u32;
    let mut lut_misses = 0u32;
    let mut unique_rgb = HashSet::with_capacity(256);

    let PaletteState {
        lin,
        all_rgb,
        both,
        blocks,
        walls,
        lazy_lut6,
        ..
    } = palette;
    let active: &PaletteSoA = match palette_mode {
        1 => blocks,
        2 => walls,
        _ => both,
    };

    for i in 0..n {
        let base = i * 4;
        if rgba[base + 3] == 0 {
            continue;
        }
        let r = rgba[base];
        let g = rgba[base + 1];
        let b = rgba[base + 2];
        unique_rgb.insert(((r as u32) << 16) | ((g as u32) << 8) | (b as u32));

        let idx = ((r as usize >> 2) << 12) | ((g as usize >> 2) << 6) | (b as usize >> 2);
        let cached = lazy_lut6[idx];
        let gid = if cached != UNCOMPUTED {
            cached
        } else {
            lut_misses += 1;
            let target = if use_oklab {
                rgb_to_oklab(r, g, b, lin)
            } else {
                rgb_to_cie76(r, g, b, lin)
            };
            let id = find_nearest(active, target, use_oklab, safe_w);
            lazy_lut6[idx] = id;
            id
        };

        block_ids_out[i] = gid;
        let rgb = all_rgb[gid as usize];
        mapped_rgba_out[base] = rgb[0];
        mapped_rgba_out[base + 1] = rgb[1];
        mapped_rgba_out[base + 2] = rgb[2];
        mapped_rgba_out[base + 3] = 255;
        counts_scratch[gid as usize] += 1;
        visible_pixels += 1;
    }

    let mut entries: Vec<(u16, u32)> = counts_scratch
        .iter()
        .enumerate()
        .filter_map(|(id, &c)| if c > 0 { Some((id as u16, c)) } else { None })
        .collect();
    entries.sort_unstable_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));

    materials_out.reserve(entries.len() * 2);
    for (id, c) in &entries {
        materials_out.push(*id as u32);
        materials_out.push(*c);
    }

    MatchStats {
        visible_pixels,
        unique_colors: unique_rgb.len() as u32,
        lut_misses,
        material_entries: entries.len() as u32,
    }
}
