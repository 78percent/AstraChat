"""Local desktop entry checks; never start the real launcher or show a dialog."""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
TEST_OUTPUT = ROOT / "dist" / "local-desktop" / "_tests"


class ScopedTestCase(unittest.TestCase):
    module_name = "scripts.desktop_entry"

    def setUp(self):
        self.assertIsNotNone(
            importlib.util.find_spec(self.module_name),
            f"{self.module_name} has not been implemented",
        )
        self.module = importlib.import_module(self.module_name)
        TEST_OUTPUT.mkdir(parents=True, exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="entry-", dir=TEST_OUTPUT)
        self.tmp = Path(temporary.name).resolve()
        self.assertTrue(self.tmp.is_relative_to(TEST_OUTPUT.resolve()))
        self.addCleanup(temporary.cleanup)

    def make_project(self, name="项目 Astra Chat"):
        root = self.tmp / name
        for relative in (
            "scripts/astrbot_launcher.py",
            ".runtime/wechat-native/.venv/Scripts/pythonw.exe",
        ):
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"")
        return root

    def frozen(self, executable, target=None):
        bundle = self.tmp / "_MEI入口"
        bundle.mkdir(exist_ok=True)
        if target is not None:
            (bundle / "desktop-target.json").write_text(
                json.dumps({"project_root": str(target)}, ensure_ascii=False),
                encoding="utf-8",
            )
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        self.enterContext(patch.object(sys, "_MEIPASS", str(bundle), create=True))
        self.enterContext(patch.object(sys, "executable", str(executable)))
        return bundle


class RootSelectionTests(ScopedTestCase):
    def test_source_root_does_not_follow_caller_cwd(self):
        root = self.make_project()
        unrelated = self.tmp / "unrelated"
        unrelated.mkdir()
        old_cwd = Path.cwd()
        self.addCleanup(os.chdir, old_cwd)
        os.chdir(unrelated)
        with patch.object(self.module, "__file__", str(root / "scripts/desktop_entry.py")):
            self.assertEqual(self.module.resolve_project_root(), root)

    def test_explicit_unicode_root_overrides_embedded_and_exe_location(self):
        chosen = self.make_project()
        other = self.make_project("old-project")
        self.frozen(other / "AstraChat.exe", other)
        self.assertEqual(self.module.resolve_project_root(str(chosen)), chosen)

    def test_relative_override_is_not_resolved_against_cwd(self):
        with self.assertRaisesRegex(self.module.EntryError, "绝对路径"):
            self.module.resolve_project_root("relative/project")

    def test_copied_exe_uses_embedded_root(self):
        root = self.make_project()
        self.frozen(self.tmp / "Desktop/AstraChat.exe", root)
        self.assertEqual(self.module.resolve_project_root(), root)

    def test_embedded_target_takes_priority_over_adjacent_project(self):
        target = self.make_project("D-target")
        adjacent = self.make_project("old-copy")
        self.frozen(adjacent / "AstraChat.exe", target)
        self.assertEqual(self.module.resolve_project_root(), target)

    def test_missing_embedded_target_never_silently_uses_an_old_copy(self):
        missing = self.tmp / "missing-D-target"
        adjacent = self.make_project("old-copy")
        self.frozen(adjacent / "AstraChat.exe", missing)
        root = self.module.resolve_project_root()
        self.assertEqual(root, missing)
        with self.assertRaises(self.module.EntryError):
            self.module.build_launch_command(root)

    def test_no_metadata_discovers_project_above_dist(self):
        root = self.make_project()
        self.frozen(root / "dist/local-desktop/AstraChat.exe")
        self.assertEqual(self.module.resolve_project_root(), root)

    def test_no_metadata_discovers_adjacent_project_directory(self):
        root = self.make_project("astrbot-roleplay")
        self.frozen(self.tmp / "AstraChat.exe")
        self.assertEqual(self.module.resolve_project_root(), root)

    def test_no_metadata_never_uses_a_valid_project_in_caller_cwd(self):
        root = self.make_project()
        self.frozen(self.tmp / "unrelated/deep/bin/AstraChat.exe")
        old_cwd = Path.cwd()
        self.addCleanup(os.chdir, old_cwd)
        os.chdir(root)
        with self.assertRaisesRegex(self.module.EntryError, "--project-root"):
            self.module.resolve_project_root()

    def test_malformed_embedded_metadata_reports_a_visible_error(self):
        root = self.make_project()
        bundle = self.frozen(root / "AstraChat.exe")
        (bundle / "desktop-target.json").write_text("not json", encoding="utf-8")
        with patch.object(self.module, "show_message") as dialog:
            with patch.object(self.module.subprocess, "Popen") as spawn:
                self.assertEqual(self.module.main([]), 1)
        dialog.assert_called_once()
        self.assertIn("构建", dialog.call_args.args[0])
        spawn.assert_not_called()

    def test_relative_embedded_metadata_is_rejected(self):
        self.frozen(self.tmp / "AstraChat.exe", "relative/project")
        with self.assertRaisesRegex(self.module.EntryError, "绝对路径"):
            self.module.resolve_project_root()


