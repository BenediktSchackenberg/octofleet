using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Linq;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// Manages the OctofleetScreenHelper process - starts it in user session from Service Session 0.
/// The same EXE runs in two roles: screen capture (no arguments) and notifications (`--notify`: the restart
/// toast and consent popups, see Notifications/ToastMessages). A notify helper marks itself with a named event
/// (<see cref="Notifications.ToastMessages"/>.MarkerName), so each role's manager uses and stops only its own.
/// </summary>
public class ScreenHelperManager
{
    private readonly ILogger _logger;
    private Process? _helperProcess;
    private readonly string _helperPath;
    private readonly bool _notify;
    private string Role => _notify ? "notification helper" : "screen helper";
    
    public bool IsHelperRunning => _helperProcess != null && !_helperProcess.HasExited;

    /// <summary>The helper this agent started or reuses has ended (false while it runs or when it is not known).</summary>
    public bool HelperExited => _helperProcess is { HasExited: true };
    
    public ScreenHelperManager(ILogger logger, bool notify = false)
    {
        _logger = logger;
        _notify = notify;
        
        // Helper is in the same folder as the service exe (not AppContext.BaseDirectory: that is the
        // folder the single-file bundle is unpacked to, see BundleExtract)
        var serviceDir = Path.GetDirectoryName(Environment.ProcessPath) ?? AppContext.BaseDirectory;
        _helperPath = Path.Combine(serviceDir, "OctofleetScreenHelper.exe");
    }
    
    /// <summary>
    /// Ensure the screen helper is running in the active user session.
    /// </summary>
    public async Task<bool> EnsureHelperRunningAsync(CancellationToken cancellationToken = default)
    {
        var sessions = GetCandidateSessions();
        if (sessions.Count == 0)
        {
            _logger.LogWarning("No user is signed in on this computer - the screen helper runs in the user's session, so there is no screen to show");
            return false;
        }

        // A helper that runs already is used only when it is in the active session (it sees that desktop);
        // one anywhere else holds the pipe and the helper's global mutex and is stopped
        var all = Process.GetProcessesByName("OctofleetScreenHelper");
        // only helpers of this role: a notify helper must not stop the screen helper, and the other way round
        var running = all.Where(p => IsNotifyHelper(p.Id) == _notify).ToArray();
        foreach (var p in all.Except(running))
            p.Dispose();
        try
        {
            var (reuse, stop) = HelperEnvironment.ChooseHelper(sessions[0],
                running.Select(p => (p.Id, SessionOf(p))));
            foreach (var pid in stop)
            {
                var other = running.First(p => p.Id == pid);
                _logger.LogInformation("Stopping the screen helper in session {Session} (PID {Pid}): the active session is {Active}",
                    SessionOf(other)?.ToString() ?? "?", pid, sessions[0]);
                try { other.Kill(); other.WaitForExit(3000); } catch (Exception ex) { _logger.LogWarning("Could not stop it: {Message}", ex.Message); }
            }
            if (reuse != null)
            {
                _logger.LogDebug("Screen helper already running in session {Session} (PID: {Pid})", sessions[0], reuse);
                _helperProcess ??= running.First(p => p.Id == reuse);
                return true;
            }
        }
        finally
        {
            foreach (var p in running)
                if (!ReferenceEquals(p, _helperProcess))
                    p.Dispose();
        }
        _helperProcess = null;

        if (!File.Exists(_helperPath))
        {
            _logger.LogWarning("Screen helper not found at: {Path}", _helperPath);
            return false;
        }

        // The console session first; when nobody is signed in there (logon screen), an active remote session
        var nobody = true;
        foreach (var sessionId in sessions)
        {
            _logger.LogInformation("Starting the {Role} in session {SessionId}", Role, sessionId);
            try
            {
                if (await TryStartWithCreateProcessAsUserAsync(sessionId, cancellationToken))
                    return true;
                nobody &= _noUser;
            }
            catch (OperationCanceledException)
            {
                throw;
            }
            catch (Exception ex)
            {
                nobody = false;
                _logger.LogError(ex, "Error starting screen helper");
            }
        }
        // No fallback that starts it as SYSTEM (an older agent used a scheduled task): that helper ran in
        // session 0, saw no desktop, and blocked the helper for the user's session
        if (nobody)
            _logger.LogInformation("No {Role}: nobody is signed on (sessions {Sessions} have no user)", Role, string.Join(", ", sessions));
        else
            _logger.LogError("Failed to start the {Role} in the user's session", Role);
        return false;
    }

