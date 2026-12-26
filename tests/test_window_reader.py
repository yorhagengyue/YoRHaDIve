"""Isolated read-only policy and pixel tests. No process discovery or actual window capture."""
import ctypes
import hashlib
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from PIL import Image

if sys.platform == "win32":
    from spacedive import behind, mcp, observer
    from spacedive.targets import Element


@unittest.skipUnless(sys.platform == "win32", "Windows window observer")
class Window(unittest.TestCase):
    def setUp(self):
        self.w = NS(hwnd=10, pid=20, process="sample.exe", minimized=False, title="Test app")
        win = NS(GetForegroundWindow=lambda: 95, IsIconic=lambda h: False, IsWindowVisible=lambda h: True)
        self.p = NS(user32=win, list_windows=lambda: [self.w], window_pid=lambda h: 20 if h == 10 else 21,
                    window_rect=lambda h: (0, 0, 300, 450), window_title=lambda h: "Test app", _cloaked=lambda h: False)
        self.snap = NS(hwnd=10, stale=False, partial=False, elements=[Element(1, "button", "Save", (10, 20, 30, 40))])
        self.h = NS(P=self.p, _shut_off=lambda: "", _shut=lambda app: False, _consent=lambda hwnd: "",
                    _about=lambda hwnd: "sample.exe", unwanted=lambda: False, book=Mock(),
                    cfg=NS(vision="auto"), observe=Mock(return_value=self.snap), leave_out=lambda t: t)
        self.img = {"b64": "QUJD", "mime": "image/jpeg"}

    def read(self, **kw):
        args = {"app": "Sample", **kw}
        return observer.inspect(self.h, args, mcp.INSPECT_EXCLUDED)

    def test_launcher_resolves_an_existing_process_without_scanning_start(self):
        from spacedive.actions import Launcher
        from spacedive.perception import WindowInfo
        from pathlib import Path
        launcher = Launcher(Path("unused"))
        launcher.defer_menu()
        win = WindowInfo(1, "Current Document", "sample.exe", 100, False)
        with patch.object(launcher, "load") as load:
            self.assertEqual(win, launcher.find_window("sample", [win]))
            load.assert_not_called()
            launcher.find_app("ExampleUtility")
            load.assert_called_once()
        self.assertTrue(callable(launcher.installed) and callable(launcher.uninstall))

    def test_controls_preserve_identity_and_hide_secrets_and_foreign_controls(self):
        for idx, info in enumerate(({"hwnd": 11}, {"value": "•••"}, {"listed": False})):
            self.snap.elements.append(Element(idx + 2, "edit", "secret", (1, 2, 3, 4), **info))
        one = self.read(budget_ms=140)
        self.h.observe.assert_called_once_with(10, 140)
        self.assertEqual("button Save", one[0]["text"])
        self.assertEqual(one, self.read())
        self.assertTrue(one[0]["_window"]["complete"])
        self.p.window_rect = lambda h: (0, 0, 302, 450)
        self.assertNotEqual(one[0]["_window"]["identity"], self.read()[0]["_window"]["identity"])

    def test_backoff_skips_only_repeat_failures_and_never_replays_a_tree(self):
        self.snap.partial = True
        with patch.object(observer.time, "monotonic", return_value=10):
            self.read()
            self.read()
            self.assertIn("Skipped", self.read()[0]["text"])
            self.assertEqual(2, self.h.observe.call_count)
            self.read(budget_ms=200)
            self.assertEqual(3, self.h.observe.call_count)
            self.assertIn("Skipped", self.read()[0]["text"])
        with patch.object(observer.time, "monotonic", return_value=16):
            self.assertIn("No reliable", self.read()[0]["text"])
            self.p.window_rect = lambda h: (0, 0, 420, 460)
            self.snap.partial = False
            self.assertEqual("button Save", self.read()[0]["text"])
            self.assertEqual(5, self.h.observe.call_count)
            self.assertEqual(0, self.h._slow_controls[0])

    def test_policy_revocation_discards_a_result_already_read(self):
        with patch.object(observer.rules, "host_allowed", side_effect=[True, False]):
            self.assertTrue(self.read()[0]["_failed"])
        self.h.observe.assert_called_once()
        self.h.book.read.assert_not_called()

    def test_no_implicit_picture_or_stale_listing(self):
        with patch.object(behind, "picture", side_effect=AssertionError) as picture:
            for key in ("partial", "stale"):
                setattr(self.snap, key, True)
                result = self.read()[0]
                self.assertNotIn("_window", result)
                self.assertNotIn("Save", result["text"])
                setattr(self.snap, key, False)
            picture.assert_not_called()

    def test_disabled_ambiguous_and_bad_arguments_never_observe(self):
        for args in ({"app": "chrome"}, {"app": "codex"}, {"app": "claude"}, {"app": "Bitwarden"},
                     {"budget_ms": True}, {"budget_ms": 49}, {"app": ""}, {"region": [0, 0, 4, 9]},
                     {"mode": "image", "region": [1, 0, 0, 4]}, {"mode": "image", "wait_ms": 500},
                     {"mode": "image", "frame": "untrusted"}, {"mode": "image", "region": [0, False, 3, 4]}):
            self.assertTrue(self.read(**args)[0]["_failed"])
        self.h.cfg.vision = "off"
        self.assertTrue(self.read(mode="image")[0]["_failed"])
        self.p.list_windows = lambda: [self.w, self.w]
        self.assertTrue(self.read()[0]["_failed"])
        self.h.observe.assert_not_called()
        self.h.book.read.assert_not_called()

    def test_background_or_policy_changes_during_capture_discard_result(self):
        for obj, name, value in ((self.p.user32, "IsWindowVisible", False), (self.p, "_cloaked", True),
                                 (self.p, "window_pid", 21), (self.p, "window_title", "New"),
                                 (self.h, "_shut", True), (self.h, "_consent", "prompt"),
                                 (self.h, "_shut_off", "bad policy")):
            with self.subTest(field=name), patch.object(obj, name, getattr(obj, name)):
                def capture(*args):
                    setattr(obj, name, lambda *_: value)
                    return self.img
                with patch.object(observer, "_capture", capture):
                    result = self.read(mode="image")
                    self.assertEqual(1, len(result))
                    self.assertTrue(result[0]["_failed"])
        self.h.book.read.assert_not_called()

    def test_image_frame_scoped_to_region_and_identity(self):
        region = [45, 7, 128, 155]
        with patch.object(behind, "picture", return_value=self.img) as picture:
            a = self.read(mode="image", region=region)
            picture.assert_called_once_with(10, 1280, region=tuple(region))
            digest = a[0]["text"].split("frame=")[1]
            self.assertEqual(64, len(digest))
            self.assertEqual(self.img["b64"], a[1]["data"])
            self.assertEqual(1, len(self.read(mode="image", region=region, frame=digest)))
            self.assertEqual(2, len(self.read(mode="image", frame=digest)))
            self.p.window_rect = lambda h: (0, 2, 300, 452)
            self.assertEqual(2, len(self.read(mode="image", region=region, frame=digest)))
        self.h.observe.assert_not_called()

    def test_wait_stops_when_frame_changes_or_is_not_available(self):
        with patch.object(observer, "_capture", return_value=self.img):
            digest = self.read(mode="image")[0]["text"].split("frame=")[1]
        changed = dict(self.img, b64="REVG")
        with patch.object(observer, "_capture", side_effect=[self.img, changed, None]), patch.object(observer.time, "sleep"):
            self.assertEqual(changed["b64"], self.read(mode="image", frame=digest, wait_ms=500)[1]["data"])
            self.assertTrue(self.read(mode="image")[0]["_failed"])

    def test_reader_skips_input_and_uia_for_image_or_restricted_app(self):
        server = mcp.Server([], lambda *_: None)
        with patch.object(mcp.Hands, "__init__", side_effect=AssertionError), \
                patch.object(mcp.Config, "load", return_value=NS(vision="off")), \
                patch("spacedive.perception.Perception", side_effect=AssertionError), \
                patch.object(mcp.system, "at_work", side_effect=AssertionError):
            self.assertTrue(server._call("inspect", {"app": "codex"})[0]["_failed"])
            self.assertIsNone(server.hands)
            self.assertIsNone(server.reader._per)
            server.reader.close()

    def test_our_confirmation_window_is_never_automatable(self):
        access = mcp.WindowAccess()
        access.P = NS(window_title=lambda h: mcp.native_task.PROMPT_TITLE)
        self.assertIn("user", access._consent(7))
        for host in ("codex", "claude", "chatgpt", "cursor"):
            self.assertTrue(mcp.barred("click", host + ".exe"))


