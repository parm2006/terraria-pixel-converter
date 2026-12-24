"""Build the zero-dependency Rust -> WASM engine and compact materials.json."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
ENGINE_DIR = ROOT / "engine"
DIST_DIR = ROOT / "site" / "dist"
WASM_OUT = ENGINE_DIR / "target" / "wasm32-unknown-unknown" / "release" / "terraria_engine.wasm"


def write_materials_json() -> tuple[int, int]:
    blocks_raw = json.loads((DATA_DIR / "cleaned_blocks.json").read_text(encoding="utf-8"))
    walls_raw = json.loads((DATA_DIR / "cleaned_walls.json").read_text(encoding="utf-8"))
    tedit_versions = json.loads((DATA_DIR / "tedit_versions.json").read_text(encoding="utf-8"))
    blocks = []
    for m in blocks_raw:
        entry = {"name": m["name"], "avg_color": m["avg_color"], "id": int(m["id"])}
        if m.get("framed"):
            entry["framed"] = True
            entry["uv"] = [int(m["uv"][0]), int(m["uv"][1])]
        blocks.append(entry)
    walls = [{"name": m["name"], "avg_color": m["avg_color"], "id": int(m["id"])} for m in walls_raw]
    compact = {
        "blocks": blocks,
        "walls": walls,
        "tedit": tedit_versions,
    }
    target = DIST_DIR / "materials.json"
    target.write_text(json.dumps(compact, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return len(compact["blocks"]), len(compact["walls"])


def build_wasm() -> None:
    cmd = ["cargo", "build", "--release", "--target", "wasm32-unknown-unknown"]
    result = subprocess.run(cmd, cwd=ENGINE_DIR, check=False)
    if result.returncode != 0:
        sys.exit(result.returncode)
    if not WASM_OUT.is_file():
        raise FileNotFoundError(f"Expected compiled WASM at {WASM_OUT}")
    dest = DIST_DIR / "engine.wasm"
    shutil.copy2(WASM_OUT, dest)
    size_kb = dest.stat().st_size / 1024.0
    print(f"Built {dest} ({size_kb:.1f} KB)")


def main() -> None:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    n_blocks, n_walls = write_materials_json()
    print(f"Wrote materials.json ({n_blocks} blocks, {n_walls} walls)")
    build_wasm()


if __name__ == "__main__":
    main()
