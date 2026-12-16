"""
Suite de tests complète pour Impression Mobile.

Créé par Younes Mahboubi.
Copyright © 2026 Younes Mahboubi. All rights reserved.
"""

from __future__ import annotations

import importlib
import io
import os
import py_compile
import sys
import threading
import types
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import kiosk
from kiosk.config import Config, get_asset_path
from kiosk.printer import parse_page_range, render_preview_png
from kiosk.scanner import ScanSessionManager, ScannerError
from kiosk.security import (
    RateLimiter,
    ValidationError,
    sanitize_filename,
    validate_file_content,
)
from kiosk.state import ItemStatus, KioskPhase, Session
from kiosk.tunnel import TRYCLOUDFLARE_RE, TunnelManager, TunnelStatus


def _make_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    p1 = Image.new("RGB", (100, 140), color=(255, 255, 255))
    p2 = Image.new("RGB", (100, 140), color=(240, 240, 240))
    p1.save(buf, format="PDF", save_all=True, append_images=[p2])
    return buf.getvalue()


def _make_image_bytes(fmt: str) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(30, 120, 220))
    img.save(buf, format=fmt)
    return buf.getvalue()


class TestBrandingAndAssets(unittest.TestCase):
    def test_branding_and_authorship(self):
        self.assertEqual(kiosk.__title__, "Impression Mobile")
        self.assertEqual(kiosk.__subtitle__, "Imprimez et numérisez vos documents simplement.")
        self.assertEqual(kiosk.__author__, "Younes Mahboubi")
        self.assertIn("Younes Mahboubi", kiosk.__copyright__)

    def test_icon_assets_exist(self):
        for fname in ("icon.ico", "icon_256.png", "icon_64.png", "favicon.png"):
            path = get_asset_path(fname)
            self.assertTrue(os.path.isfile(path), f"Icône manquante : {fname}")
            self.assertGreater(os.path.getsize(path), 100)

    def test_all_python_files_compile(self):
        for root, _dirs, files in os.walk(os.path.join(PROJECT_ROOT, "kiosk")):
            for fname in files:
                if fname.endswith(".py"):
                    py_compile.compile(os.path.join(root, fname), doraise=True)


class TestSecurityAndValidation(unittest.TestCase):
    def test_sanitize_filename_blocks_traversal(self):
        self.assertEqual(sanitize_filename("../../etc/passwd.pdf"), "passwd.pdf")
        self.assertEqual(sanitize_filename("C:\\Users\\test\\mon doc (1).pdf"), "mon_doc_1.pdf")
        self.assertEqual(sanitize_filename(""), "document.pdf")

    def test_valid_pdf_jpg_png(self):
        pdf = _make_pdf_bytes()
        name, mime, pages = validate_file_content(pdf, "rapport.pdf")
        self.assertEqual((name, mime, pages), ("rapport.pdf", "application/pdf", 2))

        jpg = _make_image_bytes("JPEG")
        name, mime, pages = validate_file_content(jpg, "photo.jpeg")
        self.assertEqual((name, mime, pages), ("photo.jpeg", "image/jpeg", 1))

        png = _make_image_bytes("PNG")
        name, mime, pages = validate_file_content(png, "capture.png")
        self.assertEqual((name, mime, pages), ("capture.png", "image/png", 1))

    def test_reject_unsupported_and_spoofed(self):
        with self.assertRaises(ValidationError):
            validate_file_content(b"hello", "notes.txt")
        with self.assertRaises(ValidationError):
            validate_file_content(b"Not a PDF", "fake.pdf")
        with self.assertRaises(ValidationError):
            validate_file_content(_make_image_bytes("JPEG"), "wrong.png")
        with self.assertRaises(ValidationError):
            validate_file_content(b"", "empty.pdf")

    def test_rate_limiter(self):
        rl = RateLimiter(max_requests=2, window_seconds=60.0)
        self.assertTrue(rl.allow("1.2.3.4"))
        self.assertTrue(rl.allow("1.2.3.4"))
        self.assertFalse(rl.allow("1.2.3.4"))


