using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.Versioning;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Win32.SafeHandles;

namespace OctofleetAgent.Service.Shell;

/// <summary>
/// A shell in a Windows pseudo console (ConPTY, Windows 10 1809 / Server 2019 and later): the shell sees a
/// real console, so PowerShell shows its prompt, line editing, history (arrow up), colours and interactive
/// programs as in a terminal window, and the page's size reaches it (ResizePseudoConsole). Without it the
/// output overwrote the start of the prompt line and the window size was ignored.
///
/// The shell runs in a job object that kills every process in it when its handle closes: Stop, a lost
/// connection, the agent's shutdown - and the agent's own end, since Windows closes the handle then - leave
/// no powershell.exe or the programs it started behind. The pseudo console's conhost.exe ends with
/// ClosePseudoConsole. Plain P/Invoke (kernel32), no extra package.
/// </summary>
[SupportedOSPlatform("windows")]
public sealed class ConPtyShell : IShellProcess
{
    private readonly IntPtr _pseudoConsole;
    private readonly SafeFileHandle _inputWrite;
    private readonly SafeFileHandle _outputRead;
    private readonly FileStream _input;
    private readonly FileStream _output;
    private readonly IntPtr _job;
    private readonly IntPtr _processHandle;
    private readonly Process _process;
    private readonly object _inputLock = new();
    private int _disposed;

    public int ProcessId { get; }
    public ShellMode Mode => ShellMode.PseudoConsole;

    private ConPtyShell(IntPtr pseudoConsole, SafeFileHandle inputWrite, SafeFileHandle outputRead, IntPtr job,
        IntPtr processHandle, Process process)
    {
        _pseudoConsole = pseudoConsole;
        _inputWrite = inputWrite;
        _outputRead = outputRead;
        _input = new FileStream(inputWrite, FileAccess.Write, 1, isAsync: false);
        _output = new FileStream(outputRead, FileAccess.Read, 1, isAsync: false);
        _job = job;
        _processHandle = processHandle;
        ProcessId = process.Id;
        _process = process;
    }

    /// <summary>Starts the shell in a new pseudo console of the given size. Throws when ConPTY is not there.</summary>
    public static ConPtyShell Start(string fileName, string arguments, string workingDirectory, short cols, short rows)
    {
        SafeFileHandle? inputRead = null, inputWrite = null, outputRead = null, outputWrite = null;
        var pseudoConsole = IntPtr.Zero;
        var attributes = IntPtr.Zero;
        var job = IntPtr.Zero;
        var pi = new PROCESS_INFORMATION();
        Process? process = null;
        var started = false;
        try
        {
            if (!CreatePipe(out inputRead, out inputWrite, IntPtr.Zero, 0) || !CreatePipe(out outputRead, out outputWrite, IntPtr.Zero, 0))
                throw new IOException($"CreatePipe failed ({Marshal.GetLastWin32Error()})");

            var hr = CreatePseudoConsole(new COORD { X = cols, Y = rows }, inputRead, outputWrite, 0, out pseudoConsole);
            if (hr != 0)
                throw new IOException($"CreatePseudoConsole failed (0x{hr:X8})");

            // The attribute that puts the new process into the pseudo console
            var size = IntPtr.Zero;
            InitializeProcThreadAttributeList(IntPtr.Zero, 1, 0, ref size);
            attributes = Marshal.AllocHGlobal(size);
            if (!InitializeProcThreadAttributeList(attributes, 1, 0, ref size))
                throw new IOException($"InitializeProcThreadAttributeList failed ({Marshal.GetLastWin32Error()})");
            if (!UpdateProcThreadAttribute(attributes, 0, (IntPtr)PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE, pseudoConsole,
                    (IntPtr)IntPtr.Size, IntPtr.Zero, IntPtr.Zero))
                throw new IOException($"UpdateProcThreadAttribute failed ({Marshal.GetLastWin32Error()})");

            // Kill the whole tree when the job's handle closes
            job = CreateJobObjectW(IntPtr.Zero, null);
            if (job == IntPtr.Zero)
                throw new IOException($"CreateJobObject failed ({Marshal.GetLastWin32Error()})");
            var limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ref limits, Marshal.SizeOf<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>()))
                throw new IOException($"SetInformationJobObject failed ({Marshal.GetLastWin32Error()})");

