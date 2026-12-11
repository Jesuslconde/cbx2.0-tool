"""Tests for the format/size conversion module (no IA)."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from cbx2_convert import (
    ConvertCancelled,
    ConvertConfig,
    ConvertError,
    convert_comic,
    supported_convert_formats,
    _encode_image,
    _target_size,
)


def make_comic(path: Path, size: tuple[int, int] = (400, 600)) -> None:
    with zipfile.ZipFile(path, "w") as archive:
        for index in (1, 2):
            image = Image.new("RGB", size, (40 * index, 120, 220 - 20 * index))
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
        archive.writestr("ComicInfo.xml", "<ComicInfo/>")


def image_bytes(mode: str = "RGBA") -> bytes:
    image = Image.new(mode, (60, 80), (10, 200, 60, 200) if mode == "RGBA" else (10, 200, 60))
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


class TargetSizeTest(unittest.TestCase):
    def test_keeps_size_when_no_limit(self) -> None:
        self.assertEqual((400, 600), _target_size(400, 600, ConvertConfig()))

    def test_fits_inside_bounds_keeping_aspect(self) -> None:
        config = ConvertConfig(max_width=200, max_height=200)
        self.assertEqual((133, 200), _target_size(400, 600, config))

    def test_single_dimension_limit(self) -> None:
        config = ConvertConfig(max_height=300)
        self.assertEqual((200, 300), _target_size(400, 600, config))

    def test_no_upscale_keeps_small_images(self) -> None:
        config = ConvertConfig(max_width=1000, max_height=1000, no_upscale=True)
        self.assertEqual((100, 100), _target_size(100, 100, config))

    def test_upscale_allowed_grows_to_bounds(self) -> None:
        config = ConvertConfig(max_width=100, max_height=100, no_upscale=False)
        self.assertEqual((100, 100), _target_size(50, 50, config))


class ConfigTest(unittest.TestCase):
    def test_defaults(self) -> None:
        config = ConvertConfig().normalized()
        self.assertEqual("jpg", config.format)
        self.assertEqual(90, config.quality)
        self.assertTrue(config.no_upscale)

    def test_quality_clamped(self) -> None:
        self.assertEqual(100, ConvertConfig(format="jpg", quality=200).normalized().quality)
        self.assertEqual(1, ConvertConfig(format="jpg", quality=-5).normalized().quality)

    def test_alias_is_normalized(self) -> None:
        self.assertEqual("webp", ConvertConfig(format="WEBP ").normalized().format)

    def test_unsupported_format_raises(self) -> None:
        with self.assertRaises(ConvertError):
            ConvertConfig(format="bmp").normalized()

    def test_negative_max_raises(self) -> None:
        with self.assertRaises(ConvertError):
            ConvertConfig(max_width=-1).normalized()

    def test_lossless_format_ignores_quality(self) -> None:
        self.assertEqual(100, ConvertConfig(format="png", quality=10).normalized().quality)


class CapabilitiesTest(unittest.TestCase):
    def test_reports_the_five_target_formats(self) -> None:
        formats = supported_convert_formats()
        self.assertEqual(
            {"jpg", "webp", "png", "avif", "jxl"},
            {item["id"] for item in formats},
        )
        for item in formats:
            self.assertTrue(item["label"])
            self.assertIsInstance(item["available"], bool)

    def test_encode_matches_capabilities(self) -> None:
        for item in supported_convert_formats():
            if not item["available"]:
                continue
            payload = _encode_image(
                Image.new("RGB", (8, 8), (10, 20, 30)),
                ConvertConfig(format=item["id"]).normalized(),
            )
            self.assertTrue(payload)
            with Image.open(io.BytesIO(payload)) as opened:
                self.assertEqual((8, 8), opened.size)


class ConvertTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / "source.cbz"
        self.output = Path(self.tmp.name) / "out.cbz"
        make_comic(self.source)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def read_output(self, path: Path) -> dict[str, bytes]:
        with zipfile.ZipFile(path) as archive:
            return {info.filename: archive.read(info) for info in archive.infolist()}

    def test_convert_to_webp_renames_pages_and_keeps_cbxy(self) -> None:
        config = ConvertConfig(format="webp", quality=80)
        self.assertEqual(2, convert_comic(self.source, self.output, config))
        entries = self.read_output(self.output)
        self.assertIn("001.webp", entries)
        self.assertIn("002.webp", entries)
        self.assertNotIn("001.jpg", entries)
        self.assertIn("cbxy/001.json", entries)
        self.assertIn("ComicInfo.xml", entries)
        meta = json.loads(entries["cbxy/001.json"])
        self.assertEqual("001.webp", meta["page"])
        self.assertEqual(
            [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.4}], meta["panels"]
        )

    def test_resize_updates_the_declared_size(self) -> None:
        convert_comic(
            self.source,
            self.output,
            ConvertConfig(format="png", max_width=200, max_height=200),
        )
        entries = self.read_output(self.output)
        meta = json.loads(entries["cbxy/001.json"])
        self.assertEqual(133, meta["width"])
        self.assertEqual(200, meta["height"])
        with Image.open(io.BytesIO(entries["001.png"])) as page:
            self.assertEqual((133, 200), page.size)

    def test_no_upscale_keeps_small_pages(self) -> None:
        convert_comic(
            self.source,
            self.output,
            ConvertConfig(
                format="jpg", max_width=5000, max_height=5000, no_upscale=True
            ),
        )
        entries = self.read_output(self.output)
        meta = json.loads(entries["cbxy/001.json"])
        self.assertEqual(400, meta["width"])
        self.assertEqual(600, meta["height"])

    def test_alpha_pages_survive_png_to_webp(self) -> None:
        source = Path(self.tmp.name) / "alpha.cbz"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("001.png", image_bytes("RGBA"))
        convert_comic(
            source,
            self.output,
            ConvertConfig(format="webp"),
        )
        entries = self.read_output(self.output)
        with Image.open(io.BytesIO(entries["001.webp"])) as page:
            self.assertEqual("RGBA", page.mode)

    def test_existing_output_is_replaced(self) -> None:
        convert_comic(self.source, self.output, ConvertConfig(format="webp"))
        first = self.read_output(self.output)["001.webp"]
        convert_comic(self.source, self.output, ConvertConfig(format="png"))
        entries = self.read_output(self.output)
        self.assertNotIn("001.webp", entries)
        self.assertIn("001.png", entries)
        self.assertTrue(entries["001.png"])
        self.assertNotEqual(first, entries.get("001.webp", b""))

    def test_progress_is_reported_per_page(self) -> None:
        seen: list[tuple[int, int]] = []
        convert_comic(
            self.source,
            self.output,
            ConvertConfig(format="jpg"),
            progress=lambda done, total, name: seen.append((done, total)),
        )
        self.assertEqual([(1, 2), (2, 2)], seen)

    def test_cancel_stops_before_writing(self) -> None:
        cancel = type("Event", (), {"is_set": lambda self: True})()
        with self.assertRaises(ConvertCancelled):
            convert_comic(
                self.source, self.output, ConvertConfig(format="jpg"), cancel=cancel
            )
        self.assertFalse(self.output.exists())

    def test_comic_without_images_raises(self) -> None:
        empty = Path(self.tmp.name) / "empty.cbz"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("ComicInfo.xml", "<ComicInfo/>")
        with self.assertRaises(ConvertError):
            convert_comic(empty, self.output, ConvertConfig(format="jpg"))


if __name__ == "__main__":
    unittest.main()
