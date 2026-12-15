using System.Collections.Concurrent;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>
/// Windows' own message for an HRESULT, in the node's language: the system's message table, then the
/// Windows Update client's (wuaueng.dll) for WU_E_* codes, which the system table does not know. The
/// server shows it for codes its own table does not explain. Cached per code; null for 0, for codes
/// Windows has no text for, and off Windows.
/// </summary>
public static class WindowsErrorText
{
    private const int MaxLength = 300;
    private const int MaxCached = 512;
    private static readonly ConcurrentDictionary<int, string?> Cache = new();

    public static string? For(int hresult)
    {
        if (hresult == 0 || !OperatingSystem.IsWindows()) return null;
        if (Cache.TryGetValue(hresult, out var cached)) return cached;
        string? text;
        try { text = Clean(Lookup(hresult)); }
        catch (Exception) { text = null; }  // never fails the caller: the code alone is still reported
        if (Cache.Count < MaxCached) Cache[hresult] = text;
        return text;
    }

    /// <summary>One line, without the trailing newline and spaces Windows' messages end with; at most 300 characters</summary>
    public static string? Clean(string? text)
    {
        if (string.IsNullOrWhiteSpace(text)) return null;
        var line = Regex.Replace(text, @"\s+", " ").Trim();
        return line.Length <= MaxLength ? line : line[..(MaxLength - 3)].TrimEnd() + "...";
    }

    private static string? Lookup(int hresult)
    {
        var text = Format(IntPtr.Zero, hresult, FormatMessageFromSystem);
        if (text != null || ((uint)hresult & 0xFFFF0000) != 0x80240000) return text;
        var path = Path.Combine(Environment.SystemDirectory, "wuaueng.dll");
        var module = LoadLibraryEx(path, IntPtr.Zero, LoadLibraryAsDatafile | LoadLibraryAsImageResource);
        if (module == IntPtr.Zero) return null;
        try { return Format(module, hresult, FormatMessageFromHModule); }
        finally { FreeLibrary(module); }
    }

    private static string? Format(IntPtr module, int hresult, uint source)
    {
        var buffer = new char[1024];
        var length = FormatMessage(source | FormatMessageIgnoreInserts, module, unchecked((uint)hresult), 0, buffer, buffer.Length, IntPtr.Zero);
        return length > 0 ? new string(buffer, 0, length) : null;
    }

    private const uint FormatMessageIgnoreInserts = 0x200;
    private const uint FormatMessageFromHModule = 0x800;
    private const uint FormatMessageFromSystem = 0x1000;
    private const uint LoadLibraryAsDatafile = 0x2;
    private const uint LoadLibraryAsImageResource = 0x20;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, EntryPoint = "FormatMessageW", SetLastError = true)]
    private static extern int FormatMessage(uint flags, IntPtr source, uint messageId, uint languageId,
        [Out] char[] buffer, int size, IntPtr arguments);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, EntryPoint = "LoadLibraryExW", SetLastError = true)]
    private static extern IntPtr LoadLibraryEx(string fileName, IntPtr file, uint flags);

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern bool FreeLibrary(IntPtr module);
}
