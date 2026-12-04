using System;
using System.Diagnostics;
using System.Threading;
using System.Threading.Tasks;

namespace OctofleetAgent.Service.Shell;

/// <summary>A running shell of a remote shell session: its output, input, size and end.</summary>
public interface IShellProcess : IDisposable
{
    int ProcessId { get; }
    ShellMode Mode { get; }

    /// <summary>Reads the shell's output and hands it on until the shell's output ends.</summary>
    Task PumpOutputAsync(Func<string, Task> onOutput, CancellationToken cancellationToken);

    Task WriteInputAsync(string input, CancellationToken cancellationToken);

    /// <summary>Sets the console size; false when the shell has no console (redirected).</summary>
    bool Resize(short cols, short rows);

    Task<int> WaitForExitAsync(CancellationToken cancellationToken);
}

/// <summary>
/// The earlier way, kept for Windows before 1809 (no ConPTY) and for bash/sh: the shell with redirected
/// standard streams and no console. No line editing, no resize. Dispose ends the shell and every process
/// it started.
/// </summary>
public sealed class RedirectedShell : IShellProcess
{
    private readonly Process _process;
    private int _disposed;

    private RedirectedShell(Process process) => _process = process;

    public int ProcessId => _process.Id;
    public ShellMode Mode => ShellMode.Redirected;

    public static RedirectedShell Start(string fileName, string arguments, string workingDirectory)
    {
        var psi = new ProcessStartInfo
        {
            FileName = fileName,
            Arguments = arguments,
            UseShellExecute = false,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
            WorkingDirectory = workingDirectory,
        };
        psi.Environment["TERM"] = "xterm-256color";
        var process = Process.Start(psi) ?? throw new InvalidOperationException($"{fileName} did not start");
        return new RedirectedShell(process);
    }

    public async Task PumpOutputAsync(Func<string, Task> onOutput, CancellationToken cancellationToken)
    {
        var gate = new SemaphoreSlim(1, 1);   // stdout and stderr: one message at a time
        async Task Pump(System.IO.StreamReader reader)
        {
            var buffer = new char[4096];
            while (!cancellationToken.IsCancellationRequested)
            {
                var read = await reader.ReadAsync(buffer.AsMemory(), cancellationToken);
                if (read == 0)
                    return;
                await gate.WaitAsync(cancellationToken);
                try { await onOutput(new string(buffer, 0, read)); }
                finally { gate.Release(); }
            }
        }
        await Task.WhenAll(Pump(_process.StandardOutput), Pump(_process.StandardError));
    }

    public async Task WriteInputAsync(string input, CancellationToken cancellationToken)
    {
        await _process.StandardInput.WriteAsync(input.AsMemory(), cancellationToken);
        await _process.StandardInput.FlushAsync();
    }

    public bool Resize(short cols, short rows) => false;

    public async Task<int> WaitForExitAsync(CancellationToken cancellationToken)
    {
        await _process.WaitForExitAsync(cancellationToken);
        return _process.ExitCode;
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref _disposed, 1) != 0)
            return;
        try
        {
            if (!_process.HasExited)
                _process.Kill(entireProcessTree: true);
            _process.WaitForExit(5000);
        }
        catch (InvalidOperationException) { }   // never started or already gone
        catch (System.ComponentModel.Win32Exception) { }
        _process.Dispose();
    }
}
