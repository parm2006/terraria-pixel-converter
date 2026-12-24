//! Stage 0: Precomputed sRGB->Linear table, Oklab & CIE76 SoA palettes, and lazy 6-bit LUT.

use std::collections::HashMap;

pub const UNCOMPUTED: u16 = 0xFFFF;
pub const LUT6_SIZE: usize = 1 << 18; // 64 * 64 * 64 = 262,144 entries (512 KB)

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum PaletteMode {
    Both = 0,
    Blocks = 1,
    Walls = 2,
}

impl PaletteMode {
    pub fn from_u8(v: u8) -> Self {
        match v {
            1 => Self::Blocks,
            2 => Self::Walls,
            _ => Self::Both,
        }
    }
}

pub fn build_srgb_to_linear() -> [f32; 256] {
    let mut table = [0.0f32; 256];
    let mut i = 0usize;
    while i < 256 {
        let c = i as f32 / 255.0;
        table[i] = if c <= 0.04045 {
            c / 12.92
        } else {
            ((c + 0.055) / 1.055).powf(2.4)
        };
        i += 1;
    }
    table
}

#[inline]
pub fn linear_to_srgb_u8(v: f32) -> u8 {
    let clamped = v.clamp(0.0, 1.0);
    let srgb = if clamped <= 0.003_130_8 {
        clamped * 12.92
    } else {
        1.055 * clamped.powf(1.0 / 2.4) - 0.055
    };
    (srgb * 255.0 + 0.5).clamp(0.0, 255.0) as u8
}

#[inline]
pub fn rgb_to_oklab(r: u8, g: u8, b: u8, lin: &[f32; 256]) -> (f32, f32, f32) {
    let lr = lin[r as usize];
    let lg = lin[g as usize];
    let lb = lin[b as usize];

    let l = (0.412_221_47 * lr + 0.536_332_54 * lg + 0.051_445_99 * lb).cbrt();
    let m = (0.211_903_5 * lr + 0.680_699_55 * lg + 0.107_396_96 * lb).cbrt();
    let s = (0.088_302_46 * lr + 0.281_718_84 * lg + 0.629_978_7 * lb).cbrt();

    let big_l = 0.210_454_26 * l + 0.793_617_8 * m - 0.004_072_047 * s;
    let a = 1.977_998_5 * l - 2.428_592_2 * m + 0.450_593_7 * s;
    let bb = 0.025_904_037 * l + 0.782_771_77 * m - 0.808_675_77 * s;
    (big_l, a, bb)
}

#[inline]
pub fn rgb_to_cie76(r: u8, g: u8, b: u8, lin: &[f32; 256]) -> (f32, f32, f32) {
    let lr = lin[r as usize];
    let lg = lin[g as usize];
    let lb = lin[b as usize];

    let x = (lr * 0.412_456_4 + lg * 0.357_576_1 + lb * 0.180_437_5) / 0.95047;
    let y = lr * 0.212_672_9 + lg * 0.715_152_2 + lb * 0.072_175_0;
    let z = (lr * 0.019_333_9 + lg * 0.119_192_0 + lb * 0.950_304_1) / 1.08883;

    #[inline]
    fn pivot(v: f32) -> f32 {
        if v > 0.008856 {
            v.cbrt()
        } else {
            7.787 * v + 16.0 / 116.0
        }
    }

    let px = pivot(x);
    let py = pivot(y);
    let pz = pivot(z);
    (116.0 * py - 16.0, 500.0 * (px - py), 200.0 * (py - pz))
}

#[derive(Default, Clone)]
pub struct PaletteSoA {
    pub global_id: Vec<u16>,
    pub r: Vec<u8>,
    pub g: Vec<u8>,
    pub b: Vec<u8>,
    pub ok_l: Vec<f32>,
    pub ok_a: Vec<f32>,
    pub ok_b: Vec<f32>,
    pub lab_l: Vec<f32>,
    pub lab_a: Vec<f32>,
    pub lab_b: Vec<f32>,
}

impl PaletteSoA {
    pub fn len(&self) -> usize {
        self.global_id.len()
    }

    pub fn is_empty(&self) -> bool {
        self.global_id.is_empty()
    }