@unittest.skipUnless(sys.platform == "win32", "Windows DIB")
class Pixels(unittest.TestCase):
    def test_matches_pillow_crop_exactly(self):
        for w, h in ((13, 19), (823, 513), (3840, 2160)):
            data = hashlib.shake_128(b"only synthetic pixels").digest(w * h * 4)
            full = Image.frombytes("RGB", (w, h), data, "raw", "BGRX")
            ptr = ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p)
            for r in (None, (0, 0, 1000, 1000), (0, 48, 1000, 122), (1, 2, 567, 196),
                      (999, 999, 1000, 1000), (333, 466, 334, 467), (0, 0, 1, 1)):
                box = behind._bounds(w, h, r)
                ref = full.crop(box)
                raw = behind._pixels(ptr.value, w, h, box)
                self.assertEqual(len(raw), ref.width * ref.height * 4)
                self.assertEqual(Image.frombytes("RGB", ref.size, raw, "raw", "BGRX"), ref)

    def test_bounds_checked_before_unmanaged_read(self):
        for region in ((-1, 1, 20, 21), (0, 0, 0, 10), (0, 0, 1000, 1001), (0, 0, 2.4, 5)):
            self.assertRaises(ValueError, behind._bounds, 100, 100, region)
        self.assertRaises(ValueError, behind._pixels, None, 10, 10, (0, 0, 2, 2))


if __name__ == "__main__":
    unittest.main()
