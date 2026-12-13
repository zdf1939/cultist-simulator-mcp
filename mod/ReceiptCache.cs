using System;
using System.Collections.Generic;

// Only accessed on the Unity thread. Dispatch serializes writes, so the newest
// entry is the only one that can still be pending when a client looks it up.
internal sealed class ReceiptCache<T> where T : class
{
    internal const int FullLimit = 128;
    internal const int ExpiredLimit = 4096;
    private readonly Dictionary<Guid, T> entries = new Dictionary<Guid, T>();
    private readonly Queue<Guid> recent = new Queue<Guid>();
    private readonly Queue<Guid> expired = new Queue<Guid>();

    internal T Find(Guid id)
    {
        T entry;
        return entries.TryGetValue(id, out entry) ? entry : null;
    }

    internal void Add(Guid id, T entry)
    {
        // Discarding a board snapshot must not authorize a second write.
        if (entries.ContainsKey(id))
            throw new InvalidOperationException("此请求编号已使用，回执已过期。请读取当前牌桌确认结果。");
        entries.Add(id, entry);
        recent.Enqueue(id);
        if (recent.Count > FullLimit)
        {
            Guid oldest = recent.Dequeue();
            entries[oldest] = null;
            expired.Enqueue(oldest);
        }
        if (expired.Count > ExpiredLimit) entries.Remove(expired.Dequeue());
    }
}
