from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from notifications import present


def snapshot(count, scope="first", instance="game"):
    return {"scene": "menu", "_notice_feed": {"scope": scope, "instance": instance,
            "entries": [{"sequence": n, "text": "same visible text"} for n in range(1, count + 1)]}}


class Notifications(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "notices.db"

    def test_history_does_not_consume_and_repeated_reads_share_batches(self):
        state = snapshot(5)
        history = present(state, self.db, history=True, limit=2, offset=1)
        self.assertEqual([n["sequence"] for n in history["items"]], [4, 3])
        self.assertEqual(history["notification_delivery"]["pending"], 5)
        first = present(state, self.db)
        self.assertNotIn("_notice_feed", first)
        self.assertEqual([n["sequence"] for n in first["notifications"]], [1, 2, 3])
        self.assertEqual(first["notification_delivery"]["pending"], 2)
        self.assertEqual([n["sequence"] for n in present(state, self.db)["notifications"]], [4, 5])
        self.assertEqual(present(state, self.db)["notifications"], [])
        self.assertEqual(present(snapshot(0), self.db, history=True)["total_matching"], 5)

    def test_scope_and_game_instance_isolation(self):
        for scope, instance in [("first", "game1"), ("first", "game2"), ("second", "game1")]:
            r = present(snapshot(1, scope, instance), self.db)
            self.assertEqual(len(r["notifications"]), 1)
        self.assertEqual(present(snapshot(0), self.db, history=True)["total_matching"], 2)
        self.assertEqual(present(snapshot(0, "second"), self.db, history=True)["total_matching"], 1)

    def test_concurrent_clients_return_each_notice_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            batches = list(pool.map(lambda _: present(snapshot(8), self.db), range(4)))
        ids = [n["history_id"] for batch in batches for n in batch["notifications"]]
        self.assertEqual(len(ids), 8)
        self.assertEqual(len(set(ids)), 8)

    def test_unavailable_database_preserves_action_and_reports_fallback(self):
        result = present(dict(snapshot(1), phase="completed"), self.db.parent)
        self.assertEqual(result["phase"], "completed")
        self.assertEqual(len(result["notifications"]), 1)
        self.assertFalse(result["notification_delivery"]["persisted"])
        self.assertTrue(result["notification_delivery"]["may_repeat"])

    def test_unavailable_history_pages_match_retained_notices_newest_first(self):
        state = snapshot(6)
        for offset, expected in [(0, [6, 5]), (1, [5, 4]), (5, [1]), (6, [])]:
            page = present(state, self.db.parent, history=True, offset=offset, limit=2)
            self.assertEqual([item["sequence"] for item in page["items"]], expected)
            self.assertEqual(page["total_matching"], 6)
            self.assertEqual(page["notification_delivery"]["status"], "storage_unavailable")
        self.assertEqual(present(snapshot(0), self.db.parent, history=True)["total_matching"], 0)
        recovered = present(state, self.db)
        self.assertEqual([n["sequence"] for n in recovered["notifications"]], [1, 2, 3])
        self.assertEqual(recovered["notification_delivery"]["pending"], 3)

    def test_native_tracker_ignores_baseline_and_merges_popups_with_observed_unlocks(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        source = Path(__file__).resolve().parents[1] / "mod/UnlockTracker.cs"
        check = self.db.parent / "Check.cs"
        check.write_text("""
using System;
using System.Collections.Generic;
class Check {
    static HashSet<string> Ids(params string[] ids) { return new HashSet<string>(ids); }
    static void Require(bool result) { if (!result) throw new Exception("tracker mismatch"); }
    static void Main() {
        var tracker = new UnlockTracker();
        tracker.Observe(Ids("old"), true, 0);
        Require(!tracker.MissingPopup("old", 60));
        tracker.Observe(Ids("old", "synced"), false, 1);
        Require(!tracker.MissingPopup("synced", 60));
        tracker.Observe(Ids("old", "synced", "one", "two"), true, 2);
        Require(!tracker.MissingPopup("one", 10));
        Require(tracker.Record("one"));
        Require(!tracker.MissingPopup("one", 12));
        Require(tracker.MissingPopup("two", 12));
        Require(tracker.Record("two"));
        Require(!tracker.Record("two"));
        Require(!tracker.Record("one"));
    }
}
""", encoding="utf-8")
        exe = check.with_suffix(".exe")
        subprocess.run([str(compiler), "/nologo", "/out:" + str(exe), str(source), str(check)], check=True)
        subprocess.run([str(exe)], check=True)
