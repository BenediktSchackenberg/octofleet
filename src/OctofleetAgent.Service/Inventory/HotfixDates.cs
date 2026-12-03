using System.Globalization;

namespace OctofleetAgent.Service.Inventory;

/// <summary>
/// Win32_QuickFixEngineering.InstalledOn is always written the US way, "M/d/yyyy" (e.g. "11/12/2026" =
/// 12 November), whatever the machine's language; some entries carry a FILETIME in hex instead. It was
/// parsed with the machine's culture: on a German Windows "11/12/2026" became 11 December - a date in
/// the future - and only days above 12 came out right, by accident. Parsed here with the invariant
/// culture and the exact formats only; anything else is null (no raw string to guess from later).
/// </summary>
public static class HotfixDates
{
    private static readonly string[] UsFormats = { "M/d/yyyy", "MM/dd/yyyy", "M/d/yyyy H:mm:ss", "M/d/yyyy h:mm:ss tt" };

    /// <summary>"yyyy-MM-dd", or null when the value is empty or in no known format</summary>
    public static string? Parse(string? value)
    {
        if (string.IsNullOrWhiteSpace(value)) return null;
        var text = value.Trim();
        if (DateTime.TryParseExact(text, UsFormats, CultureInfo.InvariantCulture, DateTimeStyles.None, out var date))
            return Plausible(date);

        // FILETIME in hex (100 ns since 1601-01-01 UTC), e.g. "01d3a4f1c2b0e000", sometimes with 0x
        var hex = text.StartsWith("0x", StringComparison.OrdinalIgnoreCase) ? text[2..] : text;
        if (hex.Length is >= 9 and <= 16 && long.TryParse(hex, NumberStyles.AllowHexSpecifier, CultureInfo.InvariantCulture, out var ticks) && ticks > 0)
        {
            try { return Plausible(DateTime.FromFileTimeUtc(ticks)); }
            catch (ArgumentOutOfRangeException) { return null; }
        }
        return null;
    }

    // Windows has no hotfixes from before 1995; a FILETIME far outside is garbage
    private static string? Plausible(DateTime date) =>
        date.Year is >= 1995 and <= 2100 ? date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : null;
}