class LaunchTests(ScopedTestCase):
    def test_command_uses_native_pythonw_and_only_existing_shell(self):
        root = self.make_project('中文 space & shell')
        self.assertEqual(self.module.build_launch_command(root), [
            str(root / ".runtime/wechat-native/.venv/Scripts/pythonw.exe"),
            "-X", "utf8", str(root / "scripts/astrbot_launcher.py"),
        ])

    def test_missing_launcher_is_reported_without_starting_anything(self):
        root = self.make_project()
        missing = root / "scripts/astrbot_launcher.py"
        missing.unlink()
        self.assert_missing(root, missing)

    def test_missing_native_pythonw_is_reported_without_falling_back(self):
        root = self.make_project()
        missing = root / ".runtime/wechat-native/.venv/Scripts/pythonw.exe"
        missing.unlink()
        self.assert_missing(root, missing)

    def assert_missing(self, root, missing):
        with patch.object(self.module, "show_message") as dialog:
            with patch.object(self.module.subprocess, "Popen") as spawn:
                self.assertEqual(self.module.main(["--project-root", str(root)]), 1)
        spawn.assert_not_called()
        dialog.assert_called_once()
        self.assertIn(str(missing), dialog.call_args.args[0])
        self.assertFalse((root / "dist").exists())

    def test_shell_launch_is_hidden_with_correct_cwd_and_waited_for(self):
        root = self.make_project()
        process = Mock()
        process.wait.return_value = 0
        with patch.object(self.module.subprocess, "Popen", return_value=process) as spawn:
            with patch.object(self.module, "reset_dll_search_path") as reset:
                with patch.object(self.module, "show_message") as dialog:
                    self.assertEqual(self.module.main(["--project-root", str(root)]), 0)
        args, kwargs = spawn.call_args
        self.assertEqual(args[0], self.module.build_launch_command(root))
        self.assertEqual(kwargs["cwd"], str(root))
        self.assertFalse(kwargs["shell"])
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertEqual(kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)
        self.assertEqual(kwargs["stdout"], kwargs["stderr"])
        self.assertEqual(Path(kwargs["stderr"].name), root / "dist/local-desktop/launcher.log")
        self.assertEqual(kwargs["env"]["PYTHONUTF8"], "1")
        process.wait.assert_called_once_with()
        reset.assert_called_once_with()
        dialog.assert_not_called()

    def test_spawn_oserror_has_friendly_visible_failure(self):
        root = self.make_project()
        with patch.object(self.module.subprocess, "Popen", side_effect=OSError("Access denied")):
            with patch.object(self.module, "show_message") as dialog:
                self.assertEqual(self.module.main(["--project-root", str(root)]), 1)
        self.assertIn("Access denied", dialog.call_args.args[0])
        self.assertIn("无法", dialog.call_args.args[0])

    def test_nonzero_child_exit_is_not_silently_reported_as_success(self):
        root = self.make_project()
        process = Mock()
        process.wait.return_value = 7
        with patch.object(self.module.subprocess, "Popen", return_value=process):
            with patch.object(self.module, "show_message") as dialog:
                self.assertEqual(self.module.main(["--project-root", str(root)]), 1)
        message = dialog.call_args.args[0]
        self.assertIn("7", message)
        self.assertIn("launcher.log", message)

    def test_bad_arguments_are_visible_and_never_forwarded(self):
        for argv in (["--start-robot"], ["--project-root"], ["--project-ro", "D:\\"]):
            with self.subTest(argv=argv):
                with patch.object(self.module, "show_message") as dialog:
                    with patch.object(self.module.subprocess, "Popen") as spawn:
                        self.assertEqual(self.module.main(argv), 1)
                dialog.assert_called_once()
                spawn.assert_not_called()

    def test_help_is_visible_without_launching(self):
        with patch.object(self.module, "show_message") as dialog:
            with patch.object(self.module.subprocess, "Popen") as spawn:
                self.assertEqual(self.module.main(["--help"]), 0)
        self.assertIn("--project-root", dialog.call_args.args[0])
        spawn.assert_not_called()

    def test_inherited_build_python_settings_are_removed_not_mutated(self):
        root = self.make_project()
        inherited = {
            "PATH": r"C:\Windows\System32", "KEEP_ME": "yes",
            "PYTHONHOME": "old-home", "PYTHONPATH": "old-path",
            "VIRTUAL_ENV": "old-venv", "_PYI_APPLICATION_HOME_DIR": "old-bundle",
            "_MEIPASS2": "old-bundle",
        }
        with patch.dict(os.environ, inherited, clear=True):
            before = dict(os.environ)
            result = self.module.child_environment(root)
            self.assertEqual(dict(os.environ), before)
        for key in ("PYTHONHOME", "PYTHONPATH", "_PYI_APPLICATION_HOME_DIR", "_MEIPASS2"):
            self.assertNotIn(key, result)
        self.assertEqual(result["VIRTUAL_ENV"], str(root / ".runtime/wechat-native/.venv"))
        self.assertEqual(result["KEEP_ME"], "yes")
        self.assertEqual(result["PYTHONUTF8"], "1")

    def test_frozen_wrapper_resets_windows_dll_search_before_launch(self):
        root = self.make_project()
        self.frozen(root / "AstraChat.exe", root)
        api = Mock(return_value=1)
        with patch.object(self.module.ctypes.windll.kernel32, "SetDllDirectoryW", api):
            self.module.reset_dll_search_path()
        api.assert_called_once_with(None)

    def test_error_dialog_uses_wide_windows_api(self):
        message = "无法打开：D:\\中文路径\\pythonw.exe"
        api = Mock(return_value=1)
        with patch.object(self.module.ctypes.windll.user32, "MessageBoxW", api):
            self.module.show_message(message)
        args = api.call_args.args
        self.assertEqual(args[1], message)
        self.assertEqual(args[2], "AstraChat")
        self.assertTrue(args[3] & 0x10)

    def test_log_creation_error_is_visible_without_spawning(self):
        root = self.make_project()
        (root / "dist").write_text("not a directory", encoding="utf-8")
        with patch.object(self.module, "show_message") as dialog:
            with patch.object(self.module.subprocess, "Popen") as spawn:
                self.assertEqual(self.module.main(["--project-root", str(root)]), 1)
        dialog.assert_called_once()
        spawn.assert_not_called()


