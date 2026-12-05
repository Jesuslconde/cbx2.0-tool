"""Tests for the e-ink grayscale conversion module."""

from __future__ import annotations

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

from cbx2_gray import (
    BUILTIN_BY_ID,
    GRAY_LEVELS,
    GrayConfig,
    GrayError,
    GrayProfileStore,
    convert_image,
    gray_comic,
    gray_output_path,
    quantize_gray,
    target_size,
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


class TargetSizeTest(unittest.TestCase):
    def test_keeps_size_when_no_limit(self) -> None:
        self.assertEqual((400, 600), target_size((400, 600), GrayConfig()))

    def test_fits_inside_bounds_without_upscaling(self) -> None:
        config = GrayConfig(max_width=200, max_height=300)
        self.assertEqual((200, 300), target_size((400, 600), config))
        self.assertEqual((100, 150), target_size((100, 150), config))

    def test_single_dimension_limit(self) -> None:
        config = GrayConfig(max_height=300)
        self.assertEqual((200, 300), target_size((400, 600), config))


class QuantizeTest(unittest.TestCase):
    def test_two_levels_are_one_bit(self) -> None:
        image = Image.new("L", (4, 1))
        image.putdata([0, 100, 200, 255])
        result = quantize_gray(image, 2)
        self.assertEqual("1", result.mode)
        self.assertEqual([0, 0, 255, 255], list(result.getdata()))

    def test_evenly_spaced_levels(self) -> None:
        image = Image.new("L", (256, 1))
        image.putdata(list(range(256)))
        result = quantize_gray(image, 4)
        values = sorted(set(result.getdata()))
        self.assertEqual([0, 85, 170, 255], values)

    def test_256_levels_keep_every_value(self) -> None:
        image = Image.new("L", (256, 1))
        image.putdata(list(range(256)))
        result = quantize_gray(image, 256)
        self.assertEqual(list(range(256)), list(result.getdata()))

    def test_convert_image_resizes_and_quantizes(self) -> None:
        image = Image.new("RGB", (400, 600), (200, 40, 30))
        result = convert_image(
            image, GrayConfig(levels=4, max_width=100, max_height=150)
        )
        self.assertEqual((100, 150), result.size)
        self.assertEqual("L", result.mode)
        self.assertTrue(set(result.getdata()).issubset({0, 85, 170, 255}))


class GrayOutputPathTest(unittest.TestCase):
    def test_cbz_gets_eink_suffix(self) -> None:
        self.assertEqual(
            Path("/a/comic.eink.cbz"),
            gray_output_path(Path("/a/comic.cbz"), False),
        )

    def test_in_place_keeps_zip_or_becomes_cbz(self) -> None:
        self.assertEqual(
            Path("/a/comic.cbz"), gray_output_path(Path("/a/comic.cbz"), True)
        )
        self.assertEqual(
            Path("/a/comic.cbz"), gray_output_path(Path("/a/comic.cbr"), True)
        )


class GrayComicTest(unittest.TestCase):
    def test_writes_pages_and_updates_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "comic.cbz"
            output = root / "comic.eink.cbz"
            make_comic(source)
            config = GrayConfig(
                levels=4, max_width=200, max_height=300, overwrite=True
            ).normalized()

            pages = gray_comic(source, output, config)

            self.assertEqual(2, pages)
            with zipfile.ZipFile(output) as archive:
                names = archive.namelist()
                self.assertIn("page-001.png", names)
                self.assertIn("page-002.png", names)
                self.assertIn("ComicInfo.xml", names)
                document = json.loads(archive.read("cbxy/page-001.json"))
                self.assertEqual("page-001.png", document["page"])
                self.assertEqual(200, document["width"])
                self.assertEqual(300, document["height"])
                self.assertEqual(1, len(document["panels"]))

                with Image.open(io.BytesIO(archive.read("page-001.png"))) as image:
                    self.assertEqual((200, 300), image.size)
                    self.assertEqual("L", image.mode)
                    self.assertTrue(
                        set(image.getdata()).issubset({0, 85, 170, 255})
                    )

    def test_existing_output_requires_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "comic.cbz"
            output = root / "comic.eink.cbz"
            make_comic(source)
            output.write_bytes(b"exists")
            with self.assertRaises(FileExistsError):
                gray_comic(source, output, GrayConfig())
            gray_comic(source, output, GrayConfig(overwrite=True))
            self.assertTrue(output.is_file())


class GrayConfigTest(unittest.TestCase):
    def test_rejects_bad_values(self) -> None:
        with self.assertRaises(GrayError):
            GrayConfig(levels=1).normalized()
        with self.assertRaises(GrayError):
            GrayConfig(levels=257).normalized()
        with self.assertRaises(GrayError):
            GrayConfig(max_width=-1).normalized()
        with self.assertRaises(GrayError):
            GrayConfig(max_height=10001).normalized()

    def test_normalizes(self) -> None:
        config = GrayConfig(
            levels="16", max_width="100", max_height="0"
        ).normalized()  # type: ignore[arg-type]
        self.assertEqual(16, config.levels)
        self.assertEqual(100, config.max_width)
        self.assertEqual(0, config.max_height)


class GrayProfileStoreTest(unittest.TestCase):
    def test_builtin_profiles_are_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = GrayProfileStore(Path(tmp) / "profiles.json")
            builtin = store.find("kindle-paperwhite")
            self.assertIsNotNone(builtin)
            self.assertTrue(builtin.builtin)
            with self.assertRaises(GrayError):
                store.save(
                    {
                        "id": "kindle-paperwhite",
                        "name": "Editado",
                        "levels": 4,
                    }
                )
            with self.assertRaises(GrayError):
                store.delete("kindle-paperwhite")

    def test_custom_profile_can_be_created_edited_and_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "profiles.json"
            store = GrayProfileStore(path)
            created = store.save(
                {
                    "name": "Mi lector",
                    "levels": 8,
                    "maxWidth": 800,
                    "maxHeight": 1200,
                }
            )
            self.assertFalse(created.builtin)
            self.assertTrue(path.is_file())

            reloaded = GrayProfileStore(path)
            found = reloaded.find(created.id)
            self.assertIsNotNone(found)
            self.assertEqual("Mi lector", found.name)
            self.assertEqual(8, found.levels)
            self.assertEqual(800, found.max_width)

            updated = reloaded.save(
                {
                    "id": created.id,
                    "name": "Mi lector 2",
                    "levels": 16,
                    "maxWidth": 1000,
                    "maxHeight": 0,
                }
            )
            self.assertEqual("Mi lector 2", updated.name)
            self.assertEqual(16, updated.levels)

            self.assertTrue(reloaded.delete(created.id))
            self.assertIsNone(GrayProfileStore(path).find(created.id))

    def test_payload_lists_builtin_and_custom_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = GrayProfileStore(Path(tmp) / "profiles.json")
            store.save({"name": "Mío", "levels": 4})
            payload = store.payload()
            ids = [profile["id"] for profile in payload["profiles"]]
            self.assertIn("kindle-paperwhite", ids)
            self.assertEqual(
                len(BUILTIN_BY_ID) + 1,
                len(payload["profiles"]),
            )
            custom = [profile for profile in payload["profiles"] if not profile["builtin"]]
            self.assertEqual(1, len(custom))
            self.assertEqual("Mío", custom[0]["name"])
            self.assertIn(custom[0]["levels"], GRAY_LEVELS)

    def test_rejects_invalid_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = GrayProfileStore(Path(tmp) / "profiles.json")
            with self.assertRaises(GrayError):
                store.save({"name": "", "levels": 16})
            with self.assertRaises(GrayError):
                store.save({"name": "Mal", "levels": 1})
            with self.assertRaises(GrayError):
                store.save({"name": "Mal", "levels": 16, "maxWidth": -5})


if __name__ == "__main__":
    unittest.main()
