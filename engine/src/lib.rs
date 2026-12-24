//! Zero-dependency Rust -> WASM engine for the 6-stage Terraria Pixel Art converter.

pub mod stage0_palette;
pub mod stage1_mipmap;
pub mod stage2_grid;
pub mod stage3_resample;
pub mod stage4_background;
pub mod stage5_match;

use stage0_palette::PaletteState;
use stage1_mipmap::MipPyramid;
use stage2_grid::{GridDetection, GridStrategy};
use stage3_resample::{ResamplePlan, ResampleStrategy};
use stage4_background::BgResult;
use stage5_match::{MatchStats, MatchStrategy};
use std::alloc::{alloc as std_alloc, dealloc as std_dealloc, Layout};
use std::cell::UnsafeCell;

pub struct Engine {
    pub palette: PaletteState,
    pub pyramid: MipPyramid,
    pub detection: GridDetection,
    pub plan: ResamplePlan,
    pub resampled_rgba: Vec<u8>,
    pub cleaned_rgba: Vec<u8>,
    pub denoised_rgba: Vec<u8>,
    pub denoised_colors: u32,
    pub bg_result: BgResult,
    pub block_ids: Vec<u16>,
    pub mapped_rgba: Vec<u8>,
    pub counts_scratch: Vec<u32>,
    pub materials_out: Vec<u32>,
    pub match_stats: MatchStats,
}

impl Default for Engine {
    fn default() -> Self {
        Self {
            palette: PaletteState::default(),
            pyramid: MipPyramid::default(),
            detection: GridDetection::default(),
            plan: ResamplePlan {
                base_w: 0,
                base_h: 0,
                out_w: 0,
                out_h: 0,
                use_grid: false,
                step_x: 1.0,
                step_y: 1.0,
                phase_x: 0.0,
                phase_y: 0.0,
            },
            resampled_rgba: Vec::new(),
            cleaned_rgba: Vec::new(),
            denoised_rgba: Vec::new(),
            denoised_colors: 0,
            bg_result: BgResult::default(),
            block_ids: Vec::new(),
            mapped_rgba: Vec::new(),
            counts_scratch: Vec::new(),
            materials_out: Vec::new(),
            match_stats: MatchStats::default(),
        }
    }
}

struct EngineCell(UnsafeCell<Option<Engine>>);
unsafe impl Sync for EngineCell {}

static ENGINE: EngineCell = EngineCell(UnsafeCell::new(None));

#[allow(clippy::mut_from_ref)]
unsafe fn engine_mut() -> &'static mut Engine {
    let slot = &mut *ENGINE.0.get();
    if slot.is_none() {
        *slot = Some(Engine::default());
    }
    slot.as_mut().unwrap()
}

#[no_mangle]
pub extern "C" fn alloc(len: usize) -> *mut u8 {
    if len == 0 {
        return std::ptr::null_mut();
    }
    let layout = Layout::from_size_align(len, 8).expect("invalid layout");
    unsafe { std_alloc(layout) }
}

#[no_mangle]
pub extern "C" fn dealloc(ptr: *mut u8, len: usize) {
    if ptr.is_null() || len == 0 {
        return;
    }
    let layout = Layout::from_size_align(len, 8).expect("invalid layout");
    unsafe { std_dealloc(ptr, layout) }
}

#[no_mangle]
pub extern "C" fn init_palette(ptr: *const u8, block_count: u32, wall_count: u32) -> u32 {
    let total = (block_count as usize) + (wall_count as usize);
    if ptr.is_null() || total == 0 {
        return 0;
    }
    unsafe {
        let bytes = std::slice::from_raw_parts(ptr, total * 4);
        engine_mut()
            .palette
            .load_from_bytes(bytes, block_count as usize, wall_count as usize) as u32
    }
}

#[no_mangle]
pub extern "C" fn reset_palette_caches() {
    unsafe {
        engine_mut().palette.reset_caches();
    }
}

#[no_mangle]
pub extern "C" fn stage1_load_image(ptr: *const u8, w: u32, h: u32) -> u32 {
    let len = (w as usize) * (h as usize) * 4;
    if ptr.is_null() || len == 0 {
        return 0;
    }
    unsafe {
        let src = std::slice::from_raw_parts(ptr, len);
        let eng = engine_mut();
        eng.pyramid = MipPyramid::build(src.to_vec(), w, h, &eng.palette.lin);
        eng.pyramid.levels.len() as u32
    }
}

