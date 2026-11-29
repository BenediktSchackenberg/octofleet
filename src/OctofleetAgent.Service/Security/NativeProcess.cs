using System.Runtime.InteropServices;
using System.Text;

namespace OctofleetAgent.Service.Security;

/// <summary>
/// Command line and image path of a running process, read from the process itself: OpenProcess with
/// PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageName and NtQueryInformationProcess
/// (ProcessCommandLineInformation, Windows 8.1 / Server 2012 R2 and later). Microseconds instead of a WMI
/// round trip, so short-lived processes still have their details. Never throws: null when the process has
/// ended, is protected, or the call is not available.
/// </summary>
public static class NativeProcess
{
    private const uint ProcessQueryLimitedInformation = 0x1000;
    private const int ProcessCommandLineInformation = 60;

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    private static extern bool QueryFullProcessImageName(IntPtr process, uint flags, StringBuilder name, ref uint size);

    [DllImport("ntdll.dll")]
    private static extern int NtQueryInformationProcess(IntPtr process, int infoClass, IntPtr info, int length, out int returnLength);

    public static (string? CommandLine, string? Path) Read(uint pid)
    {
        if (!OperatingSystem.IsWindows() || pid == 0) return (null, null);
        var handle = IntPtr.Zero;
        try
        {
            handle = OpenProcess(ProcessQueryLimitedInformation, false, pid);
            if (handle == IntPtr.Zero) return (null, null);
            return (CommandLine(handle), ImagePath(handle));
        }
        catch
        {
            return (null, null);
        }
        finally
        {
            if (handle != IntPtr.Zero) CloseHandle(handle);
        }
    }

    private static string? ImagePath(IntPtr handle)
    {
        try
        {
            var size = 1024u;
            var name = new StringBuilder((int)size);
            return QueryFullProcessImageName(handle, 0, name, ref size) ? name.ToString(0, (int)size) : null;
        }
        catch
        {
            return null;
        }
    }

    private static string? CommandLine(IntPtr handle)
    {
        var length = 0;
        var buffer = IntPtr.Zero;
        try
        {
            // first call: the size; the buffer holds a UNICODE_STRING followed by its text
            NtQueryInformationProcess(handle, ProcessCommandLineInformation, IntPtr.Zero, 0, out length);
            if (length <= 0 || length > 1 << 20) return null;
            buffer = Marshal.AllocHGlobal(length);
            if (NtQueryInformationProcess(handle, ProcessCommandLineInformation, buffer, length, out _) != 0) return null;
            var bytes = Marshal.ReadInt16(buffer) & 0xFFFF;              // UNICODE_STRING.Length (bytes)
            var text = Marshal.ReadIntPtr(buffer, IntPtr.Size);           // UNICODE_STRING.Buffer
            if (bytes == 0 || text == IntPtr.Zero) return null;
            return Marshal.PtrToStringUni(text, bytes / 2);
        }
        catch
        {
            return null;
        }
        finally
        {
            if (buffer != IntPtr.Zero) Marshal.FreeHGlobal(buffer);
        }
    }
}