    /// <summary>The helper with this PID runs in the notification role (it holds its marker event)</summary>
    private static bool IsNotifyHelper(int pid)
    {
        try
        {
            if (!EventWaitHandle.TryOpenExisting(Notifications.ToastMessages.MarkerName(pid), out var marker))
                return false;
            marker.Dispose();
            return true;
        }
        catch
        {
            return false;   // no access: not one this agent's helper made
        }
    }

    /// <summary>
    /// The notify helper in this session (one per signed-on session: each user gets the restart card): reuses the
    /// one running there, else starts it there. Helpers in other sessions stay (they show the card to their user).
    /// </summary>
    public async Task<bool> EnsureHelperInSessionAsync(int sessionId, CancellationToken cancellationToken = default)
    {
        if (_helperProcess is { HasExited: false } && SessionOf(_helperProcess) == sessionId)
            return true;
        var all = Process.GetProcessesByName("OctofleetScreenHelper");
        try
        {
            var reuse = all.FirstOrDefault(p => SessionOf(p) == sessionId && IsNotifyHelper(p.Id) == _notify);
            _helperProcess = reuse;
            if (reuse != null)
            {
                _logger.LogDebug("The {Role} runs already in session {Session} (PID: {Pid})", Role, sessionId, reuse.Id);
                return true;
            }
        }
        finally
        {
            foreach (var p in all)
                if (!ReferenceEquals(p, _helperProcess))
                    p.Dispose();
        }
        if (!File.Exists(_helperPath))
        {
            _logger.LogWarning("Screen helper not found at: {Path}", _helperPath);
            return false;
        }
        _logger.LogInformation("Starting the {Role} in session {SessionId}", Role, sessionId);
        try
        {
            return await TryStartWithCreateProcessAsUserAsync(sessionId, cancellationToken);
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            _logger.LogError(ex, "Error starting the {Role} in session {SessionId}", Role, sessionId);
            return false;
        }
    }

    /// <summary>The sessions a user is signed on to and sees (active, with a user name), the console first</summary>
    public static List<int> SignedOnSessions()
    {
        var sessions = new List<(int, bool, bool)>();
        if (WTSEnumerateSessions(IntPtr.Zero, 0, 1, out var sessionInfo, out var count))
        {
            try
            {
                var dataSize = Marshal.SizeOf<WTS_SESSION_INFO>();
                for (int i = 0; i < count; i++)
                {
                    var info = Marshal.PtrToStructure<WTS_SESSION_INFO>(sessionInfo + (i * dataSize));
                    var active = info.State == WTS_CONNECTSTATE_CLASS.WTSActive && info.SessionId != 0;
                    sessions.Add((info.SessionId, active, active && HasUser(info.SessionId)));
                }
            }
            finally
            {
                WTSFreeMemory(sessionInfo);
            }
        }
        return HelperEnvironment.SignedOnSessions(WTSGetActiveConsoleSessionId(), sessions);
    }

