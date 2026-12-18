using System.Runtime.InteropServices;

namespace OctofleetAgent.Service.Cluster;

/// <summary>The CPU time of the calling thread (kernel + user), for the cost of one WMI query of the cluster read: the
/// process's CPU time counts every thread of the agent (its inventory, other jobs), a thread's only the query that runs on
/// it. Read-only: GetCurrentThread and GetThreadTimes - the only two native calls of the cluster read (a test of
/// OctofleetAgent.ClusterRun.Tests keeps it so). Windows counts thread time in clock ticks of about 15.6 ms: a query's
/// value is a sample, the sum over the read is the useful number. null: not Windows, or not read.</summary>
public static class ThreadCpu
{
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentThread();

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetThreadTimes(IntPtr thread, out long creation, out long exit, out long kernel, out long user);

    public static double? CurrentMs()
    {
        if (!OperatingSystem.IsWindows())
            return null;
        try
        {
            // the pseudo handle of GetCurrentThread needs no CloseHandle; times in 100 ns units
            return GetThreadTimes(GetCurrentThread(), out _, out _, out var kernel, out var user) ? (kernel + user) / 10_000.0 : null;
        }
        catch (Exception ex) when (ex is DllNotFoundException or EntryPointNotFoundException)
        {
            return null;
        }
    }
}
