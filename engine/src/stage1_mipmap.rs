//! Stage 1: Image storage & linear-light premultiplied 2x2 mipmap pyramid.

use crate::stage0_palette::linear_to_srgb_u8;

#[derive(Clone, Debug)]
pub struct MipLevel {
    pub w: u32,
    pub h: u32,
    pub rgba: Vec<u8>,
}

#[derive(Default, Clone, Debug)]
pub struct MipPyramid {
    pub levels: Vec<MipLevel>,
}

impl MipPyramid {
    pub fn build(rgba: Vec<u8>, w: u32, h: u32, lin: &[f32; 256]) -> Self {
        let mut levels = Vec::new();
        if w == 0 || h == 0 || rgba.len() < (w as usize) * (h as usize) * 4 {
            return Self { levels };
        }
        levels.push(MipLevel { w, h, rgba });

        while {
            let last = levels.last().unwrap();
            last.w.max(last.h) > 1024 && last.w >= 2 && last.h >= 2
        } {
            let prev = levels.last().unwrap();
            let nw = prev.w / 2;
            let nh = prev.h / 2;
            let mut next = vec![0u8; (nw as usize) * (nh as usize) * 4];
            let pw = prev.w as usize;
            let src = &prev.rgba;

            for y in 0..nh as usize {
                let sy = y * 2;
                for x in 0..nw as usize {
                    let sx = x * 2;
                    let mut sum_r = 0.0f32;
                    let mut sum_g = 0.0f32;
                    let mut sum_b = 0.0f32;
                    let mut sum_a = 0.0f32;
                    for dy in 0..2 {
                        let row = (sy + dy) * pw;
                        for dx in 0..2 {
                            let idx = (row + sx + dx) * 4;
                            let a = src[idx + 3] as f32 / 255.0;
                            sum_r += lin[src[idx] as usize] * a;
                            sum_g += lin[src[idx + 1] as usize] * a;
                            sum_b += lin[src[idx + 2] as usize] * a;
                            sum_a += a;
                        }
                    }
                    let di = (y * nw as usize + x) * 4;
                    let avg_a = sum_a * 0.25;
                    if sum_a > 1e-6 {
                        let inv_a = 1.0 / sum_a;
                        next[di] = linear_to_srgb_u8(sum_r * inv_a);
                        next[di + 1] = linear_to_srgb_u8(sum_g * inv_a);
                        next[di + 2] = linear_to_srgb_u8(sum_b * inv_a);
                        next[di + 3] = (avg_a * 255.0 + 0.5).clamp(0.0, 255.0) as u8;
                    }
                }
            }
            levels.push(MipLevel {
                w: nw,
                h: nh,
                rgba: next,
            });
        }

        Self { levels }
    }

    pub fn base(&self) -> Option<&MipLevel> {
        self.levels.first()
    }

    /// Smallest mip level that is still >= (target_w, target_h), falling back to level 0.
    pub fn pick_for(&self, target_w: u32, target_h: u32) -> &MipLevel {
        let mut chosen = &self.levels[0];
        for level in &self.levels {
            if level.w >= target_w && level.h >= target_h {
                chosen = level;
            } else {
                break;
            }
        }
        chosen
    }

    /// Smallest mip level whose max side is <= max_side (or the smallest available level).
    pub fn pick_max_side(&self, max_side: u32) -> &MipLevel {
        for level in &self.levels {
            if level.w.max(level.h) <= max_side {
                return level;
            }
        }
        self.levels.last().unwrap()
    }
}