            var si = new STARTUPINFOEX();
            si.StartupInfo.cb = Marshal.SizeOf<STARTUPINFOEX>();
            // no inherited standard handles: the shell's console is the pseudo console
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
            si.lpAttributeList = attributes;

            // CreateProcess with a null application name searches for the first command-line token.
            // The agent runs as SYSTEM, so use a known Windows executable instead of a searched name.
            var executable = fileName.Equals("cmd.exe", StringComparison.OrdinalIgnoreCase)
                ? Path.Combine(Environment.SystemDirectory, "cmd.exe")
                : Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe");
            var commandLine = new StringBuilder(string.IsNullOrEmpty(arguments) ? $"\"{executable}\"" : $"\"{executable}\" {arguments}");
            // suspended until it is in the job, so nothing it starts can escape the job
            if (!CreateProcessW(executable, commandLine, IntPtr.Zero, IntPtr.Zero, false,
                    EXTENDED_STARTUPINFO_PRESENT | CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT, IntPtr.Zero,
                    workingDirectory, ref si, out pi))
                throw new IOException($"CreateProcess {executable} failed ({Marshal.GetLastWin32Error()})");
            if (!AssignProcessToJobObject(job, pi.hProcess))
            {
                var error = Marshal.GetLastWin32Error();
                TerminateProcess(pi.hProcess, 1);
                throw new IOException($"AssignProcessToJobObject failed ({error})");
            }
            // opened while it is suspended, so its exit code can be read even when it ends at once
            process = Process.GetProcessById((int)pi.dwProcessId);
            ResumeThread(pi.hThread);
            CloseHandle(pi.hThread);
            pi.hThread = IntPtr.Zero;

            // the pseudo console's ends of the pipes belong to conhost now
            inputRead.Dispose();
            outputWrite.Dispose();

