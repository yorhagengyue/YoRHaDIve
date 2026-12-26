"""The isolation validators only. No real Office, desktop, model or user files."""
from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
try:
    import excel_desktop as fixture
except ModuleNotFoundError as exc:
    if exc.name not in {"psutil", "pywintypes", "win32gui", "win32api", "win32con",
                        "win32job", "win32event", "win32process", "win32service"}:
        raise
    fixture = None


@unittest.skipIf(fixture is None, "install the optional Windows harness dependencies")
class DesktopFixture(unittest.TestCase):
    desk = "spacedive-test-" + "a" * 32

    def test_worker_can_own_a_console_but_must_be_unique_and_on_the_private_desktop(self):
        import repeated
        def child(name, *nested):
            return SimpleNamespace(name=lambda:name, children=lambda:list(nested),
                                   threads=lambda:[SimpleNamespace(id=10)])
        console = child("conhost.exe")
        worker = child("python.exe", console)
        with patch.object(repeated.psutil, "Process") as process, patch.object(repeated, "_desktop") as desktop:
            children = process.return_value.children
            desktop.return_value = self.desk
            # The venv trampoline has its own interpreter child. The installed
            # executable may have a hidden console host, but no child Python.
            children.return_value = [child("python.exe", worker), worker, console]
            self.assertIs(worker, repeated._verify_worker(123, self.desk))
            desktop.return_value = "Default"
            with self.assertRaisesRegex(repeated.Skip, "not on the private"):
                repeated._verify_worker(123, self.desk)
            desktop.return_value = self.desk
            for tree in ([worker, child("python.exe")], [child("python.exe", child("other.exe"))], [console]):
                children.return_value = tree
                with self.assertRaisesRegex(repeated.Skip, "identify one"):
                    repeated._verify_worker(123, self.desk)

    def test_private_desktop_requires_every_boundary(self):
        with ExitStack() as stack:
            checked = stack.enter_context(patch.object(fixture, "_desktop", return_value=self.desk))
            cwd = stack.enter_context(patch.object(Path, "cwd", return_value=Path("sd-private-probe")))
            gui = stack.enter_context(patch.object(fixture, "win32gui", create=True))
            job = stack.enter_context(patch.object(fixture, "win32job", create=True))
            stack.enter_context(patch.object(fixture, "win32api", create=True))
            gui.GetForegroundWindow.return_value = 0
            job.IsProcessInJob.return_value = True
            fixture.private(self.desk)
            for mock, invalid in ((checked, "Default"), (cwd, Path("regular")),
                                  (gui.GetForegroundWindow, 32), (job.IsProcessInJob, False)):
                valid = mock.return_value
                mock.return_value = invalid
                with self.assertRaisesRegex(fixture.ProbeError, "not_isolated"):
                    fixture.private(self.desk)
                mock.return_value = valid
            with self.assertRaisesRegex(fixture.ProbeError, "not_isolated"):
                fixture.private("Default")

    def test_no_arbitrary_workbook_or_external_template(self):
        exe = Path("EXCEL.EXE")
        inside = Path.cwd()
        with patch.object(fixture, "private"), patch.object(fixture, "office_program", return_value=exe), \
                patch.object(fixture, "excel_startup") as startup, \
                patch.object(fixture, "win32process", create=True) as process:
            for args in ([], ["/x"], ["/x", str(inside / "arbitrary.xlsx")],
                         ["/x", str(inside.parent / "external.xltx")],
                         ["/safe", str(inside / "Template.xltx")],
                         ["/x", "/s", str(inside / "Template.xltx")]):
                with self.assertRaises(fixture.ProbeError), fixture.office_process(self.desk, exe, args):
                    self.fail("unexpected launch")
            process.CreateProcess.assert_not_called()
            startup.assert_not_called()

    def test_an_extra_desktop_or_foreign_owner_rejects_the_pid(self):
        proc = Mock()
        proc.threads.return_value = [SimpleNamespace(id=1), SimpleNamespace(id=2)]
        proc.is_running.return_value = True
        with patch.object(fixture, "private"), patch.object(fixture, "psutil", create=True) as processes, \
                patch.object(fixture, "same_owner", return_value=True) as owner, \
                patch.object(fixture, "_desktop", side_effect=[self.desk, "Default"]) as where:
            processes.Process.return_value = proc
            with self.assertRaisesRegex(fixture.ProbeError, "wrong_office_identity"):
                fixture.verify_process(77, self.desk)
            where.side_effect = [self.desk, self.desk]
            owner.return_value = False
            with self.assertRaisesRegex(fixture.ProbeError, "wrong_office_identity"):
                fixture.verify_process(77, self.desk)

    def test_cannot_bind_a_reused_window_or_an_unexpected_workbook(self):
        excel = Mock()
        excel._windows.return_value = [123]
        book = excel._bind.return_value.get.return_value.get.return_value
        book.get.return_value.get.return_value.get.return_value = 2
        with patch.object(fixture, "verify_process"), patch.object(fixture, "win32process", create=True) as api:
            api.GetWindowThreadProcessId.return_value = 0, 41
            with self.assertRaisesRegex(fixture.ProbeError, "wrong_pid"):
                fixture._binding(excel, 123, 77, self.desk, ())
            excel._bind.assert_not_called()
            api.GetWindowThreadProcessId.return_value = 0, 77
            with self.assertRaisesRegex(fixture.ProbeError, "unexpected_workbooks"):
                fixture._binding(excel, 123, 77, self.desk, ())


if __name__ == "__main__":
    unittest.main()