#[no_mangle]
pub extern "C" fn stage2_detect_grid(strategy: u8) -> u8 {
    unsafe {
        let eng = engine_mut();
        eng.detection = stage2_grid::detect(&eng.pyramid, GridStrategy::from_u8(strategy));
        u8::from(eng.detection.is_pixel_art)
    }
}

#[no_mangle]
pub extern "C" fn stage3_resample(
    strategy: u8,
    pixel_width: u32,
    target_w: u32,
    target_h: u32,
    bin_size: u8,
) -> u32 {
    unsafe {
        let eng = engine_mut();
        if eng.pyramid.base().is_none() {
            return 0;
        }
        let (pixels, plan) = stage3_resample::resample(
            &eng.pyramid,
            eng.detection,
            ResampleStrategy::from_u8(strategy),
            pixel_width,
            target_w,
            target_h,
            bin_size,
            &eng.palette.lin,
        );
        eng.resampled_rgba = pixels;
        eng.plan = plan;
        plan.out_w * plan.out_h
    }
}

#[no_mangle]
pub extern "C" fn stage4_remove_bg(
    enabled: u8,
    tolerance: u8,
    contiguous: u8,
    seed_x: i32,
    seed_y: i32,
) -> u32 {
    unsafe {
        let eng = engine_mut();
        eng.bg_result = stage4_background::remove_background(
            &eng.resampled_rgba,
            &mut eng.cleaned_rgba,
            eng.plan.out_w,
            eng.plan.out_h,
            enabled != 0,
            tolerance,
            contiguous != 0,
            seed_x,
            seed_y,
            &eng.palette.lin,
        );
        eng.bg_result.removed_pixels
    }
}

#[no_mangle]
pub extern "C" fn stage4b_consolidate(bin_size: u8) -> u32 {
    unsafe {
        let eng = engine_mut();
        eng.denoised_colors = stage4_background::consolidate_colors(
            &eng.cleaned_rgba,
            &mut eng.denoised_rgba,
            bin_size,
            &eng.palette.lin,
        );
        eng.denoised_colors
    }
}

#[no_mangle]
pub extern "C" fn stage5_6_match(palette_mode: u8, strategy: u8) -> u32 {
    unsafe {
        let eng = engine_mut();
        let src = if !eng.denoised_rgba.is_empty() && eng.denoised_rgba.len() == eng.cleaned_rgba.len() {
            &eng.denoised_rgba
        } else {
            &eng.cleaned_rgba
        };
        eng.match_stats = stage5_match::match_and_count(
            src,
            eng.plan.out_w,
            eng.plan.out_h,
            &mut eng.palette,
            palette_mode,
            MatchStrategy::from_u8(strategy),
            &mut eng.block_ids,
            &mut eng.mapped_rgba,
            &mut eng.counts_scratch,
            &mut eng.materials_out,
        );
        eng.match_stats.visible_pixels
    }
}

#[no_mangle]
pub extern "C" fn stage5_6_match_weighted(palette_mode: u8, use_oklab: u8, l_weight: f32) -> u32 {
    unsafe {
        let eng = engine_mut();
        let src = if !eng.denoised_rgba.is_empty() && eng.denoised_rgba.len() == eng.cleaned_rgba.len() {
            &eng.denoised_rgba
        } else {
            &eng.cleaned_rgba
        };
        eng.match_stats = stage5_match::match_and_count_weighted(
            src,
            eng.plan.out_w,
            eng.plan.out_h,
            &mut eng.palette,
            palette_mode,
            use_oklab != 0,
            l_weight,
            &mut eng.block_ids,
            &mut eng.mapped_rgba,
            &mut eng.counts_scratch,
            &mut eng.materials_out,
        );
        eng.match_stats.visible_pixels
    }
}

// --- Output & Metadata Getters ---

