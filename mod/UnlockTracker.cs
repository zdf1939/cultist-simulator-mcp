using System.Collections.Generic;

internal sealed class UnlockTracker
{
    private HashSet<string> last;
    private readonly HashSet<string> announced = new HashSet<string>();
    private readonly Dictionary<string,float> waiting = new Dictionary<string,float>();

    internal void Observe(HashSet<string> earned, bool playing, float now)
    {
        if (playing && last != null)
            foreach (var id in earned)
                if (!last.Contains(id) && !announced.Contains(id)) waiting[id] = now;
        last = earned;
    }

    internal bool MissingPopup(string id, float now)
    {
        float since;
        return waiting.TryGetValue(id, out since) && now - since >= 9f;
    }

    internal bool Record(string id)
    {
        waiting.Remove(id);
        return announced.Add(id);
    }
}