    fn push(&mut self, gid: u16, r: u8, g: u8, b: u8, lin: &[f32; 256]) {
        let (ol, oa, ob) = rgb_to_oklab(r, g, b, lin);
        let (ll, la, lb) = rgb_to_cie76(r, g, b, lin);
        self.global_id.push(gid);
        self.r.push(r);
        self.g.push(g);
        self.b.push(b);
        self.ok_l.push(ol);
        self.ok_a.push(oa);
        self.ok_b.push(ob);
        self.lab_l.push(ll);
        self.lab_a.push(la);
        self.lab_b.push(lb);
    }

    fn clear(&mut self) {
        self.global_id.clear();
        self.r.clear();
        self.g.clear();
        self.b.clear();
        self.ok_l.clear();
        self.ok_a.clear();
        self.ok_b.clear();
        self.lab_l.clear();
        self.lab_a.clear();
        self.lab_b.clear();
    }
}

pub struct PaletteState {
    pub lin: [f32; 256],
    pub all_rgb: Vec<[u8; 3]>,
    pub both: PaletteSoA,
    pub blocks: PaletteSoA,
    pub walls: PaletteSoA,
    pub lazy_lut6: Box<[u16; LUT6_SIZE]>,
    pub exact_cache: HashMap<u32, u16>,
    pub lut_palette_mode: u8,
    pub lut_strategy: u8,
    pub lut_l_weight_bits: u32,
}

impl Default for PaletteState {
    fn default() -> Self {
        Self {
            lin: build_srgb_to_linear(),
            all_rgb: Vec::new(),
            both: PaletteSoA::default(),
            blocks: PaletteSoA::default(),
            walls: PaletteSoA::default(),
            lazy_lut6: vec![UNCOMPUTED; LUT6_SIZE]
                .into_boxed_slice()
                .try_into()
                .expect("LUT6 size mismatch"),
            exact_cache: HashMap::new(),
            lut_palette_mode: 0xFF,
            lut_strategy: 0xFF,
            lut_l_weight_bits: 0,
        }
    }
}

impl PaletteState {
    /// Load packed palette records: 4 bytes per material `[r, g, b, kind]` where `0=block`, `1=wall`.
    pub fn load_from_bytes(&mut self, bytes: &[u8], block_count: usize, wall_count: usize) -> usize {
        let total = block_count + wall_count;
        if bytes.len() < total * 4 {
            return 0;
        }
        self.all_rgb.clear();
        self.both.clear();
        self.blocks.clear();
        self.walls.clear();

        let limit = total.min(UNCOMPUTED as usize);
        for i in 0..limit {
            let base = i * 4;
            let r = bytes[base];
            let g = bytes[base + 1];
            let b = bytes[base + 2];
            let kind = bytes[base + 3];
            let gid = i as u16;
            self.all_rgb.push([r, g, b]);
            self.both.push(gid, r, g, b, &self.lin);
            if kind == 0 {
                self.blocks.push(gid, r, g, b, &self.lin);
            } else {
                self.walls.push(gid, r, g, b, &self.lin);
            }
        }
        self.reset_caches();
        limit
    }

    pub fn active(&self, mode: u8) -> &PaletteSoA {
        match PaletteMode::from_u8(mode) {
            PaletteMode::Blocks => &self.blocks,
            PaletteMode::Walls => &self.walls,
            PaletteMode::Both => &self.both,
        }
    }

    pub fn reset_caches(&mut self) {
        self.lazy_lut6.fill(UNCOMPUTED);
        self.exact_cache.clear();
        self.lut_palette_mode = 0xFF;
        self.lut_strategy = 0xFF;
        self.lut_l_weight_bits = 0;
    }

    pub fn ensure_caches(&mut self, palette_mode: u8, strategy: u8) {
        if self.lut_palette_mode != palette_mode || self.lut_strategy != strategy || self.lut_l_weight_bits != 0 {
            if matches!(strategy, 0 | 3 | 4 | 5) {
                self.lazy_lut6.fill(UNCOMPUTED);
            } else {
                self.exact_cache.clear();
            }
            self.lut_palette_mode = palette_mode;
            self.lut_strategy = strategy;
            self.lut_l_weight_bits = 0;
        }
    }

    pub fn ensure_lut_weighted(&mut self, palette_mode: u8, strategy: u8, l_weight: f32) {
        let bits = l_weight.to_bits();
        if self.lut_palette_mode != palette_mode || self.lut_strategy != strategy || self.lut_l_weight_bits != bits {
            self.lazy_lut6.fill(UNCOMPUTED);
            self.lut_palette_mode = palette_mode;
            self.lut_strategy = strategy;
            self.lut_l_weight_bits = bits;
        }
    }
}
