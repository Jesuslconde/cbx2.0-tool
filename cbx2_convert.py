"""Conversión de formato y tamaño de imágenes internas de un cómic.

Opera sin IA: re-codifica las páginas al formato elegido y opcionalmente
limita su resolución. Conserva metadatos CBXY; al redimensionar actualiza
el tamaño declarado en el JSON (las cajas ya están normalizadas 0-1).
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from cbx2_tool import (
    ComicArchive,
    cbxy_entry_name,
    is_image_entry,
    is_metadata_entry,
    normalize_path,
)

CONVERT_FORMATS = ("jpg", "webp", "png", "avif", "jxl")
FORMAT_ALIASES = {"jpeg": "jpg", "jpegxl": "jxl", "jpgxl": "jxl"}
FORMAT_LABELS = {
    "jpg": "JPEG",
    "webp": "WebP",
    "png": "PNG",
    "avif": "AVIF",
    "jxl": "JPEG XL",
}
# Pillow format names / extensions
_PIL_FORMAT = {
    "jpg": "JPEG",
    "webp": "WEBP",
    "png": "PNG",
    "avif": "AVIF",
}
_EXT = {"jpg": ".jpg", "webp": ".webp", "png": ".png", "avif": ".avif", "jxl": ".jxl"}
# formats that accept a quality parameter
_QUALITY_FORMATS = {"jpg", "webp", "avif", "jxl"}
_LOSSLESS_FORMATS = {"png"}


class ConvertError(RuntimeError):
    """Error recuperable de conversión."""


class ConvertCancelled(Exception):
    """Conversión cancelada por el usuario."""


def _pil_format_name(fmt: str) -> str:
    fmt = FORMAT_ALIASES.get(fmt, fmt)
    if fmt == "jxl":
        # Pillow registers JPEG XL as "JPEG XL" in newer builds; probe.
        try:
            if "JPEG XL" in Image.SAVE:
                return "JPEG XL"
            if "JXL" in Image.SAVE:
                return "JXL"
        except Exception:
            pass
        return "JPEG XL"
    return _PIL_FORMAT.get(fmt, fmt.upper())


def supported_convert_formats() -> list[dict[str, Any]]:
    """Return convert formats available in the current Pillow build."""
    result = []
    # Ensure plugins are loaded.
    try:
        Image.init()
    except Exception:
        pass
    save = getattr(Image, "SAVE", {}) or {}
    registered_ext = getattr(Image, "registered_extensions", lambda: {})()
    # normalize to extension set
    ext_values = set()
    if isinstance(registered_ext, dict):
        ext_values = {str(v).upper() for v in registered_ext.values()}
        ext_keys = {str(k).lower() for k in registered_ext.keys()}
    else:
        ext_keys = set()

    def has(fmt: str) -> bool:
        pil = _pil_format_name(fmt)
        if pil.upper() in {str(k).upper() for k in save.keys()}:
            return True
        ext = _EXT[fmt]
        if ext in ext_keys:
            return True
        # last resort: try a tiny encode
        try:
            buf = io.BytesIO()
            Image.new("RGB", (1, 1), (255, 255, 255)).save(buf, format=pil)
            return True
        except Exception:
            return False

    for fmt in CONVERT_FORMATS:
        ok = has(fmt)
        result.append(
            {
                "id": fmt,
                "label": FORMAT_LABELS[fmt],
                "ext": _EXT[fmt].lstrip('.'),
                "available": bool(ok),
                "supportsQuality": fmt in _QUALITY_FORMATS,
                "lossless": fmt in _LOSSLESS_FORMATS,
            }
        )
    return result


def _ensure_format_available(fmt: str) -> str:
    fmt = FORMAT_ALIASES.get(fmt, fmt)
    if fmt not in CONVERT_FORMATS:
        raise ConvertError(f"Formato no soportado: {fmt}")
    for item in supported_convert_formats():
        if item["id"] == fmt:
            if not item["available"]:
                raise ConvertError(
                    f"El formato {FORMAT_LABELS.get(fmt, fmt)} no está disponible en este sistema (Pillow)."
                )
            return fmt
    raise ConvertError(f"Formato no soportado: {fmt}")


@dataclass(frozen=True)
class ConvertConfig:
    format: str = "jpg"
    quality: int = 90
    max_width: int = 0
    max_height: int = 0
    no_upscale: bool = True

    def normalized(self) -> "ConvertConfig":
        fmt = FORMAT_ALIASES.get(str(self.format).lower().strip(), str(self.format).lower().strip())
        fmt = _ensure_format_available(fmt)
        try:
            quality = int(self.quality)
        except (TypeError, ValueError) as exc:
            raise ConvertError("La calidad no es válida.") from exc
        if fmt in _QUALITY_FORMATS:
            quality = max(1, min(100, quality))
        else:
            quality = 100
        try:
            max_width = int(self.max_width or 0)
            max_height = int(self.max_height or 0)
        except (TypeError, ValueError) as exc:
            raise ConvertError("Las dimensiones máximas no son válidas.") from exc
        if max_width < 0 or max_height < 0:
            raise ConvertError("Las dimensiones máximas no pueden ser negativas.")
        if max_width > 30000 or max_height > 30000:
            raise ConvertError("Las dimensiones máximas son demasiado grandes.")
        return ConvertConfig(
            format=fmt,
            quality=quality,
            max_width=max_width,
            max_height=max_height,
            no_upscale=bool(self.no_upscale),
        )


def _target_size(width: int, height: int, config: ConvertConfig) -> tuple[int, int]:
    max_w = config.max_width or width
    max_h = config.max_height or height
    if max_w <= 0:
        max_w = width
    if max_h <= 0:
        max_h = height
    scale = min(max_w / width, max_h / height)
    if config.no_upscale:
        scale = min(scale, 1.0)
    if abs(scale - 1.0) < 0.0001:
        return width, height
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    return new_w, new_h


def _encode_image(image: Image.Image, config: ConvertConfig) -> bytes:
    fmt = config.format
    pil_fmt = _pil_format_name(fmt)
    buf = io.BytesIO()
    save_kwargs: dict[str, Any] = {}
    img = image
    if fmt == "jpg":
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        save_kwargs.update({"quality": config.quality, "optimize": True, "progressive": True})
    elif fmt == "webp":
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        save_kwargs.update({"quality": config.quality, "method": 6})
        # lossless for very high quality not necessary; keep simple
    elif fmt == "png":
        # preserve grayscale/alpha when possible
        if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        save_kwargs.update({"optimize": True})
    elif fmt == "avif":
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        save_kwargs.update({"quality": config.quality})
    elif fmt == "jxl":
        if img.mode not in ("RGB", "RGBA", "L"):
            img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
        # Pillow's JPEG XL plugin uses 'quality' (or 'lossless'); keep compatible.
        save_kwargs.update({"quality": config.quality})
    else:
        raise ConvertError(f"Formato no soportado: {fmt}")

    try:
        img.save(buf, format=pil_fmt, **save_kwargs)
    except Exception as exc:
        # Some Pillow builds use different kw names; retry minimally.
        try:
            buf = io.BytesIO()
            minimal = {}
            if fmt in _QUALITY_FORMATS:
                minimal["quality"] = config.quality
            img.save(buf, format=pil_fmt, **minimal)
        except Exception:
            raise ConvertError(
                f"No se pudo codificar la imagen como {FORMAT_LABELS.get(fmt, fmt)}: {exc}"
            ) from exc
    return buf.getvalue()


def _load_cbxy(payload: bytes) -> dict[str, Any] | None:
    try:
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _dump_cbxy(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def convert_comic(
    source: Path,
    output: Path,
    config: ConvertConfig,
    cancel: Any = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> int:
    """Convert a comic's internal images. Returns number of processed pages."""
    config = config.normalized()
    source = Path(source)
    output = Path(output)

    archive = ComicArchive(source)
    try:
        infos = archive.infos()

        # Classify entries: convert the pages, keep the CBXY documents and
        # everything else that is not an image untouched.
        metadata: dict[str, tuple[str, bytes]] = {}
        other_entries: list[tuple[str, bytes]] = []
        page_infos: list[object] = []
        for info in infos:
            if archive.info_is_dir(info):
                continue
            name = archive.info_name(info)
            if is_metadata_entry(name):
                metadata[normalize_path(name).lower()] = (name, archive.read(info))
            elif is_image_entry(name):
                page_infos.append(info)
            else:
                other_entries.append((name, archive.read(info)))
        total = len(page_infos)
        if total == 0:
            raise ConvertError(
                f"No se encontraron páginas de imagen en {source.name}"
            )

        # First pass: convert images in memory (so we know final sizes for metadata).
        converted: list[tuple[str, bytes]] = []  # (new_name, data)
        size_map: dict[str, tuple[int, int]] = {}  # old_norm(lower) -> (new_w,new_h)
        rename_map: dict[str, str] = {}  # old_norm -> new_name
        for idx, info in enumerate(page_infos):
            if cancel is not None and getattr(cancel, "is_set", lambda: False)():
                raise ConvertCancelled()
            page_name = archive.info_name(info)
            raw = archive.read(info)
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
                orig_w, orig_h = im.size
                new_w, new_h = _target_size(orig_w, orig_h, config)
                if (new_w, new_h) != (orig_w, orig_h):
                    im2 = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
                else:
                    im2 = im.copy()
            try:
                encoded = _encode_image(im2, config)
            finally:
                im2.close()

            old_norm = normalize_path(page_name)
            head, slash, tail = old_norm.rpartition("/")
            new_base = Path(tail).stem + _EXT[config.format]
            new_name = f"{head}{slash}{new_base}" if slash else new_base
            # avoid collision with another converted page
            if new_name.lower() in {name.lower() for name, _ in converted}:
                new_base = (
                    f"{Path(tail).stem}__{idx}{_EXT[config.format]}"
                )
                new_name = f"{head}{slash}{new_base}" if slash else new_base
            rename_map[old_norm] = new_name
            size_map[old_norm.lower()] = (new_w, new_h)
            converted.append((new_name, encoded))
            if progress is not None:
                progress(idx + 1, total, page_name)

        output.parent.mkdir(parents=True, exist_ok=True)
        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".cbxy-convert-", suffix=".cbz.tmp", dir=str(output.parent))
        os.close(tmp_fd)
        tmp_path = Path(tmp_name)
        try:
            with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_STORED) as out:
                for name, data in other_entries:
                    out.writestr(name, data)
                for name, data in converted:
                    out.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED)

                # Rewrite CBXY metadata: keep the page reference in sync with the
                # new name and declare the new size when the page was resized.
                written_meta: set[str] = set()
                for meta_key, (meta_name, payload) in metadata.items():
                    target_name = meta_name
                    updated_payload = payload
                    for old_norm, new_page_name in rename_map.items():
                        if cbxy_entry_name(old_norm).lower() != meta_key:
                            continue
                        target_name = cbxy_entry_name(new_page_name)
                        data = _load_cbxy(payload)
                        if data is not None:
                            data["page"] = new_page_name
                            dims = size_map.get(old_norm.lower())
                            if dims is not None:
                                data["width"] = dims[0]
                                data["height"] = dims[1]
                                image = data.get("image")
                                if isinstance(image, dict):
                                    image["width"] = dims[0]
                                    image["height"] = dims[1]
                            updated_payload = _dump_cbxy(data)
                        break
                    low = normalize_path(target_name).lower()
                    if low in written_meta:
                        continue
                    out.writestr(target_name, updated_payload, compress_type=zipfile.ZIP_DEFLATED)
                    written_meta.add(low)

            os.replace(tmp_path, output)
        except BaseException:
            try:
                tmp_path.unlink()
            except FileNotFoundError:
                pass
            raise
        return len(converted)
    finally:
        archive.close()
