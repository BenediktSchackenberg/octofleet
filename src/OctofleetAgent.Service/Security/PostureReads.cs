namespace OctofleetAgent.Service.Security;

/// <summary>
/// Posture facts read the same on every Windows language. The posture scan parsed command output that
/// Windows localises: <c>netsh advfirewall</c> says "Status EIN" on a German Windows (never "ON", so the
/// firewall was reported off), and <c>net user Guest</c> fails where the account is called "Gast" (and says
/// "Konto aktiv"). These rules take values instead: the firewall's EnableFirewall per profile from the
/// registry (Group Policy first, as Windows applies it), and the guest account by its well-known RID 501.
/// </summary>
public static class PostureReads
{
    public const string FirewallPolicyKey = @"SOFTWARE\Policies\Microsoft\WindowsFirewall";
    public const string FirewallLocalKey = @"SYSTEM\CurrentControlSet\Services\SharedAccess\Parameters\FirewallPolicy";

    /// <summary>The three profiles: the policy key's name and the local key's name (private = "Standard")</summary>
    public static readonly (string Policy, string Local)[] FirewallProfiles =
    {
        ("DomainProfile", "DomainProfile"),
        ("PrivateProfile", "StandardProfile"),
        ("PublicProfile", "PublicProfile"),
    };

    /// <summary>
    /// Whether the firewall is on in at least one profile (what the netsh check meant): per profile the
    /// Group Policy value when set, else the local one. <paramref name="read"/>(key, value) returns the
    /// registry value or null; a read that throws counts as not set. Null when no profile has a value.
    /// </summary>
    public static bool? FirewallEnabled(Func<string, string, object?> read)
    {
        bool any = false, on = false;
        foreach (var (policy, local) in FirewallProfiles)
        {
            var value = Flag(Safe(() => read($@"{FirewallPolicyKey}\{policy}", "EnableFirewall")))
                        ?? Flag(Safe(() => read($@"{FirewallLocalKey}\{local}", "EnableFirewall")));
            if (value is null) continue;
            any = true;
            on |= value.Value;
        }
        return any ? on : null;
    }

    /// <summary>Whether the local guest account (SID S-1-5-21-...-501, whatever its name) is enabled: false
    /// when there is none (a domain controller has no local accounts), null when its state is unreadable</summary>
    public static bool? GuestEnabled(IEnumerable<(string? Sid, bool? Disabled)> localAccounts)
    {
        foreach (var (sid, disabled) in localAccounts)
        {
            if (sid is null || !sid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase)
                || !sid.EndsWith("-501", StringComparison.Ordinal)) continue;
            return disabled is null ? null : !disabled.Value;
        }
        return false;
    }

    private static object? Safe(Func<object?> read)
    {
        try { return read(); } catch { return null; }
    }

    private static bool? Flag(object? value) => value switch
    {
        int i => i != 0,
        uint u => u != 0,
        long l => l != 0,
        string s when int.TryParse(s.Trim(), System.Globalization.NumberStyles.Integer, System.Globalization.CultureInfo.InvariantCulture, out var n) => n != 0,
        _ => null,
    };
}
