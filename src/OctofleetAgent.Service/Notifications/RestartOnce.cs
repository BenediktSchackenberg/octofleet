namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// One shutdown call per restart (SystemRestart): once Windows took a restart, later triggers - the card closing
/// during the shutdown, a timer, a second job - do not call it again (that gave ERROR_SHUTDOWN_IN_PROGRESS, 1115).
/// An abort that withdrew it opens the gate again. Pure, tested off Windows.
/// </summary>
public sealed class RestartOnce
{
    private readonly object _gate = new();
    private bool _started;

    public bool Started { get { lock (_gate) return _started; } }

    /// <summary>True when no restart was initiated yet (the caller makes the call)</summary>
    public bool MayStart() { lock (_gate) return !_started; }

    /// <summary>Windows took the restart</summary>
    public void Began() { lock (_gate) _started = true; }

    /// <summary>The restart was withdrawn (AbortSystemShutdownW)</summary>
    public void Withdrawn() { lock (_gate) _started = false; }
}
