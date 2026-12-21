using Microsoft.Extensions.Hosting.WindowsServices;
using Serilog;

namespace OctofleetAgent.Service;

/// <summary>
/// Restarts the agent when one of its background loops fails. The host runs with
/// BackgroundServiceExceptionBehavior.Ignore, because .NET's default StopHost ends the service cleanly (stopped,
/// exit code 0) and Windows then runs none of the service's recovery actions ("restart after 5 s ..."), which apply
/// only when the process ends without reporting that it stopped. This guard ends the process with exit code 1 instead,
/// as Microsoft documents for BackgroundService-based Windows services, so the configured recovery restarts the agent.
/// Run interactively (a console), it stops the host with exit code 1. Registered last, so every loop has started.
/// </summary>
public sealed class AgentFaultGuard : IHostedService
{
    private readonly IServiceProvider _services;
    private readonly IHostApplicationLifetime _lifetime;
    private readonly ILogger<AgentFaultGuard> _logger;

    public AgentFaultGuard(IServiceProvider services, IHostApplicationLifetime lifetime, ILogger<AgentFaultGuard> logger)
    {
        _services = services;
        _lifetime = lifetime;
        _logger = logger;
    }

    public Task StartAsync(CancellationToken cancellationToken)
    {
        var loops = _services.GetServices<IHostedService>().OfType<BackgroundService>()
            .Where(service => service.ExecuteTask != null)
            .Select(service => (service.GetType().Name, service.ExecuteTask!))
            .ToList();
        _ = AgentLoopWatch.WatchAsync(loops, _lifetime.ApplicationStopping, Faulted);
        return Task.CompletedTask;
    }

    public Task StopAsync(CancellationToken cancellationToken) => Task.CompletedTask;

    private void Faulted(string name, Exception ex)
    {
        if (WindowsServiceHelpers.IsWindowsService())
        {
            _logger.LogCritical(ex, "{Service} failed; the agent exits with code 1 so the service's recovery restarts it", name);
            Log.CloseAndFlush();
            Environment.Exit(1);
        }
        _logger.LogCritical(ex, "{Service} failed; the agent stops with exit code 1", name);
        Environment.ExitCode = 1;
        _lifetime.StopApplication();
    }
}
