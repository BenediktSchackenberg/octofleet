using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>Reports Get-NetNeighbor only when the server enables passive discovery for this node's group.</summary>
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
            try { await ReportAsync(stoppingToken); }
            catch (Exception ex) when (!stoppingToken.IsCancellationRequested)  // also the HTTP client's timeout
            {
                _logger.LogDebug("Passive discovery skipped: {Message}", ex.Message);
            }
            await Task.Delay(TimeSpan.FromHours(1), stoppingToken);
        }
    }

    private async Task ReportAsync(CancellationToken ct)
    {
        var config = ServiceConfig.Load();
        if (!config.IsInventoryConfigured) return;
        var nodeId = Environment.MachineName.ToUpperInvariant();
        var baseUrl = config.InventoryApiUrl.TrimEnd('/');
        using var policyRequest = new HttpRequestMessage(HttpMethod.Get,
            $"{baseUrl}/api/v1/agent/neighbors/policy/{Uri.EscapeDataString(nodeId)}");
        policyRequest.Headers.Add("X-API-Key", config.InventoryApiKey);
        using var policyResponse = await _client.SendAsync(policyRequest, ct);
        if (!policyResponse.IsSuccessStatusCode) return;
        using var policy = JsonDocument.Parse(await policyResponse.Content.ReadAsStringAsync(ct));
        if (!policy.RootElement.TryGetProperty("enabled", out var enabled) || !enabled.GetBoolean()) return;

        const string script = "Get-NetNeighbor -AddressFamily IPv4 | Where-Object { $_.LinkLayerAddress -and $_.IPAddress } | Select-Object IPAddress,LinkLayerAddress,InterfaceAlias | ConvertTo-Json -Compress";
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
        if (process == null) return;
        var output = await process.StandardOutput.ReadToEndAsync(ct);
        await process.WaitForExitAsync(ct);
        if (process.ExitCode != 0 || string.IsNullOrWhiteSpace(output)) return;

        using var document = JsonDocument.Parse(output);
        var entries = document.RootElement.ValueKind == JsonValueKind.Array
            ? document.RootElement.EnumerateArray().ToArray()
            : new[] { document.RootElement };
        var neighbors = entries.Take(256).Select(item => new
        {
            ip = item.GetProperty("IPAddress").GetString(),
            mac = item.GetProperty("LinkLayerAddress").GetString(),
            @interface = item.TryGetProperty("InterfaceAlias", out var value) ? value.GetString() : null
        }).Where(item => !string.IsNullOrWhiteSpace(item.ip) && !string.IsNullOrWhiteSpace(item.mac)).ToArray();
        using var reportRequest = new HttpRequestMessage(HttpMethod.Post, $"{baseUrl}/api/v1/agent/neighbors")
        {
            Content = JsonContent.Create(new { nodeId, neighbors })
        };
        reportRequest.Headers.Add("X-API-Key", config.InventoryApiKey);
        using var response = await _client.SendAsync(reportRequest, ct);
        if (!response.IsSuccessStatusCode)
            _logger.LogDebug("Passive discovery report returned HTTP {Status}", (int)response.StatusCode);
    }
}
