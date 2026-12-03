using System;
using System.IO;
using System.Text;
using System.Text.Json;

namespace OctofleetAgent.Service.Shell;

/// <summary>How the shell process is attached: a pseudo console (ConPTY) or redirected standard streams.</summary>
public enum ShellMode
{
    /// <summary>Windows 10 1809 / Server 2019 and later: a real console - prompt, line editing, history, colours, resize.</summary>
    PseudoConsole,
    /// <summary>Older Windows and other shells: redirected stdin/stdout/stderr, no console (the earlier behaviour).</summary>
    Redirected,
}

/// <summary>One message from the server to the agent's shell: input, resize or stop.</summary>
public sealed record ShellMessage(string Type, string? Data = null, int Cols = 0, int Rows = 0);

/// <summary>
/// The remote shell's messages and choices that need no Windows: parsing what the page sends (through the
/// server), the console size, the mode and the shell's command line. Tested on any platform.
/// </summary>
public static class ShellProtocol
{
    /// <summary>The first Windows build with ConPTY (CreatePseudoConsole): Windows 10 1809, Server 2019.</summary>
    public const int PseudoConsoleMinBuild = 17763;

    /// <summary>The size a pseudo console starts with until the page sends its own.</summary>
    public const int DefaultCols = 120, DefaultRows = 30;

    /// <summary>Bounds for a resize; a page cannot ask for a console larger than this.</summary>
    public const int MaxCols = 500, MaxRows = 200;

    /// <summary>The largest message the agent reads from the server (a paste); longer ones are dropped.</summary>
    public const int MaxMessageBytes = 1024 * 1024;

    public static ShellMode ChooseMode(bool isWindows, int windowsBuild, string? shellType)
    {
        if (!isWindows || windowsBuild < PseudoConsoleMinBuild)
            return ShellMode.Redirected;
        return NormalizeShell(shellType) is "powershell" or "cmd" ? ShellMode.PseudoConsole : ShellMode.Redirected;
    }

    public static string NormalizeShell(string? shellType) => (shellType ?? "").Trim().ToLowerInvariant() switch
    {
        "cmd" => "cmd",
        "bash" => "bash",
        "sh" => "sh",
        _ => "powershell",
    };

    /// <summary>The executable and its arguments for a shell type (unknown types get PowerShell).</summary>
    public static (string FileName, string Arguments) CommandLine(string? shellType) => NormalizeShell(shellType) switch
    {
        "cmd" => ("cmd.exe", "/Q"),
        "bash" => ("/bin/bash", "--login"),
        "sh" => ("/bin/sh", ""),
        _ => ("powershell.exe", "-NoLogo -NoProfile -ExecutionPolicy Bypass"),
    };

    /// <summary>
    /// A message from the server, or null when it is not one the agent can use (not JSON, no type). A bad
    /// message is skipped; it never ends the session.
    /// </summary>
    public static ShellMessage? Parse(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object
                || !root.TryGetProperty("type", out var typeElement)
                || typeElement.ValueKind != JsonValueKind.String)
                return null;
            var type = typeElement.GetString()!;
            var data = root.TryGetProperty("data", out var d) && d.ValueKind == JsonValueKind.String ? d.GetString() : null;
            var cols = Int(root, "cols");
            var rows = Int(root, "rows");
            return new ShellMessage(type, data, cols, rows);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    /// <summary>The console size for a resize message, within bounds; null when cols or rows are missing or not positive.</summary>
    public static (short Cols, short Rows)? ResizeTo(ShellMessage message)
    {
        if (message.Cols <= 0 || message.Rows <= 0)
            return null;
        return ((short)Math.Min(message.Cols, MaxCols), (short)Math.Min(message.Rows, MaxRows));
    }

    private static int Int(JsonElement root, string name)
    {
        if (!root.TryGetProperty(name, out var e))
            return 0;
        if (e.ValueKind == JsonValueKind.Number && e.TryGetInt32(out var i))
            return i;
        if (e.ValueKind == JsonValueKind.Number && e.TryGetDouble(out var f) && f is > 0 and < int.MaxValue)
            return (int)f;
        return 0;
    }
}

/// <summary>
/// Puts a websocket message together from its frames. The agent read one frame of up to 4 KB as a whole
/// message: a longer input (a paste) did not parse and ended the session. Messages over the limit are dropped.
/// </summary>
public sealed class MessageAssembler
{
    private readonly MemoryStream _buffer = new();
    private readonly int _maxBytes;
    private bool _tooLarge;

    public MessageAssembler(int maxBytes = ShellProtocol.MaxMessageBytes) => _maxBytes = maxBytes;

    /// <summary>Adds a frame; at the message's end returns the text (null when the message was too large).</summary>
    public string? Add(ReadOnlySpan<byte> frame, bool endOfMessage, out bool complete)
    {
        if (!_tooLarge)
        {
            if (_buffer.Length + frame.Length > _maxBytes)
            {
                _tooLarge = true;
                _buffer.SetLength(0);
            }
            else
            {
                _buffer.Write(frame);
            }
        }
        complete = endOfMessage;
        if (!endOfMessage)
            return null;
        var text = _tooLarge ? null : Encoding.UTF8.GetString(_buffer.GetBuffer(), 0, (int)_buffer.Length);
        _buffer.SetLength(0);
        _tooLarge = false;
        return text;
    }
}

/// <summary>
/// The pseudo console's output is UTF-8; a read can end in the middle of a character (an umlaut is two
/// bytes). The decoder keeps the first part for the next read, so "äöü ß" never arrives as replacement characters.
/// </summary>
public sealed class Utf8Output
{
    private readonly Decoder _decoder = new UTF8Encoding(false).GetDecoder();
    private char[] _chars = new char[4096];

    public string Decode(byte[] bytes, int count)
    {
        var needed = _decoder.GetCharCount(bytes, 0, count, flush: false);
        if (_chars.Length < needed)
            _chars = new char[needed];
        var n = _decoder.GetChars(bytes, 0, count, _chars, 0, flush: false);
        return new string(_chars, 0, n);
    }
}