class TestMultiDocQueueAndBatchPrint(unittest.TestCase):
    def test_access_code_and_queue_lifecycle(self):
        sess = Session(retention_seconds=30.0)
        code = sess.access_code
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
        self.assertEqual(sess.verify_access_code(code), sess.current_token)
        self.assertIsNone(sess.verify_access_code("000000" if code != "000000" else "111111"))

        pdf = _make_pdf_bytes()
        png = _make_image_bytes("PNG")
        it1 = sess.add_document(pdf, "doc1.pdf", "application/pdf", pages=2, copies=1)
        it2 = sess.add_document(png, "img2.png", "image/png", pages=1, copies=2)
        it3 = sess.add_document(png, "img3.png", "image/png", pages=1, copies=1)

        # Réorganisation : it3 en premier
        reordered = sess.reorder_queue([it3.item_id, it1.item_id, it2.item_id])
        self.assertEqual([x["item_id"] for x in reordered], [it3.item_id, it1.item_id, it2.item_id])

        # Mise à jour plage de pages + sélection
        updated = sess.update_item(it1.item_id, copies=3, page_range="1-2", selected=True)
        self.assertEqual(updated["copies"], 3)
        self.assertEqual(updated["page_range"], "1-2")

        # Désélectionner it2 et supprimer it3
        sess.update_item(it2.item_id, selected=False)
        self.assertTrue(sess.remove_item(it3.item_id))
        self.assertEqual(len(sess.list_queue()), 2)

        # Impression sélectionnée uniquement (it1)
        count = sess.start_batch_print(mode="selected")
        self.assertEqual(count, 1)

        claimed = sess.claim_next_pending_item()
        self.assertIsNotNone(claimed)
        c_item, c_bytes = claimed
        self.assertEqual(c_item.item_id, it1.item_id)
        self.assertEqual(c_bytes, pdf)

        # Simule un échec sur it1 -> it2 reste intact dans la file !
        sess.complete_print_item(it1.item_id, False, "Erreur imprimante simulée")
        q = sess.list_queue()
        self.assertEqual(q[0]["status"], ItemStatus.FAILED.value)
        self.assertFalse(q[0]["has_bytes"])
        self.assertEqual(q[1]["status"], ItemStatus.READY.value)
        self.assertTrue(q[1]["has_bytes"])

    def test_retention_timeout_wipes_queue(self):
        expired = threading.Event()
        sess = Session(retention_seconds=15.0, on_expire=expired.set)
        sess._retention_seconds = 0.15
        sess.add_document(_make_image_bytes("PNG"), "a.png", "image/png", 1)
        self.assertTrue(expired.wait(timeout=2.0))
        self.assertFalse(sess.has_files)


class TestPageRangeAndPreview(unittest.TestCase):
    def test_parse_page_range(self):
        self.assertEqual(parse_page_range("", 5), [1, 2, 3, 4, 5])
        self.assertEqual(parse_page_range("all", 3), [1, 2, 3])
        self.assertEqual(parse_page_range("1-3, 5", 6), [1, 2, 3, 5])
        with self.assertRaises(Exception):
            parse_page_range("2-8", 5)

    def test_preview_image_png(self):
        png = _make_image_bytes("PNG")
        out = render_preview_png(png, "test.png", page_number=1)
        self.assertTrue(out.startswith(b"\x89PNG\r\n\x1a\n"))


