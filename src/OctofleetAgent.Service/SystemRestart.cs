using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service;

/// <summary>
/// The agent's one way to restart Windows and to withdraw a restart: InitiateShutdownW / AbortSystemShutdownW
/// (advapi32); shutdown.exe only as the fallback when that call fails (RestartCall). Windows then records event 1074 (System log, source User32) with
/// OctofleetAgent.Service.exe as the process, a real reason code (<see cref="RestartReason.Code"/>) and the comment
/// (Notifications/RestartComment: "Octofleet: restart planned by admin (job ...)"); right before the call the agent
/// writes the same text to its own event (Application log, source Octofleet, event <see cref="EventId"/>).
/// The service runs as SYSTEM, which holds SeShutdownPrivilege; it is enabled for the call. A restart scheduled
/// before (ERROR_SHUTDOWN_IS_SCHEDULED, e.g. shutdown.exe of an older agent) is withdrawn and replaced. Every restart
/// is forced (RestartCall.Flags): a signed-on user or an application does not stop a planned restart. Errors are
/// returned with their Win32 code and text, for the log and the job output.
/// </summary>
public static class SystemRestart
{
    public const string EventSource = "Octofleet";
    /// <summary>The agent's own event before a restart (Application log, source Octofleet)</summary>
    public const int EventId = 1074;

    public const int ERROR_SUCCESS = 0;
    public const int ERROR_SHUTDOWN_IN_PROGRESS = 1115;
    public const int ERROR_NO_SHUTDOWN_IN_PROGRESS = 1116;
    public const int ERROR_SHUTDOWN_IS_SCHEDULED = 1190;

    /// <summary>A call's outcome: 0 or the Win32 error code with Windows' text</summary>
    public sealed record Result(int Error, string Message)
    {
        public bool Ok => Error == ERROR_SUCCESS;
        /// <summary>Not restarted because this machine is a failover cluster node (Message: the refusal, Cluster.ClusterRestartGuard)</summary>
        public bool BlockedByCluster { get; init; }
        public override string ToString() => Ok ? "ok" : BlockedByCluster ? Message : $"error {Error}: {Message}";
    }

    /// <summary>The Result's code for a restart refused on a cluster node (ERROR_ACCESS_DENIED: the caller may not do it)</summary>
    public const int ERROR_REFUSED_CLUSTER_NODE = 5;

    /// <summary>
    /// The one check every restart path makes: is this machine a failover cluster node (read now, Cluster.ClusterProbe)?
    /// Null when the restart may happen, else the refusal ("Restart refused: this machine is a node of failover cluster
    /// ...; Octofleet does not restart cluster nodes"), already logged. Callers that plan a restart ask before planning
    /// (no card for a restart that will not happen); <see cref="Restart"/> asks again right before the call.
    /// </summary>
    public static string? RefusedOnCluster(RestartCaller caller, ILogger logger, Cluster.ClusterRestartPermit? permit = null)
    {
        var refusal = Cluster.ClusterRestartGuard.Decide(Cluster.ClusterProbe.Refresh(), caller, permit);
        if (refusal != null)
            logger.LogWarning("{Refusal} (asked by {Caller})", refusal, caller);
        return refusal;
    }