class BuildTests(ScopedTestCase):
    module_name = "scripts.build_local_exe"

    def test_pyinstaller_build_is_windowed_and_contains_only_entry_and_target(self):
        root = self.make_project()
        output = root / "dist/local-desktop"
        python = output / "_build/venv/Scripts/python.exe"
        metadata = output / "_build/desktop-target.json"
        command = self.module.pyinstaller_command(root, python, metadata)
        self.assertEqual(command[:4], [str(python), "-B", "-m", "PyInstaller"])
        self.assertIn("--onefile", command)
        self.assertIn("--windowed", command)
        self.assertIn("--noupx", command)
        self.assertEqual(command[command.index("--distpath") + 1], str(output))
        self.assertEqual(command[-1], str(root / "scripts/desktop_entry.py"))
        self.assertEqual(command.count("--add-data"), 1)
        self.assertEqual(command[command.index("--add-data") + 1], f"{metadata}:.")
        for flag in ("--workpath", "--specpath"):
            self.assertTrue(Path(command[command.index(flag) + 1]).is_relative_to(output))
        self.assertNotIn("--collect-all", command)
        self.assertFalse(any("astrbot_launcher.py" in arg for arg in command))

    def test_build_caches_and_temp_files_are_scoped_to_owned_output(self):
        output = self.tmp / "dist/local-desktop"
        with patch.dict(os.environ, {"PYTHONPATH": "unrelated", "PYTHONHOME": "old"}):
            env = self.module.build_environment(output)
        for key in ("PYINSTALLER_CONFIG_DIR", "TEMP", "TMP"):
            self.assertTrue(Path(env[key]).is_relative_to(output))
        self.assertEqual(env["PYTHONDONTWRITEBYTECODE"], "1")
        self.assertNotIn("PYTHONPATH", env)
        self.assertNotIn("PYTHONHOME", env)


if __name__ == "__main__":
    unittest.main()