class TestScannerManager(unittest.TestCase):
    def test_multipage_scan_pdf_rename_and_cleanup(self):
        fake_png = _make_image_bytes("PNG")
        mgr = ScanSessionManager(
            retention_seconds=30.0,
            acquire_fn=lambda scanner_name="", color=True, dpi=200: fake_png,
        )
        self.assertEqual(mgr.scan_next_page(color=True, dpi=200), 1)
        self.assertEqual(mgr.scan_next_page(color=False, dpi=300), 2)

        doc = mgr.finalize_pdf("facture_bureau")
        self.assertEqual(doc.filename, "facture_bureau.pdf")
        self.assertEqual(doc.page_count, 2)
        self.assertTrue(bytes(doc.pdf_bytes).startswith(b"%PDF-"))

        # Lien sécurisé
        self.assertIsNone(mgr.get_scan(doc.scan_id, "mauvais_jeton"))
        self.assertIsNotNone(mgr.get_scan(doc.scan_id, doc.download_token))

        # Renommage
        new_name = mgr.rename_scan(doc.scan_id, doc.download_token, "contrat_2026")
        self.assertEqual(new_name, "contrat_2026.pdf")

        # Suppression & effacement mémoire
        mgr.delete_scan(doc.scan_id)
        self.assertIsNone(mgr.get_scan(doc.scan_id, doc.download_token))

    def test_concurrent_scan_blocked(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_acquire(**_kw):
            entered.set()
            release.wait(timeout=2.0)
            return _make_image_bytes("PNG")

        mgr = ScanSessionManager(acquire_fn=slow_acquire)
        t = threading.Thread(target=mgr.scan_next_page)
        t.start()
        self.assertTrue(entered.wait(timeout=1.0))
        with self.assertRaises(ScannerError):
            mgr.scan_next_page()
        release.set()
        t.join(timeout=2.0)


class TestTunnelManager(unittest.TestCase):
    def test_url_regex_excludes_api(self):
        self.assertIsNone(TRYCLOUDFLARE_RE.search("https://api.trycloudflare.com"))
        m = TRYCLOUDFLARE_RE.search("INF | https://office-print-fast-42.trycloudflare.com |")
        self.assertIsNotNone(m)
        self.assertEqual(m.group(0), "https://office-print-fast-42.trycloudflare.com")

    def test_tunnel_capture_restart_and_url_change(self):
        events = []
        done = threading.Event()

        def on_status(status, url, msg):
            events.append((status, url, msg))
            urls = [u for s, u, _ in events if s == TunnelStatus.ACTIVE and u]
            if len(urls) >= 2:
                done.set()

        class FakeProc:
            def __init__(self, lines):
                self.stdout = iter(lines)
                self._rc = None

            def poll(self):
                return self._rc

            def wait(self, timeout=None):
                self._rc = 1
                return 1

            def terminate(self):
                self._rc = 0

            def kill(self):
                self._rc = -9

        spawn_count = 0

        def fake_spawn(_binary):
            nonlocal spawn_count
            spawn_count += 1
            if spawn_count == 1:
                return FakeProc(["INF | https://first-url.trycloudflare.com |\n"])
            return FakeProc(["INF | https://second-url.trycloudflare.com |\n"])

        tm = TunnelManager(
            local_port=5000,
            on_status=on_status,
            binary_path="/fake/cloudflared",
            verify_public_url=False,
        )
        with patch.object(tm, "_ensure_binary", return_value="/fake/cloudflared"), \
             patch.object(tm, "_spawn_process", side_effect=fake_spawn):
            tm.start()
            self.assertTrue(done.wait(timeout=6.0))
            tm.stop()

        active_urls = [u for s, u, _ in events if s == TunnelStatus.ACTIVE]
        self.assertEqual(active_urls[0], "https://first-url.trycloudflare.com")
        self.assertEqual(active_urls[1], "https://second-url.trycloudflare.com")
        self.assertIn(TunnelStatus.RECONNECTING, [s for s, _, _ in events])


class TestPrinterEngineMocked(unittest.TestCase):
    def test_print_document_with_page_range(self):
        mock_win32con = types.SimpleNamespace(
            DM_COPIES=1, DM_COLOR=2, DM_DUPLEX=4,
            DMCOLOR_COLOR=2, DMCOLOR_MONOCHROME=1,
            DMDUP_VERTICAL=2, DMDUP_SIMPLEX=1,
            HORZRES=8, VERTRES=10, LOGPIXELSX=88,
        )
        mock_dc = MagicMock()
        mock_dc.GetDeviceCaps.side_effect = lambda cap: 300 if cap == 88 else 2400
        mock_dc.GetHandleOutput.return_value = 1234

        mock_win32ui = MagicMock()
        mock_win32ui.CreateDCFromHandle.return_value = mock_dc

        mock_win32gui = MagicMock()
        mock_win32gui.CreateDC.return_value = 999

        devmode = types.SimpleNamespace(Copies=1, Color=1, Duplex=1, Fields=0)
        mock_win32print = MagicMock()
        mock_win32print.PRINTER_ENUM_LOCAL = 2
        mock_win32print.PRINTER_ENUM_CONNECTIONS = 4
        mock_win32print.EnumPrinters.return_value = [(0, "", "Microsoft Print to PDF", "")]
        mock_win32print.GetDefaultPrinter.return_value = "Microsoft Print to PDF"
        mock_win32print.GetPrinter.return_value = {"pDevMode": devmode}

        mock_page = MagicMock()
        mock_page.get_pixmap.return_value = types.SimpleNamespace(
            width=10, height=10, samples=b"\xff" * (10 * 10 * 3)
        )
        mock_doc = MagicMock()
        mock_doc.page_count = 3
        mock_doc.__getitem__.return_value = mock_page
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = mock_doc

        with patch.dict(
            sys.modules,
            {
                "fitz": mock_fitz,
                "win32con": mock_win32con,
                "win32gui": mock_win32gui,
                "win32print": mock_win32print,
                "win32ui": mock_win32ui,
            },
        ), patch("PIL.ImageWin.Dib", return_value=MagicMock()):
            printer_mod = importlib.import_module("kiosk.printer")
            importlib.reload(printer_mod)

            res = printer_mod.print_document(
                data=_make_pdf_bytes(),
                filename="test.pdf",
                opts=printer_mod.PrintOptions(copies=2, color=True, page_range="1, 3"),
                output_file="out.pdf",
            )
            self.assertEqual(res["printed_pages"], 2)
            self.assertEqual(mock_dc.StartPage.call_count, 2)


if __name__ == "__main__":
    unittest.main()
