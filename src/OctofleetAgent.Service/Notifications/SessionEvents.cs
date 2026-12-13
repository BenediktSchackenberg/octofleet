namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// The service's session change notifications (SERVICE_CONTROL_SESSIONCHANGE, see SessionAwareServiceLifetime): a
/// user signed on, reconnected or unlocked - the restart card the session did not get comes then (CardDelivery).
/// Without them (the agent runs as a console program) the coordinator checks the sessions every 60 s while a restart
/// with a card is planned. Pure, tested off Windows.
/// </summary>
public static class SessionEvents
{
    /// <summary>Signed on (logon), back (reconnected, unlocked), left (disconnected), signed off (logoff)</summary>
    public enum Kind { SignedOn, Reconnected, Unlocked, Left, SignedOff }

    /// <summary>The session's user is back: reconnected or unlocked</summary>
    public static bool IsBack(Kind kind) => kind is Kind.Reconnected or Kind.Unlocked;

    /// <summary>For the log line of a card a session change brought: "User signed on", "User reconnected", "User
    /// unlocked the session"</summary>
    public static string Describe(Kind kind) => kind switch
    {
        Kind.SignedOn => "User signed on",
        Kind.Reconnected => "User reconnected",
        Kind.Unlocked => "User unlocked the session",
        Kind.Left => "User disconnected",
        _ => "User signed off",
    };

    /// <summary>The service gets the notifications (set when the service lifetime accepts them)</summary>
    public static bool Available { get; set; }

    public static event Action<Kind, int>? Changed;

    public static void Raise(Kind kind, int session) => Changed?.Invoke(kind, session);

    /// <summary>The WTS_* reason of the notification (WTSSESSION_NOTIFICATION; SessionChangeReason has the same values),
    /// null for those that change nothing here (lock, remote control)</summary>
    public static Kind? FromReason(int reason) => reason switch
    {
        5 => Kind.SignedOn,                 // WTS_SESSION_LOGON
        1 or 3 => Kind.Reconnected,         // WTS_CONSOLE_CONNECT, WTS_REMOTE_CONNECT
        8 => Kind.Unlocked,                 // WTS_SESSION_UNLOCK
        2 or 4 => Kind.Left,                // WTS_CONSOLE_DISCONNECT, WTS_REMOTE_DISCONNECT
        6 => Kind.SignedOff,                // WTS_SESSION_LOGOFF
        _ => null,
    };
}
