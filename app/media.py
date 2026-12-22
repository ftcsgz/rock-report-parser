"""为浏览器无法显示的真实嵌图生成可追溯 PNG；原文件始终保留。"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
import warnings
from pathlib import Path

from PIL import Image, UnidentifiedImageError

PREVIEW_EXTENSIONS = frozenset({".emf", ".wmf", ".tif", ".tiff"})
_RENDER_LOCK = threading.Lock()  # Pillow Windows WMF handler contains shared bbox state.
_VERSION = "pillow-windows-preview-v1"


def prepare_preview(path: Path | str) -> Path | None:
    """Render a cached PNG copy, or return None when the actual decoder cannot read it.

    Supported vector sources use Pillow's installed Windows GDI metafile reader.
    TIFF uses its first frame; this is recorded in a sidecar. Pixel dimensions are
    capped at 4096 for web previews, with original bytes available separately.
    The API caller must independently restrict source paths to project assets.
    """
    source = Path(path)
    if source.suffix.lower() not in PREVIEW_EXTENSIONS or not source.is_file():
        return None
    destination = source.with_name(source.name + ".preview.png")
    metadata_path = source.with_name(source.name + ".preview.json")
    temporary = destination.with_name(destination.name + "." + uuid.uuid4().hex + ".tmp")
    with _RENDER_LOCK:
        try:
            with source.open("rb") as source_stream:
                digest = hashlib.file_digest(source_stream, "sha256").hexdigest()
            if destination.is_file() and metadata_path.is_file():
                cached = json.loads(metadata_path.read_text(encoding="utf-8"))
                if cached.get("source_sha256") == digest and cached.get("renderer") == _VERSION:
                    return destination
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(source) as original:
                    dimensions = list(original.size)
                    frames = getattr(original, "n_frames", 1)
                    if min(original.size) < 1:
                        return None
                    if source.suffix.lower() in {".emf", ".wmf"}:
                        dpi = original.info.get("dpi", 72)
                        xdpi, ydpi = dpi if isinstance(dpi, tuple) else (dpi, dpi)
                        requested_dpi = min(144.0, 4096 * xdpi / original.width, 4096 * ydpi / original.height)
                        original.load(dpi=requested_dpi)
                    else:
                        original.seek(0)
                        original.load()
                    rendered = original.convert("RGBA" if "A" in original.getbands() else "RGB")
                    rendered.thumbnail((4096, 4096), Image.Resampling.LANCZOS)
                    rendered.save(temporary, format="PNG")
                    temporary.replace(destination)
                    metadata_path.write_text(json.dumps({
                        "renderer": _VERSION, "source_file": source.name, "source_sha256": digest,
                        "source_dimensions": dimensions, "preview_dimensions": list(rendered.size),
                        "source_frames": frames, "preview_frame": 1,
                        "note": "原始内容的浏览器预览副本；原图未修改。多帧 TIFF 预览首帧。"
                    }, ensure_ascii=False, indent=2), encoding="utf-8")
                    rendered.close()
            return destination
        except (OSError, ValueError, SyntaxError, UnidentifiedImageError,
                Image.DecompressionBombError, Image.DecompressionBombWarning, ZeroDivisionError):
            return None
        finally:
            if temporary.is_file():
                temporary.unlink()
