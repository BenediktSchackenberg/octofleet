using System.Diagnostics;
using System.Globalization;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>Finds a DC of the computer's domain (Windows: the DC locator)</summary>
public interface IAdDcLocator
{
    /// <summary>The DNS name of a DC of this computer's domain; <paramref name="forceRediscovery"/> ignores the cache</summary>
    string Locate(bool forceRediscovery);
}

/// <summary>The server's side of a scan: batches and the failure report</summary>
public interface IAdScanServer
{
    /// <summary>Sends one batch; returns when the server acknowledged it. Throws <see cref="AdUploadException"/>.</summary>
    void Send(AdBatch batch, CancellationToken ct);

    /// <summary>Reports a failed scan (best effort: the lease expires anyway)</summary>
    void Fail(AdFailure failure, CancellationToken ct);
}

public sealed class AdUploadException : Exception
{
    public AdUploadException(string message, bool transient, int? status = null) : base(message)
    {
        Transient = transient;
        Status = status;
    }

    public bool Transient { get; }
    public int? Status { get; }
}

public sealed record AdScanResult(bool Full, string? Reason, DcInfo Dc, int Objects, int Pages, int Batches, TimeSpan Duration);

/// <summary>
/// One granted scan, synchronous, on the caller's thread (the service runs it on a low-priority thread of its own):
/// bind to the cursor's DC if it answers (keeps the delta valid), else to one from the DC locator; decide full or
/// delta; read page by page and send each batch when it is full, waiting for the server's acknowledgement before
/// reading on - only one page and one batch are held at a time. The last batch (final) carries the totals.
/// </summary>
public sealed class AdScanRunner
{
    public static readonly TimeSpan[] RetryDelays = { TimeSpan.FromSeconds(2), TimeSpan.FromSeconds(10), TimeSpan.FromSeconds(30) };
    private readonly IAdDcLocator _locator;
    private readonly Func<string, IAdDirectory> _connect;
    private readonly IAdScanServer _server;
    private readonly Action<TimeSpan, CancellationToken> _sleep;
    private readonly TimeSpan? _timeLimit;

    /// <param name="timeLimit">Tests only: instead of the grant's time limit (at least a minute)</param>
    public AdScanRunner(IAdDcLocator locator, Func<string, IAdDirectory> connect, IAdScanServer server,
        Action<TimeSpan, CancellationToken>? sleep = null, TimeSpan? timeLimit = null)
    {
        _timeLimit = timeLimit;
        _locator = locator;
        _connect = connect;
        _server = server;
        _sleep = sleep ?? ((delay, ct) => ct.WaitHandle.WaitOne(delay));
    }

    /// <summary>Runs the scan; every failure is reported to the server (with its kind, code and text) and rethrown</summary>
    public AdScanResult Run(AdScanGrant grant, string nodeId, CancellationToken stopping)
    {
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(stopping);
        var timeLimit = _timeLimit ?? grant.TimeLimit;
        limit.CancelAfter(timeLimit);
        string? dc = null;
        try
        {
            return Scan(grant, nodeId, limit.Token, name => dc = name);
        }
        catch (Exception ex) when (!stopping.IsCancellationRequested)
        {
            var failure = ToFailure(ex, dc, timeLimit);
            try
            {
                _server.Fail(new AdFailure(nodeId, grant.SourceId, grant.ScanId, grant.Token, failure.Kind, failure.Code,
                    Trim(failure.Message), failure.Dc ?? dc, failure.Scope), stopping);
            }
            catch (Exception) when (!stopping.IsCancellationRequested)
            {
                // the lease expires on the server and says so on the source row
            }
            throw failure == ex ? failure : new AdScanException(failure.Kind, failure.Code, failure.Message, failure.Dc, ex);
        }
    }

