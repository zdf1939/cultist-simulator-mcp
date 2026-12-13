"""Run the mod's clock policy with simulated Unity time, without loading any save."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class NativeClock(unittest.TestCase):
    def test_clock_and_revision_guards(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as directory:
            check = Path(directory) / "Check.cs"
            check.write_text("""
using System;

class Check {
    static void Require(bool ok, string description) {
        if (!ok) throw new Exception(description);
    }

    static void Main() {
        // A hidden table can look like all the cards vanished. Don't report it
        // as stopped, and don't wait for a second change once input comes back.
        var step = new ClockStop(7, 0, 6);
        Require(step.Poll(1, true, 7, false, true, true) == null, "transient lock");
        Require(step.NextPoll > 1 && step.NextPoll < 1.15f, "quick recheck");
        Require(step.Poll(1.1f, true, 7, false, false, false) == "input_unlocked", "pause on unlock");

        step = new ClockStop(7, 0, 6);
        Require(step.Poll(1, true, 7, false, true, false) == null, "locked in fast mode");
        Require(step.Poll(1.2f, true, 7, false, false, true) == "board_changed", "action finished under lock");

        step = new ClockStop(7, 0, 1);
        Require(step.Poll(1, true, 7, false, true, false) == null, "lock at deadline");
        Require(step.Poll(2.9f, true, null, false, true, false) == null, "temporarily missing table");
        Require(step.Poll(3, true, 7, false, true, false) == "input_locked", "bounded wait");

        step = new ClockStop(7, 0, 0);
        Require(step.PauseOnly && step.Poll(0, true, 7, false, true, false) == null, "emergency pause waits");
        Require(step.Poll(0.1f, true, 7, false, false, false) == "pause_requested", "pause never resumes");
        Require(step.Poll(0.1f, true, 7, true, true, false) == "game_stopped", "already paused");
        Require(step.Poll(0.1f, false, null, false, false, false) == "scene_changed", "left game");
        Require(!step.SameTable(8) && step.Poll(0.1f, true, 8, false, false, false) == "scene_changed", "new table");

        step = new ClockStop(7, 4, 1);
        Require(!step.PauseOnly && step.Poll(4.99f, true, 7, false, false, false) == null, "normal tick");
        Require(step.NextPoll == 5 && step.Poll(5, true, 7, false, false, false) == "deadline", "deadline");

        var revisions = new PauseRevisions();
        revisions.Observe(7, "before");
        revisions.Observe(7, "after");
        Require(revisions.Accepts("after", "after", false), "exact version");
        Require(revisions.Accepts("before", "after", true), "late same-table pause");
        Require(!revisions.Accepts("before", "after", false), "stale resume or play");
        Require(!revisions.Accepts("unknown", "after", true), "unseen version");
        revisions.Clear();
        Require(!revisions.Accepts("before", "after", true), "intervening command");
        revisions.Observe(7, "after");
        revisions.Observe(8, "other");
        Require(!revisions.Accepts("after", "other", true), "different game");
        for (int i = 0; i < 32; i++) revisions.Observe(8, i.ToString());
        Require(!revisions.Accepts("other", "31", true), "bounded history");
    }
}
""", encoding="utf-8")
            exe = check.with_suffix(".exe")
            subprocess.run([str(compiler), "/nologo", "/out:" + str(exe),
                            str(ROOT / "mod/ClockStop.cs"), str(check)], check=True)
            subprocess.run([str(exe)], check=True)
