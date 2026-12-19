import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from maw import startup_probe


class StartupProbeTests(unittest.TestCase):
    def tearDown(self):
        startup_probe.begin(gui=False)

    def test_gui_records_entry_then_ready_and_does_not_inherit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            attempt = root / "maw-startup-probe-12-345-0"
            attempt.mkdir()
            with patch.dict(os.environ, {
                "MAW_STARTUP_PROBE_DIR": str(attempt), "MAW_STARTUP_PROBE_ROOT": str(root),
            }):
                startup_probe.begin(gui=True)
                self.assertNotIn("MAW_STARTUP_PROBE_DIR", os.environ)
                self.assertNotIn("MAW_STARTUP_PROBE_ROOT", os.environ)
                self.assertTrue((attempt / "python-entry").is_file())
                self.assertFalse((attempt / "launcher-ready").exists())
                startup_probe.report_stage("webview-starting")
                startup_probe.report_stage("launcher-page-loaded")
                self.assertTrue((attempt / "webview-starting").is_file())
                self.assertTrue((attempt / "launcher-page-loaded").is_file())
                self.assertFalse((attempt / "launcher-ready").exists())
                startup_probe.report_stage("../unrecognised")
                self.assertFalse((root / "unrecognised").exists())
                startup_probe.report_launcher(ready=True)
                self.assertTrue((attempt / "launcher-ready").is_file())

    def test_cli_or_unrecognised_directory_does_not_publish(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            attempt = root / "maw-startup-probe-12-345-0"
            attempt.mkdir()
            with patch.dict(os.environ, {"MAW_STARTUP_PROBE_DIR": str(attempt), "MAW_STARTUP_PROBE_ROOT": str(root)}):
                startup_probe.begin(gui=False)
                startup_probe.report_launcher(ready=False)
            with patch.dict(os.environ, {"MAW_STARTUP_PROBE_DIR": str(root), "MAW_STARTUP_PROBE_ROOT": str(root)}):
                startup_probe.begin(gui=True)
                startup_probe.report_launcher(ready=True)
            self.assertEqual([], list(attempt.iterdir()))
            self.assertFalse((root / "launcher-ready").exists())

    def test_gui_error_keeps_existing_dialog_and_exception_owner(self):
        import maw_gui

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            attempt = root / "maw-startup-probe-12-345-0"
            attempt.mkdir()
            error = RuntimeError("test startup failure")

            def show_hint(**_kwargs):
                self.assertTrue((attempt / "python-error-reported").is_file())

            with patch.dict(os.environ, {
                "MAW_STARTUP_PROBE_DIR": str(attempt), "MAW_STARTUP_PROBE_ROOT": str(root),
            }), patch("maw_gui.sys.platform", "win32"), \
                    patch("maw_gui.main", side_effect=error), \
                    patch("maw_gui._write_startup_error_log", return_value=None), \
                    patch("maw_gui._show_unknown_startup_hint", side_effect=show_hint) as hint:
                with self.assertRaises(RuntimeError) as raised:
                    maw_gui.run_entrypoint([])
            self.assertIs(raised.exception, error)
            hint.assert_called_once()
