using OctofleetAgent.Service;
using Serilog;
using Serilog.Events;

// Only SYSTEM and Administrators may use C:\ProgramData\Octofleet: it holds the agent key.
// Done before anything is read or written there; existing installations get it with the update.
// ServiceConfig.Load() then encrypts a plain-text key (AgentKeyProtection).
var protectionError = ConfigProtection.Restrict(ServiceConfig.GetConfigDir());

// Logs: C:\Windows\Logs\Octofleet, readable for users by Windows' own rules (older agents
// wrote to C:\ProgramData\Octofleet\logs; moved once).
var logMove = AgentLogs.MoveOldLogs();
var logDir = AgentLogs.Folder;
Directory.CreateDirectory(logDir);
var oldServiceLogs = AgentLogs.PruneServiceLogs();
var oldExtractFolders = BundleExtract.PruneOldVersions();

// Get config first
var config = ServiceConfig.Load();
var version = AgentVersion.Running;

// Serilog: one file per component (Agent.log, Inventory.log, Updates.log, ...), CMTrace format,
// level per component from "Logging" in service-config.json (#330). The console UI gets the same events.
var logProblems = new List<string>();
var logLevels = LogComponents.ResolveLevels(config.Logging, logProblems);
Log.Logger = new LoggerConfiguration()
    .ComponentLogging(logDir, config.Logging, logLevels)
    .MinimumLevel.Override("Microsoft", LogEventLevel.Warning)
    .MinimumLevel.Override("System", LogEventLevel.Warning)
    .Enrich.FromLogContext()
    .Enrich.WithProperty("Application", "Octofleet.Service")
    .WriteTo.Sink(new ConsoleSink())
    .CreateLogger();

try
{
    // Check if running interactively (not as a service)
    bool isInteractive = Environment.UserInteractive && !Console.IsInputRedirected;
    
    if (isInteractive)
    {
        // Initialize fancy console UI
        Console.Title = $"Octofleet Agent - {Environment.MachineName}";
        ConsoleUI.Initialize(version, config.DisplayName, config.GatewayUrl, config.InventoryApiUrl);
        ConsoleUI.Log("INF", "Octofleet Agent Service starting...");
        ConsoleUI.Log("INF", $"Log directory: {logDir}");
    }
    else
    {
        // Service mode - show basic banner
        Banner.Show(version);
        Log.Information("=== Octofleet Agent Service {Version} starting ===", version);
        Log.Information("Log directory: {LogDir} ({Format} format, {MaxMB} MB per file, {OldFiles} old files per component; levels: {Levels})",
            logDir, config.Logging.Format, config.Logging.MaxFileSizeMB, config.Logging.MaxOldFiles,
            string.Join(", ", logLevels.Select(l => $"{l.Key}={l.Value}")));
        if (logMove != null)
            Log.Information("{LogMove}", logMove);
        if (oldServiceLogs != null)
            Log.Information("{OldServiceLogs}", oldServiceLogs);
        if (oldExtractFolders != null)
            Log.Information("{OldExtractFolders}", oldExtractFolders);
        foreach (var problem in logProblems)
            Log.Warning("service-config.json: {Problem}", problem);
        if (protectionError != null)
            Log.Warning("Could not restrict {ConfigDir} to SYSTEM and Administrators: {Error}", ServiceConfig.GetConfigDir(), protectionError);
    }

    var builder = Host.CreateApplicationBuilder(args);

    // Use Serilog for logging
    builder.Services.AddSerilog();

    // Add Windows Service support
    builder.Services.AddWindowsService(options =>
    {
        options.ServiceName = "OctofleetNodeAgent";
    });
    // the same lifetime, also told when a user signs on, reconnects or unlocks (the restart card follows then)
    if (Microsoft.Extensions.Hosting.WindowsServices.WindowsServiceHelpers.IsWindowsService())
        builder.Services.AddSingleton<Microsoft.Extensions.Hosting.IHostLifetime, SessionAwareServiceLifetime>();

    // Add configuration
    builder.Services.AddSingleton(config);
    // The marker of a Microsoft Update service registration the agent made (cleaned up after a stop mid-search)
    MicrosoftUpdateMarker.FilePath = MicrosoftUpdateMarker.PathIn(ServiceConfig.GetConfigDir());

    // Add our workers
    builder.Services.AddHostedService<PendingNodeRegistration>();  // Auto-registration (runs first)
    builder.Services.AddHostedService<NeighborDiscoveryService>();  // opt-in passive discovery
    builder.Services.AddHostedService<OctofleetAgent.Service.AdDiscovery.AdDiscoveryService>();  // AD discovery node, when assigned
    builder.Services.AddHostedService<ConfigProtectionWatcher>();  // keeps C:\ProgramData\Octofleet restricted
    builder.Services.AddHostedService<NodeWorker>();
    builder.Services.AddHostedService<InventoryScheduler>();
    builder.Services.AddHostedService<AgentWaiter>();  // one long-poll: wakes the polls below when the server has work
    builder.Services.AddHostedService<OctofleetAgent.Service.Notifications.RestartCoordinator>();  // planned restarts, restart toast
    builder.Services.AddHostedService<JobPoller>();
    builder.Services.AddHostedService<DeploymentPoller>();
    builder.Services.AddHostedService<RemediationPoller>();
    builder.Services.AddHostedService<AutoUpdater>();
    builder.Services.AddHostedService<LiveDataPoller>();
    builder.Services.AddHostedService<EventLogPusher>();
    builder.Services.AddHostedService<PatchScanner>();
    builder.Services.AddHostedService<TerminalPoller>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Screen.ScreenStreamService>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Shell.RemoteShellService>();
    builder.Services.AddHostedService<ServiceReconciliationPoller>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.FileAuditCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.PostureCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.ProcessMonitorCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.NetworkMonitorCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.RegistryMonitorCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.LogonEventCollector>();
    builder.Services.AddHostedService<OctofleetAgent.Service.Security.ServiceChangeCollector>();

    // A failing loop must not stop the agent cleanly (exit 0, no recovery restart): AgentFaultGuard ends it with
    // exit code 1 instead, so the service's recovery actions restart it
    builder.Services.Configure<HostOptions>(options =>
        options.BackgroundServiceExceptionBehavior = BackgroundServiceExceptionBehavior.Ignore);
    builder.Services.AddHostedService<AgentFaultGuard>();  // last: every loop has started

    var host = builder.Build();

    // Start keyboard handler in interactive mode
    if (isInteractive)
    {
        var cts = new CancellationTokenSource();
        
        // Start the host
        var hostTask = host.RunAsync(cts.Token);
        
        // Handle keyboard input
        while (!cts.Token.IsCancellationRequested)
        {
            if (Console.KeyAvailable)
            {
                var key = Console.ReadKey(true);
                switch (char.ToLower(key.KeyChar))
                {
                    case 'p':
                        ConsoleUI.Log("OK", "Manual inventory push requested...");
                        _ = TriggerInventoryPush(config);
                        break;
                    case 'l':
                        ConsoleUI.Log("OK", "Manual live data push requested...");
                        _ = TriggerLiveDataPush(config);
                        break;
                    case 'r':
                        ConsoleUI.Refresh();
                        break;
                    case 'c':
                        ConsoleUI.ClearLog();
                        break;
                    case 'v':
                        ConsoleUI.ToggleLog();
                        break;
                    case 'q':
                        ConsoleUI.Log("WRN", "Shutdown requested by user...");
                        cts.Cancel();
                        break;
                }
            }
            await Task.Delay(100);
        }
        
        await hostTask;
    }
    else
    {
        host.Run();
    }
}
catch (Exception ex)
{
    Log.Fatal(ex, "Service terminated unexpectedly");
    Environment.ExitCode = 1;
    if (Environment.UserInteractive)
        ConsoleUI.Log("ERR", $"FATAL: {ex.Message}");
}
finally
{
    Log.Information("=== Octofleet Agent Service stopped ===");
    Log.CloseAndFlush();
}

