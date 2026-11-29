namespace OctofleetAgent.Service;

/// <summary>
/// Entries waiting to be pushed, between the event log subscriptions (which add on the event log's
/// threads) and the push loop. Bounded: when the server is unreachable for long, the oldest entries are
/// dropped and counted instead of the agent growing without limit. A failed push puts its entries back in
/// front, so the order stays. Thread-safe; never throws.
/// </summary>
public sealed class EventBuffer<T>
{
    private readonly LinkedList<T> _items = new();
    private readonly object _lock = new();
    private readonly SemaphoreSlim _signal = new(0, int.MaxValue);
    private long _dropped;

    public EventBuffer(int capacity) => Capacity = capacity < 1 ? 1 : capacity;

    public int Capacity { get; }

    public int Count { get { lock (_lock) return _items.Count; } }

    /// <summary>Entries dropped because the buffer was full, since the last call (then 0 again)</summary>
    public long TakeDropped() => Interlocked.Exchange(ref _dropped, 0);

    public void Add(T item)
    {
        lock (_lock)
        {
            _items.AddLast(item);
            while (_items.Count > Capacity)
            {
                _items.RemoveFirst();
                _dropped++;
            }
        }
        _signal.Release();
    }

    /// <summary>Up to max entries, oldest first</summary>
    public List<T> Take(int max)
    {
        var taken = new List<T>();
        lock (_lock)
        {
            while (taken.Count < max && _items.First is { } first)
            {
                taken.Add(first.Value);
                _items.RemoveFirst();
            }
        }
        return taken;
    }

    /// <summary>Entries of a failed push back in front, in their order (as many as still fit)</summary>
    public void ReturnToFront(IReadOnlyList<T> items)
    {
        lock (_lock)
        {
            for (var i = items.Count - 1; i >= 0; i--)
            {
                if (_items.Count >= Capacity)
                {
                    _dropped += i + 1;   // the oldest of them no longer fit
                    break;
                }
                _items.AddFirst(items[i]);
            }
        }
    }

    /// <summary>Waits until something was added since the last wait, or the timeout; true when added</summary>
    public async Task<bool> WaitAsync(TimeSpan timeout, CancellationToken ct)
    {
        var added = await _signal.WaitAsync(timeout, ct).ConfigureAwait(false);
        while (_signal.CurrentCount > 0 && _signal.Wait(0)) { }   // one wake-up for a burst
        return added;
    }
}
