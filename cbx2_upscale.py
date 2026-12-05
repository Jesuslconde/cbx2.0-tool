"""Blend-based comic upscaling backed by an external NCNN model.

The AI model is deliberately **not** vendored in this repository. The tool
expects a folder containing the official Real-ESRGAN ``realesrgan-ncnn-vulkan``
portable release (the executable plus a ``models/`` folder) and can download it
on demand when it is missing.

The upscaler runs the model at its native 2x scale (``realesr-animevideov3``),
then blends the result with a plain Lanczos 2x resize.  The blend keeps most of
the paper/print texture while recovering sharp text edges:

    result = blend * AI + (1 - blend) * Lanczos

Optionally the Lanczos layer gets a mild unsharp mask first.  The blended image
is then resized to the requested output scale (1.5x or 2x).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, ImageFilter

from cbx2_tool import (
    ComicArchive,
    is_image_entry,
    is_metadata_entry,
    natural_key,
    normalize_path,
)

# ---------------------------------------------------------------------------
# Model discovery / download
# ---------------------------------------------------------------------------

UPSCALE_ENV = "CBX2_UPSCALE_DIR"
BINARY_NAMES = ("realesrgan-ncnn-vulkan", "realesrgan-ncnn-vulkan.exe")
DEFAULT_MODEL = "realesr-animevideov3"
NATIVE_SCALE = 2

_RELEASE_VERSION = "v0.2.5.0"
_RELEASE_TAG = "realesrgan-ncnn-vulkan-20220424"
_SUPPORTED_MACHINES = {"x86_64", "amd64"}

RELEASES: dict[str, dict[str, str | None]] = {
    "Linux": {
        "asset": f"{_RELEASE_TAG}-ubuntu.zip",
        "url": (
            "https://github.com/xinntao/Real-ESRGAN/releases/download/"
            f"{_RELEASE_VERSION}/{_RELEASE_TAG}-ubuntu.zip"
        ),
        # sha256 of the official linux x86_64 portable release
        "sha256": "e5aa6eb131234b87c0c51f82b89390f5e3e642b7b70f2b9bbe95b6a285a40c96",
    },
    "Windows": {
        "asset": f"{_RELEASE_TAG}-windows.zip",
        "url": (
            "https://github.com/xinntao/Real-ESRGAN/releases/download/"
            f"{_RELEASE_VERSION}/{_RELEASE_TAG}-windows.zip"
        ),
        "sha256": None,
    },
}

IMAGE_EXTENSIONS_AI = {".jpg", ".jpeg", ".png", ".webp"}
OUTPUT_FORMATS = {"avif": "AVIF", "webp": "WEBP", "jpeg": "JPEG", "jpg": "JPEG"}


class UpscaleError(RuntimeError):
    """A recoverable upscaling error with a user-facing message."""


class UpscaleCancelled(Exception):
    """Raised internally when a job is cancelled."""


def release_info() -> dict[str, str | None] | None:
    """Return the release descriptor for this platform, or ``None``."""
    info = RELEASES.get(platform.system())
    if info is None:
        return None
    if platform.machine().lower() not in _SUPPORTED_MACHINES:
        return None
    return info


def download_supported() -> bool:
    return release_info() is not None


def default_model_dir() -> Path:
    """Best existing model folder, or the suggested download destination."""
    env = os.environ.get(UPSCALE_ENV)
    candidates = [
        Path(env).expanduser() if env else None,
        Path.home() / ".local" / "opt" / "upscale-tools",
        Path.home() / "cbx2-upscale-models",
        Path(__file__).resolve().parent / "models" / "upscale",
    ]
    for candidate in candidates:
        if candidate is not None and inspect_model_dir(candidate)["ok"]:
            return candidate.resolve(strict=False)
    return Path.home() / "cbx2-upscale-models"


def _find_binary(base: Path) -> Path | None:
    if base.is_file() and base.name in BINARY_NAMES:
        return base
    if base.is_dir():
        for name in BINARY_NAMES:
            candidate = base / name
            if candidate.is_file():
                return candidate
        for child in base.iterdir():
            if child.is_file() and child.name in BINARY_NAMES:
                return child
    for name in BINARY_NAMES:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _find_models_dir(base: Path, binary: Path | None) -> Path | None:
    candidates: list[Path] = []
    if base.is_dir():
        candidates.extend([base / "models", base])
    if binary is not None:
        candidates.append(binary.parent / "models")
    for candidate in candidates:
        if candidate.is_dir() and any(candidate.glob("*.param")):
            return candidate
    return None


def _model_scales(models_dir: Path) -> dict[str, list[int]]:
    """Group ``*.param`` files by model name and expose their native scales."""
    grouped: dict[str, set[int | None]] = {}
    for param in models_dir.glob("*.param"):
        if not (models_dir / (param.stem + ".bin")).is_file():
            continue
        stem = param.stem
        scale: int | None = None
        base = stem
        match = re.match(r"^(.*)-x([234])$", stem)
        if match:
            base, scale = match.group(1), int(match.group(2))
        grouped.setdefault(base, set()).add(scale)

    result: dict[str, list[int]] = {}
    for base, values in grouped.items():
        scales = sorted(value for value in values if value is not None)
        if not scales:
            # Single-file models (e.g. realesrgan-x4plus) are x4.
            scales = [4]
        result[base] = scales
    return result


_GPU_ADAPTER_RE = re.compile(r"^\[(\d+)\s+([^\]]+)\]")


def detect_gpu(
    binary: str | Path,
    models_dir: str | Path | None = None,
    model_name: str = DEFAULT_MODEL,
    *,
    timeout: float = 15.0,
) -> dict[str, Any]:
    """Run a tiny upscale to learn which Vulkan adapter the model uses.

    It is deliberately a *probe*: the 8x8 image takes well under a second and
    keeps the check independent from the actual pages.  NCNN prints the
    adapter with ``-v`` even before processing the image.
    """
    binary_path = Path(binary).expanduser()
    if not binary_path.is_file():
        return {
            "ok": False,
            "adapter": None,
            "devices": [],
            "error": f"No se encontró el ejecutable {binary_path}.",
        }

    with tempfile.TemporaryDirectory(prefix="cbx2-gpu-probe-") as work:
        work_dir = Path(work)
        input_path = work_dir / "probe.png"
        output_path = work_dir / "probe-out.png"
        try:
            Image.new("RGB", (8, 8), "white").save(input_path)
        except Exception as exc:  # pragma: no cover - Pillow is a dependency
            return {
                "ok": False,
                "adapter": None,
                "devices": [],
                "error": f"No se pudo preparar la sonda de GPU: {exc}",
            }

        command = [
            str(binary_path),
            "-i",
            str(input_path),
            "-o",
            str(output_path),
            "-n",
            model_name,
            "-s",
            str(NATIVE_SCALE),
            "-f",
            "png",
            "-v",
        ]
        if models_dir is not None:
            command.extend(["-m", str(Path(models_dir).expanduser())])

        try:
            process = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            return {
                "ok": False,
                "adapter": None,
                "devices": [],
                "error": f"No se pudo ejecutar el modelo: {binary_path}",
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "adapter": None,
                "devices": [],
                "error": "La sonda de GPU tardó demasiado.",
            }
        except OSError as exc:
            return {
                "ok": False,
                "adapter": None,
                "devices": [],
                "error": f"No se pudo ejecutar la sonda de GPU: {exc}",
            }

        output = "\n".join(
            part for part in (process.stdout, process.stderr) if part
        )
        devices: list[dict[str, Any]] = []
        for line in output.splitlines():
            match = _GPU_ADAPTER_RE.match(line.strip())
            if match is None:
                continue
            gpu_id = int(match.group(1))
            name = match.group(2).strip()
            if not name or any(item["id"] == gpu_id for item in devices):
                continue
            devices.append({"id": gpu_id, "name": name})

        if devices:
            return {
                "ok": True,
                "adapter": devices[0]["name"],
                "devices": devices,
                "error": None,
            }

        detail = " / ".join((output.strip().splitlines() or [])[-3:])
        return {
            "ok": False,
            "adapter": None,
            "devices": [],
            "error": (
                "No se detectó ningún dispositivo Vulkan."
                + (f" Detalle: {detail}" if detail else "")
            ),
        }


def inspect_model_dir(
    raw: str | Path | None = None, *, probe_gpu: bool = False
) -> dict[str, Any]:
    """Inspect a folder (or executable) and report what is usable for blending."""
    base = Path(raw).expanduser() if raw else default_model_dir()
    base = base.resolve(strict=False)

    binary = _find_binary(base)
    models_dir = _find_models_dir(base, binary)
    scales = _model_scales(models_dir) if models_dir else {}
    models = [
        {"name": name, "scales": values, "blend": NATIVE_SCALE in values}
        for name, values in sorted(scales.items())
    ]
    blend_models = [model["name"] for model in models if model["blend"]]

    error: str | None = None
    if binary is None:
        error = (
            "No se encontró el ejecutable «realesrgan-ncnn-vulkan». "
            "Selecciona la carpeta del paquete o descárgalo."
        )
    elif models_dir is None:
        error = (
            "No se encontró la carpeta de modelos (*.param/*.bin). "
            "Selecciona la carpeta del paquete o descárgalo."
        )
    elif not blend_models:
        error = (
            "No hay ningún modelo con escala 2x nativa. El paquete oficial "
            "incluye «realesr-animevideov3»."
        )

    gpu: dict[str, Any] | None = None
    if probe_gpu and binary is not None and models_dir is not None and blend_models:
        chosen = (
            DEFAULT_MODEL
            if DEFAULT_MODEL in blend_models
            else blend_models[0]
        )
        gpu = detect_gpu(binary, models_dir, chosen)

    return {
        "path": str(base),
        "ok": error is None,
        "binary": str(binary) if binary else None,
        "modelsDir": str(models_dir) if models_dir else None,
        "models": models,
        "blendModels": blend_models,
        "defaultModel": DEFAULT_MODEL if DEFAULT_MODEL in blend_models else (
            blend_models[0] if blend_models else None
        ),
        "gpu": gpu,
        "platform": platform.system(),
        "machine": platform.machine(),
        "downloadSupported": download_supported(),
        "releaseAsset": (release_info() or {}).get("asset"),
        "suggestedDir": str(Path.home() / "cbx2-upscale-models"),
        "error": error,
    }


def _flatten_single_dir(dest: Path) -> None:
    entries = [entry for entry in dest.iterdir() if not entry.name.startswith(".")]
    if len(entries) != 1 or not entries[0].is_dir():
        return
    inner = entries[0]
    if any((dest / name).exists() for name in BINARY_NAMES):
        return
    for child in inner.iterdir():
        target = dest / child.name
        if target.exists():
            continue
        shutil.move(str(child), str(target))
    try:
        inner.rmdir()
    except OSError:
        pass


def _ensure_executable(dest: Path) -> None:
    for name in BINARY_NAMES:
        for candidate in dest.rglob(name):
            if candidate.is_file():
                try:
                    candidate.chmod(candidate.stat().st_mode | 0o111)
                except OSError:
                    pass


def download_release(
    dest: str | Path,
    *,
    progress: Callable[[int, int], None] | None = None,
    cancel: threading.Event | None = None,
) -> dict[str, Any]:
    """Download and extract the official portable release into ``dest``."""
    info = release_info()
    if info is None:
        raise UpscaleError(
            f"No hay un paquete oficial para {platform.system()} "
            f"({platform.machine()}). Instala el modelo manualmente."
        )

    destination = Path(dest).expanduser().resolve(strict=False)
    destination.mkdir(parents=True, exist_ok=True)
    part = destination / ".realesrgan-download.zip.part"
    digest = hashlib.sha256() if info.get("sha256") else None

    request = urllib.request.Request(
        str(info["url"]),
        headers={"User-Agent": "cbx2.0-tool"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with part.open("wb") as handle:
                while True:
                    if cancel is not None and cancel.is_set():
                        raise UpscaleCancelled()
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    if digest is not None:
                        digest.update(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, total)
        if digest is not None and digest.hexdigest() != info.get("sha256"):
            raise UpscaleError(
                "La descarga no coincide con el hash esperado. Inténtalo de nuevo."
            )

        with zipfile.ZipFile(part) as archive:
            root = destination.resolve()
            for member in archive.infolist():
                target = (destination / member.filename).resolve()
                if target != root and root not in target.parents:
                    raise UpscaleError("El paquete contiene rutas no seguras.")
            archive.extractall(destination)
    finally:
        try:
            part.unlink()
        except FileNotFoundError:
            pass

    _flatten_single_dir(destination)
    _ensure_executable(destination)
    return inspect_model_dir(destination)


class ModelDownloadJob:
    """Background download of the upscale model package."""

    def __init__(self, dest: Path):
        self.dest = dest
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.status = "pending"
        self.done = 0
        self.total = 0
        self.error: str | None = None
        self.result: dict[str, Any] | None = None
        self.started_at = time.time()
        self.finished_at: float | None = None

    def start(self) -> None:
        thread = threading.Thread(
            target=self.run, name="cbx2-upscale-download", daemon=True
        )
        self.thread = thread
        thread.start()

    def request_cancel(self) -> None:
        self.cancel_event.set()

    def _progress(self, done: int, total: int) -> None:
        with self.lock:
            self.done = done
            self.total = total

    def run(self) -> None:
        with self.lock:
            self.status = "downloading"
        try:
            result = download_release(
                self.dest, progress=self._progress, cancel=self.cancel_event
            )
            with self.lock:
                self.result = result
                self.status = "completed" if result["ok"] else "failed"
                self.error = None if result["ok"] else result.get("error")
        except UpscaleCancelled:
            with self.lock:
                self.status = "cancelled"
        except Exception as exc:  # noqa: BLE001 - surface the reason in the UI
            with self.lock:
                self.status = "failed"
                self.error = str(exc) or exc.__class__.__name__
        finally:
            with self.lock:
                self.finished_at = time.time()

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "status": self.status,
                "dest": str(self.dest),
                "done": self.done,
                "total": self.total,
                "percent": round((self.done / self.total) * 100, 1)
                if self.total
                else None,
                "error": self.error,
                "model": self.result,
                "canCancel": self.status in {"pending", "downloading"},
                "startedAt": self.started_at,
                "finishedAt": self.finished_at,
            }


# ---------------------------------------------------------------------------
# Blend pipeline
# ---------------------------------------------------------------------------


@dataclass
class UpscaleConfig:
    model_name: str = DEFAULT_MODEL
    scale: float = 2.0
    blend: float = 0.3
    sharpen: bool = True
    format: str = "avif"
    quality: int = 60
    overwrite: bool = False
    in_place: bool = False

    def normalized(self) -> "UpscaleConfig":
        fmt = self.format.lower().strip()
        if fmt not in OUTPUT_FORMATS:
            raise UpscaleError(f"Formato de salida no soportado: {self.format}")
        scale = float(self.scale)
        if not 1.0 <= scale <= NATIVE_SCALE:
            raise UpscaleError("La escala debe estar entre 1.0 y 2.0.")
        blend = float(self.blend)
        if not 0.0 <= blend <= 1.0:
            raise UpscaleError("El porcentaje de IA debe estar entre 0 y 1.")
        quality = int(self.quality)
        if not 1 <= quality <= 100:
            raise UpscaleError("La calidad debe estar entre 1 y 100.")
        return UpscaleConfig(
            model_name=self.model_name,
            scale=scale,
            blend=blend,
            sharpen=bool(self.sharpen),
            format=fmt,
            quality=quality,
            overwrite=bool(self.overwrite),
            in_place=bool(self.in_place),
        )


def upscale_output_path(path: Path, in_place: bool) -> Path:
    is_zip = path.suffix.lower() in {".cbz", ".zip"}
    if in_place:
        return path if is_zip else path.with_suffix(".cbz")
    if not is_zip:
        return path.with_suffix(".cbz")
    return path.with_name(path.stem + ".upscaled.cbz")


def _encode(image: Image.Image, fmt: str, quality: int) -> tuple[bytes, str]:
    buffer = io.BytesIO()
    fmt = fmt.lower()
    if fmt == "avif":
        try:
            image.save(buffer, format="AVIF", quality=quality, speed=6)
        except TypeError:
            image.save(buffer, format="AVIF", quality=quality)
        return buffer.getvalue(), "avif"
    if fmt == "webp":
        image.save(buffer, format="WEBP", quality=quality, method=4)
        return buffer.getvalue(), "webp"
    image.save(
        buffer,
        format="JPEG",
        quality=quality,
        subsampling=0,
        optimize=True,
    )
    return buffer.getvalue(), "jpg"


def _blend_images(
    original: Image.Image,
    ai: Image.Image,
    config: UpscaleConfig,
) -> Image.Image:
    width, height = original.size
    target_native = (max(1, width * NATIVE_SCALE), max(1, height * NATIVE_SCALE))

    ai = ai.convert("RGB")
    if ai.size != target_native:
        ai = ai.resize(target_native, Image.Resampling.LANCZOS)

    lanczos = original.convert("RGB").resize(target_native, Image.Resampling.LANCZOS)
    if config.sharpen:
        lanczos = lanczos.filter(
            ImageFilter.UnsharpMask(radius=1.0, percent=70, threshold=3)
        )

    if config.blend <= 0:
        blended = lanczos
    elif config.blend >= 1:
        blended = ai
    else:
        blended = Image.blend(lanczos, ai, config.blend)

    if abs(config.scale - NATIVE_SCALE) > 1e-6:
        target = (
            max(1, round(width * config.scale)),
            max(1, round(height * config.scale)),
        )
        blended = blended.resize(target, Image.Resampling.LANCZOS)
    return blended


def _run_ai(
    binary: Path,
    models_dir: Path,
    model_name: str,
    input_dir: Path,
    output_dir: Path,
    cancel: threading.Event | None,
) -> None:
    command = [
        str(binary),
        "-i",
        str(input_dir),
        "-o",
        str(output_dir),
        "-n",
        model_name,
        "-s",
        str(NATIVE_SCALE),
        "-m",
        str(models_dir),
        "-f",
        "png",
        "-j",
        "2:2:2",
    ]
    try:
        process = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=60 * 60,
        )
    except FileNotFoundError as exc:
        raise UpscaleError(
            f"No se pudo ejecutar el modelo: {binary}"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise UpscaleError("El modelo tardó demasiado en procesar el cómic.") from exc
    if cancel is not None and cancel.is_set():
        raise UpscaleCancelled()
    if process.returncode != 0:
        detail = (process.stderr or process.stdout or "").strip().splitlines()
        tail = " / ".join(detail[-3:]) if detail else "sin detalles"
        raise UpscaleError(
            "El modelo de reescalado falló. Comprueba que la GPU/Vulkan "
            f"funciona. Detalle: {tail}"
        )


def upscale_comic(
    path: Path,
    output: Path,
    config: UpscaleConfig,
    model: dict[str, Any],
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> int:
    """Upscale one comic and write a CBZ. Returns the number of pages."""
    if output.exists() and output != path and not config.overwrite:
        raise FileExistsError(
            f"Ya existe {output.name}; activa «Sobrescribir» para reemplazarlo."
        )
    if not model.get("ok"):
        raise UpscaleError(model.get("error") or "El modelo no está disponible.")
    if config.model_name not in model.get("blendModels", []):
        raise UpscaleError(
            f"El modelo «{config.model_name}» no tiene escala 2x nativa."
        )

    binary = Path(model["binary"])
    models_dir = Path(model["modelsDir"])
    output.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=".cbx2-upscale-", suffix=".tmp", dir=str(output.parent)
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        with tempfile.TemporaryDirectory(prefix="cbx2-upscale-") as work:
            work_dir = Path(work)
            input_dir = work_dir / "in"
            ai_dir = work_dir / "ai"
            input_dir.mkdir()
            ai_dir.mkdir()

            with ComicArchive(path) as archive:
                pages = archive.page_names()
                if not pages:
                    raise UpscaleError(f"No se encontraron páginas en {path.name}")

                infos = archive.infos()
                info_by_name = {
                    archive.info_name(info): info
                    for info in infos
                    if not archive.info_is_dir(info)
                }

                # 1) Extract every page in comic page order.
                stems: list[str] = []
                for index, name in enumerate(pages, start=1):
                    payload = archive.read(info_by_name[name])
                    suffix = Path(name).suffix.lower()
                    stem = f"{index:04d}"
                    stems.append(stem)
                    if suffix in IMAGE_EXTENSIONS_AI:
                        (input_dir / f"{stem}{suffix}").write_bytes(payload)
                    else:
                        with Image.open(io.BytesIO(payload)) as image:
                            image.convert("RGB").save(
                                input_dir / f"{stem}.png", format="PNG"
                            )

                if cancel is not None and cancel.is_set():
                    raise UpscaleCancelled()

                # 2) One model pass over the whole page folder (native 2x).
                _run_ai(
                    binary,
                    models_dir,
                    config.model_name,
                    input_dir,
                    ai_dir,
                    cancel,
                )

                ai_files = {
                    Path(item).stem: Path(item) for item in ai_dir.glob("*.png")
                }
                missing = [stem for stem in stems if stem not in ai_files]
                if missing:
                    raise UpscaleError(
                        "El modelo no generó todas las páginas "
                        f"({len(missing)} de {len(stems)})."
                    )

                # 3) Map existing CBXY documents to their page index.
                page_lookup = {normalize_path(name): name for name in pages}
                index_by_page = {name: i for i, name in enumerate(pages, start=1)}
                metadata: dict[int, dict[str, Any]] = {}
                for info in infos:
                    name = archive.info_name(info)
                    if not is_metadata_entry(name):
                        continue
                    try:
                        document = json.loads(archive.read(info).decode("utf-8"))
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        continue
                    page_name = document.get("page")
                    index = None
                    if isinstance(page_name, str):
                        index = index_by_page.get(page_lookup.get(normalize_path(page_name), ""))
                    if index is None:
                        # Fall back to the metadata entry name (cbxy/page-001.json).
                        stem = Path(normalize_path(name)).stem
                        for candidate, candidate_index in index_by_page.items():
                            if Path(candidate).stem == stem:
                                index = candidate_index
                                break
                    if index is not None:
                        metadata[index] = document

                # 4) Blend, resize, encode and rebuild the archive.
                with zipfile.ZipFile(
                    tmp_path, "w", compression=zipfile.ZIP_STORED
                ) as out:
                    for index, name in enumerate(pages, start=1):
                        if cancel is not None and cancel.is_set():
                            raise UpscaleCancelled()
                        original_path = next(input_dir.glob(f"{index:04d}.*"))
                        with Image.open(original_path) as original:
                            original.load()
                            with Image.open(ai_files[f"{index:04d}"]) as ai:
                                blended = _blend_images(original, ai, config)
                                payload, extension = _encode(
                                    blended, config.format, config.quality
                                )
                        new_name = f"page-{index:03d}.{extension}"
                        out.writestr(new_name, payload)

                        document = metadata.get(index)
                        if document is not None:
                            updated = dict(document)
                            updated["page"] = new_name
                            updated["width"] = int(blended.width)
                            updated["height"] = int(blended.height)
                            entry = f"cbxy/page-{index:03d}.json"
                            out.writestr(
                                zipfile.ZipInfo(entry),
                                json.dumps(
                                    updated, ensure_ascii=False, indent=2
                                ).encode("utf-8"),
                                compress_type=zipfile.ZIP_DEFLATED,
                            )
                        if progress is not None:
                            progress(index, len(pages), name)

                    # Preserve unrelated payloads (ComicInfo.xml, etc.).
                    for info in infos:
                        name = archive.info_name(info)
                        if archive.info_is_dir(info):
                            continue
                        if is_image_entry(name) or is_metadata_entry(name):
                            continue
                        out.writestr(name, archive.read(info))

        try:
            mode = (path.stat().st_mode & 0o777) if output == path else 0o644
            os.chmod(tmp_path, mode)
        except OSError:
            pass
        os.replace(tmp_path, output)
        return len(pages)
    except BaseException:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        raise


class UpscaleJob:
    """Run blend upscaling over every comic of a folder in a background thread."""

    def __init__(
        self,
        job_id: str,
        folder: Path,
        comics: Sequence[Path],
        *,
        config: UpscaleConfig,
        model: dict[str, Any],
    ):
        self.id = job_id
        self.folder = folder
        self.config = config
        self.model = model
        self.lock = threading.RLock()
        self.cancel_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.status = "running"
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.error: str | None = None
        self.current: str | None = None
        self.current_page = 0
        self.current_pages = 0
        self.items: list[dict[str, Any]] = [
            {
                "name": comic.name,
                "path": str(comic),
                "output": str(upscale_output_path(comic, config.in_place)),
                "status": "pending",
                "pages": 0,
                "error": None,
            }
            for comic in comics
        ]

    @property
    def is_running(self) -> bool:
        with self.lock:
            return self.status in {"running", "cancelling"}

    def start(self) -> None:
        thread = threading.Thread(
            target=self.run, name=f"cbx2-upscale-{self.id}", daemon=True
        )
        self.thread = thread
        thread.start()

    def request_cancel(self) -> None:
        self.cancel_event.set()
        with self.lock:
            if self.status == "running":
                self.status = "cancelling"

    def run(self) -> None:
        try:
            for item in self.items:
                if self.cancel_event.is_set():
                    break
                path = Path(item["path"])
                output = Path(item["output"])
                with self.lock:
                    item["status"] = "running"
                    self.current = item["name"]
                    self.current_page = 0
                    self.current_pages = 0
                try:
                    def _progress(page: int, total: int, _name: str) -> None:
                        with self.lock:
                            self.current_page = page
                            self.current_pages = total

                    pages = upscale_comic(
                        path,
                        output,
                        self.config,
                        self.model,
                        cancel=self.cancel_event,
                        progress=_progress,
                    )
                    with self.lock:
                        item["status"] = "success"
                        item["pages"] = pages
                except UpscaleCancelled:
                    with self.lock:
                        item["status"] = "cancelled"
                    break
                except Exception as exc:  # noqa: BLE001 - keep the batch going
                    with self.lock:
                        item["status"] = "error"
                        item["error"] = str(exc) or exc.__class__.__name__
        except Exception as exc:  # defensive: environment/model failure
            with self.lock:
                self.status = "failed"
                self.error = str(exc) or exc.__class__.__name__
        finally:
            with self.lock:
                self.current = None
                self.current_page = 0
                self.finished_at = time.time()
                if self.status not in {"failed", "cancelling", "cancelled"}:
                    self.status = "completed"
                elif self.status == "cancelling":
                    self.status = "cancelled"

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            successes = sum(1 for item in self.items if item["status"] == "success")
            failures = sum(1 for item in self.items if item["status"] == "error")
            finished = successes + failures
            return {
                "id": self.id,
                "folder": str(self.folder),
                "status": self.status,
                "config": {
                    "modelName": self.config.model_name,
                    "scale": self.config.scale,
                    "blend": self.config.blend,
                    "sharpen": self.config.sharpen,
                    "format": self.config.format,
                    "quality": self.config.quality,
                    "inPlace": self.config.in_place,
                    "overwrite": self.config.overwrite,
                },
                "modelDir": self.model.get("path"),
                "startedAt": self.started_at,
                "finishedAt": self.finished_at,
                "current": self.current,
                "currentPage": self.current_page,
                "currentPages": self.current_pages,
                "error": self.error,
                "total": len(self.items),
                "finished": finished,
                "success": successes,
                "failed": failures,
                "pages": sum(int(item["pages"]) for item in self.items),
                "items": [dict(item) for item in self.items],
                "canCancel": self.status in {"running", "cancelling"},
            }
