"""Tests for the visual CBXY editor session and helpers."""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from cbx2_editor import (
    EditorApp,
    EditorError,
    EditorRequestHandler,
    EditorSession,
    EditorStateStore,
    _browser_image,
    batch_output_path,
    load_assets,
    normalize_panels,
)
from cbx2_tool import DetectResult, Panel


def image_bytes(size: tuple[int, int] = (400, 600)) -> bytes:
    image = Image.new("RGB", size, (225, 225, 225))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def pdf_bytes(size: tuple[int, int] = (300, 450), pages: int = 1) -> bytes:
    images = [
        Image.new("RGB", size, (60 * index % 255, 120, 200))
        for index in range(pages)
    ]
    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format="PDF",
        save_all=pages > 1,
        append_images=images[1:],
    )
    return buffer.getvalue()


def page_document(name: str, panels: list[dict[str, float]]) -> str:
    return (
        json.dumps(
            {
                "page": name,
                "width": 400,
                "height": 600,
                "panels": panels,
            },
            indent=2,
        )
        + "\n"
    )


class NormalizePanelsTest(unittest.TestCase):
    def test_values_are_clamped_and_rounded(self) -> None:
        self.assertEqual(
            [{"x": 0.9, "y": 0.0, "w": 0.1, "h": 0.2}],
            normalize_panels([{"x": 0.9, "y": -0.1, "w": 0.5, "h": 0.2}]),
        )

    def test_zero_sized_panels_are_dropped(self) -> None:
        self.assertEqual(
            [], normalize_panels([{"x": 0.1, "y": 0.1, "w": 0, "h": 0.2}])
        )

    def test_missing_field_is_rejected(self) -> None:
        with self.assertRaises(EditorError):
            normalize_panels([{"x": 0.1, "y": 0.1, "w": 0.2}])

    def test_not_a_list_is_rejected(self) -> None:
        with self.assertRaises(EditorError):
            normalize_panels({"x": 0.1})


class BrowserImageTest(unittest.TestCase):
    def test_exif_orientation_is_not_applied_or_forwards(self) -> None:
        image = Image.new("RGB", (40, 20), (200, 100, 50))
        exif = Image.Exif()
        exif[0x0112] = 6
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", exif=exif)

        body, content_type = _browser_image(buffer.getvalue(), "oriented.jpg")
        self.assertEqual("image/png", content_type)
        with Image.open(io.BytesIO(body)) as served:
            self.assertEqual((40, 20), served.size)
            self.assertIn(served.getexif().get(0x0112, 1), (1, None))

    def test_plain_png_is_served_as_is(self) -> None:
        image = Image.new("RGB", (20, 40), (10, 20, 30))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        payload = buffer.getvalue()
        body, content_type = _browser_image(payload, "page.png")
        self.assertEqual("image/png", content_type)
        self.assertEqual(payload, body)


class EditorSessionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.comic = self.root / "comic.cbz"
        self.original_page_one = [
            {"x": 0.03, "y": 0.02, "w": 0.42, "h": 0.44}
        ]
        self.original_page_two = [
            {"x": 0.5, "y": 0.5, "w": 0.4, "h": 0.4}
        ]
        with zipfile.ZipFile(self.comic, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("page-001.jpg", image_bytes())
            archive.writestr("page-002.jpg", image_bytes())
            archive.writestr("page-003.jpg", image_bytes())
            archive.writestr(
                "cbxy/page-001.json",
                page_document("page-001.jpg", self.original_page_one),
            )
            archive.writestr(
                "cbxy/page-002.json",
                json.dumps(
                    {
                        "page": "page-002.jpg",
                        "width": 400,
                        "height": 600,
                        "panels": self.original_page_two,
                    },
                    indent=4,
                )
                + "\n",
            )
            archive.writestr("ComicInfo.xml", "<ComicInfo/>")
        self.sessions: list[EditorSession] = []

    def tearDown(self) -> None:
        for session in self.sessions:
            session.close()
        self.tempdir.cleanup()

    def open_session(self, output: Path | None = None) -> EditorSession:
        session = EditorSession(
            self.comic,
            output or (self.root / "edited.cbz"),
            model_path=None,
        )
        self.sessions.append(session)
        return session

    def test_page_metadata_and_image_size_are_loaded(self) -> None:
        session = self.open_session()
        page = session.get_page(0)
        self.assertEqual(400, page["width"])
        self.assertEqual(600, page["height"])
        self.assertEqual(self.original_page_one, page["panels"])
        self.assertTrue(page["hasMetadata"])
        self.assertFalse(page["edited"])
        self.assertEqual(self.original_page_two, session.get_page(1)["panels"])
        self.assertEqual([], session.get_page(2)["panels"])

    def test_pdf_pages_are_rendered_and_exported_as_cbz(self) -> None:
        pdf = self.root / "comic.pdf"
        pdf.write_bytes(pdf_bytes((300, 450), pages=2))
        output = self.root / "from-pdf.cbz"
        session = EditorSession(pdf, output, model_path=None)
        self.sessions.append(session)

        payload = session.session_payload()
        self.assertEqual("comic.pdf", payload["comic"])
        self.assertEqual(2, len(payload["pages"]))
        self.assertEqual("page-001.png", payload["pages"][0]["name"])
        self.assertEqual("page-002.png", payload["pages"][1]["name"])
        self.assertFalse(payload["pages"][0]["hasMetadata"])

        page = session.get_page(0)
        self.assertEqual((600, 900), (page["width"], page["height"]))
        self.assertEqual([], page["panels"])

        panels = [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
        session.update_page(0, panels)
        result = session.save()
        self.assertTrue(result["changed"])
        self.assertTrue(output.is_file())

        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            self.assertIn("page-001.png", names)
            self.assertIn("page-002.png", names)
            document = json.loads(archive.read("cbxy/page-001.json"))
            self.assertTrue(archive.read("page-001.png").startswith(b"\x89PNG"))

        self.assertEqual(panels, document["panels"])
        self.assertEqual("page-001.png", document["page"])
        self.assertEqual("ltr", document["readingDirection"])

        exported = session.get_page(0)
        self.assertEqual((600, 900), (exported["width"], exported["height"]))
        self.assertEqual(panels, exported["panels"])

    def test_rtl_session_writes_rtl_reading_direction(self) -> None:
        output = self.root / "rtl.cbz"
        session = EditorSession(
            self.comic, output, model_path=None, rtl=True
        )
        self.sessions.append(session)
        session.update_page(0, [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
        session.save()
        with zipfile.ZipFile(output) as archive:
            document = json.loads(archive.read("cbxy/page-001.json"))
        self.assertEqual("rtl", document["readingDirection"])

    def test_update_and_save_writes_new_metadata(self) -> None:
        session = self.open_session()
        updated = [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
        page = session.update_page(0, updated)
        self.assertTrue(page["edited"])
        self.assertEqual(updated, page["panels"])

        result = session.save()
        self.assertTrue(result["changed"])
        with zipfile.ZipFile(self.root / "edited.cbz") as archive:
            names = archive.namelist()
            self.assertIn("ComicInfo.xml", names)
            document = json.loads(archive.read("cbxy/page-001.json"))
        self.assertEqual(updated, document["panels"])
        self.assertEqual("page-001.jpg", document["page"])

    def test_untouched_metadata_is_preserved_byte_for_byte(self) -> None:
        session = self.open_session()
        with zipfile.ZipFile(self.comic) as archive:
            original_two = archive.read("cbxy/page-002.json")
        session.update_page(0, [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}])
        session.save()
        with zipfile.ZipFile(self.root / "edited.cbz") as archive:
            self.assertEqual(original_two, archive.read("cbxy/page-002.json"))

    def test_second_save_keeps_previous_pages(self) -> None:
        session = self.open_session()
        session.update_page(0, [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
        session.save()

        session.update_page(1, [{"x": 0.6, "y": 0.6, "w": 0.2, "h": 0.2}])
        session.save()

        with zipfile.ZipFile(self.root / "edited.cbz") as archive:
            page_one = json.loads(archive.read("cbxy/page-001.json"))
            page_two = json.loads(archive.read("cbxy/page-002.json"))
        self.assertEqual(
            [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}], page_one["panels"]
        )
        self.assertEqual(
            [{"x": 0.6, "y": 0.6, "w": 0.2, "h": 0.2}], page_two["panels"]
        )

    def test_page_without_metadata_gets_it_on_save(self) -> None:
        session = self.open_session()
        session.update_page(2, [{"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.6}])
        session.save()
        with zipfile.ZipFile(self.root / "edited.cbz") as archive:
            document = json.loads(archive.read("cbxy/page-003.json"))
        self.assertEqual(
            [{"x": 0.2, "y": 0.2, "w": 0.6, "h": 0.6}], document["panels"]
        )

    def test_reset_discards_draft(self) -> None:
        session = self.open_session()
        session.update_page(0, [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
        self.assertTrue(session.session_payload()["dirty"])
        page = session.reset_page(0)
        self.assertFalse(page["edited"])
        self.assertEqual(self.original_page_one, page["panels"])
        self.assertFalse(session.session_payload()["dirty"])

    def test_in_place_save_reopens_the_archive(self) -> None:
        session = EditorSession(self.comic, self.comic, model_path=None, in_place=True)
        self.sessions.append(session)
        session.update_page(0, [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}])
        result = session.save()
        self.assertTrue(result["changed"])
        with zipfile.ZipFile(self.comic) as archive:
            document = json.loads(archive.read("cbxy/page-001.json"))
        self.assertEqual(
            [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}], document["panels"]
        )
        self.assertEqual(
            [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}],
            session.get_page(0)["panels"],
        )

    def test_save_without_drafts_is_a_noop(self) -> None:
        session = self.open_session()
        result = session.save()
        self.assertFalse(result["changed"])
        self.assertFalse((self.root / "edited.cbz").exists())

    def test_detection_requires_model(self) -> None:
        session = self.open_session()
        self.assertFalse(session.session_payload()["canDetect"])
        with self.assertRaises(EditorError):
            session.detect_page(0)


class EditorStateStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.source = self.root / "comic.cbz"
        self.output = self.root / "comic.edited.cbz"
        self.state_path = self.root / "state" / "editor.json"
        self.original_page_one = [
            {"x": 0.03, "y": 0.02, "w": 0.42, "h": 0.44}
        ]
        with zipfile.ZipFile(self.source, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("page-001.jpg", image_bytes())
            archive.writestr("page-002.jpg", image_bytes())
            archive.writestr(
                "cbxy/page-001.json",
                page_document("page-001.jpg", self.original_page_one),
            )
        self.sessions: list[EditorSession] = []

    def tearDown(self) -> None:
        for session in self.sessions:
            session.close()
        self.tempdir.cleanup()

    def open_session(self, output: Path | None = None) -> EditorSession:
        session = EditorSession(
            self.source,
            output or self.output,
            model_path=None,
            state_store=EditorStateStore(self.state_path),
        )
        self.sessions.append(session)
        return session

    def test_unsaved_drafts_and_page_are_restored(self) -> None:
        session = self.open_session()
        panels = [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
        session.update_page(0, panels)
        session.set_page_index(1)
        session.close()
        self.sessions.remove(session)

        restored = self.open_session()
        payload = restored.session_payload()
        self.assertEqual(1, payload["pendingState"]["resume"]["editedPages"])
        self.assertEqual(1, payload["resumePageIndex"])
        self.assertFalse(restored.get_page(0)["edited"])
        self.assertEqual(self.original_page_one, restored.get_page(0)["panels"])

        payload = restored.restore_saved_session()
        self.assertIsNone(payload["pendingState"])
        self.assertTrue(payload["dirty"])
        self.assertTrue(restored.get_page(0)["edited"])
        self.assertEqual(panels, restored.get_page(0)["panels"])

    def test_unresolved_saved_session_survives_close(self) -> None:
        session = self.open_session()
        panels = [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}]
        session.update_page(0, panels)
        session.close()
        self.sessions.remove(session)

        pending = self.open_session()
        self.assertIsNotNone(pending.session_payload()["pendingState"]["resume"])
        pending.close()
        self.sessions.remove(pending)

        reopened = self.open_session()
        payload = reopened.session_payload()
        self.assertEqual(1, payload["pendingState"]["resume"]["editedPages"])

    def test_state_is_ignored_when_archive_changes(self) -> None:
        session = self.open_session()
        session.update_page(0, [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}])
        session.close()
        self.sessions.remove(session)

        future = time.time() + 30
        os.utime(self.source, (future, future))
        restored = self.open_session()
        self.assertIsNone(restored.session_payload()["pendingState"])

    def test_save_remembers_output_and_offers_it_from_original(self) -> None:
        session = self.open_session()
        panels = [{"x": 0.2, "y": 0.2, "w": 0.5, "h": 0.5}]
        session.update_page(0, panels)
        session.set_page_index(1)
        session.save()
        session.close()
        self.sessions.remove(session)
        self.assertTrue(self.output.is_file())

        original = EditorSession(
            self.source,
            self.root / "fallback.cbz",
            model_path=None,
            state_store=EditorStateStore(self.state_path),
        )
        self.sessions.append(original)
        payload = original.session_payload()
        self.assertNotIn("resume", payload["pendingState"])
        self.assertEqual(
            str(self.output.resolve()),
            payload["pendingState"]["savedElsewhere"]["path"],
        )
        self.assertEqual(1, payload["resumePageIndex"])

        saved = EditorSession(
            self.output,
            self.root / "fallback.cbz",
            model_path=None,
            state_store=EditorStateStore(self.state_path),
        )
        self.sessions.append(saved)
        saved_payload = saved.session_payload()
        self.assertIsNone(saved_payload["pendingState"])
        self.assertEqual(str(self.output.resolve()), saved_payload["output"])
        self.assertEqual(1, saved_payload["resumePageIndex"])
        self.assertEqual(panels, saved.get_page(0)["panels"])

        saved.update_page(0, [{"x": 0.15, "y": 0.15, "w": 0.4, "h": 0.4}])
        saved.save()
        self.assertFalse((self.root / "comic.edited.edited.cbz").exists())
        with zipfile.ZipFile(self.output) as archive:
            document = json.loads(archive.read("cbxy/page-001.json"))
        self.assertEqual(
            [{"x": 0.15, "y": 0.15, "w": 0.4, "h": 0.4}], document["panels"]
        )

    def test_app_reopens_saved_output_without_double_suffix(self) -> None:
        app = EditorApp(
            self.source,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            app.require_session().update_page(
                0, [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3}]
            )
            result = app.save()
        finally:
            app.close()
        saved = Path(result["output"])
        self.assertEqual("comic.edited.cbz", saved.name)
        self.assertTrue(saved.is_file())

        reopened = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = reopened.open_comic(str(saved))
            self.assertIsNone(payload["pendingState"])
            self.assertEqual(str(saved.resolve()), payload["output"])
            self.assertFalse((self.root / "comic.edited.edited.cbz").exists())
        finally:
            reopened.close()

        original = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = original.open_comic(str(self.source))
            self.assertEqual(
                str(saved.resolve()),
                payload["pendingState"]["savedElsewhere"]["path"],
            )
        finally:
            original.close()

    def test_app_continue_with_original_clears_the_offer(self) -> None:
        app = EditorApp(
            self.source,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            app.require_session().update_page(
                0, [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3}]
            )
            app.save()
        finally:
            app.close()

        opened = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = opened.open_comic(str(self.source))
            self.assertIn("savedElsewhere", payload["pendingState"])
            payload = opened.continue_with_original()
            self.assertIsNone(payload["pendingState"])
        finally:
            opened.close()

        reopened = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = reopened.open_comic(str(self.source))
            self.assertIsNone(payload["pendingState"])
        finally:
            reopened.close()

    def test_app_restore_and_discard_saved_sessions(self) -> None:
        app = EditorApp(
            self.source,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        panels = [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.3}]
        app.require_session().update_page(0, panels)
        app.require_session().set_page_index(1)
        app.close()

        restored_app = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = restored_app.open_comic(str(self.source))
            self.assertIsNotNone(payload["pendingState"]["resume"])
            payload = restored_app.restore_saved_session()
            self.assertIsNone(payload["pendingState"])
            self.assertTrue(payload["dirty"])
            self.assertEqual(
                panels, restored_app.require_session().get_page(0)["panels"]
            )
        finally:
            restored_app.close()

        discard_app = EditorApp(
            None,
            None,
            model_path=None,
            editor_state_path=self.state_path,
        )
        try:
            payload = discard_app.open_comic(str(self.source))
            self.assertIsNotNone(payload["pendingState"]["resume"])
            payload = discard_app.discard_saved_session()
            self.assertIsNone(payload["pendingState"])
            self.assertFalse(payload["dirty"])
            self.assertIsNone(
                EditorStateStore(self.state_path).get_entry(self.source)
            )
        finally:
            discard_app.close()


class EditorAppTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.comic_one = self.root / "one.cbz"
        self.comic_two = self.root / "two.cbz"
        self.build_comic(self.comic_one, "one-page.jpg")
        self.build_comic(self.comic_two, "two-page.jpg")
        self.apps: list[EditorApp] = []

    def tearDown(self) -> None:
        for app in self.apps:
            app.close()
        self.tempdir.cleanup()

    def build_comic(self, path: Path, page_name: str) -> None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(page_name, image_bytes())
            archive.writestr(
                f"cbxy/{Path(page_name).stem}.json",
                page_document(
                    page_name, [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}]
                ),
            )

    def make_app(self) -> EditorApp:
        app = EditorApp(None, None, model_path=None)
        self.apps.append(app)
        return app

    def test_empty_app_has_no_comic(self) -> None:
        payload = self.make_app().session_payload()
        self.assertIsNone(payload["comic"])
        self.assertEqual([], payload["pages"])
        self.assertFalse(payload["dirty"])

    def test_open_comic_from_browser(self) -> None:
        app = self.make_app()
        payload = app.open_comic(str(self.comic_one))
        self.assertEqual("one.cbz", payload["comic"])
        self.assertEqual(1, len(payload["pages"]))
        self.assertEqual(
            "one.edited.cbz", Path(payload["output"]).name
        )
        page = app.require_session().get_page(0)
        self.assertEqual([{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}], page["panels"])

    def test_gray_session_converts_open_comic_and_keeps_panels(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        panels = [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}]

        payload = app.gray_session(levels=4, max_width=200, max_height=300)

        output = Path(payload["output"])
        self.assertTrue(output.is_file())
        with zipfile.ZipFile(output) as archive:
            self.assertIn("page-001.png", archive.namelist())
            document = json.loads(archive.read("cbxy/page-001.json"))
            with Image.open(io.BytesIO(archive.read("page-001.png"))) as image:
                self.assertEqual((200, 300), image.size)
                self.assertTrue(
                    set(image.getdata()).issubset({0, 85, 170, 255})
                )
        self.assertEqual((200, 300), (document["width"], document["height"]))
        self.assertEqual("page-001.png", document["page"])
        self.assertEqual(panels, document["panels"])
        page = app.require_session().get_page(0)
        self.assertEqual((200, 300), (page["width"], page["height"]))
        self.assertEqual(panels, page["panels"])

    def test_gray_profiles_are_managed_by_the_app(self) -> None:
        profiles_path = self.root / "gray-profiles.json"
        app = EditorApp(
            None, None, model_path=None, gray_profiles_path=profiles_path
        )
        self.apps.append(app)

        payload = app.gray_profiles_payload()
        self.assertTrue(
            any(profile["id"] == "kindle-paperwhite" for profile in payload["profiles"])
        )

        with self.assertRaises(EditorError) as context:
            app.save_gray_profile(
                {
                    "id": "kindle-paperwhite",
                    "name": "Modificado",
                    "levels": 4,
                }
            )
        self.assertEqual(422, context.exception.status)

        result = app.save_gray_profile(
            {
                "name": "Mi lector",
                "levels": 8,
                "maxWidth": 800,
                "maxHeight": 1200,
            }
        )
        saved = result["saved"]
        self.assertFalse(saved["builtin"])
        self.assertTrue(profiles_path.is_file())
        with self.assertRaises(EditorError) as context:
            app.delete_gray_profile("kindle-paperwhite")
        self.assertEqual(422, context.exception.status)
        self.assertTrue(app.delete_gray_profile(saved["id"])["profiles"])
        self.assertFalse(
            any(
                profile["id"] == saved["id"]
                for profile in app.gray_profiles_payload()["profiles"]
            )
        )

    def test_batch_accepts_gray_options(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        app = EditorApp(None, None, model_path=model)
        self.apps.append(app)

        with patch("cbx2_editor.MangaPanelDetector"), patch(
            "cbx2_editor.gray_comic", return_value=1
        ) as gray, patch("cbx2_editor.process_comic", return_value=1):
            started = app.start_batch(
                str(self.root),
                gray={
                    "enabled": True,
                    "levels": 8,
                    "maxWidth": 800,
                    "maxHeight": 1200,
                },
            )
            self.assertEqual(
                {"levels": 8, "maxWidth": 800, "maxHeight": 1200},
                started["gray"],
            )
            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "completed":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not finish")

        self.assertEqual(2, gray.call_count)
        self.assertEqual(2, snapshot["success"])

    def test_batch_converts_without_detection(self) -> None:
        app = EditorApp(
            None, None, model_path=None, batch_state_path=self.root / "state/batch.json"
        )
        self.apps.append(app)

        with patch("cbx2_editor.process_comic") as process, patch(
            "cbx2_editor.MangaPanelDetector"
        ) as detector:
            started = app.start_batch(
                str(self.root),
                detect=False,
                convert={"enabled": True, "format": "webp", "quality": 80},
            )
            self.assertEqual(2, started["total"])

            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "completed":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not finish")

        self.assertEqual("completed", snapshot["status"])
        self.assertEqual(2, snapshot["success"])
        self.assertFalse(detector.called)
        self.assertFalse(process.called)
        for comic, page in (
            ("one.cbxy.cbz", "one-page"),
            ("two.cbxy.cbz", "two-page"),
        ):
            with zipfile.ZipFile(self.root / comic) as archive:
                entries = archive.namelist()
                document = json.loads(archive.read(f"cbxy/{page}.json"))
            self.assertIn(f"{page}.webp", entries)
            self.assertNotIn(f"{page}.jpg", entries)
            self.assertIn(f"cbxy/{page}.json", entries)
            self.assertEqual(f"{page}.webp", document["page"])

    def test_convert_only_batch_survives_a_pause(self) -> None:
        state_path = self.root / "state" / "batch.json"
        app = EditorApp(None, None, model_path=None, batch_state_path=state_path)
        self.apps.append(app)

        started = threading.Event()
        release = threading.Event()

        def fake_convert(*args, **kwargs) -> int:
            started.set()
            release.wait(timeout=5)
            return 1

        with patch("cbx2_editor.convert_comic", side_effect=fake_convert):
            job = app.start_batch(
                str(self.root),
                detect=False,
                convert={"enabled": True, "format": "webp", "maxWidth": 600},
            )
            self.assertTrue(started.wait(timeout=2))
            paused = app.stop_batch(job["id"])["job"]
            self.assertEqual("pausing", paused["status"])
            release.set()

            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "paused":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not pause")

        self.assertEqual(False, snapshot["detect"])
        self.assertEqual(
            {"format": "webp", "quality": 90, "maxWidth": 600, "maxHeight": 0, "noUpscale": True},
            snapshot["convert"],
        )
        self.assertTrue(snapshot["canResume"])

        restored = EditorApp(
            None, None, model_path=None, batch_state_path=state_path
        )
        self.apps.append(restored)
        resumed = restored.batch_status()["job"]
        self.assertEqual("paused", resumed["status"])
        self.assertEqual(False, resumed["detect"])
        self.assertEqual("webp", resumed["convert"]["format"])

    def test_batch_requires_at_least_one_operation(self) -> None:
        app = self.make_app()
        with self.assertRaises(EditorError) as context:
            app.start_batch(str(self.root), detect=False)
        self.assertEqual(400, context.exception.status)

    def test_batch_rejects_unavailable_convert_format(self) -> None:
        app = self.make_app()
        with self.assertRaises(EditorError) as context:
            app.start_batch(
                str(self.root),
                detect=False,
                convert={"enabled": True, "format": "bmp"},
            )
        self.assertEqual(422, context.exception.status)

    def test_upscale_session_can_skip_detection(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        output = Path(app.session_payload()["output"])
        model = {
            "ok": True,
            "path": str(self.root),
            "binary": "/bin/false",
            "modelsDir": str(self.root),
            "models": [],
            "blendModels": ["fake"],
            "defaultModel": "fake",
        }

        def fake_upscale(source, target, config, info, **kwargs):
            shutil.copyfile(source, target)
            return 1

        with patch(
            "cbx2_editor.inspect_model_dir", return_value=model
        ), patch("cbx2_editor.upscale_comic", side_effect=fake_upscale):
            payload = app.upscale_session(model_name="fake", detect=False)

        self.assertTrue(output.is_file())
        self.assertEqual("idle", payload["detection"]["state"])
        self.assertTrue(payload["pages"][0]["hasMetadata"])

    def test_pdf_is_listed_and_opened_as_cbz(self) -> None:
        pdf = self.root / "manga.pdf"
        pdf.write_bytes(pdf_bytes(pages=1))
        app = self.make_app()

        payload = app.browse(str(self.root), mode="open")
        names = [entry["name"] for entry in payload["entries"]]
        self.assertIn("manga.pdf", names)

        opened = app.open_comic(str(pdf))
        self.assertEqual("manga.pdf", opened["comic"])
        self.assertEqual(1, len(opened["pages"]))
        self.assertEqual("page-001.png", opened["pages"][0]["name"])
        self.assertEqual("manga.edited.cbz", Path(opened["output"]).name)

        page = app.require_session().get_page(0)
        self.assertEqual((600, 900), (page["width"], page["height"]))
        self.assertEqual([], page["panels"])

    def test_pdf_in_place_uses_sibling_cbz(self) -> None:
        pdf = self.root / "manga.pdf"
        pdf.write_bytes(pdf_bytes())
        app = EditorApp(pdf, None, in_place=True, model_path=None)
        self.apps.append(app)
        output = Path(app.session_payload()["output"])
        self.assertEqual(self.root / "manga.cbz", output)

    def test_browse_lists_comics_and_directories(self) -> None:
        app = self.make_app()
        (self.root / "subdir").mkdir()
        (self.root / "notes.txt").write_text("not a comic", encoding="utf-8")
        (self.root / ".hidden.cbz").write_bytes(self.comic_one.read_bytes())

        payload = app.browse(str(self.root), mode="open", show_hidden=False)
        names = [entry["name"] for entry in payload["entries"]]
        self.assertEqual(["subdir", "one.cbz", "two.cbz"], names)
        self.assertEqual(str(self.root), payload["path"])
        self.assertEqual(str(self.root.parent), payload["parent"])
        self.assertFalse(payload["truncated"])

        hidden_payload = app.browse(str(self.root), mode="open", show_hidden=True)
        hidden_names = [entry["name"] for entry in hidden_payload["entries"]]
        self.assertIn(".hidden.cbz", hidden_names)

        folder_payload = app.browse(str(self.root), mode="folder")
        folder_names = [entry["name"] for entry in folder_payload["entries"]]
        self.assertEqual(["subdir"], folder_names)

    def test_save_browser_only_lists_cbz_and_zip(self) -> None:
        app = self.make_app()
        (self.root / "archive.cbr").write_bytes(self.comic_one.read_bytes())
        (self.root / "archive.zip").write_bytes(self.comic_one.read_bytes())
        payload = app.browse(str(self.root), mode="save", show_hidden=False)
        names = [entry["name"] for entry in payload["entries"] if entry["type"] == "file"]
        self.assertIn("archive.zip", names)
        self.assertIn("one.cbz", names)
        self.assertNotIn("archive.cbr", names)

    def test_save_as_requires_overwrite_for_existing_file(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        session = app.require_session()
        session.update_page(0, [{"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3}])
        target = self.root / "export.cbz"
        target.write_bytes(b"existing")

        with self.assertRaises(EditorError) as context:
            app.save(str(target), overwrite=False)
        self.assertEqual(409, context.exception.status)
        self.assertTrue(context.exception.details.get("exists"))

        result = app.save(str(target), overwrite=True)
        self.assertTrue(result["changed"])
        with zipfile.ZipFile(target) as archive:
            document = json.loads(archive.read("cbxy/one-page.json"))
        self.assertEqual(
            [{"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3}], document["panels"]
        )

    def test_export_without_changes_writes_a_copy(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        target = self.root / "copy.cbz"
        result = app.save(str(target), force=True)
        self.assertTrue(result["changed"])
        self.assertTrue(target.is_file())
        with zipfile.ZipFile(target) as archive:
            self.assertIn("one-page.jpg", archive.namelist())
            self.assertIn("cbxy/one-page.json", archive.namelist())
        self.assertEqual(target.resolve(), app.require_session().source_path)

    def test_opening_another_comic_switches_session(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        payload = app.open_comic(str(self.comic_two))
        self.assertEqual("two.cbz", payload["comic"])
        self.assertEqual("two-page.jpg", payload["pages"][0]["name"])
        self.assertEqual(
            "two.edited.cbz", Path(payload["output"]).name
        )

    def test_opening_comic_runs_ml_detection_for_pages_without_metadata(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        detect_comic = self.root / "detect.cbz"
        with zipfile.ZipFile(detect_comic, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("detect-page.jpg", image_bytes())
        result = DetectResult(
            [Panel(0.05, 0.05, 0.95, 0.45), Panel(0.05, 0.55, 0.95, 0.95)],
            [],
        )
        with patch("cbx2_editor.MangaPanelDetector") as detector_class:
            detector_class.return_value.detect.return_value = result
            app = EditorApp(detect_comic, None, model_path=model)
            self.apps.append(app)

            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.detection_status()["detection"]
                if snapshot["state"] != "running":
                    break
                time.sleep(0.01)
            else:
                self.fail("automatic detection did not finish")

        self.assertEqual("completed", snapshot["state"])
        self.assertEqual(1, snapshot["total"])
        self.assertEqual(1, snapshot["finished"])
        self.assertEqual(0, snapshot["skipped"])
        payload = app.session_payload()
        self.assertEqual("completed", payload["detection"]["state"])
        self.assertTrue(payload["dirty"])
        self.assertTrue(payload["pages"][0]["edited"])
        self.assertTrue(app.require_session().get_page(0)["panels"])

    def test_opening_comic_with_metadata_skips_ml_detection(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        with patch("cbx2_editor.MangaPanelDetector") as detector_class:
            app = EditorApp(self.comic_one, None, model_path=model)
            self.apps.append(app)
            snapshot = app.detection_status()["detection"]
            detector_class.assert_not_called()

        self.assertEqual("completed", snapshot["state"])
        self.assertEqual(0, snapshot["total"])
        self.assertEqual(1, snapshot["skipped"])
        payload = app.session_payload()
        self.assertFalse(payload["dirty"])
        self.assertFalse(payload["pages"][0]["edited"])
        self.assertEqual(
            [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}],
            app.require_session().get_page(0)["panels"],
        )

    def test_smb_url_resolves_to_existing_gvfs_mount(self) -> None:
        app = self.make_app()
        mount_root = self.root / "gvfs"
        target = (
            mount_root
            / "smb-share:server=omv.local,share=appdata"
            / "grimmory"
            / "bookdrop"
        )
        target.mkdir(parents=True)
        with patch("cbx2_editor._gvfs_root", return_value=mount_root):
            resolved = app._resolve_path(
                "smb://omv.local/appdata/grimmory/bookdrop/"
            )
        self.assertEqual(target.resolve(), resolved)

    def test_export_to_smb_url_writes_into_gvfs_mount(self) -> None:
        app = self.make_app()
        app.open_comic(str(self.comic_one))
        app.require_session().update_page(
            0, [{"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3}]
        )
        mount_root = self.root / "gvfs"
        target_dir = (
            mount_root
            / "smb-share:server=omv.local,share=appdata"
            / "grimmory"
            / "bookdrop"
        )
        target_dir.mkdir(parents=True)
        with patch("cbx2_editor._gvfs_root", return_value=mount_root):
            result = app.save(
                "smb://omv.local/appdata/grimmory/bookdrop/export.cbz",
                force=True,
            )
        self.assertTrue(result["changed"])
        target = target_dir / "export.cbz"
        self.assertTrue(target.is_file())
        with zipfile.ZipFile(target) as archive:
            document = json.loads(archive.read("cbxy/one-page.json"))
        self.assertEqual(
            [{"x": 0.2, "y": 0.2, "w": 0.3, "h": 0.3}], document["panels"]
        )

    def test_file_url_resolves_to_local_path(self) -> None:
        app = self.make_app()
        target = self.root / "export.cbz"
        self.assertEqual(target.resolve(), app._resolve_path(target.as_uri()))

    def test_unsupported_url_scheme_is_rejected(self) -> None:
        app = self.make_app()
        with self.assertRaises(EditorError) as context:
            app._resolve_path("ftp://example.com/export.cbz")
        self.assertEqual(400, context.exception.status)

    def test_batch_output_paths_match_cli(self) -> None:
        self.assertEqual(
            self.root / "comic.cbxy.cbz",
            batch_output_path(self.root / "comic.cbz", False),
        )
        self.assertEqual(
            self.root / "comic.cbz",
            batch_output_path(self.root / "comic.cbz", True),
        )
        self.assertEqual(
            self.root / "comic.cbz",
            batch_output_path(self.root / "comic.cbr", True),
        )

    def test_batch_requires_model(self) -> None:
        app = self.make_app()
        with self.assertRaises(EditorError) as context:
            app.start_batch(str(self.root))
        self.assertEqual(409, context.exception.status)

    def test_batch_rejects_folder_without_comics(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        app = EditorApp(None, None, model_path=model)
        self.apps.append(app)
        empty = self.root / "empty"
        empty.mkdir()
        with self.assertRaises(EditorError) as context:
            app.start_batch(str(empty))
        self.assertEqual(422, context.exception.status)

    def test_batch_runs_detection_in_background(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        app = EditorApp(None, None, model_path=model)
        self.apps.append(app)

        with patch("cbx2_editor.MangaPanelDetector"), patch(
            "cbx2_editor.process_comic", return_value=2
        ) as process:
            started = app.start_batch(str(self.root), in_place=False)
            self.assertEqual(2, started["total"])
            self.assertIn(started["status"], {"running", "completed"})

            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if not snapshot["canCancel"]:
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not finish")

        self.assertEqual("completed", snapshot["status"])
        self.assertEqual(2, snapshot["success"])
        self.assertEqual(4, snapshot["pages"])
        self.assertEqual(2, process.call_count)
        self.assertEqual(
            [
                self.root / "one.cbxy.cbz",
                self.root / "two.cbxy.cbz",
            ],
            [Path(item["output"]) for item in snapshot["items"]],
        )

    def test_batch_can_be_paused_and_resumed(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        state_path = self.root / "state" / "batch.json"
        app = EditorApp(
            None, None, model_path=model, batch_state_path=state_path
        )
        self.apps.append(app)

        started = threading.Event()
        release = threading.Event()
        processed: list[str] = []

        def fake_process(**kwargs):
            processed.append(Path(kwargs["path"]).name)
            started.set()
            release.wait(timeout=5)
            return 1

        with patch("cbx2_editor.MangaPanelDetector"), patch(
            "cbx2_editor.process_comic", side_effect=fake_process
        ):
            job = app.start_batch(str(self.root), in_place=False)
            self.assertTrue(started.wait(timeout=2))
            paused = app.stop_batch(job["id"])["job"]
            self.assertEqual("pausing", paused["status"])
            release.set()

            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "paused":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not pause")

            self.assertTrue(snapshot["canResume"])
            self.assertEqual(1, snapshot["success"])
            self.assertEqual("pending", snapshot["items"][1]["status"])
            self.assertTrue(state_path.is_file())

            app.resume_batch(job["id"])
            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "completed":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not resume")

        self.assertEqual(2, snapshot["success"])
        self.assertEqual(
            ["one.cbz", "two.cbz"], sorted(processed)
        )

    def test_interrupted_batch_is_restored_as_paused(self) -> None:
        model = self.root / "fake.tflite"
        model.write_bytes(b"model")
        state_path = self.root / "state" / "batch.json"
        app = EditorApp(
            None, None, model_path=model, batch_state_path=state_path
        )
        self.apps.append(app)

        with patch("cbx2_editor.MangaPanelDetector"), patch(
            "cbx2_editor.process_comic", return_value=1
        ):
            job = app.start_batch(str(self.root), in_place=False)
            deadline = time.time() + 5
            while time.time() < deadline:
                snapshot = app.batch_status()["job"]
                if snapshot["status"] == "completed":
                    break
                time.sleep(0.01)
            else:
                self.fail("batch job did not finish")

        # Simulate the editor being closed while a comic was in progress.
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["status"] = "running"
        state["finishedAt"] = None
        state["items"][0]["status"] = "pending"
        state["items"][1]["status"] = "running"
        state_path.write_text(
            json.dumps(state), encoding="utf-8"
        )

        restored = EditorApp(
            None, None, model_path=model, batch_state_path=state_path
        )
        self.apps.append(restored)
        snapshot = restored.batch_status()["job"]
        self.assertIsNotNone(snapshot)
        self.assertEqual("paused", snapshot["status"])
        self.assertTrue(snapshot["canResume"])
        self.assertEqual("pending", snapshot["items"][1]["status"])
        self.assertEqual("two.cbz", snapshot["items"][1]["name"])


class HttpApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.comic = self.root / "api.cbz"
        with zipfile.ZipFile(self.comic, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("api-page.jpg", image_bytes())
            archive.writestr(
                "cbxy/api-page.json",
                page_document(
                    "api-page.jpg", [{"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8}]
                ),
            )

        self.app = EditorApp(
            None,
            None,
            model_path=None,
            batch_state_path=self.root / "state/batch.json",
            editor_state_path=self.root / "state/editor.json",
        )
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), EditorRequestHandler)
        self.server.daemon_threads = True
        self.server.app = self.app  # type: ignore[attr-defined]
        self.server.assets = load_assets()  # type: ignore[attr-defined]
        self.server.verbose = False  # type: ignore[attr-defined]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.app.close()
        self.tempdir.cleanup()

    def request(
        self,
        path: str,
        method: str = "GET",
        body: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(f"{self.base}{path}", data=data, method=method)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_session_browse_open_and_export_flow(self) -> None:
        status, payload = self.request("/api/session")
        self.assertEqual(200, status)
        self.assertIsNone(payload["comic"])

        from urllib.parse import quote

        status, payload = self.request(
            f"/api/browse?path={quote(str(self.root))}&mode=open"
        )
        self.assertEqual(200, status)
        self.assertIn("api.cbz", [entry["name"] for entry in payload["entries"]])

        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}
        )
        self.assertEqual(403, status)
        self.assertIn("error", payload)

        status, payload = self.request(
            "/api/open",
            "POST",
            {"path": str(self.comic)},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        self.assertEqual("api.cbz", payload["comic"])

        status, payload = self.request("/api/page/0")
        self.assertEqual(200, status)
        self.assertEqual(1, len(payload["panels"]))

        export = self.root / "api-export.cbz"
        status, payload = self.request(
            "/api/save",
            "POST",
            {"path": str(export), "force": True},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        self.assertTrue(export.is_file())

    def test_saved_session_endpoints(self) -> None:
        headers = {"X-Editor": "cbxy"}
        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}, headers
        )
        self.assertEqual(200, status)
        panels = [{"x": 0.2, "y": 0.2, "w": 0.5, "h": 0.5}]
        status, _ = self.request(
            "/api/page/0", "PUT", {"panels": panels}, headers
        )
        self.assertEqual(200, status)
        status, payload = self.request(
            "/api/session/view", "POST", {"pageIndex": 0}, headers
        )
        self.assertEqual(200, status)
        self.assertEqual(0, payload["pageIndex"])

        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}, headers
        )
        self.assertEqual(200, status)
        self.assertIn("resume", payload["pendingState"])

        status, payload = self.request(
            "/api/session/state/restore", "POST", {}, headers
        )
        self.assertEqual(200, status)
        self.assertIsNone(payload["pendingState"])
        self.assertTrue(payload["dirty"])
        status, page = self.request("/api/page/0")
        self.assertEqual(200, status)
        self.assertEqual(panels, page["panels"])

        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}, headers
        )
        self.assertEqual(200, status)
        self.assertIn("resume", payload["pendingState"])
        status, payload = self.request(
            "/api/session/state/discard", "POST", {}, headers
        )
        self.assertEqual(200, status)
        self.assertIsNone(payload["pendingState"])
        self.assertFalse(payload["dirty"])

        copy = self.root / "continue-export.cbz"
        status, payload = self.request(
            "/api/save", "POST", {"path": str(copy)}, headers
        )
        self.assertEqual(200, status)
        self.assertEqual(str(copy.resolve()), payload["output"])
        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}, headers
        )
        self.assertEqual(200, status)
        self.assertIn("savedElsewhere", payload["pendingState"])
        status, payload = self.request(
            "/api/session/state/continue", "POST", {}, headers
        )
        self.assertEqual(200, status)
        self.assertIsNone(payload["pendingState"])
        status, payload = self.request(
            "/api/open", "POST", {"path": str(self.comic)}, headers
        )
        self.assertEqual(200, status)
        self.assertIsNone(payload["pendingState"])

    def test_gray_profiles_endpoint(self) -> None:
        status, payload = self.request("/api/gray/profiles")
        self.assertEqual(200, status)
        self.assertTrue(
            any(profile["builtin"] for profile in payload["profiles"])
        )
        self.assertTrue(
            any(profile["id"] == "kobo-libra" for profile in payload["profiles"])
        )

        status, payload = self.request(
            "/api/gray/profiles/save",
            "POST",
            {"profile": {"name": "Mi lector", "levels": 8, "maxWidth": 200}},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        self.assertEqual("Mi lector", payload["saved"]["name"])
        saved_id = payload["saved"]["id"]

        status, payload = self.request(
            "/api/gray/profiles/delete",
            "POST",
            {"id": saved_id},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        self.assertNotIn(
            saved_id, [profile["id"] for profile in payload["profiles"]]
        )

    def test_gray_session_endpoint(self) -> None:
        status, payload = self.request(
            "/api/open",
            "POST",
            {"path": str(self.comic)},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)

        status, payload = self.request(
            "/api/gray/session",
            "POST",
            {"levels": 4, "maxWidth": 200, "maxHeight": 0},
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        output = Path(payload["output"])
        self.assertTrue(output.is_file())
        with zipfile.ZipFile(output) as archive:
            document = json.loads(archive.read("cbxy/page-001.json"))
        self.assertEqual(200, document["width"])
        self.assertEqual(300, document["height"])

    def test_convert_capabilities_endpoint(self) -> None:
        status, payload = self.request("/api/convert/capabilities")
        self.assertEqual(200, status)
        self.assertEqual(
            {"jpg", "webp", "png", "avif", "jxl"},
            {item["id"] for item in payload["formats"]},
        )

    def test_batch_start_endpoint_converts_in_place_without_detection(self) -> None:
        status, payload = self.request(
            "/api/batch/start",
            "POST",
            {
                "folder": str(self.root),
                "inPlace": True,
                "detect": False,
                "convert": {"enabled": True, "format": "webp", "maxWidth": 200},
            },
            {"X-Editor": "cbxy"},
        )
        self.assertEqual(200, status)
        self.assertEqual(1, payload["total"])

        snapshot: dict = {}
        deadline = time.time() + 8
        while time.time() < deadline:
            _, snapshot = self.request("/api/batch/status")
            if snapshot["job"]["status"] in {"completed", "failed"}:
                break
            time.sleep(0.02)
        else:
            self.fail("batch job did not finish")

        job = snapshot["job"]
        self.assertEqual("completed", job["status"])
        self.assertEqual(1, job["success"])
        self.assertEqual("api.cbz", Path(job["items"][0]["output"]).name)
        with zipfile.ZipFile(self.comic) as archive:
            entries = archive.namelist()
            document = json.loads(archive.read("cbxy/api-page.json"))
        self.assertIn("api-page.webp", entries)
        self.assertNotIn("api-page.jpg", entries)
        self.assertEqual("api-page.webp", document["page"])
        self.assertEqual(200, document["width"])
        self.assertEqual(300, document["height"])
        self.assertEqual(1, len(document["panels"]))

    def test_batch_status_endpoint_and_mutation_header(self) -> None:
        status, payload = self.request("/api/batch/status")
        self.assertEqual(200, status)
        self.assertIsNone(payload["job"])

        status, payload = self.request(
            "/api/batch/start", "POST", {"folder": str(self.root)}
        )
        self.assertEqual(403, status)
        self.assertIn("error", payload)


if __name__ == "__main__":
    unittest.main()
