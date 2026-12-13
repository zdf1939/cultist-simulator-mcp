using System.Collections.Generic;

// A delayed pause can only stop the same table, with no intervening player
// command. Normal event changes while the clock runs do not invalidate it.
internal sealed class PauseRevisions
{
    private readonly Queue<string> recent = new Queue<string>();
    private int? table;

    internal void Clear() { recent.Clear(); }

    internal void Observe(int? tableId, string revision)
    {
        if (table != tableId) Clear();
        table = tableId;
        if (!table.HasValue || recent.Contains(revision)) return;
        if (recent.Count == 32) recent.Dequeue();
        recent.Enqueue(revision);
    }

    internal bool Accepts(string requested, string current, bool pauseOnly)
    {
        return requested == current || (pauseOnly && recent.Contains(requested));
    }
}

// One operation owns the clock until the original table can be paused or
// control must be returned. Times are unscaled Unity realtime seconds.
internal sealed class ClockStop
{
    private const float LockGrace = 2f;
    private readonly int table;
    private readonly float deadline;
    private float? lockedUntil;
    internal readonly bool PauseOnly;
    internal float NextPoll { get; private set; }

    internal ClockStop(int tableId, float now, int seconds)
    {
        table = tableId;
        deadline = now + seconds;
        PauseOnly = seconds == 0;
        NextPoll = now;
    }

    internal bool SameTable(int? tableId) { return table == tableId; }

    // null means keep polling. Never treat disabled input as a stopped clock.
    internal string Poll(float now, bool tabletop, int? tableId, bool paused, bool locked, bool changed)
    {
        if (!tabletop || (tableId.HasValue && !SameTable(tableId))) return "scene_changed";
        if (paused) return "game_stopped";
        if (locked || !tableId.HasValue)
        {
            if (!lockedUntil.HasValue) lockedUntil = now + LockGrace;
            if (now >= lockedUntil.Value) return "input_locked";
            NextPoll = System.Math.Min(now + 0.05f, lockedUntil.Value);
            return null;
        }
        if (PauseOnly) return "pause_requested";
        if (changed) return "board_changed";
        if (lockedUntil.HasValue) return "input_unlocked";
        if (now >= deadline) return "deadline";
        NextPoll = System.Math.Min(now + 0.15f, deadline);
        return null;
    }
}
