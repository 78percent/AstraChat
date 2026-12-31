"""Offline guarded configuration and rollback fixtures."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("configure_gateway", PROJECT / "scripts/configure_gateway.py")
assert SPEC and SPEC.loader
gateway = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gateway)


class ConfigureGatewayTests(unittest.TestCase):
    def setUp(self):
        base = PROJECT / "work/test-configure-gateway"
        base.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="gateway-", dir=base)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root / "runtime"
        (self.runtime / "astrbot").mkdir(parents=True)
        self.source_path = self.root / "persona-source.txt"
        self.source_path.write_bytes(b"synthetic source")
        self.config_path = self.runtime / "astrbot/cmd_config.json"
        self.config_path.write_bytes(b'{"unrelated":true}\n')
        self.plugin_path = self.runtime / gateway.PLUGIN_FILE

    def make_plan(self):
        files = [(self.plugin_path, b'{"mode":"roleplay_stream"}\n'),
                 (self.config_path, b'{"unrelated":true,"changed":true}\n')]
        return {
            "root": self.root, "runtime": self.runtime,
            "read_only_guards": {self.source_path: self.source_path.read_bytes()},
            "files": [(path, gateway.read_optional(path), data) for path, data in files],
        }


    def test_second_replace_failure_restores_new_file_absence(self):
        before = self.config_path.read_bytes()
        original_replace = gateway.os.replace
        count = 0
        def fail_once(source, target):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError("simulated replacement failure")
            return original_replace(source, target)
        with patch.object(gateway.os, "replace", side_effect=fail_once):
            with self.assertRaisesRegex(gateway.ConfigurationError, "apply_failed_rolled_back"):
                gateway.apply_plan(self.make_plan())
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(self.plugin_path.exists())
        self.assertFalse((self.runtime / ".configure-gateway.lock").exists())
        self.assertEqual(list(self.runtime.rglob(".gateway-*.tmp")), [])

    def test_first_replace_failure_removes_reserved_new_file(self):
        before = self.config_path.read_bytes()
        with patch.object(gateway.os, "replace", side_effect=OSError("simulated")):
            with self.assertRaisesRegex(gateway.ConfigurationError, "apply_failed_rolled_back"):
                gateway.apply_plan(self.make_plan())
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(self.plugin_path.exists())

    def test_concurrent_new_file_is_not_overwritten(self):
        plan = self.make_plan()
        self.plugin_path.parent.mkdir(parents=True)
        self.plugin_path.write_text('{"user_owned":true}', "utf-8")
        before = self.plugin_path.read_bytes()
        with self.assertRaisesRegex(gateway.ConfigurationError, "runtime_changed_since_plan"):
            gateway.apply_plan(plan)
        self.assertEqual(self.plugin_path.read_bytes(), before)

    def test_read_only_input_change_before_lock_prevents_output_writes(self):
        plan = self.make_plan()
        inputs_path = self.source_path
        changed = inputs_path.read_bytes() + b"\n"
        original_open = Path.open
        lock = self.runtime / ".configure-gateway.lock"
        def mutate_before_lock(path, *args, **kwargs):
            if path == lock and args and args[0] in ("x", "a+b"):
                inputs_path.write_bytes(changed)
            return original_open(path, *args, **kwargs)
        before = self.config_path.read_bytes()
        with patch.object(Path, "open", mutate_before_lock):
            with self.assertRaisesRegex(gateway.ConfigurationError, "read_only_guard_changed_since_plan"):
                gateway.apply_plan(plan)
        self.assertEqual(inputs_path.read_bytes(), changed)
        self.assertEqual(self.config_path.read_bytes(), before)
        self.assertFalse(self.plugin_path.exists())
        self.assertFalse((self.runtime / "backups").exists())
        self.assertFalse(lock.exists())

    def test_read_only_guard_change_during_first_or_last_replace_rolls_back_outputs(self):
        source = self.root / "external-source.txt"
        source.write_bytes(b"synthetic source before")
        original_replace = gateway.atomic_replace
        for change_number in (1, 2):
            with self.subTest(replacement=change_number):
                source.write_bytes(b"synthetic source before")
                plan = self.make_plan()
                plan["read_only_guards"][source] = source.read_bytes()
                before = self.config_path.read_bytes()
                count = 0
                changed = b"synthetic source concurrently edited"
                def replace_and_edit(path, data, expected):
                    nonlocal count
                    self.assertNotIn(path, plan["read_only_guards"])
                    original_replace(path, data, expected)
                    count += 1
                    if count == change_number:
                        source.write_bytes(changed)
                with patch.object(gateway, "atomic_replace", side_effect=replace_and_edit):
                    with self.assertRaisesRegex(gateway.ConfigurationError, "apply_failed_rolled_back"):
                        gateway.apply_plan(plan)
                self.assertEqual(self.config_path.read_bytes(), before)
                self.assertFalse(self.plugin_path.exists())
                self.assertEqual(source.read_bytes(), changed)
                self.assertFalse((self.runtime / ".configure-gateway.lock").exists())
                self.assertEqual(list(self.runtime.rglob(".gateway-*.tmp")), [])
                for backup in (self.runtime / "backups").iterdir():
                    self.assertFalse((backup / source.name).exists())
                    self.assertEqual(json.loads((backup / "status.json").read_text("utf-8"))["status"],
                                     "apply_failed_rolled_back")

    def test_read_only_guards_cannot_escape_root_overlap_outputs_or_omit_root(self):
        outside = self.root.parent / (self.root.name + "-outside.txt")
        outside.write_bytes(b"synthetic outside fixture")
        self.addCleanup(outside.unlink)
        cases = (({outside: outside.read_bytes()}, "read_only_guard_outside_root"),
                 ({self.config_path: self.config_path.read_bytes()}, "read_only_guard_conflicts_with_output"),
                 ({self.root / "missing.txt": b"expected"}, "read_only_guard_changed_since_plan"),
                 ({self.root / "bad.txt": None}, "invalid_read_only_guards"))
        for guards, code in cases:
            with self.subTest(code=code):
                plan = self.make_plan()
                plan["read_only_guards"] = guards
                with self.assertRaisesRegex(gateway.ConfigurationError, code):
                    gateway.apply_plan(plan)
                self.assertFalse(self.plugin_path.exists())
                self.assertFalse((self.runtime / "backups").exists())
        plan = self.make_plan()
        plan.pop("root")
        with self.assertRaisesRegex(gateway.ConfigurationError, "invalid_read_only_guard_root"):
            gateway.apply_plan(plan)

    def test_unchanged_plan_still_checks_read_only_guards(self):
        gateway.apply_plan(self.make_plan())
        plan = self.make_plan()
        self.assertTrue(all(before == after for _, before, after in plan["files"]))
        backups = list((self.runtime / "backups").iterdir())
        inputs_path = self.source_path
        inputs_path.write_bytes(inputs_path.read_bytes() + b"\n")
        with self.assertRaisesRegex(gateway.ConfigurationError, "read_only_guard_changed_since_plan"):
            gateway.apply_plan(plan)
        self.assertEqual(list((self.runtime / "backups").iterdir()), backups)
        self.assertFalse((self.runtime / ".configure-gateway.lock").exists())

    def test_path_escape_is_rejected(self):
        with self.assertRaisesRegex(gateway.ConfigurationError, "path_outside_root"):
            gateway.checked_path(self.runtime, "../outside.json")


if __name__ == "__main__":
    unittest.main()
