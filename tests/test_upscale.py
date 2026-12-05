"""Tests for the blend upscaling module (no GPU/model execution)."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from cbx2_upscale import (
    UpscaleConfig,
    UpscaleError,
    _model_scales,
    detect_gpu,
    inspect_model_dir,
    upscale_comic,
    upscale_output_path,
)


def make_model_dir(root: Path, *, include_2x: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    binary = root / "realesrgan-ncnn-vulkan"
    binary.write_bytes(b"#!/bin/sh\n")
    binary.chmod(0o755)
    models = root / "models"
    models.mkdir()
    if include_2x:
        (models / "realesr-animevideov3-x2.param").write_text("param")
        (models / "realesr-animevideov3-x2.bin").write_bytes(b"bin")
    (models / "realesrgan-x4plus.param").write_text("param")
    (models / "realesrgan-x4plus.bin").write_bytes(b"bin")
    return root


def make_comic(path: Path, size: tuple[int, int] = (120, 180)) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for index in (1, 2):
            image = Image.new("RGB", size, (210, 200, 170))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=90)
            archive.writestr(f"00{index}.jpg", buffer.getvalue())
            archive.writestr(
                f"cbxy/00{index}.json",
                json.dumps(
                    {
                        "page": f"00{index}.jpg",
                        "width": size[0],
                        "height": size[1],
                        "panels": [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.4}],
                    }
                ),
            )


def fake_run_ai(binary, models_dir, model_name, input_dir, output_dir, cancel):
    """Emulate the model at 2x by resizing each input with Lanczos."""
    for source in sorted(Path(input_dir).iterdir()):
        with Image.open(source) as image:
            image = image.convert("RGB")
            image = image.resize(
                (image.width * 2, image.height * 2), Image.Resampling.LANCZOS
            )
            image.save(Path(output_dir) / f"{source.stem}.png", format="PNG")


class PillowLimitsTest(unittest.TestCase):
    def test_limit_covers_two_times_upscaled_pages(self) -> None:
        # A 5000x7000 page becomes 10000x14000 (140 MP) after the native 2x
        # pass, well above Pillow's default 89 MP warning threshold.
        self.assertGreaterEqual(Image.MAX_IMAGE_PIXELS or 0, 140_000_000)


class ModelDiscoveryTest(unittest.TestCase):
    def test_finds_native_2x_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_model_dir(Path(tmp) / "upscale")
            info = inspect_model_dir(root)
            self.assertTrue(info["ok"])
            self.assertEqual(info["blendModels"], ["realesr-animevideov3"])
            self.assertEqual(info["defaultModel"], "realesr-animevideov3")
            self.assertEqual(
                {model["name"] for model in info["models"]},
                {"realesr-animevideov3", "realesrgan-x4plus"},
            )

    def test_models_without_2x_are_not_blendable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_model_dir(Path(tmp) / "upscale", include_2x=False)
            info = inspect_model_dir(root)
            self.assertFalse(info["ok"])
            self.assertEqual(info["blendModels"], [])
            self.assertIn("2x", info["error"])

    def test_model_scales_grouping(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = make_model_dir(Path(tmp) / "upscale")
            scales = _model_scales(root / "models")
            self.assertEqual(scales["realesr-animevideov3"], [2])
            self.assertEqual(scales["realesrgan-x4plus"], [4])


class GpuProbeTest(unittest.TestCase):
    def test_detect_gpu_parses_adapter_from_verbose_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "realesrgan-ncnn-vulkan"
            binary.write_bytes(b"#!/bin/sh\n")
            output = (
                "[0 AMD Radeon RX 6800 (RADV NAVI21)]  queueC=1[4]\n"
                "[0 AMD Radeon RX 6800 (RADV NAVI21)]  fp16-p/s/a=1/1/1\n"
                "[1 Intel(R) UHD Graphics (Intel)]  queueC=0[1]\n"
            )
            fake = SimpleNamespace(stdout="", stderr=output, returncode=0)
            with patch("cbx2_upscale.subprocess.run", return_value=fake) as run:
                info = detect_gpu(binary, Path(tmp) / "models")

            self.assertTrue(info["ok"])
            self.assertEqual(info["adapter"], "AMD Radeon RX 6800 (RADV NAVI21)")
            self.assertEqual([device["id"] for device in info["devices"]], [0, 1])
            self.assertIn("-v", run.call_args.args[0])

    def test_detect_gpu_reports_missing_vulkan(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "realesrgan-ncnn-vulkan"
            binary.write_bytes(b"#!/bin/sh\n")
            fake = SimpleNamespace(
                stdout="", stderr="vkCreateInstance failed", returncode=1
            )
            with patch("cbx2_upscale.subprocess.run", return_value=fake):
                info = detect_gpu(binary, Path(tmp) / "models")

            self.assertFalse(info["ok"])
            self.assertIsNone(info["adapter"])
            self.assertIn("Vulkan", info["error"])

    def test_inspect_model_dir_probes_gpu_only_on_demand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            model_dir = make_model_dir(Path(tmp) / "model")
            info = inspect_model_dir(model_dir)
            self.assertIsNone(info["gpu"])

            probed = {
                "ok": True,
                "adapter": "AMD Radeon RX 6800 (RADV NAVI21)",
                "devices": [],
                "error": None,
            }
            with patch("cbx2_upscale.detect_gpu", return_value=probed) as detect:
                info = inspect_model_dir(model_dir, probe_gpu=True)

            self.assertEqual(info["gpu"], probed)
            detect.assert_called_once()


class OutputPathTest(unittest.TestCase):
    def test_cbz_gets_upscaled_suffix(self) -> None:
        self.assertEqual(
            upscale_output_path(Path("/a/comic.cbz"), False),
            Path("/a/comic.upscaled.cbz"),
        )

    def test_in_place_keeps_zip(self) -> None:
        self.assertEqual(
            upscale_output_path(Path("/a/comic.cbz"), True),
            Path("/a/comic.cbz"),
        )

    def test_cbr_in_place_becomes_cbz(self) -> None:
        self.assertEqual(
            upscale_output_path(Path("/a/comic.cbr"), True),
            Path("/a/comic.cbz"),
        )


class ConfigTest(unittest.TestCase):
    def test_rejects_bad_values(self) -> None:
        with self.assertRaises(UpscaleError):
            UpscaleConfig(scale=3).normalized()
        with self.assertRaises(UpscaleError):
            UpscaleConfig(blend=1.5).normalized()
        with self.assertRaises(UpscaleError):
            UpscaleConfig(format="png").normalized()
        with self.assertRaises(UpscaleError):
            UpscaleConfig(quality=0).normalized()

    def test_normalizes(self) -> None:
        config = UpscaleConfig(scale=1.5, blend=0.4, format="WEBP").normalized()
        self.assertEqual(config.scale, 1.5)
        self.assertEqual(config.format, "webp")


class UpscaleComicTest(unittest.TestCase):
    def test_blend_writes_pages_and_updates_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model_dir = make_model_dir(root / "model")
            info = inspect_model_dir(model_dir)
            source = root / "comic.cbz"
            make_comic(source)
            output = root / "comic.upscaled.cbz"
            config = UpscaleConfig(
                model_name="realesr-animevideov3",
                scale=2.0,
                blend=0.3,
                format="avif",
                quality=60,
                overwrite=True,
            ).normalized()

            with patch("cbx2_upscale._run_ai", side_effect=fake_run_ai):
                pages = upscale_comic(source, output, config, info)

            self.assertEqual(pages, 2)
            with zipfile.ZipFile(output) as archive:
                names = archive.namelist()
                self.assertEqual(
                    names,
                    [
                        "page-001.avif",
                        "cbxy/page-001.json",
                        "page-002.avif",
                        "cbxy/page-002.json",
                    ],
                )
                document = json.loads(archive.read("cbxy/page-001.json"))
                self.assertEqual(document["page"], "page-001.avif")
                self.assertEqual(document["width"], 240)
                self.assertEqual(document["height"], 360)
                self.assertEqual(len(document["panels"]), 1)

                payload = archive.read("page-001.avif")
                with Image.open(io.BytesIO(payload)) as image:
                    self.assertEqual(image.size, (240, 360))
                    self.assertEqual(image.format, "AVIF")

    def test_existing_output_requires_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = inspect_model_dir(make_model_dir(root / "model"))
            source = root / "comic.cbz"
            make_comic(source)
            output = root / "comic.upscaled.cbz"
            output.write_bytes(b"exists")
            config = UpscaleConfig(overwrite=False).normalized()
            with self.assertRaises(FileExistsError):
                upscale_comic(source, output, config, info)


if __name__ == "__main__":
    unittest.main()
