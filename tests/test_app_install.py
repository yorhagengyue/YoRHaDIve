"""Verify the personal App update and uninstall contract with disposable files."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "installer"))
import app_install as installer  # noqa: E402


class TestAppPublish(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / "用户 日本語" / "Programs" / "spacedive"
        self.source = self.base / "private" / "payload"
        for name in ("spacedive.exe", "Uninstall.exe", "spacedive-core.exe", "runtime/python.exe",
                     "runtime/pythonw.exe", "spacedive/shutdown.py", "spacedive/connect.py",
                     "spacedive/connect_ui.py", "lib/sample.dll", "models/x-asr/model.onnx"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"previous:" + name.encode())

    def publish(self):
        installer.publish(self.source, self.root)

    def files(self):
        return {file.relative_to(self.root): (file.stat().st_ino, file.read_bytes())
                for file in self.root.rglob("*") if file.is_file()}

    def update(self):
        self.publish()
        (self.root / "user.txt").write_bytes(b"unmanaged")
        for file in self.source.rglob("*"):
            if file.is_file():
                file.write_bytes(b"replacement")
        (self.source / "lib/new").mkdir()
        (self.source / "lib/new/example.dll").write_bytes(b"new component")

    def clean(self):
        self.assertFalse(list(self.root.parent.glob(".spacedive-*")))

    def test_new_and_upgrade_keep_user_data_on_destination_volume(self):
        self.update()
        user = self.files()[Path("user.txt")]
        original = installer.move
        def local_only(src, dst):
            self.assertTrue(src.is_relative_to(self.root.parent))
            self.assertTrue(dst.is_relative_to(self.root.parent))
            original(src, dst)
        with patch.object(installer, "move", side_effect=local_only):
            self.publish()
        self.assertEqual(self.files()[Path("user.txt")], user)
        self.assertEqual((self.root / "spacedive.exe").read_bytes(), b"replacement")
        self.assertEqual((self.root / "lib/new/example.dll").read_bytes(), b"new component")
        self.clean()

    def test_missing_connect_never_replaces_old_app(self):
        self.update()
        snapshot = self.files()
        (self.source / "spacedive/connect.py").unlink()
        with self.assertRaises(installer.Stop) as failed:
            self.publish()
        self.assertEqual(failed.exception.code, 24)
        self.assertEqual(snapshot, self.files())
        self.clean()

    def test_no_space_or_locked_file_before_transfer(self):
        self.update()
        before = self.files()
        with patch.object(installer.shutil, "copytree", side_effect=OSError("full disk")):
            with self.assertRaises(OSError):
                self.publish()
        self.assertEqual(before, self.files())
        with patch.object(installer, "available", side_effect=installer.Stop(22)):
            with self.assertRaises(installer.Stop) as failure:
                self.publish()
        self.assertEqual(failure.exception.code, 22)
        self.assertEqual(before, self.files())
        self.clean()

    def test_partial_switch_rolls_back_previous_identities_and_removes_new_dirs(self):
        self.update()
        before = self.files()
        original = installer.move
        for phase in ("backing up", "publishing"):
            hit = []
            def interrupt(src, dst):
                transferring = ((phase == "backing up" and src.is_relative_to(self.root))
                                or (phase == "publishing" and dst.is_relative_to(self.root)))
                if transferring and len(hit) < 4:
                    hit.append(src)
                    if len(hit) == 4:
                        raise PermissionError("late lock")
                original(src, dst)
            with self.subTest(phase), patch.object(installer, "move", side_effect=interrupt):
                with self.assertRaises(PermissionError):
                    self.publish()
                self.assertEqual(len(hit), 4)
                self.assertEqual(self.files(), before)
                self.assertFalse((self.root / "lib/new").exists())
                self.clean()

    @unittest.skipUnless(os.name == "nt", "Windows delete sharing")
    def test_real_open_file_blocks_upgrade(self):
        self.update()
        snapshot = self.files()
        with (self.root / "models/x-asr/model.onnx").open("rb"):
            with self.assertRaises(installer.Stop) as failure:
                self.publish()
        self.assertEqual(failure.exception.code, 22)
        self.assertEqual(self.files(), snapshot)
        self.clean()

    def test_existing_foreign_tree_is_preserved(self):
        self.root.mkdir(parents=True)
        (self.root / "other.txt").write_bytes(b"unrelated")
        before = self.files()
        with self.assertRaises(installer.Stop) as failure:
            self.publish()
        self.assertEqual(failure.exception.code, 21)
        self.assertEqual(before, self.files())
        self.clean()

    def test_nsis_aborts_before_deleting_any_app_or_shortcut(self):
        source = (ROOT / "installer/setup.nsi").read_text(encoding="utf-8")
        uninstall = source.split('Section "Uninstall"')[1]
        self.assertLess(uninstall.index("cleanup --apply"), uninstall.index("SetErrorLevel 23"))
        self.assertLess(uninstall.index("SetErrorLevel 23"), uninstall.index("Abort"))
        self.assertLess(uninstall.index("Abort"), uninstall.index('Delete "'))
        self.assertLess(uninstall.index("Abort"), uninstall.index("DeleteRegKey"))
        self.assertLess(uninstall.index("Abort"), uninstall.index("uninstall-files.nsh"))
        main = source.split("SectionIn RO")[1].split("SectionEnd")[0]
        self.assertLess(main.index("$PLUGINSDIR\\payload"), main.index("File /r"))
        self.assertLess(main.index("File /r"), main.index("!insertmacro CloseApp"))
        self.assertLess(main.index("app_install.py"), main.index('SetOutPath "$INSTDIR"'))
        self.assertLess(main.index('SetOutPath "$INSTDIR"'), main.index("WriteRegStr"))
        self.assertNotIn("cleanup --apply", main)


if __name__ == "__main__":
    unittest.main()
