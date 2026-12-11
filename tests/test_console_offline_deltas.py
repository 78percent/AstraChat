"""New offline regression specifications; not run after the renewed no-tests instruction."""
import unittest
from unittest.mock import patch

import test_console_offline as fixture
from scripts.console_export_snapshot import PLUGIN


class OfflineDeltaTests(unittest.TestCase):
    setUp = fixture.OfflineTests.setUp
    boot = fixture.OfflineTests.boot
    detail = fixture.OfflineTests.detail
    summary = fixture.OfflineTests.summary

    def clear(self, backup=True):
        session = self.detail()["session"]
        return self.workspace.manage(dict(op="context",action="clear",id=session["id"],
            version=session["version"],backupBeforeClear=backup))

    def restore(self):
        detail = self.detail()
        return self.workspace.manage(dict(op="context",action="restore",id=detail["session"]["id"],
            version=detail["session"]["version"],backupId=detail["backups"][0]["id"]))

    def test_repeated_clear_restore_maps_newest_id_without_restore_backups(self):
        self.clear()
        self.restore()
        self.summary("new summary")
        self.clear()
        self.assertEqual(len(self.detail()["backups"]),1)
        self.restore()
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()["pending"],0)
        self.assertEqual(self.workspace.status()["error"],"")
        self.assertEqual(self.detail()["summary"],"new summary")
        self.assertEqual(len(list((self.data/PLUGIN/"native/console-backups").glob("*.json"))),1)

    def test_new_boolean_clear_opt_out_replays_unchanged(self):
        self.clear(False)
        self.assertEqual(self.detail()["backups"],[])
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()["pending"],0)
        self.assertFalse(next(call for call in self.calls if call.get("action")=="clear")["backupBeforeClear"])

    def test_scoped_worldbook_replays_as_scoped_and_keeps_persona_fallback(self):
        selected = dict(channel="native",kind="private",peerId="wxid_fixture")
        content = dict(id="world",title="World",content="Room only",enabled=True,mode="always",position="after",keywords=[])
        feature = self.workspace.manage(dict(op="features",scope=selected))
        self.workspace.manage(dict(op="features",action="worldbook",scope=selected,revision=feature["revision"],
            personaId=feature["personaId"],entries=[content]))
        self.assertEqual(self.workspace.manage(dict(op="features"))["entries"],[])
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()["pending"],0)
        self.assertEqual(self.remote(dict(op="features",scope=selected))["entries"],[content])
        self.assertEqual(self.remote(dict(op="features"))["entries"],[])

    def test_old_edit_backup_bookkeeping_without_restore_does_not_stall_replay(self):
        self.summary("upgraded edit")
        state = self.workspace.state()
        state["queue"][0]["backups"] = ["obsolete-generated-id"]
        self.workspace.save_state(state)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()["error"],"")
        self.assertEqual(self.workspace.status()["pending"],0)

    def test_old_backup_dependency_stays_local_before_any_remote_mutation(self):
        self.summary("local only")
        state = self.workspace.state()
        state["queue"][0]["backups"] = ["old-backup"]
        state["queue"].append({"payload":dict(op="context",action="restore",backupId="old-backup")})
        self.workspace.save_state(state)
        self.workspace.refresh()
        self.assertEqual(self.workspace.status()["error"],"legacy_backup_queue_requires_review")
        self.assertEqual(self.workspace.status()["pending"],2)
        self.assertFalse(any(call.get("op")=="context" for call in self.calls))
        self.assertEqual(self.detail()["summary"],"local only")


if __name__ == "__main__":
    unittest.main()