#[no_mangle]
pub extern "C" fn get_det_is_pixel_art() -> u8 {
    unsafe { u8::from(engine_mut().detection.is_pixel_art) }
}
#[no_mangle]
pub extern "C" fn get_det_step_x() -> f32 {
    unsafe { engine_mut().detection.step_x }
}
#[no_mangle]
pub extern "C" fn get_det_step_y() -> f32 {
    unsafe { engine_mut().detection.step_y }
}
#[no_mangle]
pub extern "C" fn get_det_phase_x() -> f32 {
    unsafe { engine_mut().detection.phase_x }
}
#[no_mangle]
pub extern "C" fn get_det_phase_y() -> f32 {
    unsafe { engine_mut().detection.phase_y }
}
#[no_mangle]
pub extern "C" fn get_det_confidence() -> u8 {
    unsafe { engine_mut().detection.confidence }
}
#[no_mangle]
pub extern "C" fn get_det_method() -> u8 {
    unsafe { engine_mut().detection.method }
}

#[no_mangle]
pub extern "C" fn get_base_w() -> u32 {
    unsafe { engine_mut().plan.base_w }
}
#[no_mangle]
pub extern "C" fn get_base_h() -> u32 {
    unsafe { engine_mut().plan.base_h }
}
#[no_mangle]
pub extern "C" fn get_out_w() -> u32 {
    unsafe { engine_mut().plan.out_w }
}
#[no_mangle]
pub extern "C" fn get_out_h() -> u32 {
    unsafe { engine_mut().plan.out_h }
}

#[no_mangle]
pub extern "C" fn get_bg_color_packed() -> u32 {
    unsafe {
        let c = engine_mut().bg_result.bg_rgb;
        ((c[0] as u32) << 16) | ((c[1] as u32) << 8) | (c[2] as u32)
    }
}
#[no_mangle]
pub extern "C" fn get_bg_removed() -> u32 {
    unsafe { engine_mut().bg_result.removed_pixels }
}

#[no_mangle]
pub extern "C" fn get_visible_pixels() -> u32 {
    unsafe { engine_mut().match_stats.visible_pixels }
}
#[no_mangle]
pub extern "C" fn get_unique_colors() -> u32 {
    unsafe { engine_mut().match_stats.unique_colors }
}
#[no_mangle]
pub extern "C" fn get_lut_misses() -> u32 {
    unsafe { engine_mut().match_stats.lut_misses }
}
#[no_mangle]
pub extern "C" fn get_materials_len() -> u32 {
    unsafe { engine_mut().match_stats.material_entries }
}

