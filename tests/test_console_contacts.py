"""Contact regression specifications. Only temporary configuration/registry files.

Not executed after the user's renewed no-tests instruction on 2026-11-22.
"""
from contextlib import nullcontext
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

from plugins.astrbot_plugin_roleplay_gateway.storage import atomic_json
from scripts.console_data_bridge import BridgeError
from scripts.console.native_accounts import NativeAccountsController
from scripts.wechat.accounts.registry import Registry
from scripts.wechat.native.bridge_core import BridgeSettings, COMMIT, PLATFORM, URL


class ContactTests(unittest.TestCase):
    def setUp(self):
        from scripts.console.contacts import ContactsController
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.plugin_path = self.root / "runtime/astrbot/config/astrbot_plugin_roleplay_gateway_config.json"
        self.host_path = self.root / "config/wechat-native-bridge.local.json"
        self.config = dict(native_enabled=True, native_platform_id=PLATFORM, native_self_id="wxid_fixture_self",
            native_bridge_token="a" * 64, native_allowed_group_ids=["123@chatroom"], native_allowed_private_ids=[],
            native_admin_ids=["wxid_admin"], native_group_voice_ai_wake=False, wake_names=["unchanged"],
            mode="roleplay_stream", provider_id="deepseek-flash-official", persona_id="fixture-role",
            persona_name="Fixture", persona_filename="fixture.txt", persona_sha256="b" * 64,
            unrelated={"api_key":"SYNTHETIC_SECRET_CANARY"})
        self.host = dict(enabled=True, expected_self="wxid_fixture_self", token="a" * 64,
            platform_id=PLATFORM, url=URL, upstream_commit=COMMIT, allowed_room="123@chatroom",
            allowed_rooms=["123@chatroom"], private_peer=None, private_peers=[])
        atomic_json(self.plugin_path, self.config)
        atomic_json(self.host_path, self.host)
        self.offline = Obj(lock=threading.RLock(), work_lock=threading.Lock(), online=False, current=lambda:None,
            fetch=Mock(return_value={"sessions":[dict(channel="native",kind="private",peerId="wxid_seen",peerLabel="Known friend")]}))
        self.launcher = Obj(lock=threading.Lock(), status=Mock(return_value={"stage":"stopped","active":False,"connected":False}))
        self.native = object.__new__(NativeAccountsController)
        self.native.registry = Registry(self.root / "registry.sqlite3")
        self.native._mutation_lock = threading.RLock()
        self.native._owned = nullcontext
        self.native._discover = Mock()
        self.native.runtime = Obj(_io_lock=threading.RLock(), _operation=threading.Lock(),
            status=lambda:dict(account_id=None,state="stopped"))
        self.sync_allowed = Mock()
        self.native.workspace = lambda _:Obj(sync_allowed=self.sync_allowed)
        self.native._application = lambda _:"saved"
        self.patch_root = patch("scripts.console.native_accounts.ROOT", self.root)
        self.patch_root.start()
        self.addCleanup(self.patch_root.stop)
        self.contacts = ContactsController(self.native, self.offline, self.launcher, root=self.root)

    def read(self, path):
        return json.loads(path.read_text("utf-8"))

    def test_legacy_read_is_whitelisted_and_discovers_only_real_snapshot_peers(self):
        before = self.plugin_path.read_bytes(), self.host_path.read_bytes()
        result = self.contacts.get("")
        self.assertEqual(result["contacts"][0]["peerId"], "123@chatroom")
        self.assertTrue(result["contacts"][0]["enabled"])
        self.assertEqual(result["discovered"][0]["peerId"], "wxid_seen")
        for row in result["contacts"] + result["discovered"]:
            self.assertEqual(set(row), {"id","peerId","name","kind","enabled"})
        self.assertNotIn("SYNTHETIC_SECRET_CANARY", json.dumps(result))
        self.assertNotIn("a" * 64, json.dumps(result))
        self.assertEqual(before, (self.plugin_path.read_bytes(), self.host_path.read_bytes()))

    def test_legacy_register_disable_enable_remove_persists_both_scopes_without_history_loss(self):
        history = self.root / "runtime/astrbot/plugin_data/keep-history.sqlite3"
        history.parent.mkdir(parents=True)
        history.write_bytes(b"synthetic-history-must-remain")
        created = self.contacts.post(dict(op="register", peerId="wxid_seen", kind="private", name="Friend"))
        self.assertFalse(created["contact"]["enabled"])
        self.assertTrue(created["saved"])
        self.assertFalse(created["applied"])
        self.assertEqual(self.read(self.host_path)["private_peers"], [])
        self.contacts.post(dict(op="update", peerId="wxid_seen", kind="private", enabled=True))
        self.assertEqual(self.read(self.host_path)["private_peers"], ["wxid_seen"])
        self.assertEqual(self.read(self.plugin_path)["native_allowed_private_ids"], ["wxid_seen"])
        BridgeSettings.parse(self.read(self.host_path))
        self.contacts.post(dict(op="remove", peerId="wxid_seen", kind="private"))
        self.assertEqual(self.read(self.host_path)["private_peers"], [])
        self.assertEqual(self.read(self.plugin_path)["native_allowed_private_ids"], [])
        self.assertEqual(history.read_bytes(), b"synthetic-history-must-remain")
        stored = self.read(self.plugin_path)
        for key in ("native_admin_ids","native_group_voice_ai_wake","wake_names","native_bridge_token","unrelated"):
            self.assertEqual(stored[key], self.config[key])
        self.assertEqual(self.contacts.get("")["discovered"][0]["peerId"], "wxid_seen")

    def test_live_legacy_returns_truthful_stop_required_without_saving_or_queuing(self):
        before = self.plugin_path.read_bytes(), self.host_path.read_bytes()
        self.launcher.status.return_value = dict(stage="ready",active=True,connected=True)
        result = self.contacts.post(dict(op="update",peerId="123@chatroom",kind="group",enabled=False))
        self.assertEqual(result["application"], "restart_required")
        self.assertEqual({k:result[k] for k in ("saved","applied","pending","restart_required")},
                         dict(saved=False,applied=False,pending=False,restart_required=True))
        self.assertTrue(result["contact"]["enabled"])
        self.assertEqual(before, (self.plugin_path.read_bytes(), self.host_path.read_bytes()))

    def test_legacy_mismatch_is_not_silently_normalized_or_reported_enabled(self):
        atomic_json(self.host_path, {**self.host,"allowed_rooms":[],"allowed_room":""})
        self.assertFalse(self.contacts.get("")["contacts"][0]["enabled"])
        with self.assertRaises(BridgeError) as ctx:
            self.contacts.post(dict(op="update",peerId="123@chatroom",kind="group",enabled=True))
        self.assertEqual(ctx.exception.code, "legacy_scope_mismatch")

    def test_managed_uses_registry_controller_and_isolates_accounts(self):
        a = self.native.registry.register_account("wxid_account_a", "Account A")["id"]
        b = self.native.registry.register_account("wxid_account_b", "Account B")["id"]
        self.native.registry.observe(a, "private", "wxid_seen", "Observed")
        self.native.registry.observe(b, "private", "wxid_other", "Other")
        registered = self.contacts.post(dict(op="register",accountId=a,peerId="wxid_seen",kind="private"))
        self.assertFalse(registered["contact"]["enabled"])
        self.contacts.post(dict(op="update",accountId=a,peerId="wxid_seen",kind="private",enabled=True,name="Renamed"))
        self.assertEqual(self.native.registry.allowed(a)["private_ids"], ["wxid_seen"])
        self.assertEqual(self.contacts.get("accountId="+b)["contacts"], [])
        self.sync_allowed.assert_called()
        self.contacts.post(dict(op="remove",accountId=a,peerId="wxid_seen",kind="private"))
        row = self.native.registry.get_conversation(a, registered["contact"]["id"])
        self.assertFalse(row["registered"])
        self.assertFalse(row["enabled"])
        self.assertEqual(row["source_name"], "Observed")

    def test_validation_before_any_write_and_archived_accounts(self):
        before = self.plugin_path.read_bytes(), self.host_path.read_bytes()
        bad = [dict(op="register",kind="group",peerId="wxid_seen"),
               dict(op="register",kind="private",peerId="123@chatroom"),
               dict(op="register",kind="private",peerId="wxid_fixture_self"),
               dict(op="register",kind="private",peerId="wxid_seen",enabled="false"),
               dict(op="update",kind="group",peerId="123@chatroom",name="bad\nname"),
               dict(op="remove",kind="group",peerId="123@chatroom",extra="forbidden")]
        for payload in bad:
            with self.assertRaises(BridgeError):
                self.contacts.post(payload)
        for query in ("accountId=../unsafe","accountId=","accountId=a&accountId=b","unknown=true"):
            with self.assertRaises(BridgeError):
                self.contacts.get(query)
        self.assertEqual(before, (self.plugin_path.read_bytes(), self.host_path.read_bytes()))
        identity = self.native.registry.register_account("wxid_account_a", "Account A")["id"]
        self.native.registry.archive_account(identity)
        with self.assertRaises(BridgeError) as ctx:
            self.contacts.post(dict(op="register",accountId=identity,peerId="wxid_seen",kind="private"))
        self.assertEqual(ctx.exception.code, "account_archived")

    def test_failed_second_file_write_rolls_back_the_first(self):
        from scripts.console import contacts
        before = self.plugin_path.read_bytes(), self.host_path.read_bytes()
        original = contacts.atomic_replace
        def fail_host(path, data, expected):
            if path == self.host_path:
                raise OSError("synthetic disk failure")
            return original(path, data, expected)
        with patch.object(contacts, "atomic_replace", side_effect=fail_host):
            with self.assertRaises(BridgeError):
                self.contacts.post(dict(op="update",kind="group",peerId="123@chatroom",enabled=False))
        self.assertEqual(before, (self.plugin_path.read_bytes(), self.host_path.read_bytes()))


class ContactRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import the real handlers without creating the real registry or runtime manager.
        cls.contacts = Obj(get=Mock(return_value={"contacts":[],"discovered":[]}), post=Mock(return_value={"saved":True}))
        spec = importlib.util.spec_from_file_location("contact_fixture_server", Path(__file__).parents[1]/"scripts/serve_console_preview.py")
        cls.server = importlib.util.module_from_spec(spec)
        with patch("scripts.console.native_accounts.NativeAccountsController"), patch("scripts.console.launcher_control.LauncherControl"), patch("scripts.console.offline.OfflineConsole"):
            spec.loader.exec_module(cls.server)
        cls.server.CONTACTS = cls.contacts

    def request(self, method, headers, body=None, path="/api/console/contacts"):
        h = object.__new__(self.server.PreviewHandler)
        h.headers, h.path = headers, path
        h.rfile = io.BytesIO(body or b"")
        values = []
        h._json = lambda status, payload:values.append((status,payload))
        getattr(h, "do_"+method)()
        return values[-1]

    def test_route_headers_query_validation_and_rejected_origins(self):
        base = {"Host":"127.0.0.1:5178","X-Console-Read":"1"}
        self.assertEqual(self.request("GET", base, path="/api/console/contacts?accountId=legacy")[0],200)
        self.contacts.get.assert_called_with("accountId=legacy")
        for extra in ({"Origin":"https://foreign.invalid"},{"Sec-Fetch-Site":"cross-site"},{"Host":"evil.invalid"}):
            self.assertEqual(self.request("GET", {**base,**extra})[0],403)
        payload = json.dumps(dict(op="register",kind="private",peerId="wxid_fixture")).encode()
        headers = {**base,"Content-Type":"application/json","Content-Length":str(len(payload))}
        self.assertEqual(self.request("POST", headers,payload)[0],403)
        self.assertEqual(self.request("POST", {**headers,"X-Console-Write":"1"},payload)[0],200)


if __name__ == "__main__":
    unittest.main()
