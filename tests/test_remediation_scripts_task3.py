"""Regression tests for Task 3: scripts/bridge P0/P1 bugs, perf, and diagnostics."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import MagicMock, patch

from scripts.check_runtime import check_runtime
from scripts.console.contacts import ContactsController
from scripts.console.offline import OfflineConsole
from scripts.console_data_bridge import BridgeError
from scripts.wechat.accounts.runtime import NativeRuntimeManager
from scripts.wechat.native.files import atomic_json
from scripts.wechat_native_transport import DLLS, NativeTransport, TransportError, verify_upstream


class Task3TransportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        # Create matching DLLs WITHOUT initializing a git repository (dirty/non-git tree must pass).
        for rel, (size, digest) in DLLS.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"\x00" * size)
        (self.root / "untracked-debug.txt").write_text("debug", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_verify_upstream_allows_untracked_files_without_git_while_checking_dll_fingerprints(self):
        # Patch _digest so our zero-filled placeholder DLLs match expected digests.
        digests = {str((self.root / rel).resolve()): d for rel, (_, d) in DLLS.items()}
        with patch("scripts.wechat_native_transport._digest", side_effect=lambda p: digests[str(Path(p).resolve())]), \
                patch("scripts.wechat_native_transport._git", side_effect=AssertionError("git must not be called")):
            result = verify_upstream(self.root)
        self.assertTrue(result["bridge_fingerprints_match"])

        # Corrupting a DLL size must still fail with bridge_fingerprint_mismatch.
        first_rel = next(iter(DLLS))
        (self.root / first_rel).write_bytes(b"corrupt")
        with self.assertRaisesRegex(TransportError, "bridge_fingerprint_mismatch"):
            verify_upstream(self.root)

    def test_transport_send_uses_lightweight_check_not_full_hash_and_is_locked(self):
        transport = NativeTransport(self.root, expected_self="wxid_bot")
        self.assertIsInstance(getattr(transport, "_lock", None), type(threading.RLock()))
        transport.pid = 1234
        transport.self_id = "wxid_bot"
        transport.loaded = True
        transport.started = True
        transport.channel = Obj(pending=False)
        transport._api = Obj(native=Obj(
            TEXT_DLL=str(self.root / "native/build_text/text_bridge.dll"),
            run=MagicMock(return_value={"code": 0, "pid": 1234, "cleanup_code": 0}),
        ))
        check_calls = []

        def spy_check(*, full=False, require_loaded=False, require_absent=False):
            check_calls.append(full)

        transport._check_runtime = spy_check
        result = transport.send("123@chatroom", "hello")
        self.assertEqual(result["code"], 0)
        self.assertEqual(check_calls, [False])

    def test_transport_does_not_swallow_keyboard_interrupt_and_marks_pending(self):
        transport = NativeTransport(self.root, expected_self="wxid_bot")
        transport.pid = 1234
        transport.self_id = "wxid_bot"
        transport.loaded = True
        transport.started = True
        transport.channel = Obj(pending=False)
        transport._check_runtime = lambda **kw: None
        transport._api = Obj(native=Obj(
            TEXT_DLL=str(self.root / "native/build_text/text_bridge.dll"),
            run=MagicMock(side_effect=KeyboardInterrupt()),
        ))
        with self.assertRaises(KeyboardInterrupt):
            transport.send("123@chatroom", "hello")
        self.assertTrue(transport.pending)
        self.assertFalse(transport.started)

    def test_transport_close_does_not_deadlock_when_native_call_is_inflight(self):
        transport = NativeTransport(self.root, expected_self="wxid_bot")
        transport.pid = 1234
        transport.self_id = "wxid_bot"
        transport.loaded = True
        transport.started = True
        transport.channel = Obj(pending=False)
        transport._check_runtime = lambda **kw: None
        entered = threading.Event()
        release = threading.Event()

        def blocking_run(*args, **kwargs):
            entered.set()
            release.wait(timeout=5)
            return {"code": 0, "pid": 1234, "cleanup_code": 0}

        transport._api = Obj(native=Obj(
            TEXT_DLL=str(self.root / "native/build_text/text_bridge.dll"),
            run=blocking_run,
        ))
        worker = threading.Thread(target=lambda: transport.send("123@chatroom", "hello"))
        worker.start()
        self.assertTrue(entered.wait(timeout=2))
        try:
            closed = transport.close()
            self.assertEqual(closed["state"], "UNKNOWN")
            self.assertTrue(closed["pending"])
        finally:
            release.set()
            worker.join(timeout=2)


class Task3HostScriptsTests(unittest.TestCase):
    def test_check_runtime_allows_edited_compose_yaml_without_sha256_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for d in ("runtime/astrbot/config", "runtime/roleplay", "plugins/astrbot_plugin_roleplay_gateway"):
                (root / d).mkdir(parents=True)
            # Custom compose.yaml (edited port/comment — different SHA-256 from old APPROVED_COMPOSE).
            (root / "compose.yaml").write_text("name: astrbot-roleplay\nservices:\n  astrbot:\n    image: test\n", encoding="utf-8")
            (root / "Dockerfile.astrbot").write_text("FROM scratch\n", encoding="utf-8")
            (root / "requirements-runtime.txt").write_text("regex==2026.9.29\n", encoding="utf-8")
            (root / "runtime/astrbot.env").write_text("ASTRBOT_DASHBOARD_INITIAL_PASSWORD=testpass\n", encoding="utf-8")
            (root / "runtime/astrbot/cmd_config.json").write_text(json.dumps({
                "dashboard": {"enable": True, "host": "0.0.0.0", "port": 6185, "username": "admin"},
                "provider_settings": {"enable": False},
                "disable_builtin_commands": True,
                "plugin_set": [],
            }), encoding="utf-8")
            (root / "runtime/astrbot/config/astrbot_plugin_roleplay_gateway_config.json").write_text(json.dumps({
                "mode": "neutral_receipt",
                "provider_id": "deepseek-flash-official",
                "native_enabled": False,
            }), encoding="utf-8")
            report = check_runtime(root)
            self.assertEqual(report["mode"], "personal-wechat")

            # Non-loopback port syntax & host network mode must be rejected semantically.
            from scripts.check_runtime import _validate_compose
            self.assertFalse(_validate_compose("services:\n  astrbot:\n    ports:\n      - '6198:6198'\n"))
            self.assertFalse(_validate_compose("services:\n  astrbot:\n    ports:\n      - '[::]:6198:6198'\n"))
            self.assertFalse(_validate_compose("services:\n  astrbot:\n    ports: ['0.0.0.0:6185:6185']\n"))
            self.assertFalse(_validate_compose("services:\n  astrbot:\n    image: a\n  other:\n    ports:\n      - '6185:6185'\n"))
            self.assertFalse(_validate_compose("services:\n  astrbot:\n    network_mode: host\n"))
            self.assertFalse(_validate_compose("# services:\n#   astrbot:\n"))
            self.assertTrue(_validate_compose("services:\n  astrbot:\n    ports: ['127.0.0.1:6185:6185']\n"))
            self.assertTrue(_validate_compose("services:\n  astrbot:\n    ports:\n      - '127.0.0.1:6185:6185' # comment\n"))

    def test_native_runtime_status_allows_small_negative_clock_jitter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            status_path = root / "status.json"
            # Simulate wall clock 1.0s behind status updated_at (NTP jitter).
            status_path.write_text(json.dumps({
                "account_id": "acc1", "session_id": "sess1",
                "connected": True, "updated_at": time.time() + 1.0,
                "permission_revision": "rev1",
            }), encoding="utf-8")
            mgr = NativeRuntimeManager(registry=Obj(), workspace=lambda _a: Obj())
            mgr._state.update(account_id="acc1", session_id="sess1", state="running")
            with patch("scripts.wechat.accounts.runtime.resolve_account_paths", return_value=Obj(status=status_path)):
                st = mgr.status()
            self.assertEqual(st["state"], "running")
            self.assertEqual(st["connection_state"], "connected")

    def test_native_runtime_apply_login_sessions_populates_cache_without_spawning_probes(self):
        mgr = NativeRuntimeManager(
            registry=Obj(list_accounts=lambda: [
                {"id": "acc1", "self_id": "wxid_a"},
                {"id": "acc2", "self_id": "wxid_b"},
            ]),
            workspace=lambda _a: Obj(),
        )
        mgr.apply_login_sessions({"sessions": [{"self_id": "wxid_a", "pid": 100, "registered_account_id": "acc1"}]})
        self.assertEqual(mgr._login_cache["acc1"][1]["login_state"], "logged_in")
        self.assertEqual(mgr._login_cache["acc2"][1]["login_state"], "logged_out")

    def test_offline_recover_export_without_snapshot_raises_bridge_error_not_type_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            console = OfflineConsole(root=Path(tmp))
            with self.assertRaises(BridgeError) as ctx:
                console.recover({"action": "export"})
            self.assertEqual(ctx.exception.code, "offline_snapshot_missing")

    def test_contacts_persist_survives_stale_lockfile_from_prior_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runtime").mkdir(parents=True)
            # Simulate stale lockfile left behind after a prior crash.
            (root / "runtime/.configure-gateway.lock").write_text("", encoding="utf-8")
            target = root / "runtime/sample.json"
            target.write_text('{"a": 1}\n', encoding="utf-8")
            ctrl = ContactsController(native=Obj(), offline=Obj(), launcher=Obj(), root=root)
            ctrl._persist([(target, target.read_bytes(), {"a": 2})])
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"a": 2})

            # Holding config_lock concurrently must reject with 409 configuration_locked (never 503).
            from scripts.configure_gateway import config_lock
            with config_lock(root / "runtime/.configure-gateway.lock"):
                with self.assertRaises(BridgeError) as ctx:
                    ctrl._persist([(target, target.read_bytes(), {"a": 3})])
            self.assertEqual(ctx.exception.code, "configuration_locked")
            self.assertEqual(ctx.exception.status, 409)

    def test_atomic_json_uses_unique_temp_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Pre-create the old fixed `.tmp` file as a directory to prove atomic_json does not collide with it.
            (root / "data.json.tmp").mkdir()
            target = root / "data.json"
            atomic_json(target, {"ok": True})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"ok": True})

    def test_desktop_entry_messages_do_not_hardcode_d_drive(self):
        from scripts import desktop_entry
        src = Path(desktop_entry.__file__).read_text(encoding="utf-8")
        self.assertNotIn("D 盘", src)

    def test_astrbot_launcher_maps_all_startup_error_codes(self):
        from scripts import astrbot_launcher
        for code in ("console_server_project_mismatch", "console_upgrade_requires_stopped_robot",
                     "console_python_missing", "console_server_unavailable", "console_server_version_mismatch"):
            msg = astrbot_launcher.startup_error_message(code)
            self.assertTrue(msg and msg != code)


if __name__ == "__main__":
    unittest.main()