    /// <summary>What a failure of a scan or a preview is: its kind, code and text, and whether it is node-local</summary>
    public static AdScanException ToFailure(Exception ex, string? dc, TimeSpan timeLimit) => ex switch
    {
        AdScanException scan => scan,
        System.DirectoryServices.Protocols.DirectoryException directory => AdErrors.Search(directory, dc ?? ""),
        OperationCanceledException => new AdScanException("time_limit", null, "The query was stopped after its time limit of "
            + (timeLimit.TotalMinutes >= 2
                ? string.Create(CultureInfo.InvariantCulture, $"{timeLimit.TotalMinutes:0.#} minutes")
                : string.Create(CultureInfo.InvariantCulture, $"{timeLimit.TotalSeconds:0} seconds")), dc),
        AdUploadException upload => new AdScanException("upload_failed",
            upload.Status is int s ? $"HTTP {s}" : null, upload.Message, dc),
        _ => new AdScanException("agent_error", ex.GetType().Name, ex.Message, dc),
    };

    private AdScanResult Scan(AdScanGrant grant, string nodeId, CancellationToken ct, Action<string> usingDc)
    {
        var clock = Stopwatch.StartNew();
        using var directory = Bind(grant.Cursor?.Dc, usingDc);
        var dc = directory.ReadDc();
        usingDc(dc.Name);
        var (full, reason) = AdScanPlan.Decide(grant, dc);
        var filter = AdScanPlan.Filter(grant.LdapFilter, full, grant.Cursor);
        var builder = new AdBatchBuilder(grant.MaxObjects, grant.MaxBytes);
        int seq = 0, objects = 0, pages = 0;
        void Send(IReadOnlyList<AdComputer> items, bool final) =>
            Upload(new AdBatch(nodeId, grant.SourceId, grant.ScanId, grant.Token, ++seq, final, full, reason, dc, items,
                final ? clock.ElapsedMilliseconds : null), ct);

        foreach (var baseDn in grant.BaseDns)
        {
            foreach (var page in directory.Search(baseDn, grant.SearchScope, filter, grant.Page, ct))
            {
                pages++;
                foreach (var computer in page)
                {
                    objects++;
                    if (builder.Add(computer) is { } batch) Send(batch, false);
                }
            }
        }
        Send(builder.Take(), true);
        return new AdScanResult(full, reason, dc, objects, pages, seq, clock.Elapsed);
    }

    /// <summary>The cursor's DC first, so a delta stays valid; when it does not answer, a DC from the locator
    /// (then the scan is full: another DC). A Kerberos failure is not hidden by trying elsewhere.</summary>
    private IAdDirectory Bind(string? cursorDc, Action<string> usingDc)
    {
        if (!string.IsNullOrEmpty(cursorDc))
        {
            try
            {
                usingDc(cursorDc);
                return _connect(cursorDc);
            }
            catch (AdScanException ex) when (ex.Kind == "dc_unreachable")
            {
                // another DC from the locator; the locator's cache may still name this one
                return Located(true, cursorDc, usingDc);
            }
        }
        return Located(false, null, usingDc);
    }

    internal IAdDirectory Located(bool force, string? unreachable, Action<string> usingDc)
    {
        string dc;
        try
        {
            dc = _locator.Locate(force);
        }
        catch (Exception ex)
        {
            throw AdErrors.Locate(ex);
        }
        if (unreachable != null && string.Equals(dc, unreachable, StringComparison.OrdinalIgnoreCase))
            throw new AdScanException("dc_unreachable", null, "The DC locator found no other domain controller", dc);
        usingDc(dc);
        return _connect(dc);
    }

    /// <summary>Sends a batch, again after a transient failure (the server applies a batch once, so a resend after
    /// a lost answer changes nothing); a refusal (4xx) ends the scan</summary>
    private void Upload(AdBatch batch, CancellationToken ct)
    {
        for (var attempt = 0; ; attempt++)
        {
            ct.ThrowIfCancellationRequested();
            try
            {
                _server.Send(batch, ct);
                return;
            }
            catch (AdUploadException ex) when (ex.Transient && attempt < RetryDelays.Length)
            {
                _sleep(RetryDelays[attempt], ct);
            }
        }
    }

    internal static string Trim(string text) => text.Length <= 900 ? text : text[..900];
}
