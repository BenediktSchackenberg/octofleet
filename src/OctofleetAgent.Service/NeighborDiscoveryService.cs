using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using OctofleetAgent.Service.Discovery;

namespace OctofleetAgent.Service;

/// <summary>
/// Reports Get-NetNeighbor only when the server enables passive discovery for this node's group, at the interval the
/// policy gives (reportMinutes, 15 minutes to 24 hours; one hour from an older server or without an answer).
/// </summary>
public sealed class NeighborDiscoveryService : BackgroundService
{
    private readonly ILogger<NeighborDiscoveryService> _logger;
    private readonly HttpClient _client = AgentHttp.Create(TimeSpan.FromSeconds(15));

    public NeighborDiscoveryService(ILogger<NeighborDiscoveryService> logger) => _logger = logger;

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        await Task.Delay(TimeSpan.FromMinutes(2), stoppingToken);
        while (!stoppingToken.IsCancellationRequested)
        {
            var interval = NeighborFilter.DefaultReportInterval;
            try { interval = await ReportAsync(stoppingToken); }
            catch (Exception ex) when (!stoppingToken.IsCancellationRequested)  // also the HTTP client's timeout
            {
                _logger.LogDebug("Passive discovery skipped: {Message}", ex.Message);
            }
            await Task.Delay(interval, stoppingToken);
        }
    }

    /// <summary>Reads the policy, reports when enabled; returns the wait until the next report</summary>
    private async Task<TimeSpan> ReportAsync(CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (!config.IsInventoryConfigured) return NeighborFilter.DefaultReportInterval;
        var nodeId = Environment.MachineName.ToUpperInvariant();
        var baseUrl = config.InventoryApiUrl.TrimEnd('/');
        using var policyRequest = new HttpRequestMessage(HttpMethod.Get,
            $"{baseUrl}/api/v1/agent/neighbors/policy/{Uri.EscapeDataString(nodeId)}");
        policyRequest.Headers.Add("X-API-Key", config.InventoryApiKey);
        using var policyResponse = await _client.SendAsync(policyRequest, ct);
        if (!policyResponse.IsSuccessStatusCode) return NeighborFilter.DefaultReportInterval;
        using var policy = JsonDocument.Parse(await policyResponse.Content.ReadAsStringAsync(ct));
        var interval = NeighborFilter.ReportInterval(policy.RootElement);
        if (!policy.RootElement.TryGetProperty("enabled", out var enabled) || !enabled.GetBoolean()) return interval;

        var skip = NeighborFilter.Patterns(policy.RootElement);
        // the entry's state (the server drops unresolved ones) and the prefix length of this machine's address on
        // the interface (the server drops the subnet's broadcast and network address)
        const string script = "$p = @{}; Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | ForEach-Object { $p[$_.InterfaceAlias] = $_.PrefixLength }; "
            + "Get-NetNeighbor -AddressFamily IPv4 | Where-Object { $_.LinkLayerAddress -and $_.IPAddress } | "
            + "Select-Object IPAddress,LinkLayerAddress,InterfaceAlias,@{n='State';e={\"$($_.State)\"}},@{n='PrefixLength';e={$p[$_.InterfaceAlias]}} | ConvertTo-Json -Compress";
        var start = new ProcessStartInfo("powershell.exe")
        {
            UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true,
            CreateNoWindow = true
        };
        start.ArgumentList.Add("-NoProfile");
        start.ArgumentList.Add("-NonInteractive");
        start.ArgumentList.Add("-Command");
        start.ArgumentList.Add(script);
        using var process = Process.Start(start);
        if (process == null) return interval;
        var output = await process.StandardOutput.ReadToEndAsync(ct);
        await process.WaitForExitAsync(ct);
        if (process.ExitCode != 0 || string.IsNullOrWhiteSpace(output)) return interval;

        using var document = JsonDocument.Parse(output);
        var entries = document.RootElement.ValueKind == JsonValueKind.Array
            ? document.RootElement.EnumerateArray().ToArray()
            : new[] { document.RootElement };
        var neighbors = entries.Select(item => new
        {
            ip = item.GetProperty("IPAddress").GetString(),
            mac = item.GetProperty("LinkLayerAddress").GetString(),
            @interface = item.TryGetProperty("InterfaceAlias", out var value) ? value.GetString() : null,
            state = item.TryGetProperty("State", out var state) && state.ValueKind == JsonValueKind.String ? state.GetString() : null,
            prefixLength = item.TryGetProperty("PrefixLength", out var prefix) && prefix.ValueKind == JsonValueKind.Number
                ? prefix.GetInt32() : (int?)null
        }).Where(item => !string.IsNullOrWhiteSpace(item.ip) && !string.IsNullOrWhiteSpace(item.mac)
                         && !NeighborFilter.Skip(item.@interface, skip))
          .Take(256).ToArray();
        using var reportRequest = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/api/v1/agent/neighbors")
        {
            Content = JsonContent.Create(new { nodeId, neighbors })
        };
        reportRequest.Headers.Add("X-API-Key", config.InventoryApiKey);
        using var response = await _client.SendAsync(reportRequest, ct);
        if (!response.IsSuccessStatusCode)
            _logger.LogDebug("Passive discovery report returned HTTP {Status}", (int)response.StatusCode);
        return interval;
    }
}