#[no_mangle]
pub extern "C" fn get_resampled_ptr() -> *const u8 {
    unsafe { engine_mut().resampled_rgba.as_ptr() }
}
#[no_mangle]
pub extern "C" fn get_cleaned_ptr() -> *const u8 {
    unsafe { engine_mut().cleaned_rgba.as_ptr() }
}
#[no_mangle]
pub extern "C" fn get_denoised_ptr() -> *const u8 {
    unsafe {
        let eng = engine_mut();
        if !eng.denoised_rgba.is_empty() {
            eng.denoised_rgba.as_ptr()
        } else {
            eng.cleaned_rgba.as_ptr()
        }
    }
}
#[no_mangle]
pub extern "C" fn get_denoised_colors() -> u32 {
    unsafe { engine_mut().denoised_colors }
}
#[no_mangle]
pub extern "C" fn get_mapped_ptr() -> *const u8 {
    unsafe { engine_mut().mapped_rgba.as_ptr() }
}
#[no_mangle]
pub extern "C" fn get_block_ids_ptr() -> *const u16 {
    unsafe { engine_mut().block_ids.as_ptr() }
}
#[no_mangle]
pub extern "C" fn get_materials_ptr() -> *const u32 {
    unsafe { engine_mut().materials_out.as_ptr() }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn synthetic_sprite(gw: u32, gh: u32) -> Vec<u8> {
        let pal = [
            [20u8, 30, 45, 255],
            [180, 70, 35, 255],
            [55, 130, 90, 255],
            [210, 200, 140, 255],
            [95, 60, 145, 255],
        ];
        let mut seed = 123456789u64;
        let mut out = vec![0u8; (gw * gh * 4) as usize];
        for i in 0..(gw * gh) as usize {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            let c = pal[((seed >> 32) as usize) % pal.len()];
            out[i * 4..i * 4 + 4].copy_from_slice(&c);
        }
        out
    }

    fn scale_nearest(src: &[u8], w: u32, h: u32, sx: f32, sy: f32, phase_x: u32, phase_y: u32) -> (Vec<u8>, u32, u32) {
        let nw = (w as f32 * sx).round() as u32 + phase_x;
        let nh = (h as f32 * sy).round() as u32 + phase_y;
        let mut out = vec![0u8; (nw * nh * 4) as usize];
        for y in 0..nh {
            let oy = (((y.saturating_sub(phase_y)) as f32 / sy).floor() as u32).min(h - 1);
            for x in 0..nw {
                let ox = (((x.saturating_sub(phase_x)) as f32 / sx).floor() as u32).min(w - 1);
                let si = (oy * w + ox) as usize * 4;
                let di = (y * nw + x) as usize * 4;
                out[di..di + 4].copy_from_slice(&src[si..si + 4]);
            }
        }
        (out, nw, nh)
    }

    fn add_noise(rgba: &mut [u8], amp: i16) {
        let mut seed = 987654321u64;
        for px in rgba.chunks_exact_mut(4) {
            for c in 0..3 {
                seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1);
                let n = ((seed >> 48) as i32 % (amp as i32 * 2 + 1)) - amp as i32;
                px[c] = (px[c] as i32 + n).clamp(0, 255) as u8;
            }
        }
    }

    fn sample_palette() -> PaletteState {
        let mut ps = PaletteState::default();
        let raw: Vec<u8> = [
            20, 30, 45, 0,
            180, 70, 35, 0,
            55, 130, 90, 1,
            210, 200, 140, 1,
            95, 60, 145, 0,
        ]
        .to_vec();
        assert_eq!(ps.load_from_bytes(&raw, 3, 2), 5);
        ps
    }

    #[test]
    fn stage0_oklab_sanity() {
        let lin = stage0_palette::build_srgb_to_linear();
        let black = stage0_palette::rgb_to_oklab(0, 0, 0, &lin);
        let white = stage0_palette::rgb_to_oklab(255, 255, 255, &lin);
        assert!(black.0.abs() < 1e-4);
        assert!((white.0 - 1.0).abs() < 1e-3);
        assert!(white.1.abs() < 1e-3 && white.2.abs() < 1e-3);
    }

    #[test]
    fn stage1_mipmap_builds_pyramid() {
        let lin = stage0_palette::build_srgb_to_linear();
        let rgba = vec![128u8; 2048 * 1024 * 4];
        let pyr = MipPyramid::build(rgba, 2048, 1024, &lin);
        assert!(pyr.levels.len() >= 2);
        assert_eq!((pyr.levels[1].w, pyr.levels[1].h), (1024, 512));
        let picked = pyr.pick_for(200, 100);
        assert_eq!((picked.w, picked.h), (1024, 512));
    }

    #[test]
    fn stage2_detects_clean_noisy_and_nonsquare_grids() {
        let lin = stage0_palette::build_srgb_to_linear();
        let native = synthetic_sprite(20, 18);

        for &scale in &[2.0f32, 3.0, 5.0, 7.0, 8.5] {
            let (mut scaled, w, h) = scale_nearest(&native, 20, 18, scale, scale, 0, 0);
            let pyr_clean = MipPyramid::build(scaled.clone(), w, h, &lin);
            let dc = stage2_grid::detect(&pyr_clean, GridStrategy::Consensus);
            let da = stage2_grid::detect(&pyr_clean, GridStrategy::Autocorr1D);
            assert!(dc.is_pixel_art, "consensus clean {scale}x");
            assert!((dc.step_x - scale).abs() <= 0.6, "consensus clean {scale}x step={}", dc.step_x);
            assert!(da.is_pixel_art, "autocorr clean {scale}x");
            assert!((da.step_x - scale).abs() <= 0.6, "autocorr clean {scale}x step={}", da.step_x);

            add_noise(&mut scaled, 6);
            let pyr_noisy = MipPyramid::build(scaled, w, h, &lin);
            let dn = stage2_grid::detect(&pyr_noisy, GridStrategy::Consensus);
            assert!(dn.is_pixel_art, "consensus noisy {scale}x");
            assert!((dn.step_x - scale).abs() <= 0.7, "consensus noisy {scale}x step={}", dn.step_x);
        }

        // Non-square 7x8 cells
        let (ns, nw, nh) = scale_nearest(&native, 20, 18, 7.0, 8.0, 0, 0);
        let pyr_ns = MipPyramid::build(ns, nw, nh, &lin);
        let dns = stage2_grid::detect(&pyr_ns, GridStrategy::Consensus);
        assert!(dns.is_pixel_art);
        assert!((dns.step_x - 7.0).abs() <= 0.5 && (dns.step_y - 8.0).abs() <= 0.5);
    }

    #[test]
    fn stage2_photo_gradient_flagged_non_pixel_art() {
        let lin = stage0_palette::build_srgb_to_linear();
        let (w, h) = (256u32, 256u32);
        let mut rgba = vec![255u8; (w * h * 4) as usize];
        for y in 0..h {
            for x in 0..w {
                let i = (y * w + x) as usize * 4;
                rgba[i] = x as u8;
                rgba[i + 1] = y as u8;
                rgba[i + 2] = ((x + y) / 2) as u8;
            }
        }
        let pyr = MipPyramid::build(rgba, w, h, &lin);
        let det = stage2_grid::detect(&pyr, GridStrategy::Consensus);
        assert!(!det.is_pixel_art);
    }

    #[test]
    fn stage3_target_size_preserves_aspect_ratio() {
        let det = GridDetection {
            is_pixel_art: false,
            step_x: 1.0,
            step_y: 1.0,
            ..Default::default()
        };
        let p = stage3_resample::compute_dimensions(1000, 500, det, 0, 150, 150);
        assert_eq!((p.out_w, p.out_h), (150, 75));
        let p2 = stage3_resample::compute_dimensions(1000, 500, det, 5, 0, 0);
        assert_eq!((p2.out_w, p2.out_h), (200, 100));
    }

    #[test]
    fn stage4_border_gate_and_contiguous_vs_global() {
        let lin = stage0_palette::build_srgb_to_linear();
        // 5x5 white border, black ring, white center hole.
        let mut img = vec![255u8; 5 * 5 * 4];
        for y in 1..4 {
            for x in 1..4 {
                let i = (y * 5 + x) * 4;
                img[i] = 0;
                img[i + 1] = 0;
                img[i + 2] = 0;
            }
        }
        let ci = (2 * 5 + 2) * 4;
        img[ci..ci + 4].copy_from_slice(&[255, 255, 255, 255]);

        let mut out_c = Vec::new();
        let rc = stage4_background::remove_background(&img, &mut out_c, 5, 5, true, 3, true, -1, -1, &lin);
        assert_eq!(rc.removed_pixels, 16);
        assert_eq!(out_c[ci + 3], 255); // Enclosed hole preserved

        let mut out_g = Vec::new();
        let rg = stage4_background::remove_background(&img, &mut out_g, 5, 5, true, 3, false, -1, -1, &lin);
        assert_eq!(rg.removed_pixels, 17);
        assert_eq!(out_g[ci + 3], 0); // Global removes enclosed hole too
    }

    #[test]
    fn stage5_6_lut6_matches_exact_and_sorts_counts() {
        let mut pal = sample_palette();
        let rgba = [
            20, 30, 45, 255,
            20, 30, 45, 255,
            180, 70, 35, 255,
            0, 0, 0, 0,
        ];
        let mut ids_lut = Vec::new();
        let mut mapped_lut = Vec::new();
        let mut scratch = Vec::new();
        let mut mats = Vec::new();
        let st_lut = stage5_match::match_and_count(
            &rgba, 2, 2, &mut pal, 0, MatchStrategy::OklabLazyLut6,
            &mut ids_lut, &mut mapped_lut, &mut scratch, &mut mats,
        );
        assert_eq!(st_lut.visible_pixels, 3);
        assert_eq!(mats, vec![0, 2, 1, 1]);

        // Warm LUT produces 0 misses on second consecutive run.
        let st_warm = stage5_match::match_and_count(
            &rgba, 2, 2, &mut pal, 0, MatchStrategy::OklabLazyLut6,
            &mut ids_lut, &mut mapped_lut, &mut scratch, &mut mats,
        );
        assert_eq!(st_warm.lut_misses, 0);

        let mut ids_exact = Vec::new();
        let mut mapped_exact = Vec::new();
        let _ = stage5_match::match_and_count(
            &rgba, 2, 2, &mut pal, 0, MatchStrategy::OklabExact,
            &mut ids_exact, &mut mapped_exact, &mut scratch, &mut mats,
        );
        assert_eq!(ids_lut, ids_exact);
    }

    #[test]
    fn stage4b_consolidates_speckle_noise() {
        let lin = stage0_palette::build_srgb_to_linear();
        let mut img = Vec::with_capacity(110 * 4);
        for _ in 0..100 {
            img.extend_from_slice(&[178, 108, 66, 255]);
        }
        for _ in 0..5 {
            img.extend_from_slice(&[180, 109, 68, 255]);
        }
        for _ in 0..5 {
            img.extend_from_slice(&[0, 0, 0, 255]);
        }

        let mut grouped = Vec::new();
        let clusters = stage4_background::consolidate_colors(&img, &mut grouped, 52, &lin);
        assert_eq!(clusters, 2); // Noisy wood merged into main wood; black stays separate
        assert_eq!(&grouped[100 * 4..100 * 4 + 4], &[178, 108, 66, 255]);
        assert_eq!(&grouped[105 * 4..105 * 4 + 4], &[0, 0, 0, 255]);

        let mut raw_copy = Vec::new();
        let _ = stage4_background::consolidate_colors(&img, &mut raw_copy, 0, &lin);
        assert_eq!(&raw_copy[100 * 4..100 * 4 + 4], &[180, 109, 68, 255]);
    }

    #[test]
    fn stage5_balanced_and_cie76_lut6_cache_isolation() {
        let mut pal = sample_palette();
        let rgba = [
            20, 30, 45, 255,
            180, 70, 35, 255,
            55, 130, 90, 255,
            210, 200, 140, 255,
        ];
        let mut ids = Vec::new();
        let mut mapped = Vec::new();
        let mut scratch = Vec::new();
        let mut mats = Vec::new();

        for &strat in &[
            MatchStrategy::OklabLazyLut6,
            MatchStrategy::BalancedOklabLut6,
            MatchStrategy::BalancedCie76Lut6,
            MatchStrategy::Cie76LazyLut6,
        ] {
            // Switching strategies must clear lazy_lut6 and recompute all 4 unique colors.
            let cold = stage5_match::match_and_count(
                &rgba, 2, 2, &mut pal, 0, strat, &mut ids, &mut mapped, &mut scratch, &mut mats,
            );
            assert_eq!(cold.lut_misses, 4, "cold misses for {strat:?}");
            // Second run on same strategy must be 100% cache hit.
            let warm = stage5_match::match_and_count(
                &rgba, 2, 2, &mut pal, 0, strat, &mut ids, &mut mapped, &mut scratch, &mut mats,
            );
            assert_eq!(warm.lut_misses, 0, "warm misses for {strat:?}");
        }
    }

    #[test]
    fn stage5_weighted_lut6_invalidates_on_weight_change() {
        let mut pal = sample_palette();
        let rgba = [
            20, 30, 45, 255,
            180, 70, 35, 255,
            55, 130, 90, 255,
            210, 200, 140, 255,
        ];
        let mut ids = Vec::new();
        let mut mapped = Vec::new();
        let mut scratch = Vec::new();
        let mut mats = Vec::new();

        let c1 = stage5_match::match_and_count_weighted(
            &rgba, 2, 2, &mut pal, 0, true, 0.28, &mut ids, &mut mapped, &mut scratch, &mut mats,
        );
        assert_eq!(c1.lut_misses, 4);
        let w1 = stage5_match::match_and_count_weighted(
            &rgba, 2, 2, &mut pal, 0, true, 0.28, &mut ids, &mut mapped, &mut scratch, &mut mats,
        );
        assert_eq!(w1.lut_misses, 0);
        // Changing L weight must invalidate lazy_lut6.
        let c2 = stage5_match::match_and_count_weighted(
            &rgba, 2, 2, &mut pal, 0, true, 0.16, &mut ids, &mut mapped, &mut scratch, &mut mats,
        );
        assert_eq!(c2.lut_misses, 4);
    }
}
