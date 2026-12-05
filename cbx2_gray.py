"""Conversión de cómics en color a blanco y negro para pantallas e-ink.

La conversión está pensada para lectores electrónicos: se reduce la paleta a
los niveles de gris reales del dispositivo, se limita la resolución a la de su
pantalla y se conserva la nitidez del dibujo. Las páginas se guardan como PNG
(en escala de grises o 1 bit si se eligen 2 niveles) para evitar artefactos de
compresión alrededor de las líneas.

La reducción de tamaño se hace con un promedio de área en espacio lineal
(gamma correcta), que no genera halos ni anillos alrededor de las líneas, y se
recupera un poco de contraste con un ``unsharp`` suave. Es el método que mejor
conserva el trazo de un cómic al reducir resolución.

Los perfiles de dispositivo (Kindle, Kobo, etc.) son de solo lectura. Los
perfiles personalizados se guardan en un JSON del usuario y se pueden crear,
editar y eliminar desde la interfaz.
"""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np
from PIL import Image, ImageFilter

from cbx2_tool import (
    ComicArchive,
    is_image_entry,
    is_metadata_entry,
    normalize_path,
)

# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

PROFILES_ENV = "CBX2_GRAY_PROFILES"
PROFILES_FILE_VERSION = 1
GRAY_LEVELS = (2, 4, 8, 16, 32, 64, 256)
DEFAULT_LEVELS = 16
MAX_DIMENSION = 10000


class GrayError(RuntimeError):
    """A recoverable grayscale conversion error with a user-facing message."""


class GrayCancelled(Exception):
    """Raised internally when a conversion is stopped."""


@dataclass(frozen=True)
class GrayProfile:
    id: str
    name: str
    levels: int = DEFAULT_LEVELS
    max_width: int = 0
    max_height: int = 0
    description: str = ""
    builtin: bool = False

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "levels": self.levels,
            "maxWidth": self.max_width,
            "maxHeight": self.max_height,
            "description": self.description,
            "builtin": self.builtin,
        }


BUILTIN_PROFILES: tuple[GrayProfile, ...] = (
    GrayProfile(
        "kindle-basic",
        "Kindle básico (11.ª gen)",
        max_width=1072,
        max_height=1448,
        description='6" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kindle-paperwhite",
        "Kindle Paperwhite (11.ª gen)",
        max_width=1236,
        max_height=1648,
        description='6,8" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kindle-oasis",
        "Kindle Oasis / Paperwhite (12.ª gen)",
        max_width=1264,
        max_height=1680,
        description='7" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kindle-scribe",
        "Kindle Scribe",
        max_width=1860,
        max_height=2480,
        description='10,2" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kobo-clara",
        "Kobo Clara 2E / BW",
        max_width=1072,
        max_height=1448,
        description='6" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kobo-libra",
        "Kobo Libra 2 / Colour",
        max_width=1264,
        max_height=1680,
        description='7" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kobo-sage",
        "Kobo Sage / Forma",
        max_width=1440,
        max_height=1920,
        description='8" · 300 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "kobo-elipsa",
        "Kobo Elipsa 2E",
        max_width=1404,
        max_height=1872,
        description='10,3" · 227 ppp · 16 niveles',
        builtin=True,
    ),
    GrayProfile(
        "generic-eink",
        "e-ink genérico (sin reducir)",
        max_width=0,
        max_height=0,
        description="16 niveles · mantiene la resolución original",
        builtin=True,
    ),
)

BUILTIN_BY_ID = {profile.id: profile for profile in BUILTIN_PROFILES}


def default_profiles_path() -> Path:
    """Return the JSON file where custom e-ink profiles are stored."""
    override = os.environ.get(PROFILES_ENV)
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        raw_base = os.environ.get("APPDATA")
        base = Path(raw_base) if raw_base else Path.home() / "AppData" / "Roaming"
    else:
        raw_base = os.environ.get("XDG_CONFIG_HOME")
        base = Path(raw_base).expanduser() if raw_base else Path.home() / ".config"
    return base / "cbx2-tool" / "gray-profiles.json"


