namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>The server's side of a preview: the answer</summary>
public interface IAdPreviewServer
{
    /// <summary>Sends the preview's result or error. Throws <see cref="AdUploadException"/>.</summary>
    void Answer(AdPreviewResult result, CancellationToken ct);
}

/// <summary>
/// A preview the admin asked for before saving a source: the same bind as a scan (the DC locator's DC, Kerberos only,
/// signed and sealed - <see cref="LdapAdDirectory.Connect"/> with <see cref="AdLdapSecurity.Required"/>) and the same
/// filter as a full scan, with a size limit - the first <see cref="AdPreviewGrant.Rows"/> objects (one page of that
/// size, nothing more is read) - and the count of all matches, read page by page without attributes until the time
/// limit (then the count says "at least"). Errors are the scan's, with the same readable codes. Nothing is stored on
/// the node.
/// </summary>
public sealed class AdPreviewRunner
{
    private readonly IAdDcLocator _locator;
    private readonly Func<string, IAdDirectory> _connect;
    private readonly IAdPreviewServer _server;
    private readonly TimeSpan? _timeLimit;
    private readonly Action<TimeSpan, CancellationToken> _sleep;

    /// <param name="timeLimit">Tests only: instead of the grant's time limit (at least 10 s)</param>
    public AdPreviewRunner(IAdDcLocator locator, Func<string, IAdDirectory> connect, IAdPreviewServer server,
        TimeSpan? timeLimit = null, Action<TimeSpan, CancellationToken>? sleep = null)
    {
        _locator = locator;
        _connect = connect;
        _server = server;
        _timeLimit = timeLimit;
        _sleep = sleep ?? ((delay, ct) => ct.WaitHandle.WaitOne(delay));
    }

    public AdPreviewResult Run(AdPreviewGrant grant, string nodeId, CancellationToken stopping)
    {
        var timeLimit = _timeLimit ?? grant.TimeLimit;
        using var limit = CancellationTokenSource.CreateLinkedTokenSource(stopping);
        limit.CancelAfter(timeLimit);
        string? dc = null;
        AdPreviewResult result;
        try
        {
            try
            {
                dc = _locator.Locate(false);
            }
            catch (Exception ex)
            {
                throw AdErrors.Locate(ex);
            }
            using var directory = _connect(dc);
            var info = directory.ReadDc();
            dc = info.Name;
            var filter = AdScanPlan.Filter(grant.LdapFilter, full: true, cursor: null);
            var rows = new List<AdPreviewRow>(grant.Rows);
            foreach (var baseDn in grant.BaseDns)
            {
                if (rows.Count >= grant.Rows) break;
                // one page of the rows still missing; leaving the loop ends the paged search
                foreach (var page in directory.Search(baseDn, grant.SearchScope, filter, grant.Rows - rows.Count, limit.Token))
                {
                    rows.AddRange(page.Take(grant.Rows - rows.Count).Select(c =>
                        new AdPreviewRow(c.Name, c.DnsHostName, c.OperatingSystem, c.DistinguishedName)));
                    break;
                }
            }
            var count = 0;
            var complete = true;
            try
            {
                foreach (var baseDn in grant.BaseDns)
                    foreach (var entries in directory.Count(baseDn, grant.SearchScope, filter, grant.Page, limit.Token))
                        count += entries;
            }
            catch (OperationCanceledException) when (!stopping.IsCancellationRequested)
            {
                complete = false; // the time limit: as many as were counted, "at least"
            }
            result = new AdPreviewResult(nodeId, grant.PreviewId, grant.Token, dc, Math.Max(count, rows.Count), complete,
                rows, null);
        }
        catch (Exception ex) when (!stopping.IsCancellationRequested)
        {
            var failure = AdScanRunner.ToFailure(ex, dc, timeLimit);
            result = new AdPreviewResult(nodeId, grant.PreviewId, grant.Token, failure.Dc ?? dc, 0, false,
                Array.Empty<AdPreviewRow>(),
                new AdPreviewError(failure.Kind, failure.Code, AdScanRunner.Trim(failure.Message), failure.Dc ?? dc));
        }
        Send(result, stopping);
        return result;
    }

    /// <summary>Once more after a transient failure; the request expires on the server anyway</summary>
    private void Send(AdPreviewResult result, CancellationToken ct)
    {
        try
        {
            _server.Answer(result, ct);
        }
        catch (AdUploadException ex) when (ex.Transient)
        {
            _sleep(AdScanRunner.RetryDelays[0], ct);
            _server.Answer(result, ct);
        }
    }
}