            var shell = new ConPtyShell(pseudoConsole, inputWrite, outputRead, job, pi.hProcess, process);
            started = true;
            return shell;
        }
        finally
        {
            if (attributes != IntPtr.Zero)
            {
                DeleteProcThreadAttributeList(attributes);
                Marshal.FreeHGlobal(attributes);
            }
            if (!started)
            {
                process?.Dispose();
                if (pi.hThread != IntPtr.Zero) CloseHandle(pi.hThread);
                if (pi.hProcess != IntPtr.Zero) CloseHandle(pi.hProcess);
                if (job != IntPtr.Zero) CloseHandle(job);   // kills a process that was assigned already
                if (pseudoConsole != IntPtr.Zero) ClosePseudoConsole(pseudoConsole);
                inputRead?.Dispose(); inputWrite?.Dispose(); outputRead?.Dispose(); outputWrite?.Dispose();
            }
        }
    }

    public Task PumpOutputAsync(Func<string, Task> onOutput, CancellationToken cancellationToken)
    {
        // Anonymous pipes have no overlapped reads: one thread reads until conhost closes its end
        return Task.Factory.StartNew(() =>
        {
            var decoder = new Utf8Output();
            var buffer = new byte[8192];
            while (!cancellationToken.IsCancellationRequested)
            {
                int read;
                try { read = _output.Read(buffer, 0, buffer.Length); }
                catch (IOException) { return; }            // pipe broken: the console is gone
                catch (ObjectDisposedException) { return; }
                if (read == 0)
                    return;
                var text = decoder.Decode(buffer, read);
                if (text.Length > 0)
                    onOutput(text).GetAwaiter().GetResult();
            }
        }, cancellationToken, TaskCreationOptions.LongRunning, TaskScheduler.Default);
    }

    public Task WriteInputAsync(string input, CancellationToken cancellationToken)
    {
        var bytes = Encoding.UTF8.GetBytes(input);
        lock (_inputLock)
        {
            _input.Write(bytes, 0, bytes.Length);
            _input.Flush();
        }
        return Task.CompletedTask;
    }

    public bool Resize(short cols, short rows)
    {
        if (Volatile.Read(ref _disposed) != 0)
            return false;
        return ResizePseudoConsole(_pseudoConsole, new COORD { X = cols, Y = rows }) == 0;
    }

    public async Task<int> WaitForExitAsync(CancellationToken cancellationToken)
    {
        await _process.WaitForExitAsync(cancellationToken);
        return _process.ExitCode;
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
            return;
        // 1. the shell and everything it started
        TerminateJobObject(_job, 1);
        // 2. no more input
        try { _input.Dispose(); } catch (IOException) { }
        // 3. the console host. Older Windows waits in ClosePseudoConsole until its last output is read, so
        //    it runs while the output is still drained; closing our end of the output breaks a wait that is left.
        var close = Task.Run(() => ClosePseudoConsole(_pseudoConsole));
        if (!close.Wait(TimeSpan.FromSeconds(3)))
        {
            try { _output.Dispose(); } catch (IOException) { }
            close.Wait(TimeSpan.FromSeconds(3));
        }
        try { _output.Dispose(); } catch (IOException) { }
        _inputWrite.Dispose();
        _outputRead.Dispose();
        CloseHandle(_job);
        CloseHandle(_processHandle);
        _process.Dispose();
    }

    #region Native

    private const int PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016;
    private const uint EXTENDED_STARTUPINFO_PRESENT = 0x00080000;
    private const uint CREATE_SUSPENDED = 0x00000004;
    private const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;
    private const int STARTF_USESTDHANDLES = 0x00000100;
    private const int JobObjectExtendedLimitInformation = 9;
    private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;

    [StructLayout(LayoutKind.Sequential)]
    private struct COORD { public short X; public short Y; }

    [StructLayout(LayoutKind.Sequential)]
    private struct STARTUPINFO
    {
        public int cb;
        public IntPtr lpReserved, lpDesktop, lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2;
        public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct STARTUPINFOEX { public STARTUPINFO StartupInfo; public IntPtr lpAttributeList; }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROCESS_INFORMATION { public IntPtr hProcess; public IntPtr hThread; public uint dwProcessId; public uint dwThreadId; }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
    {
        public long PerProcessUserTimeLimit, PerJobUserTimeLimit;
        public uint LimitFlags;
        public UIntPtr MinimumWorkingSetSize, MaximumWorkingSetSize;
        public uint ActiveProcessLimit;
        public UIntPtr Affinity;
        public uint PriorityClass, SchedulingClass;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct IO_COUNTERS { public ulong ReadOperationCount, WriteOperationCount, OtherOperationCount, ReadTransferCount, WriteTransferCount, OtherTransferCount; }

    [StructLayout(LayoutKind.Sequential)]
    private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    {
        public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
        public IO_COUNTERS IoInfo;
        public UIntPtr ProcessMemoryLimit, JobMemoryLimit, PeakProcessMemoryUsed, PeakJobMemoryUsed;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CreatePipe(out SafeFileHandle hReadPipe, out SafeFileHandle hWritePipe, IntPtr lpPipeAttributes, int nSize);

    [DllImport("kernel32.dll")]
    private static extern int CreatePseudoConsole(COORD size, SafeFileHandle hInput, SafeFileHandle hOutput, uint dwFlags, out IntPtr phPC);

    [DllImport("kernel32.dll")]
    private static extern int ResizePseudoConsole(IntPtr hPC, COORD size);

    [DllImport("kernel32.dll")]
    private static extern void ClosePseudoConsole(IntPtr hPC);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool InitializeProcThreadAttributeList(IntPtr lpAttributeList, int dwAttributeCount, int dwFlags, ref IntPtr lpSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool UpdateProcThreadAttribute(IntPtr lpAttributeList, uint dwFlags, IntPtr attribute, IntPtr lpValue, IntPtr cbSize, IntPtr lpPreviousValue, IntPtr lpReturnSize);

    [DllImport("kernel32.dll")]
    private static extern void DeleteProcThreadAttributeList(IntPtr lpAttributeList);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool CreateProcessW(string? lpApplicationName, StringBuilder lpCommandLine, IntPtr lpProcessAttributes,
        IntPtr lpThreadAttributes, bool bInheritHandles, uint dwCreationFlags, IntPtr lpEnvironment, string? lpCurrentDirectory,
        ref STARTUPINFOEX lpStartupInfo, out PROCESS_INFORMATION lpProcessInformation);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string? lpName);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, ref JOBOBJECT_EXTENDED_LIMIT_INFORMATION info, int cbInfo);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool TerminateProcess(IntPtr hProcess, uint uExitCode);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern uint ResumeThread(IntPtr hThread);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr hObject);

    #endregion
}