    /// <summary>
    /// Restarts the machine after <paramref name="graceSeconds"/> (0: now) with <paramref name="comment"/> (event 1074,
    /// and the message Windows shows signed-on users during the grace period). Always forced (RestartCall.Flags): a
    /// signed-on user or an application that blocks the end of the session does not stop it. A restart scheduled before
    /// is replaced (<paramref name="replaced"/> true then). When InitiateShutdownW fails, shutdown.exe is tried once
    /// (RestartCall.FallBack); the result names both errors when that fails too. Never on a failover cluster node
    /// (<see cref="RefusedOnCluster"/>): the result is then <see cref="Result.BlockedByCluster"/>, nothing is called.
    /// </summary>
    public static Result Restart(int graceSeconds, string comment, RestartCause cause, RestartCaller caller, ILogger logger, out bool replaced,
        Cluster.ClusterRestartPermit? permit = null)
    {
        replaced = false;
        if (!OperatingSystem.IsWindows())
            return new Result(RestartCall.ERROR_NOT_SUPPORTED, "not supported off Windows");
        // a failover cluster node: never (draining it and its storage is the cluster's own procedure)
        if (RefusedOnCluster(caller, logger, permit) is { } refusal)
            return new Result(ERROR_REFUSED_CLUSTER_NODE, refusal) { BlockedByCluster = true };
        // one call per restart: a later trigger (the card closing during the shutdown, a timer) does nothing
        if (!Once.MayStart())
        {
            logger.LogInformation("Restart already initiated; not called again ({Comment})", comment);
            return new Result(ERROR_SUCCESS, "");
        }
        // built by RestartComment ("Octofleet: ..."), at most 512 characters
        if (comment.Length > Notifications.RestartComment.MaxLength)
            comment = comment[..Notifications.RestartComment.MaxLength];
        graceSeconds = Math.Max(0, graceSeconds);
        var flags = RestartCall.FlagsFor(caller);
        var reason = RestartReason.Code(cause);
        WriteAgentEvent(comment, graceSeconds, logger);
        var privilege = EnableShutdownPrivilege();
        if (!privilege.Ok)
            logger.LogWarning("SeShutdownPrivilege not enabled ({Error}); trying the restart anyway", privilege);
        var error = InitiateShutdownW(null, comment, (uint)graceSeconds, flags, reason);
        if (error == ERROR_SHUTDOWN_IS_SCHEDULED)
        {
            // one scheduled before (shutdown.exe /t of an older agent or job, an earlier call): replaced by this one
            var abort = Abort();
            logger.LogInformation("A restart was already scheduled; withdrawn ({Abort}) and replaced", abort);
            replaced = abort.Ok;
            error = InitiateShutdownW(null, comment, (uint)graceSeconds, flags, reason);
        }
        // already shutting down (another call, Windows itself): that restart is the one
        if (error == ERROR_SHUTDOWN_IN_PROGRESS)
            error = ERROR_SUCCESS;
        var result = ToResult(error);
        if (result.Ok)
        {
            logger.LogInformation("Restart initiated by {Caller} (in {Seconds} s, flags 0x{Flags:X}, reason 0x{Reason:X8}): {Comment}",
                caller, graceSeconds, flags, reason, comment);
        }
        else
        {
            logger.LogWarning("Restart not initiated by {Caller}: {Error} (in {Seconds} s, flags 0x{Flags:X}, reason 0x{Reason:X8})",
                caller, result, graceSeconds, flags, reason);
            if (RestartCall.FallBack(error))
            {
                var fallback = ShutdownExe(graceSeconds, cause, comment, logger);
                if (fallback.Ok)
                {
                    logger.LogInformation("Restart initiated by shutdown.exe after InitiateShutdownW failed ({Error})", result);
                    result = new Result(ERROR_SUCCESS, "");
                }
                else
                {
                    logger.LogWarning("Restart by shutdown.exe failed too: {Fallback}", fallback);
                    result = new Result(error, $"{result.Message}; shutdown.exe: {fallback}");
                }
            }
        }
        if (result.Ok)
            Once.Began();
        return result;
    }