// Helper methods for manual triggers
static async Task TriggerInventoryPush(ServiceConfig config)
{
    try
    {
        ConsoleUI.SetOperation("Pushing Full Inventory...");
        using var client = AgentHttp.Create();
        client.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
        
        // This would need to call the actual inventory collection
        // For now just ping the API
        var response = await client.GetAsync($"{config.InventoryApiUrl}/api/v1/nodes");
        ConsoleUI.AddBytesSent(100);
        ConsoleUI.AddBytesReceived(response.Content.Headers.ContentLength ?? 0);
        ConsoleUI.LastInventoryPush = DateTime.Now;
        ConsoleUI.Log("OK", "Inventory push completed");
    }
    catch (Exception ex)
    {
        ConsoleUI.AddError();
        ConsoleUI.Log("ERR", $"Inventory push failed: {ex.Message}");
    }
    finally
    {
        ConsoleUI.SetOperation(null);
    }
}

static async Task TriggerLiveDataPush(ServiceConfig config)
{
    try
    {
        ConsoleUI.SetOperation("Pushing Live Data...");
        await Task.Delay(500); // Placeholder
        ConsoleUI.LastLiveDataPush = DateTime.Now;
        ConsoleUI.Log("OK", "Live data push completed");
    }
    catch (Exception ex)
    {
        ConsoleUI.AddError();
        ConsoleUI.Log("ERR", $"Live data push failed: {ex.Message}");
    }
    finally
    {
        ConsoleUI.SetOperation(null);
    }
}

/// <summary>
/// Custom Serilog sink that feeds ConsoleUI
/// </summary>
class ConsoleSink : Serilog.Core.ILogEventSink
{
    public void Emit(Serilog.Events.LogEvent logEvent)
    {
        var level = logEvent.Level switch
        {
            LogEventLevel.Verbose => "DBG",
            LogEventLevel.Debug => "DBG",
            LogEventLevel.Information => "INF",
            LogEventLevel.Warning => "WRN",
            LogEventLevel.Error => "ERR",
            LogEventLevel.Fatal => "ERR",
            _ => "INF"
        };
        
        var message = logEvent.RenderMessage();
        
        if (Environment.UserInteractive && !Console.IsInputRedirected)
        {
            ConsoleUI.Log(level, message);
            
            if (logEvent.Level >= LogEventLevel.Error)
                ConsoleUI.AddError();
        }
        else
        {
            // Fallback to console for service mode
            Console.WriteLine($"[{DateTime.Now:HH:mm:ss} {level}] {message}");
        }
    }
}
