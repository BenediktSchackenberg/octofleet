using System.Runtime.InteropServices;

namespace OctofleetAgent.Service;

/// <summary>
/// The average and the maximum of samples since it was last taken: the live data reports both per
/// interval, so a short spike between two reports is not lost. Thread-safe; ignores NaN/infinity.
/// </summary>
public sealed class MetricWindow
{
    private readonly object _lock = new();
    private double _sum;
    private double _max = double.NaN;
    private int _count;

    public void Add(double value)
    {
        if (double.IsNaN(value) || double.IsInfinity(value)) return;
        lock (_lock)
        {
            _sum += value;
            _count++;
            if (double.IsNaN(_max) || value > _max) _max = value;
        }
    }

    /// <summary>Average, maximum and number of samples since the last call; null when there were none</summary>
    public (double Avg, double Max, int Count)? TakeAndReset()
    {
        lock (_lock)
        {
            if (_count == 0) return null;
            var result = (_sum / _count, _max, _count);
            _sum = 0;
            _count = 0;
            _max = double.NaN;
            return result;
        }
    }
}

/// <summary>
/// CPU and memory in use from two system calls (GetSystemTimes, GlobalMemoryStatusEx) - no WMI, so the
/// agent can sample every few seconds at no measurable cost. Never throws.
/// </summary>
public sealed class SystemSampler
{
    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GetSystemTimes(out long idle, out long kernel, out long user);

    [StructLayout(LayoutKind.Sequential)]
    private struct MemoryStatusEx
    {
        public uint Length;
        public uint MemoryLoad;
        public ulong TotalPhys;
        public ulong AvailPhys;
        public ulong TotalPageFile;
        public ulong AvailPageFile;
        public ulong TotalVirtual;
        public ulong AvailVirtual;
        public ulong AvailExtendedVirtual;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool GlobalMemoryStatusEx(ref MemoryStatusEx status);

    private long _idle, _kernel, _user;
    private bool _primed;
    private readonly object _lock = new();

    /// <summary>The busy share of all processors since the previous call, in percent; null on the first
    /// call (no interval yet) or when the times cannot be read. Kernel time includes idle time.</summary>
    public static double? Busy(long idleDelta, long kernelDelta, long userDelta)
    {
        var total = kernelDelta + userDelta;
        if (total <= 0 || idleDelta < 0) return null;
        return Math.Clamp((total - idleDelta) * 100.0 / total, 0, 100);
    }

    public double? CpuPercent()
    {
        if (!OperatingSystem.IsWindows()) return null;
        try
        {
            if (!GetSystemTimes(out var idle, out var kernel, out var user)) return null;
            lock (_lock)
            {
                double? busy = _primed ? Busy(idle - _idle, kernel - _kernel, user - _user) : null;
                (_idle, _kernel, _user, _primed) = (idle, kernel, user, true);
                return busy;
            }
        }
        catch
        {
            return null;
        }
    }

    /// <summary>Physical memory in use (total minus available), in percent; null when it cannot be read</summary>
    public static double? MemoryPercent()
    {
        if (!OperatingSystem.IsWindows()) return null;
        try
        {
            var status = new MemoryStatusEx { Length = (uint)Marshal.SizeOf<MemoryStatusEx>() };
            if (!GlobalMemoryStatusEx(ref status) || status.TotalPhys == 0) return null;
            return (status.TotalPhys - status.AvailPhys) * 100.0 / status.TotalPhys;
        }
        catch
        {
            return null;
        }
    }
}