def _profile_int(value: Any, field: str, *, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        raise GrayError(f"El campo {field} no es válido.")
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise GrayError(f"El campo {field} no es un número.") from exc
    return number


def _normalize_profile(
    data: Any,
    *,
    profile_id: str | None = None,
    builtin: bool = False,
) -> GrayProfile:
    if not isinstance(data, dict):
        raise GrayError("El perfil no es un objeto.")
    name = str(data.get("name") or "").strip()
    if not name:
        raise GrayError("El perfil necesita un nombre.")
    if len(name) > 80:
        raise GrayError("El nombre del perfil es demasiado largo (máximo 80).")
    if profile_id is None:
        raw_id = str(data.get("id") or "").strip()
        profile_id = raw_id or f"custom-{uuid.uuid4().hex[:8]}"
    if not profile_id or len(profile_id) > 64:
        raise GrayError("El identificador del perfil no es válido.")
    if not all(character.isalnum() or character in "-_." for character in profile_id):
        raise GrayError("El identificador del perfil no es válido.")
    levels = _profile_int(data.get("levels"), "levels", default=DEFAULT_LEVELS)
    if not 2 <= levels <= 256:
        raise GrayError("Los niveles de gris deben estar entre 2 y 256.")
    max_width = _profile_int(data.get("maxWidth"), "maxWidth")
    max_height = _profile_int(data.get("maxHeight"), "maxHeight")
    if not 0 <= max_width <= MAX_DIMENSION or not 0 <= max_height <= MAX_DIMENSION:
        raise GrayError(
            f"La resolución debe estar entre 0 y {MAX_DIMENSION} px "
            "(0 significa mantenerla)."
        )
    description = str(data.get("description") or "").strip()
    if len(description) > 200:
        description = description[:200]
    return GrayProfile(
        id=profile_id,
        name=name,
        levels=levels,
        max_width=max_width,
        max_height=max_height,
        description=description,
        builtin=builtin,
    )


class GrayProfileStore:
    """Built-in (read-only) and user-defined e-ink profiles."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path).expanduser() if path is not None else None
        self.lock = threading.RLock()
        self._custom: list[GrayProfile] = []
        self._load()

    # -- persistence -------------------------------------------------------

    def _load(self) -> None:
        if self.path is None:
            return
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError:
            return
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict):
            return
        profiles = data.get("profiles")
        if not isinstance(profiles, list):
            return
        loaded: list[GrayProfile] = []
        for item in profiles:
            if not isinstance(item, dict):
                continue
            raw_id = str(item.get("id") or "").strip()
            if not raw_id or raw_id in BUILTIN_BY_ID:
                continue
            try:
                loaded.append(_normalize_profile(item, profile_id=raw_id))
            except GrayError:
                continue
        self._custom = loaded

    def _save(self) -> None:
        if self.path is None:
            return
        payload = {
            "version": PROFILES_FILE_VERSION,
            "profiles": [
                {
                    "id": profile.id,
                    "name": profile.name,
                    "levels": profile.levels,
                    "maxWidth": profile.max_width,
                    "maxHeight": profile.max_height,
                    "description": profile.description,
                }
                for profile in self._custom
            ],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            tmp_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp_path, self.path)
        except OSError:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise GrayError(
                f"No se pudieron guardar los perfiles en {self.path}."
            )

    # -- queries -----------------------------------------------------------

    def find(self, profile_id: str | None) -> GrayProfile | None:
        if not profile_id:
            return None
        with self.lock:
            builtin = BUILTIN_BY_ID.get(profile_id)
            if builtin is not None:
                return builtin
            for profile in self._custom:
                if profile.id == profile_id:
                    return profile
        return None

    def payload(self) -> dict[str, Any]:
        with self.lock:
            profiles = [*BUILTIN_PROFILES, *self._custom]
            return {
                "profiles": [profile.to_payload() for profile in profiles],
                "customPath": str(self.path) if self.path else None,
            }

    # -- mutations ---------------------------------------------------------

    def save(self, data: Any) -> GrayProfile:
        if not isinstance(data, dict):
            raise GrayError("El perfil no es un objeto.")
        raw_id = data.get("id")
        profile_id = str(raw_id).strip() if isinstance(raw_id, str) else ""
        if profile_id in BUILTIN_BY_ID:
            raise GrayError("Los perfiles integrados no se pueden modificar.")
        with self.lock:
            existing = None
            if profile_id:
                for profile in self._custom:
                    if profile.id == profile_id:
                        existing = profile
                        break
                if existing is None:
                    raise GrayError("El perfil personalizado no existe.")
            profile = _normalize_profile(
                data, profile_id=profile_id or None
            )
            if existing is None:
                if any(item.id == profile.id for item in self._custom):
                    profile = _normalize_profile(
                        {**data, "id": f"custom-{uuid.uuid4().hex[:8]}"}
                    )
                self._custom.append(profile)
            else:
                index = self._custom.index(existing)
                self._custom[index] = profile
            self._custom.sort(key=lambda item: item.name.lower())
            self._save()
            return profile

    def delete(self, profile_id: str) -> bool:
        if profile_id in BUILTIN_BY_ID:
            raise GrayError("Los perfiles integrados no se pueden eliminar.")
        with self.lock:
            before = len(self._custom)
            self._custom = [
                profile for profile in self._custom if profile.id != profile_id
            ]
            if len(self._custom) == before:
                return False
            self._save()
            return True


# ---------------------------------------------------------------------------
# Conversion pipeline
# ---------------------------------------------------------------------------


@dataclass
class GrayConfig:
    levels: int = DEFAULT_LEVELS
    max_width: int = 0
    max_height: int = 0
    overwrite: bool = False
    in_place: bool = False

    def normalized(self) -> "GrayConfig":
        levels = int(self.levels)
        if not 2 <= levels <= 256:
            raise GrayError("Los niveles de gris deben estar entre 2 y 256.")
        max_width = int(self.max_width)
        max_height = int(self.max_height)
        if not 0 <= max_width <= MAX_DIMENSION or not 0 <= max_height <= MAX_DIMENSION:
            raise GrayError(
                f"La resolución debe estar entre 0 y {MAX_DIMENSION} px "
                "(0 significa mantenerla)."
            )
        return GrayConfig(
            levels=levels,
            max_width=max_width,
            max_height=max_height,
            overwrite=bool(self.overwrite),
            in_place=bool(self.in_place),
        )


def target_size(
    size: tuple[int, int], config: GrayConfig
) -> tuple[int, int]:
    """Fit within the configured bounds without ever enlarging the image."""
    width, height = size
    width = max(1, int(width))
    height = max(1, int(height))
    limits: list[float] = []
    if config.max_width > 0:
        limits.append(config.max_width / width)
    if config.max_height > 0:
        limits.append(config.max_height / height)
    if not limits:
        return (width, height)
    scale = min(1.0, *limits)
    if scale >= 1.0:
        return (width, height)
    return (
        max(1, int(width * scale)),
        max(1, int(height * scale)),
    )


def _srgb_to_linear(values: np.ndarray) -> np.ndarray:
    return np.where(
        values <= 0.04045,
        values / 12.92,
        ((values + 0.055) / 1.055) ** 2.4,
    )


def _linear_to_srgb(values: np.ndarray) -> np.ndarray:
    values = np.clip(values, 0.0, 1.0)
    return np.where(
        values <= 0.0031308,
        values * 12.92,
        1.055 * (values ** (1.0 / 2.4)) - 0.055,
    )


def _resize_gray(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """Downscale in linear light with area averaging and a light unsharp mask."""
    if image.size == size:
        return image
    gray = image.convert("L")
    values = np.asarray(gray, dtype=np.float32) / 255.0
    linear = Image.fromarray(_srgb_to_linear(values), mode="F")
    resized = linear.resize(size, Image.Resampling.BOX)
    srgb = _linear_to_srgb(np.asarray(resized, dtype=np.float32))
    result = Image.fromarray(
        np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8), mode="L"
    )
    return result.filter(
        ImageFilter.UnsharpMask(radius=0.8, percent=55, threshold=2)
    )


def quantize_gray(image: Image.Image, levels: int) -> Image.Image:
    """Map a grayscale image to ``levels`` evenly spaced gray values."""
    gray = image.convert("L")
    if levels >= 256:
        return gray
    if levels <= 2:
        return gray.point(lambda value: 255 if value >= 128 else 0, "1")
    step = 255.0 / (levels - 1)
    lookup = [
        min(255, max(0, int(round(round(value / step) * step))))
        for value in range(256)
    ]
    return gray.point(lookup)


def convert_image(image: Image.Image, config: GrayConfig) -> Image.Image:
    """Convert one page to the target grayscale and resolution."""
    gray = image.convert("L")
    size = target_size(gray.size, config)
    if size != gray.size:
        gray = _resize_gray(gray, size)
    return quantize_gray(gray, config.levels)


def _encode_gray(image: Image.Image) -> tuple[bytes, str]:
    buffer = io.BytesIO()
    if image.mode == "1":
        image.save(buffer, format="PNG", optimize=True)
    else:
        image.save(buffer, format="PNG", optimize=True, compress_level=9)
    return buffer.getvalue(), "png"


def gray_output_path(path: Path, in_place: bool) -> Path:
    """Default batch-style output for a grayscale-only conversion."""
    is_zip = path.suffix.lower() in {".cbz", ".zip"}
    if in_place:
        return path if is_zip else path.with_suffix(".cbz")
    if not is_zip:
        return path.with_suffix(".cbz")
    return path.with_name(path.stem + ".eink.cbz")


def _metadata_documents(archive: ComicArchive) -> tuple[list[Any], dict[int, dict[str, Any]]]:
    infos = archive.infos()
    pages = archive.page_names()
    page_lookup = {normalize_path(name): name for name in pages}
    index_by_page = {name: index for index, name in enumerate(pages, start=1)}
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
            index = index_by_page.get(
                page_lookup.get(normalize_path(page_name), "")
            )
        if index is None:
            stem = Path(normalize_path(name)).stem
            for candidate, candidate_index in index_by_page.items():
                if Path(candidate).stem == stem:
                    index = candidate_index
                    break
        if index is not None:
            metadata[index] = document
    return infos, metadata


def gray_comic(
    path: Path,
    output: Path,
    config: GrayConfig,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> int:
    """Convert one comic to e-ink grayscale and write a CBZ.

    Returns the number of converted pages.
    """
    if output.exists() and output != path and not config.overwrite:
        raise FileExistsError(
            f"Ya existe {output.name}; activa «Sobrescribir» para reemplazarlo."
        )
    output.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_name = tempfile.mkstemp(
        prefix=".cbx2-eink-", suffix=".tmp", dir=str(output.parent)
    )
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    try:
        with ComicArchive(path) as archive:
            pages = archive.page_names()
            if not pages:
                raise GrayError(f"No se encontraron páginas en {path.name}")
            infos, metadata = _metadata_documents(archive)
            info_by_name = {
                archive.info_name(info): info
                for info in infos
                if not archive.info_is_dir(info)
            }

            with zipfile.ZipFile(
                tmp_path, "w", compression=zipfile.ZIP_STORED
            ) as out:
                for index, name in enumerate(pages, start=1):
                    if cancel is not None and cancel.is_set():
                        raise GrayCancelled()
                    info = info_by_name.get(name)
                    if info is None:
                        raise GrayError(
                            f"No se encontró la entrada de la página {name}."
                        )
                    try:
                        with Image.open(io.BytesIO(archive.read(info))) as source:
                            source.load()
                            converted = convert_image(source, config)
                    except Exception as exc:  # noqa: BLE001 - report the page
                        raise GrayError(
                            f"No se pudo convertir la página {name}: {exc}"
                        ) from exc

                    payload, extension = _encode_gray(converted)
                    new_name = f"page-{index:03d}.{extension}"
                    out.writestr(new_name, payload)

                    document = metadata.get(index)
                    if document is not None:
                        updated = dict(document)
                        updated["page"] = new_name
                        updated["width"] = int(converted.width)
                        updated["height"] = int(converted.height)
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


class GrayJob:
    """Run e-ink conversion over every comic of a folder in a background thread."""

    def __init__(
        self,
        job_id: str,
        folder: Path,
        comics: Sequence[Path],
        *,
        config: GrayConfig,
    ):
        self.id = job_id
        self.folder = folder
        self.config = config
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
                "output": str(gray_output_path(comic, config.in_place)),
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
            target=self.run, name=f"cbx2-eink-{self.id}", daemon=True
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

                    pages = gray_comic(
                        path,
                        output,
                        self.config,
                        cancel=self.cancel_event,
                        progress=_progress,
                    )
                    with self.lock:
                        item["status"] = "success"
                        item["pages"] = pages
                except GrayCancelled:
                    with self.lock:
                        item["status"] = "cancelled"
                    break
                except Exception as exc:  # noqa: BLE001 - keep the batch going
                    with self.lock:
                        item["status"] = "error"
                        item["error"] = str(exc) or exc.__class__.__name__
        except Exception as exc:  # defensive: environment failure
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
                    "levels": self.config.levels,
                    "maxWidth": self.config.max_width,
                    "maxHeight": self.config.max_height,
                    "inPlace": self.config.in_place,
                    "overwrite": self.config.overwrite,
                },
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
