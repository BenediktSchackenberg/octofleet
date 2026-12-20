using System.DirectoryServices.ActiveDirectory;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>
/// AD discovery on a domain-joined node (#610). Asks the server for its policy the way NeighborDiscoveryService does;
/// no assigned AD source and no preview, no query. When the server grants a scan, it reads AD with the computer account
/// (Kerberos, signed and sealed) on a below-normal thread with the scan's time limit and uploads the computer objects
/// in bounded batches. A preview the admin asked for runs the same way with a size and time limit. The long-poll
/// (<see cref="AgentWake"/>, kind "ad-discovery") asks for the policy at once when the server has a preview for this
/// node; otherwise it asks at the policy's interval. Only counts are logged, never object data.
/// </summary>
public sealed class AdDiscoveryService : BackgroundService
{
    private readonly ILogger<AdDiscoveryService> _logger;
    private readonly HttpClient _client = AgentHttp.Create(TimeSpan.FromSeconds(60));

    public AdDiscoveryService(ILogger<AdDiscoveryService> logger) => _logger = logger;

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await Task.Delay(TimeSpan.FromMinutes(2), stoppingToken);
        while (!stoppingToken.IsCancellationRequested)
        {
            var wait = TimeSpan.FromMinutes(15);
            try
            {
                wait = await RunOnceAsync(stoppingToken);
            }
            catch (Exception ex) when (ex is not OperationCanceledException)
            {
                _logger.LogDebug("AD discovery skipped: {Message}", ex.Message);
            }
            await AgentWake.WaitAsync(AdPolicy.WakeKind, wait, stoppingToken);
        }
    }

    private async Task<TimeSpan> RunOnceAsync(CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (!config.IsInventoryConfigured) return TimeSpan.FromMinutes(15);
        var nodeId = Environment.MachineName.ToUpperInvariant();
        var server = new AdDiscoveryHttp(_client, config.InventoryApiUrl, config.InventoryApiKey);
        var policy = await server.PolicyAsync(nodeId, ct);
        if (policy == null) return TimeSpan.FromMinutes(15);
        if (policy.Preview is { } preview)
        {
            var answer = await RunOnThreadAsync(() => new AdPreviewRunner(new WindowsDcLocator(),
                dc => LdapAdDirectory.Connect(dc, preview.TimeLimit), server).Run(preview, nodeId, ct));
            if (answer.Exception != null)
                _logger.LogWarning("AD discovery preview not answered: {Message}", answer.Exception.Message);
            else if (answer.Value?.Error is { } error)
                _logger.LogWarning("AD discovery preview failed ({Kind}, {Code})", error.Kind, error.Code);
            else if (answer.Value is { } done)
                _logger.LogInformation("AD discovery preview: {Count}{More} objects, {Rows} rows from {Dc}",
                    done.Count, done.CountComplete ? "" : "+", done.Rows.Count, done.Dc);
            return TimeSpan.FromSeconds(2); // a scan may be due as well
        }
        if (policy.Scan is { } grant)
        {
            var result = await RunOnThreadAsync(() => new AdScanRunner(new WindowsDcLocator(),
                dc => LdapAdDirectory.Connect(dc, TimeSpan.FromMinutes(2)), server).Run(grant, nodeId, ct));
            if (result.Exception is AdScanException failed)
                _logger.LogWarning("AD discovery scan failed ({Kind}, {Code}): {Message}", failed.Kind, failed.Code, failed.Message);
            else if (result.Exception != null)
                _logger.LogWarning("AD discovery scan failed: {Message}", result.Exception.Message);
            else if (result.Value is { } done)
                _logger.LogInformation("AD discovery: {Kind} scan of {Objects} objects from {Dc} in {Batches} batches, {Seconds:0.0} s",
                    done.Full ? "full" : "delta", done.Objects, done.Dc.Name, done.Batches, done.Duration.TotalSeconds);
            return TimeSpan.FromSeconds(5); // the next answer is a short one: nothing due
        }
        return TimeSpan.FromSeconds(policy.PollSeconds);
    }

    /// <summary>The scan on a thread of its own below normal priority, so a large domain never competes with the
    /// user's work for CPU</summary>
    private static Task<(T? Value, Exception? Exception)> RunOnThreadAsync<T>(Func<T> work)
    {
        var done = new TaskCompletionSource<(T?, Exception?)>(TaskCreationOptions.RunContinuationsAsynchronously);
        var thread = new Thread(() =>
        {
            try { done.SetResult((work(), null)); }
            catch (Exception ex) { done.SetResult((default, ex)); }
        })
        {
            IsBackground = true, Priority = ThreadPriority.BelowNormal, Name = "AD discovery scan",
        };
        thread.Start();
        return done.Task;
    }
}

/// <summary>The Windows DC locator for the computer's own domain (DsGetDcName through .NET's DomainController.FindOne)</summary>
public sealed class WindowsDcLocator : IAdDcLocator
{
    public string Locate(bool forceRediscovery)
    {
        if (!OperatingSystem.IsWindows()) throw new PlatformNotSupportedException("The DC locator runs on Windows");
        using var domain = Domain.GetComputerDomain();
        var context = new DirectoryContext(DirectoryContextType.Domain, domain.Name);
        using var dc = forceRediscovery
            ? DomainController.FindOne(context, LocatorOptions.ForceRediscovery)
            : DomainController.FindOne(context);
        return dc.Name.ToLowerInvariant();
    }
}
