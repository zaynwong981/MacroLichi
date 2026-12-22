"""Default desktop startup never needs access to the user's personal workspace."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import server


class DesktopLaunch(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "Finder is POSIX-only")
    def test_duplicate_launch_reuses_only_the_same_live_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "space 项目"
            with server.desktop_session(root, None) as (marker, running):
                self.assertIsNone(running)
                marker.write("8771 " + server.core.VERSION)
                marker.flush()
                with server.desktop_session(root, None) as (second, live):
                    self.assertIsNone(second)
                    self.assertEqual(live, 8771)
                with server.desktop_session(root.parent / "other", None) as (other, live):
                    self.assertIsNone(live)
                    self.assertIsNotNone(other)
                with patch("server.Service") as service, patch("server.announce") as announce:
                    server.serve(root, None, True)
                    service.assert_not_called()
                    announce.assert_called_once_with(8771, True, running=True)
            # A prior crash may have left a port in the marker. The lock, not the
            # number in that file, determines whether the process is alive.
            (root / "data" / ".workbench").write_text("8768 0.9.1")
            with server.desktop_session(root, None) as (fresh, live):
                self.assertIsNone(live)
                self.assertIsNotNone(fresh)
                self.assertEqual(fresh.read(), "")
                fresh.write("8768 0.9.1")
                fresh.flush()
                with self.assertRaisesRegex(ValueError, "旧版本"):
                    with server.desktop_session(root, None):
                        self.fail("should not join another version")

    @unittest.skipUnless(os.name == "posix", "Finder is POSIX-only")
    def test_free_startup_cannot_silently_reuse_a_paid_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with server.desktop_session(root, None) as (marker, running):
                marker.write("8771 " + server.core.VERSION)
                marker.flush()
                with patch.dict(os.environ, {"MACROLICHI_FREE_SOURCES": "1"}):
                    with self.assertRaisesRegex(ValueError, "数据模式不同"):
                        with server.desktop_session(root, None):
                            self.fail("must not reuse other mode")
                    marker.write(" free")
                    marker.flush()
                    with server.desktop_session(root, None) as (_, port):
                        self.assertEqual(port, 8771)

    def test_explicit_port_does_not_acquire_default_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            with server.desktop_session(Path(tmp), 0) as lock:
                self.assertEqual(lock, (None, None))
            self.assertFalse((Path(tmp) / "data").exists())

    def test_open_uses_the_bound_port_and_has_a_text_fallback(self):
        out = StringIO()
        with patch("server.sys.platform", "darwin"), patch("server.subprocess.run") as opener, redirect_stdout(out):
            server.announce(8770, False)
            opener.assert_not_called()
            opener.return_value.returncode = 1
            server.announce(8770, True)
            opener.assert_called_once_with(["/usr/bin/open", "http://127.0.0.1:8770/"], check=False)
        self.assertIn("未能自动打开", out.getvalue())
        self.assertIn("http://127.0.0.1:8770/", out.getvalue())
