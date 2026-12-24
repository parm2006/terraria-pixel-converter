"""Vercel HTTP endpoint for the Terraria pixel-art converter."""

from __future__ import annotations

import base64
import json
import os
import re
import time
import warnings
from io import BytesIO
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageOps, UnidentifiedImageError

import insights
import owner_auth
import owner_view
from grid_cleanup import recover_grid
from pixel_art import (
    count_visible_colors,
    draw_material_reconstruction,
    load_database,
    match_materials,
    remove_edge_background,
)


MAX_UPLOAD_BYTES = 4_000_000
MAX_IMAGE_PIXELS = 16_000_000
ALLOWED_IMAGE_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "MPO": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
    "AVIF": "image/avif",
    "TIFF": "image/tiff",
    "ICO": "image/x-icon",
    "TGA": "image/x-tga",
}
ALLOWED_CONTENT_TYPES = frozenset({
    *ALLOWED_IMAGE_FORMATS.values(),
    "image/x-png",
    "image/apng",
    "image/jpg",
    "image/pjpeg",
    "image/x-bmp",
    "image/x-ms-bmp",
    "image/x-tiff",
    "image/vnd.microsoft.icon",
    "image/tga",
})
SUPPORTED_FORMATS_LABEL = "PNG, JPG/JPEG, WebP, GIF, BMP, AVIF, TIFF, ICO, or TGA"
DB_DIR = Path(__file__).resolve().parents[1] / "data"
STATIC_DIR = Path(__file__).resolve().parents[1] / "site" / "dist"
BLOCKS = load_database(DB_DIR, "blocks")
WALLS = load_database(DB_DIR, "walls")
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS


def _bool_param(params: dict[str, list[str]], name: str, default: bool) -> bool:
    value = params.get(name, ["1" if default else "0"])[0].lower()
    return value in {"1", "true", "yes", "on"}


def _int_param(
    params: dict[str, list[str]],
    name: str,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    try:
        value = int(params.get(name, [str(default)])[0])
    except ValueError as error:
        raise ValueError(f"{name} must be a whole number") from error
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _png_data_url(image: Image.Image) -> str:
    output = BytesIO()
    image.save(output, format="PNG", optimize=True)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _decode_upload(body: bytes) -> Image.Image:
    """Decode only a complete image in the supported raster formats.

    The detected Pillow format is authoritative.  A filename or HTTP
    Content-Type is user-controlled metadata and is never used to decide how
    the bytes are handled.  Multi-frame inputs (such as camera MPO JPEGs or
    animated sprites) use their primary first frame.
    """
    try:
        # verify() validates the full file structure without retaining decoded
        # pixels; reopening prevents a partially verified decoder from being
        # used for conversion.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(body)) as opened:
                detected_format = opened.format
                if detected_format not in ALLOWED_IMAGE_FORMATS:
                    raise ValueError(f"Unsupported image format. Use {SUPPORTED_FORMATS_LABEL}")
                opened.verify()

            with Image.open(BytesIO(body)) as opened:
                # Recheck after reopening so both validation and decoding use
                # a strictly allowlisted image codec.
                if opened.format != detected_format:
                    raise ValueError("The uploaded image could not be validated")
                if getattr(opened, "n_frames", 1) > 1:
                    opened.seek(0)
                source = ImageOps.exif_transpose(opened).convert("RGBA")
                source.load()
    except ValueError:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
    ) as error:
        raise ValueError(f"The uploaded file is not a valid {SUPPORTED_FORMATS_LABEL} image") from error

    if source.width * source.height > MAX_IMAGE_PIXELS:
        raise ValueError("Image is too large; maximum decoded size is 16 megapixels")
    return source


def convert_request(body: bytes, query: str) -> dict:
    if not body:
        raise ValueError("Request body must contain an image")
    if len(body) > MAX_UPLOAD_BYTES:
        raise ValueError("Image must be smaller than 4 MB")

    params = parse_qs(query)
    remove_background = _bool_param(params, "remove_background", True)
    tolerance = _int_param(params, "tolerance", 3, 0, 255)
    pixel_width = _int_param(params, "pixel_width", 0, 0, 256)
    bin_size = _int_param(params, "bin_size", 52, 1, 255)
    palette = params.get("palette", ["both"])[0]
    if palette not in {"both", "blocks", "walls"}:
        raise ValueError("palette must be blocks, walls, or both")

    started = time.perf_counter()
    source = _decode_upload(body)

    cleaned, detection = recover_grid(source, pixel_width=pixel_width, bin_size=bin_size)
    selected_pixel_width = pixel_width or max(1, round(detection['step_x']))

    background = None
    if remove_background:
        cleaned, background_color, removed_count = remove_edge_background(
            cleaned,
            tolerance=tolerance,
        )
        background = {
            "color": list(background_color),
            "removed_pixels": removed_count,
            "tolerance": tolerance,
        }

    color_counts = count_visible_colors(cleaned)
    blocks = BLOCKS if palette in {"both", "blocks"} else []
    walls = WALLS if palette in {"both", "walls"} else []
    color_matches, material_summary = match_materials(color_counts, blocks, walls)
    mapped = draw_material_reconstruction(cleaned, color_matches, cleaned.size)

    return {
        "grid": {"width": cleaned.width, "height": cleaned.height},
        "source": {"width": source.width, "height": source.height},
        "visible_pixels": sum(color_counts.values()),
        "unique_colors": len(color_counts),
        "settings": {
            "pixel_width": pixel_width,
            "automatic_pixel_width": selected_pixel_width if pixel_width == 0 else None,
            "selected_pixel_width": selected_pixel_width,
            "bin_size": bin_size,
            "palette": palette,
            "remove_background": remove_background,
        },
        "processing_ms": round((time.perf_counter() - started) * 1000),
        "smoothing": {"method": "cell_dominant_color", "detection_filter": "bilateral"},
        "grid_refinement": [],
        "detection": detection,
        "background": background,
        "materials": material_summary,
        "color_matches": color_matches,
        "cleaned_png": _png_data_url(cleaned),
        "mapped_png": _png_data_url(mapped),
    }


class handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # BaseHTTPRequestHandler otherwise logs raw client addresses.
        pass

    def _private_headers(self):
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        for cookie in getattr(self, "response_cookies", []):
            self.send_header("Set-Cookie", cookie)

    def _send_json(self, status: int, payload: dict) -> None:
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self._private_headers()
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(encoded)

    def _send_static(self, filename: str, content_type: str, head_only: bool = False) -> None:
        path = STATIC_DIR / filename
        if not path.is_file():
            self._send_json(404, {"error": "Not found"})
            return
        content = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        cache_control = "public, max-age=0, must-revalidate" if os.environ.get("VERCEL") == "1" else "no-store"
        self.send_header("Cache-Control", cache_control)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; object-src 'none'; "
            "frame-ancestors 'none'; form-action 'none'; img-src 'self' data: blob:; "
            "style-src 'self'; script-src 'self' 'wasm-unsafe-eval'; worker-src 'self'",
        )
        self.end_headers()
        if not head_only:
            self.wfile.write(content)

    def _serve_route(self, head_only: bool = False) -> None:
        path = urlparse(self.path).path
        static_routes = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/styles.css": ("styles.css", "text/css; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/worker.js": ("worker.js", "text/javascript; charset=utf-8"),
            "/engine.wasm": ("engine.wasm", "application/wasm"),
            "/materials.json": ("materials.json", "application/json; charset=utf-8"),
            "/loading.gif": ("loading.gif", "image/gif"),
            "/favicon.ico": ("favicon.ico", "image/x-icon"),
            "/favicon.svg": ("favicon.svg", "image/svg+xml"),
            "/favicon-48x48.png": ("favicon-48x48.png", "image/png"),
            "/favicon-192x192.png": ("favicon-192x192.png", "image/png"),
            "/apple-touch-icon.png": ("apple-touch-icon.png", "image/png"),
            "/og-image.png": ("og-image.png", "image/png"),
            "/robots.txt": ("robots.txt", "text/plain; charset=utf-8"),
            "/sitemap.xml": ("sitemap.xml", "application/xml; charset=utf-8"),
        }
        if path in static_routes:
            filename, content_type = static_routes[path]
            self._send_static(filename, content_type, head_only=head_only)
            return
        if path != "/api/convert":
            self._send_json(404, {"error": "Not found"})
            return
        self._send_json(
            200,
            {
                "status": "ready",
                "max_upload_bytes": MAX_UPLOAD_BYTES,
                "materials": len(BLOCKS) + len(WALLS),
            },
        )

    def do_OPTIONS(self) -> None:
        self._send_json(204, {})

    def do_HEAD(self) -> None:
        self._serve_route(head_only=True)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)
        callback = parsed.path == "/api/convert" and ("code" in params or "error" in params)
        entry = owner_auth.private_path()
        is_owner_route = (entry is not None and parsed.path == entry) or bool(
            re.fullmatch(r"/[0-9a-f]{48}", parsed.path)
        )
        if not callback and not is_owner_route:
            self._serve_route(head_only=False)
            return
        self.response_cookies = []
        try:
            if entry and owner_auth.valid_host(self):
                if callback:
                    route = owner_auth.finish(self, params)
                    if route:
                        owner_view.serve(self, route)
                        return
                else:
                    active = owner_auth.active_route(self)
                    if active and parsed.path in (active, entry):
                        owner_view.serve(self, active)
                        return
                    if parsed.path == entry:
                        status, payload = owner_auth.begin(self)
                        if status == 200:
                            self.send_response(303)
                            self._private_headers()
                            self.send_header("Location", payload["url"])
                            self.send_header("X-Robots-Tag", "noindex, nofollow")
                            self.end_headers()
                            return
        except Exception:
            # Never echo the private path, authorization code or provider errors.
            pass
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        try:
            if urlparse(self.path).path != "/api/convert":
                self._send_json(404, {"error": "Not found"})
                return
            action = parse_qs(urlparse(self.path).query).get("insights")
            if action:
                self.response_cookies = []
                self._send_json(*insights.handle(self, action[0]))
                return
            content_length_header = self.headers.get("Content-Length")
            if content_length_header is None:
                self._send_json(411, {"error": "Content-Length is required"})
                return
            try:
                content_length = int(content_length_header)
            except ValueError:
                self._send_json(400, {"error": "Content-Length must be a whole number"})
                return
            if content_length <= 0:
                self._send_json(400, {"error": "Request body must contain an image"})
                return
            if content_length > MAX_UPLOAD_BYTES:
                self._send_json(413, {"error": "Image must be smaller than 4 MB"})
                return
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type not in ALLOWED_CONTENT_TYPES:
                self._send_json(415, {"error": f"Unsupported Content-Type. Use {SUPPORTED_FORMATS_LABEL}"})
                return
            body = self.rfile.read(content_length)
            if len(body) != content_length:
                self._send_json(400, {"error": "Upload body was incomplete"})
                return
            result = convert_request(body, urlparse(self.path).query)
            insights.converted(self)
            self._send_json(200, result)
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
        except Exception:
            self._send_json(
                500,
                {"error": "Conversion failed. Try a smaller image or set the pixel width manually."},
            )
