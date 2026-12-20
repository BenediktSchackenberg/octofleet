using System.Globalization;
using System.Text.Json;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>
/// Full or delta, and the LDAP filter. uSNChanged is per DC: a delta is valid only against the DC and invocationId
/// the cursor was taken on (Microsoft: "Polling for changes using uSNChanged",
/// https://learn.microsoft.com/en-us/windows/win32/ad/polling-for-changes-using-usnchanged - bind to the same DC,
/// detect a restore through its invocationID, otherwise run a full synchronization with the new DC).
/// </summary>
public static class AdScanPlan
{
    /// <summary>The attributes read, exactly these: computer objects only, no user attributes</summary>
    public static readonly string[] Attributes =
    {
        "name", "dNSHostName", "operatingSystem", "lastLogonTimestamp", "pwdLastSet", "objectGUID", "uSNChanged",
        "distinguishedName",
    };

    /// <summary>(full, reason). The server's reasons first (first scan, settings changed, failover, daily);
    /// then another DC or another invocationId than the cursor's.</summary>
    public static (bool Full, string? Reason) Decide(AdScanGrant grant, DcInfo dc)
    {
        if (grant.FullRequired) return (true, grant.FullReason ?? "server");
        var cursor = grant.Cursor;
        if (cursor == null) return (true, "first");
        if (!string.Equals(cursor.Dc, dc.Name, StringComparison.OrdinalIgnoreCase)) return (true, "dc_changed");
        if (!string.Equals(cursor.InvocationId, dc.InvocationId, StringComparison.OrdinalIgnoreCase))
            return (true, "invocation_changed");
        if (dc.HighestCommittedUsn < cursor.Usn) return (true, "usn_lower");
        return (false, null);
    }

    /// <summary>(&amp;(objectCategory=computer)[admin filter][(uSNChanged&gt;=cursor+1)]); the admin filter was
    /// validated by the server when it was saved.</summary>
    public static string Filter(string? adminFilter, bool full, AdCursor? cursor)
    {
        var filter = "(objectCategory=computer)";
        if (!string.IsNullOrWhiteSpace(adminFilter)) filter += adminFilter.Trim();
        if (!full && cursor != null)
            filter += "(uSNChanged>=" + (cursor.Usn + 1).ToString(CultureInfo.InvariantCulture) + ")";
        return "(&" + filter + ")";
    }
}

/// <summary>
/// Collects objects into bounded batches: at most <c>maxObjects</c> objects or <c>maxBytes</c> of JSON (the
/// envelope included), whichever comes first. Only the open batch is held, never the whole domain.
/// </summary>
public sealed class AdBatchBuilder
{
    /// <summary>Room for the batch's envelope (IDs, token, DC, flags) beside the objects</summary>
    public const int EnvelopeBytes = 1024;
    private readonly int _maxObjects;
    private readonly int _maxBytes;
    private List<AdComputer> _open = new();
    private int _bytes = EnvelopeBytes;

    public AdBatchBuilder(int maxObjects, int maxBytes)
    {
        _maxObjects = maxObjects;
        _maxBytes = maxBytes;
    }

    public int Count => _open.Count;

    public static int SizeOf(AdComputer computer) =>
        JsonSerializer.SerializeToUtf8Bytes(computer, AdPolicy.Json).Length + 1; // + the comma

    /// <summary>Adds an object; returns the batch that is full before it (the object starts the next one), else null</summary>
    public IReadOnlyList<AdComputer>? Add(AdComputer computer)
    {
        var size = SizeOf(computer);
        IReadOnlyList<AdComputer>? full = null;
        if (_open.Count > 0 && (_open.Count >= _maxObjects || _bytes + size > _maxBytes)) full = Take();
        _open.Add(computer);
        _bytes += size;
        return full;
    }

    /// <summary>The open batch (possibly empty), and a new one starts</summary>
    public IReadOnlyList<AdComputer> Take()
    {
        var batch = _open;
        _open = new List<AdComputer>(Math.Min(_maxObjects, 512));
        _bytes = EnvelopeBytes;
        return batch;
    }
}
