"""Migration regressions; never operate real Docker or WeChat."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from scripts import start_wechat_desktop as startup
from scripts import astrbot_launcher as desktop


def mounts(root):
    return [{"Destination": target, "Source": str(root / local), "RW": writable}
            for local, target, writable in [
                ("runtime/astrbot", "/AstrBot/data", True),
                ("runtime/roleplay", "/AstrBot/data/roleplay", True),
                ("plugins/astrbot_plugin_roleplay_gateway", "/AstrBot/data/plugins/astrbot_plugin_roleplay_gateway", False)]]


class MigrationTests(unittest.TestCase):
    def test_old_mount_is_rejected_before_container_start(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "current"
            inspection = {"State": {"Running": False}, "Mounts": mounts(Path(folder) / "old")}
            with patch.object(startup, "ROOT", root), patch.object(startup, "command", return_value=SimpleNamespace(returncode=0, stdout="container")) as command, patch.object(startup, "json_command", return_value=inspection):
                with self.assertRaisesRegex(startup.StartupError, "^astrbot_mount_mismatch$"):
                    startup.start_astrbot("docker")
                self.assertEqual(command.call_count, 1)

    def test_current_mounts_allow_running_container(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inspection = {"State": {"Running": True, "StartedAt": "2026-11-22T12:00:00Z"}, "Mounts": mounts(root)}
            with patch.object(startup, "ROOT", root), patch.object(startup, "command", return_value=SimpleNamespace(returncode=0, stdout="container")) as command, patch.object(startup, "json_command", return_value=inspection):
                self.assertGreater(startup.start_astrbot("docker"), 0)
                self.assertEqual(command.call_count, 1)

    def test_missing_mount_evidence_is_not_accepted(self):
        with patch.object(startup, "command", return_value=SimpleNamespace(returncode=0, stdout="container")), patch.object(startup, "json_command", return_value={"State": {"Running": True}}):
            with self.assertRaisesRegex(startup.StartupError, "^astrbot_mount_mismatch$"):
                startup.start_astrbot("docker")

    def test_server_uses_native_python_not_copied_uv_launcher(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            native = root / ".runtime/wechat-native/.venv/Scripts/pythonw.exe"
            native.parent.mkdir(parents=True)
            native.touch()
            with patch.object(desktop, "ROOT", root):
                self.assertEqual(desktop.server_python(), native)

    def test_server_fails_explicitly_when_interpreter_missing(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(desktop, "ROOT", Path(folder)):
            with self.assertRaisesRegex(RuntimeError, "console_python_missing"):
                desktop.server_python()

    def test_health_from_other_directory_is_refused(self):
        with self.assertRaisesRegex(RuntimeError, "console_server_project_mismatch"):
            desktop.require_server_project({"projectRoot": str(desktop.ROOT / "other")})


if __name__ == "__main__":
    unittest.main()
