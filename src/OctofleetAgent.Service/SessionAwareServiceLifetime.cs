using System.Runtime.Versioning;
using System.ServiceProcess;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Hosting.WindowsServices;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using OctofleetAgent.Service.Notifications;

namespace OctofleetAgent.Service;

/// <summary>
/// The Windows service lifetime that also accepts session change notifications (SERVICE_ACCEPT_SESSIONCHANGE): a
/// user signing on, reconnecting to a disconnected session or unlocking wakes the restart coordinator, which then
/// shows the restart card that session did not get (SessionEvents, CardDelivery). Windows sends them; nothing polls.
/// </summary>
[SupportedOSPlatform("windows")]
public sealed class SessionAwareServiceLifetime : WindowsServiceLifetime
{
    public SessionAwareServiceLifetime(IHostEnvironment environment, IHostApplicationLifetime applicationLifetime,
        ILoggerFactory loggerFactory, IOptions<HostOptions> optionsAccessor, IOptions<WindowsServiceLifetimeOptions> windowsServiceOptionsAccessor)
        : base(environment, applicationLifetime, loggerFactory, optionsAccessor, windowsServiceOptionsAccessor)
    {
        CanHandleSessionChangeEvent = true;
        SessionEvents.Available = true;
    }

    protected override void OnSessionChange(SessionChangeDescription changeDescription)
    {
        if (SessionEvents.FromReason((int)changeDescription.Reason) is { } kind)
            SessionEvents.Raise(kind, changeDescription.SessionId);
        base.OnSessionChange(changeDescription);
    }
}
