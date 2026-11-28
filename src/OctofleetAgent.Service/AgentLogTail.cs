using System.Globalization;
using System.Text;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>
/// The newest lines of the agent's own log (Agent.log in C:\Windows\Logs\Octofleet: every warning and
/// error of all components and the Agent component's information, see ComponentLogs) for the live
/// view's Agent tab. Reads only the end of the file, shared with the writer, and understands both log
/// formats: CMTrace (default) and Text.
/// </summary>
public static class AgentLogTail
{
    /// <summary>Bytes read from the end of the file: far more than 50 lines, never the whole file.</summary>
    private const int TailBytes = 128 * 1024;

    public sealed record Line(DateTimeOffset Time, string Level, string Component, string Message);

    // <![LOG[message]LOG]!><time="15:26:04.561-060" date="11-24-2026" component="Updates" context="" type="2" ...>
    private static readonly Regex CmTrace = new(
        "<!\\[LOG\\[(?<msg>.*?)\\]LOG\\]!><time=\"(?<time>\\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)?)(?<bias>[+-]\\d+)\" date=\"(?<date>\\d{2}-\\d{2}-\\d{4})\" component=\"(?<comp>[^\"]*)\"[^>]*?type=\"(?<type>\\d)\"",
        RegexOptions.Singleline | RegexOptions.CultureInvariant);

    // 2026-11-24 15:26:04.561 +01:00 [INF] [Updates] message
    private static readonly Regex Text = new(
        "^(?<ts>\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}(?:\\.\\d+)? [+-]\\d{2}:\\d{2}) \\[(?<lvl>[A-Z]{3})\\] \\[(?<comp>[^\\]]*)\\] (?<msg>.*)$",
        RegexOptions.Multiline | RegexOptions.CultureInvariant);

    /// <summary>The newest `max` lines of the log, newest first; empty when the file does not exist.</summary>
    public static List<Line> Read(string path, int max)
    {
        if (!File.Exists(path)) return new List<Line>();
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        var start = Math.Max(0, stream.Length - TailBytes);
        stream.Seek(start, SeekOrigin.Begin);
        using var reader = new StreamReader(stream, Encoding.UTF8);
        var text = reader.ReadToEnd();
        if (start > 0)
        {
            // the first line is probably cut: start at the next full entry
            var next = text.IndexOf('\n');
            text = next < 0 ? "" : text[(next + 1)..];
        }
        return Parse(text, max);
    }

    /// <summary>Entries of a log text, newest first, at most `max`; lines in neither format are skipped.</summary>
    public static List<Line> Parse(string text, int max)
    {
        var lines = new List<Line>();
        foreach (Match m in CmTrace.Matches(text))
        {
            if (!TryCmTraceTime(m.Groups["date"].Value, m.Groups["time"].Value, m.Groups["bias"].Value, out var time)) continue;
            var level = m.Groups["type"].Value switch { "3" => "Error", "2" => "Warning", _ => "Information" };
            lines.Add(new Line(time, level, m.Groups["comp"].Value, Shorten(m.Groups["msg"].Value)));
        }
        if (lines.Count == 0)
        {
            foreach (Match m in Text.Matches(text))
            {
                if (!DateTimeOffset.TryParseExact(m.Groups["ts"].Value, new[] { "yyyy-MM-dd HH:mm:ss.fff zzz", "yyyy-MM-dd HH:mm:ss zzz" },
                        CultureInfo.InvariantCulture, DateTimeStyles.None, out var time)) continue;
                var level = m.Groups["lvl"].Value switch { "ERR" or "FTL" => "Error", "WRN" => "Warning", _ => "Information" };
                lines.Add(new Line(time, level, m.Groups["comp"].Value, Shorten(m.Groups["msg"].Value.TrimEnd('\r'))));
            }
        }
        lines.Reverse();
        return lines.Count > max ? lines.GetRange(0, max) : lines;
    }

    /// <summary>CMTrace writes the local time and the bias in minutes (UTC minus local).</summary>
    internal static bool TryCmTraceTime(string date, string time, string bias, out DateTimeOffset result)
    {
        result = default;
        if (!DateTime.TryParseExact($"{date} {time}", new[] { "MM-dd-yyyy HH:mm:ss.fff", "MM-dd-yyyy HH:mm:ss" },
                CultureInfo.InvariantCulture, DateTimeStyles.None, out var local)) return false;
        if (!int.TryParse(bias, NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var minutes)) return false;
        result = new DateTimeOffset(local, TimeSpan.FromMinutes(-minutes));
        return true;
    }

    private static string Shorten(string message)
    {
        var line = message.Trim();
        return line.Length > 500 ? line[..500] + "..." : line;
    }
}
