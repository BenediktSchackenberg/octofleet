using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>The server's answer to GET /api/v1/agent/ad-discovery/policy/{node} (backend/ad_agent_discovery.py):
/// a scan to run, or a preview the admin asked for (one at a time)</summary>
public sealed record AdPolicy(bool Enabled, int PollSeconds, AdScanGrant? Scan, AdPreviewGrant? Preview = null)
{
    /// <summary>The long-poll kind that asks for the policy at once (backend agent_wait.KINDS, AgentWake.Kinds)</summary>
    public const string WakeKind = "ad-discovery";

    public static readonly JsonSerializerOptions Json = new(JsonSerializerDefaults.Web)
    {
        DefaultIgnoreCondition = JsonIgnoreCondition.Never,
    };

    /// <summary>The policy from the server's JSON; null for anything else (an older server's 404 page, a proxy).
    /// Without a policy the agent never queries AD.</summary>
    public static AdPolicy? Parse(string json)
    {
        try
        {
            var policy = JsonSerializer.Deserialize<AdPolicy>(json, Json);
            if (policy == null) return null;
            if (policy.Scan != null && !policy.Scan.IsUsable) policy = policy with { Scan = null };
            if (policy.Preview != null && !policy.Preview.IsUsable) policy = policy with { Preview = null };
            return policy with { PollSeconds = Math.Clamp(policy.PollSeconds <= 0 ? 900 : policy.PollSeconds, 60, 3600) };
        }
        catch (JsonException)
        {
            return null;
        }
    }
}

/// <summary>A scan the server granted to this node: the lease (scan ID + token), what to read and the limits</summary>
public sealed record AdScanGrant(
    string SourceId, string ScanId, string Token, int LeaseSeconds, int TimeLimitSeconds,
    string[] BaseDns, string SearchScope, string? LdapFilter, bool FullRequired, string? FullReason,
    AdCursor? Cursor, int PageSize, int BatchMaxObjects, int BatchMaxBytes)
{
    [JsonIgnore]
    public bool IsUsable => !string.IsNullOrEmpty(SourceId) && !string.IsNullOrEmpty(ScanId) && !string.IsNullOrEmpty(Token)
        && BaseDns is { Length: > 0 } && BaseDns.All(dn => !string.IsNullOrWhiteSpace(dn));

    /// <summary>The limits within the agent's own bounds, whatever the server sent</summary>
    [JsonIgnore] public int Page => Math.Clamp(PageSize, 1, 1000);
    [JsonIgnore] public int MaxObjects => Math.Clamp(BatchMaxObjects, 1, 500);
    [JsonIgnore] public int MaxBytes => Math.Clamp(BatchMaxBytes, 16 * 1024, 256 * 1024);
    [JsonIgnore] public TimeSpan TimeLimit => TimeSpan.FromSeconds(Math.Clamp(TimeLimitSeconds, 60, 4 * 3600));
}

/// <summary>Where the last complete scan stopped: the DC, its invocationId and its highestCommittedUSN then</summary>
public sealed record AdCursor(string Dc, string? InvocationId, long Usn);

/// <summary>The DC a scan reads from (rootDSE dnsHostName, the invocationId of its nTDSDSA object, highestCommittedUSN)</summary>
public sealed record DcInfo(string Name, string InvocationId, long HighestCommittedUsn);

/// <summary>One computer object, the attributes the server stores and nothing else</summary>
public sealed record AdComputer(
    string Guid, string? Name, string? DnsHostName, string? OperatingSystem, long? LastLogonTimestamp,
    long? PwdLastSet, long? UsnChanged, string? DistinguishedName);

/// <summary>POST /api/v1/agent/ad-discovery/batches</summary>
public sealed record AdBatch(
    string NodeId, string SourceId, string ScanId, string Token, int Seq, bool Final, bool Full, string? FullReason,
    DcInfo Dc, IReadOnlyList<AdComputer> Objects, long? DurationMs);

/// <summary>POST /api/v1/agent/ad-discovery/failure. Scope "node": the cause is local to this node (the other node
/// may succeed, the server fails over); "domain": the same from every node (no failover).</summary>
public sealed record AdFailure(
    string NodeId, string SourceId, string ScanId, string Token, string Kind, string? Code, string Message, string? Dc,
    string? Scope = null);

/// <summary>A preview the admin asked for (nothing saved): the same query with a size and a time limit - the count of
/// matches and the first rows</summary>
public sealed record AdPreviewGrant(
    string PreviewId, string Token, string[] BaseDns, string SearchScope, string? LdapFilter, int MaxRows,
    int TimeLimitSeconds, int PageSize)
{
    [JsonIgnore]
    public bool IsUsable => !string.IsNullOrEmpty(PreviewId) && !string.IsNullOrEmpty(Token)
        && BaseDns is { Length: > 0 } && BaseDns.All(dn => !string.IsNullOrWhiteSpace(dn));

    /// <summary>The limits within the agent's own bounds, whatever the server sent</summary>
    [JsonIgnore] public int Rows => Math.Clamp(MaxRows, 1, 50);
    [JsonIgnore] public int Page => Math.Clamp(PageSize, 1, 1000);
    [JsonIgnore] public TimeSpan TimeLimit => TimeSpan.FromSeconds(Math.Clamp(TimeLimitSeconds, 10, 60));
}

/// <summary>One row of a preview: what the admin needs to judge the query, nothing more</summary>
public sealed record AdPreviewRow(string? Name, string? DnsHostName, string? OperatingSystem, string? DistinguishedName);

public sealed record AdPreviewError(string Kind, string? Code, string Message, string? Dc);

/// <summary>POST /api/v1/agent/ad-discovery/preview-result: the count (complete, or as far as the time limit
/// allowed), the first rows and the DC that answered - or the error</summary>
public sealed record AdPreviewResult(
    string NodeId, string PreviewId, string Token, string? Dc, int Count, bool CountComplete,
    IReadOnlyList<AdPreviewRow> Rows, AdPreviewError? Error);