    /// <summary>The fallback, once: shutdown.exe /r /f /t /d /c (RestartCall.ShutdownExeArguments); its exit code is the
    /// Win32 error (1115: already shutting down - that restart is the one)</summary>
    private static Result ShutdownExe(int graceSeconds, RestartCause cause, string comment, ILogger logger)
    {
        try
        {
            var start = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "shutdown.exe"))
            {
                UseShellExecute = false,
                CreateNoWindow = true,
            };
            foreach (var argument in RestartCall.ShutdownExeArguments(graceSeconds, cause, comment))
                start.ArgumentList.Add(argument);
            using var process = Process.Start(start);
            if (process == null)
                return new Result(-1, "shutdown.exe not started");
            if (!process.WaitForExit(30_000))
                return new Result(-1, "shutdown.exe did not finish within 30 s");
            var code = process.ExitCode;
            return code is ERROR_SUCCESS or ERROR_SHUTDOWN_IN_PROGRESS ? new Result(ERROR_SUCCESS, "") : ToResult(code);
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException or IOException)
        {
            logger.LogWarning("shutdown.exe not run: {Error}", ex.Message);
            return new Result(-1, ex.Message);
        }
    }

    /// <summary>Withdraws a restart that is still in its grace period (shutdown /a). ERROR_NO_SHUTDOWN_IN_PROGRESS
    /// (1116): there was none.</summary>
    public static Result Abort()
    {
        if (!OperatingSystem.IsWindows())
            return new Result(50, "not supported off Windows");
        EnableShutdownPrivilege();
        if (!AbortSystemShutdownW(null))
            return ToResult(Marshal.GetLastWin32Error());
        Once.Withdrawn();
        return new Result(ERROR_SUCCESS, "");
    }

    // a restart was initiated in this process (until an abort withdraws it)
    private static readonly Notifications.RestartOnce Once = new();

    private static Result ToResult(int error) =>
        error == ERROR_SUCCESS ? new Result(ERROR_SUCCESS, "") : new Result(error, new Win32Exception(error).Message);

    /// <summary>The agent's own event right before the call, with the same text (best effort: the restart does not wait for it)</summary>
    private static void WriteAgentEvent(string comment, int graceSeconds, ILogger logger)
    {
        if (!OperatingSystem.IsWindows())
            return;
        try
        {
            if (!EventLog.SourceExists(EventSource))
                EventLog.CreateEventSource(EventSource, "Application");
            var text = graceSeconds > 0 ? $"{comment}\r\n(The restart starts in {graceSeconds} s.)" : comment;
            EventLog.WriteEntry(EventSource, text, EventLogEntryType.Information, EventId);
        }
        catch (Exception ex) when (ex is InvalidOperationException or ArgumentException or Win32Exception
                                       or System.Security.SecurityException or UnauthorizedAccessException or IOException)
        {
            logger.LogWarning("Event log entry before the restart not written: {Error}", ex.Message);
        }
    }

    private static Result EnableShutdownPrivilege()
    {
        if (!OpenProcessToken(Process.GetCurrentProcess().Handle, TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, out var token))
            return ToResult(Marshal.GetLastWin32Error());
        try
        {
            if (!LookupPrivilegeValueW(null, "SeShutdownPrivilege", out var luid))
                return ToResult(Marshal.GetLastWin32Error());
            var privileges = new TOKEN_PRIVILEGES { PrivilegeCount = 1, Luid = luid, Attributes = SE_PRIVILEGE_ENABLED };
            if (!AdjustTokenPrivileges(token, false, ref privileges, 0, IntPtr.Zero, IntPtr.Zero))
                return ToResult(Marshal.GetLastWin32Error());
            // ERROR_NOT_ALL_ASSIGNED (1300): the account does not hold it
            return ToResult(Marshal.GetLastWin32Error());
        }
        finally
        {
            CloseHandle(token);
        }
    }

    private const uint TOKEN_ADJUST_PRIVILEGES = 0x0020;
    private const uint TOKEN_QUERY = 0x0008;
    private const uint SE_PRIVILEGE_ENABLED = 0x00000002;

    [StructLayout(LayoutKind.Sequential)]
    private struct LUID { public uint LowPart; public int HighPart; }

    [StructLayout(LayoutKind.Sequential)]
    private struct TOKEN_PRIVILEGES { public uint PrivilegeCount; public LUID Luid; public uint Attributes; }

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern int InitiateShutdownW(string? machineName, string? message, uint gracePeriod, uint shutdownFlags, uint reason);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AbortSystemShutdownW(string? machineName);

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool LookupPrivilegeValueW(string? systemName, string name, out LUID luid);

    [DllImport("advapi32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AdjustTokenPrivileges(IntPtr tokenHandle, [MarshalAs(UnmanagedType.Bool)] bool disableAll,
        ref TOKEN_PRIVILEGES newState, uint bufferLength, IntPtr previousState, IntPtr returnLength);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CloseHandle(IntPtr handle);
}