    /// <summary>The sessions whose user is disconnected (Remote Desktop closed without signing out): the restart card
    /// waits for them to reconnect</summary>
    public static List<int> DisconnectedUserSessions()
    {
        var result = new List<int>();
        if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out var sessionInfo, out var count))
            return result;
        try
        {
            var dataSize = Marshal.SizeOf<WTS_SESSION_INFO>();
            for (int i = 0; i < count; i++)
            {
                var info = Marshal.PtrToStructure<WTS_SESSION_INFO>(sessionInfo + (i * dataSize));
                if (info.State == WTS_CONNECTSTATE_CLASS.WTSDisconnected && info.SessionId != 0 && HasUser(info.SessionId))
                    result.Add(info.SessionId);
            }
            return result;
        }
        finally
        {
            WTSFreeMemory(sessionInfo);
        }
    }

    /// <summary>The session's user as DOMAIN\user (or user), null when Windows does not say</summary>
    public static string? SessionUser(int sessionId)
    {
        var user = QuerySession(sessionId, WtsUserName);
        if (string.IsNullOrEmpty(user))
            return null;
        var domain = QuerySession(sessionId, WtsDomainName);
        return string.IsNullOrEmpty(domain) ? user : $"{domain}\\{user}";
    }

    private static string? QuerySession(int sessionId, int infoClass)
    {
        if (!WTSQuerySessionInformation(IntPtr.Zero, sessionId, infoClass, out var buffer, out _))
            return null;
        try
        {
            return Marshal.PtrToStringUni(buffer);
        }
        finally
        {
            WTSFreeMemory(buffer);
        }
    }

    private static bool HasUser(int sessionId)
    {
        if (!WTSQuerySessionInformation(IntPtr.Zero, sessionId, WtsUserName, out var buffer, out _))
            return false;
        try
        {
            return !string.IsNullOrEmpty(Marshal.PtrToStringUni(buffer));
        }
        finally
        {
            WTSFreeMemory(buffer);
        }
    }

    /// <summary>The PID runs this agent's helper EXE in this session (the pipe's server of that session's helper)</summary>
    public bool IsHelperProcess(int pid, int sessionId)
    {
        try
        {
            using var p = Process.GetProcessById(pid);
            return p.SessionId == sessionId && IsHelperProcess(pid);
        }
        catch
        {
            return false;
        }
    }

    /// <summary>The PID runs this agent's helper EXE (the pipe's server is checked with it: no other program
    /// may answer the agent on the helper's pipe)</summary>
    public bool IsHelperProcess(int pid)
    {
        try
        {
            using var p = Process.GetProcessById(pid);
            return string.Equals(p.MainModule?.FileName, _helperPath, StringComparison.OrdinalIgnoreCase);
        }
        catch
        {
            return false;
        }
    }

    private static int? SessionOf(Process process)
    {
        try { return process.SessionId; } catch { return null; }   // the process has exited, or no access
    }

    private static List<int> GetCandidateSessions()
    {
        var sessions = new List<(int, bool)>();
        if (WTSEnumerateSessions(IntPtr.Zero, 0, 1, out var sessionInfo, out var count))
        {
            try
            {
                var dataSize = Marshal.SizeOf<WTS_SESSION_INFO>();
                for (int i = 0; i < count; i++)
                {
                    var info = Marshal.PtrToStructure<WTS_SESSION_INFO>(sessionInfo + (i * dataSize));
                    sessions.Add((info.SessionId, info.State == WTS_CONNECTSTATE_CLASS.WTSActive));
                }
            }
            finally
            {
                WTSFreeMemory(sessionInfo);
            }
        }
        return HelperEnvironment.CandidateSessions(WTSGetActiveConsoleSessionId(), sessions);
    }

    /// <summary>The user's environment block without the variables that break the helper (see HelperEnvironment).</summary>
    private static IntPtr UserEnvironmentBlock(IntPtr token)
    {
        List<string> variables;
        if (CreateEnvironmentBlock(out var envBlock, token, false))
        {
            try
            {
                variables = new List<string>();
                var offset = 0;
                while (true)
                {
                    var entry = Marshal.PtrToStringUni(envBlock + offset);
                    if (string.IsNullOrEmpty(entry))
                        break;
                    variables.Add(entry);
                    offset += (entry.Length + 1) * 2;
                }
            }
            finally
            {
                DestroyEnvironmentBlock(envBlock);
            }
        }
        else
        {
            // the service's own variables then; still without the extraction folder
            variables = Environment.GetEnvironmentVariables().Cast<System.Collections.DictionaryEntry>()
                .Select(e => $"{e.Key}={e.Value}").ToList();
        }
        return Marshal.StringToHGlobalUni(HelperEnvironment.ToBlock(HelperEnvironment.ForUserSession(variables)));
    }
    
    private const int ErrorNoToken = 1008;
    // the last start found nobody signed on in its session (not a failure)
    private bool _noUser;

    private async Task<bool> TryStartWithCreateProcessAsUserAsync(int sessionId, CancellationToken cancellationToken)
    {
        _noUser = false;
        try
        {
            // Get token of the logged-in user
            if (!WTSQueryUserToken((uint)sessionId, out var userToken))
            {
                var error = Marshal.GetLastWin32Error();
                // 1008 (ERROR_NO_TOKEN): nobody is signed on there - normal (a sign-in screen, a session that just ended)
                if (error == ErrorNoToken)
                {
                    _noUser = true;
                    _logger.LogInformation("No {Role} in session {Session}: nobody is signed on there", Role, sessionId);
                }
                else
                    _logger.LogWarning("WTSQueryUserToken failed with error {Error} in session {Session}", error, sessionId);
                return false;
            }
            
            try
            {
                // Duplicate token for CreateProcessAsUser
                if (!DuplicateTokenEx(
                    userToken,
                    0x10000000, // GENERIC_ALL
                    IntPtr.Zero,
                    2, // SecurityIdentification
                    1, // TokenPrimary
                    out var duplicatedToken))
                {
                    _logger.LogWarning("DuplicateTokenEx failed");
                    return false;
                }
                
                try
                {
                    // Set up process creation
                    var si = new STARTUPINFO();
                    si.cb = Marshal.SizeOf(si);
                    si.lpDesktop = "winsta0\\default";
                    
                    var pi = new PROCESS_INFORMATION();
                    
                    var envBlock = UserEnvironmentBlock(duplicatedToken);
                    
                    try
                    {
                        var flags = 0x00000010 | // CREATE_NEW_CONSOLE  
                                   0x00000400;  // CREATE_UNICODE_ENVIRONMENT
                        
                        // the full command line (argv[0] included); a buffer CreateProcessAsUserW may write to
                        var commandLine = _notify
                            ? new System.Text.StringBuilder($"\"{_helperPath}\" {Notifications.ToastMessages.NotifySwitch}")
                            : null;
                        if (!CreateProcessAsUser(
                            duplicatedToken,
                            _helperPath,
                            commandLine,
                            IntPtr.Zero,
                            IntPtr.Zero,
                            false,
                            flags,
                            envBlock,
                            Path.GetDirectoryName(_helperPath),
                            ref si,
                            out pi))
                        {
                            var error = Marshal.GetLastWin32Error();
                            _logger.LogWarning("CreateProcessAsUser failed with error {Error}", error);
                            return false;
                        }
                        
                        _logger.LogInformation("The {Role} started with CreateProcessAsUser (PID: {Pid})", Role, pi.dwProcessId);
                        
                        // Track the process
                        try
                        {
                            _helperProcess = Process.GetProcessById((int)pi.dwProcessId);
                        }
                        catch { }
                        
                        // Wait a bit for it to initialize
                        await Task.Delay(1000, cancellationToken);

                        // A helper that ends at once will not answer: say so instead of five pipe timeouts
                        if (_helperProcess is { HasExited: true })
                        {
                            _logger.LogError("The screen helper exited right after its start (exit code {Code}); the Application event log (source .NET Runtime) says why",
                                _helperProcess.ExitCode);
                            _helperProcess.Dispose();
                            _helperProcess = null;
                            return false;
                        }
                        
                        return true;
                    }
                    finally
                    {
                        Marshal.FreeHGlobal(envBlock);
                        if (pi.hProcess != IntPtr.Zero)
                        {
                            CloseHandle(pi.hProcess);
                        }
                        if (pi.hThread != IntPtr.Zero)
                        {
                            CloseHandle(pi.hThread);
                        }
                    }
                }
                finally
                {
                    CloseHandle(duplicatedToken);
                }
            }
            finally
            {
                CloseHandle(userToken);
            }
        }
        catch (OperationCanceledException)
        {
            throw;
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "CreateProcessAsUser method failed");
            return false;
        }
    }
    
    /// <summary>
    /// Stop the screen helper process.
    /// </summary>
    public void StopHelper()
    {
        try
        {
            if (_helperProcess != null && !_helperProcess.HasExited)
            {
                _helperProcess.Kill();
                _helperProcess.Dispose();
                _helperProcess = null;
                _logger.LogInformation("Screen helper stopped");
            }
        }
        catch (Exception ex)
        {
            _logger.LogWarning(ex, "Error stopping screen helper");
        }
    }
    
    #region Native Interop
    
    [DllImport("kernel32.dll")]
    private static extern uint WTSGetActiveConsoleSessionId();
    
    [DllImport("wtsapi32.dll", SetLastError = true)]
    private static extern bool WTSQueryUserToken(uint sessionId, out IntPtr token);
    
    [DllImport("wtsapi32.dll", SetLastError = true)]
    private static extern bool WTSEnumerateSessions(
        IntPtr hServer,
        int reserved,
        int version,
        out IntPtr ppSessionInfo,
        out int pCount);
    
    [DllImport("wtsapi32.dll")]
    private static extern void WTSFreeMemory(IntPtr memory);

    private const int WtsUserName = 5;
    private const int WtsDomainName = 7;

    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "WTSQuerySessionInformationW")]
    private static extern bool WTSQuerySessionInformation(IntPtr server, int sessionId, int infoClass, out IntPtr buffer, out int bytes);
    
    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool DuplicateTokenEx(
        IntPtr hExistingToken,
        uint dwDesiredAccess,
        IntPtr lpTokenAttributes,
        int impersonationLevel,
        int tokenType,
        out IntPtr phNewToken);
    
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcessAsUser(
        IntPtr hToken,
        string lpApplicationName,
        System.Text.StringBuilder? lpCommandLine,
        IntPtr lpProcessAttributes,
        IntPtr lpThreadAttributes,
        bool bInheritHandles,
        int dwCreationFlags,
        IntPtr lpEnvironment,
        string? lpCurrentDirectory,
        ref STARTUPINFO lpStartupInfo,
        out PROCESS_INFORMATION lpProcessInformation);
    
    [DllImport("userenv.dll", SetLastError = true)]
    private static extern bool CreateEnvironmentBlock(out IntPtr lpEnvironment, IntPtr hToken, bool bInherit);
    
    [DllImport("userenv.dll")]
    private static extern bool DestroyEnvironmentBlock(IntPtr lpEnvironment);
    
    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);
    
    [StructLayout(LayoutKind.Sequential)]
    private struct WTS_SESSION_INFO
    {
        public int SessionId;
        [MarshalAs(UnmanagedType.LPStr)]
        public string pWinStationName;
        public WTS_CONNECTSTATE_CLASS State;
    }
    
    private enum WTS_CONNECTSTATE_CLASS
    {
        WTSActive,
        WTSConnected,
        WTSConnectQuery,
        WTSShadow,
        WTSDisconnected,
        WTSIdle,
        WTSListen,
        WTSReset,
        WTSDown,
        WTSInit
    }
    
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct STARTUPINFO
    {
        public int cb;
        public string lpReserved;
        public string lpDesktop;
        public string lpTitle;
        public int dwX;
        public int dwY;
        public int dwXSize;
        public int dwYSize;
        public int dwXCountChars;
        public int dwYCountChars;
        public int dwFillAttribute;
        public int dwFlags;
        public short wShowWindow;
        public short cbReserved2;
        public IntPtr lpReserved2;
        public IntPtr hStdInput;
        public IntPtr hStdOutput;
        public IntPtr hStdError;
    }
    
    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION
    {
        public IntPtr hProcess;
        public IntPtr hThread;
        public uint dwProcessId;
        public uint dwThreadId;
    }
    
    #endregion
}
