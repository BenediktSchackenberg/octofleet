using System.Globalization;

namespace OctofleetAgent.Service.Cluster;

/// <summary>The agent's CPU time as text. Windows counts a process's CPU time in clock ticks of about 15.6 ms, so a value
/// below 16 ms only says "less than one tick" - "0 ms" would be wrong (the read did use CPU). The server shows it the same
/// way (cluster_run.cpu_text).</summary>
public static class CpuTime
{
    public const double TickMs = 16;

    public static string Text(double ms) =>
        ms < TickMs ? "<16 ms" : string.Create(CultureInfo.InvariantCulture, $"{ms:0} ms");

    /// <summary>R3-6: a duration as said in a read's error, with one decimal ("0.3 s", "20.0 s") - never "0 s" for a short
    /// time limit or a query that took a moment (the format "0" rounded 0.3 s to "0 s"); always with a point</summary>
    public static string Seconds(TimeSpan duration) =>
        string.Create(CultureInfo.InvariantCulture, $"{Math.Max(0, duration.TotalSeconds):0.0} s");
}

/// <summary>The cost of one WMI query of a cluster read: the class read (never a value), the rows it gave, its wall time,
/// the CPU time of the thread that ran it (null: not measured), its error (null: ok)</summary>
public sealed record QueryCost(string Query, int Rows, long Ms, double? CpuMs, string? Error);

/// <summary>Collects the QueryCost of each query read while a collector is set (the pretend run's read sets one; the
/// regular inventory does not). AsyncLocal: a read on another flow (the inventory running at the same time) is not mixed
/// in.</summary>
public static class QueryCosts
{
    private static readonly AsyncLocal<List<QueryCost>?> Collector = new();

    public static List<QueryCost>? Current => Collector.Value;

    /// <summary>Starts collecting on this flow; returns the list (read it after the read)</summary>
    public static List<QueryCost> Start() => Collector.Value = new List<QueryCost>();

    public static void Stop() => Collector.Value = null;

    public static void Add(QueryCost cost)
    {
        var list = Collector.Value;
        if (list == null)
            return;
        lock (list)
            list.Add(cost);
    }

    /// <summary>The class a query reads, for the log and the report: "MSCluster_Node", "MSFT_StorageNodeToPhysicalDisk
    /// (references)" - never the object path or a value of the query</summary>
    public static string Name(string query)
    {
        static string Word(string text, int at)
        {
            var end = at;
            while (end < text.Length && (char.IsLetterOrDigit(text[end]) || text[end] == '_'))
                end++;
            return text[at..end];
        }
        var resultClass = query.IndexOf("ResultClass", StringComparison.OrdinalIgnoreCase);
        if (query.StartsWith("REFERENCES OF", StringComparison.OrdinalIgnoreCase) && resultClass >= 0)
        {
            var eq = query.IndexOf('=', resultClass);
            return eq < 0 ? "references" : Word(query, SkipSpaces(query, eq + 1)) + " (references)";
        }
        var from = query.IndexOf(" FROM ", StringComparison.OrdinalIgnoreCase);
        return from < 0 ? "query" : Word(query, SkipSpaces(query, from + 6));
    }

    private static int SkipSpaces(string text, int at)
    {
        while (at < text.Length && text[at] == ' ')
            at++;
        return at;
    }

    /// <summary>The sum of the threads' CPU time of the queries; null when one was not measured (never a partial sum)</summary>
    public static double? CpuSum(IReadOnlyCollection<QueryCost> costs) =>
        costs.Count == 0 || costs.Any(c => c.CpuMs == null) ? null : costs.Sum(c => c.CpuMs!.Value);

    /// <summary>The queries, costliest first, for the log: "MSFT_PhysicalDisk 24 rows 120 ms CPU 31 ms, ..."</summary>
    public static string Text(IEnumerable<QueryCost> costs, int max = 40) =>
        string.Join(", ", costs.OrderByDescending(c => c.CpuMs ?? 0).ThenByDescending(c => c.Ms).Take(max).Select(c =>
            string.Create(CultureInfo.InvariantCulture, $"{c.Query} {c.Rows} rows {c.Ms} ms CPU {(c.CpuMs is { } cpu ? $"{cpu:0}" : "-")} ms")
            + (c.Error != null ? " (failed)" : "")));
}
