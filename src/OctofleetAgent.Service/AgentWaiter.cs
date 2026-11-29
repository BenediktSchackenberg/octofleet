namespace OctofleetAgent.Service;

/// <summary>Keeps one long-poll open to the server (GET /api/v1/agent/wait/{node}, #283) and wakes the
/// agent's polls when the server says there is work (<see cref="AgentWake"/>). Replaces the idle
/// polling of jobs, screen, shell, terminal, deployments, remediation and live data: the server answers
/// at once when there is something, else after its hold time (55 s), and the agent asks again.
///
/// An older server without the long-poll (404, or an answer that is not one) turns it off: the polls
/// keep their own intervals, and the long-poll is tried again every <see cref="RetryOff"/>.</summary>
public class AgentWaiter : BackgroundService
{
    private static readonly TimeSpan HoldSeconds = TimeSpan.FromSeconds(55);
    private static readonly TimeSpan RetryOff = TimeSpan.FromMinutes(10);
    private static readonly TimeSpan RetryError = TimeSpan.FromSeconds(30);

    private readonly ILogger<AgentWaiter> _logger;
    private readonly HttpClient _httpClient;
    private readonly string _nodeId;

    public AgentWaiter(ILogger<AgentWaiter> logger)
    {
        _logger = logger;
        // the server holds the request up to HoldSeconds: room for it and the network
        _httpClient = AgentHttp.Create(HoldSeconds + TimeSpan.FromSeconds(20));
        _nodeId = Environment.MachineName.ToUpperInvariant();
    }

    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        // Wait for the inventory configuration (the API URL and key)
        while (!stoppingToken.IsCancellationRequested)
        {
            var config = ServiceConfig.Load();
            if (!string.IsNullOrEmpty(config.InventoryApiUrl) && !string.IsNullOrEmpty(config.InventoryApiKey))
                break;
            await Task.Delay(5000, stoppingToken);
        }
        _logger.LogInformation("AgentWaiter started for node {NodeId}: one long-poll for {Kinds}",
            _nodeId, string.Join(", ", AgentWake.Kinds));

        while (!stoppingToken.IsCancellationRequested)
        {
            try
            {
                var config = ServiceConfig.Load();
                var url = $"{config.InventoryApiUrl!.TrimEnd('/')}/api/v1/agent/wait/{_nodeId}" +
                          $"?kinds={string.Join(",", AgentWake.Kinds)}&timeout={(int)HoldSeconds.TotalSeconds}";
                using var request = new HttpRequestMessage(HttpMethod.Get, url);
                request.Headers.Add("X-API-Key", config.InventoryApiKey);
                using var response = await _httpClient.SendAsync(request, stoppingToken);
                var body = await response.Content.ReadAsStringAsync(stoppingToken);
                var kinds = response.IsSuccessStatusCode ? AgentWake.ParseAnswer(body) : null;
                if (kinds == null)
                {
                    // 404 or no long-poll answer: an older server or a proxy. The polls keep their intervals.
                    if (AgentWake.Active || response.StatusCode == System.Net.HttpStatusCode.NotFound)
                        _logger.LogInformation("Long-poll not available ({Status}); the polls keep their own intervals, trying again in {Minutes} min",
                            (int)response.StatusCode, RetryOff.TotalMinutes);
                    AgentWake.Active = false;
                    await Task.Delay(RetryOff, stoppingToken);
                    continue;
                }
                if (!AgentWake.Active)
                    _logger.LogInformation("Long-poll active: idle polls wait up to {Minutes} min and run at once on a wake-up",
                        AgentWake.IdleInterval.TotalMinutes);
                AgentWake.Active = true;
                if (kinds.Length > 0)
                {
                    _logger.LogDebug("Long-poll woke {Kinds}", string.Join(", ", kinds));
                    AgentWake.Wake(kinds);
                }
            }
            catch (OperationCanceledException) when (stoppingToken.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                // the server is not reachable or the request timed out: polls fall back to their intervals
                if (AgentWake.Active)
                    _logger.LogInformation("Long-poll failed ({Error}); the polls keep their own intervals meanwhile", ex.Message);
                AgentWake.Active = false;
                await Task.Delay(RetryError, stoppingToken);
            }
        }
        AgentWake.Active = false;
    }
}
