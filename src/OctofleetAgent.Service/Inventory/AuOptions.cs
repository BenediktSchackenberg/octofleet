using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service.Inventory;

/// <summary>The two values of "Configure Automatic Updates" (null: not set)</summary>
public sealed record AuValues(
    [property: JsonPropertyName("AUOptions")] long? AuOptions,
    [property: JsonPropertyName("NoAutoUpdate")] long? NoAutoUpdate);

/// <summary>What the server asked for (job set_au_options) and what happened. result: set, already, refused, failed</summary>
public sealed record AuOptionsResult(
    [property: JsonPropertyName("result")] string Result,
    [property: JsonPropertyName("reason")] string? Reason,
    [property: JsonPropertyName("origin")] string? Origin,
    [property: JsonPropertyName("old")] AuValues? Old,
    [property: JsonPropertyName("new")] AuValues? New)
{
    [JsonIgnore] public bool Success => Result is "set" or "already";
    public string ToJson() => JsonSerializer.Serialize(this);
}

/// <summary>
/// Sets "Configure Automatic Updates" (HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU) to 7 - "Notify for install
/// and notify for restart", Windows Server 2016 and later only
/// (https://learn.microsoft.com/en-us/windows/deployment/update/waas-wu-settings) - where nothing else controls it. The
/// node decides itself, from what it reads now: a value a Group Policy or an MDM sets is never changed (it would come back
/// anyway), and what could not be read is never taken for "nobody controls it".
/// </summary>
public static class AuOptions
{
    public const long Wanted = 7;
    public const string Key = UpdateClientConfig.PolicyRoot + @"\AU";
    /// <summary>Windows Server 2016 (10.0.14393), the first with option 7</summary>
    public const int FirstBuild = 14393;

    private static readonly string[] Controlled = { "gpo", "gpoProbable", "localGpo", "mdm" };
    // parts of the read that say who controls the value; an error in one of them: not known
    private static readonly string[] Needed = { "groupPolicy", "localPolicyFile", "domainPolicyFile", "domainPolicyFiles", "registry AU", "registry MdmUpdate", "os" };

    public static AuValues Values(UpdateClientInfo info) => new(Number(info, "AU", "AUOptions"), Number(info, "AU", "NoAutoUpdate"));

    /// <summary>The answer when nothing is to be written; null: write it</summary>
    public static AuOptionsResult? Decide(UpdateClientInfo info, bool? server)
    {
        var old = Values(info);
        AuOptionsResult Refuse(string reason, string? origin = null) => new("refused", reason, origin, old, null);
        if (info.Errors.FirstOrDefault(e => Needed.Any(n => e.StartsWith(n + ":", StringComparison.Ordinal))) != null)
            return Refuse("not_readable");
        if (server != true) return Refuse(server == null ? "not_readable" : "not_a_server");
        if (info.OsBuild is not { } build) return Refuse("not_readable");
        if (build < FirstBuild) return Refuse("os_too_old");
        var control = info.Policies.FirstOrDefault(p => Controlled.Contains(p.Origin) && (
            p.Key == "AU" && (Is(p, "AUOptions") || Is(p, "NoAutoUpdate")) || p.Key == "MdmUpdate" && Is(p, "AllowAutoUpdate")));
        if (control != null)
            return old.AuOptions == Wanted && old.NoAutoUpdate is (null or 0) && control.Key == "AU"
                ? new("already", null, control.Origin, old, old) : Refuse("policy", control.Origin);
        return old.AuOptions == Wanted && old.NoAutoUpdate is (null or 0) ? new("already", null, "unknown", old, old) : null;
    }

    /// <summary>Reads, decides, writes and reads again: "set" only when Windows shows the new values</summary>
    public static AuOptionsResult Apply(Func<UpdateClientInfo> read, bool? server, Action<string, long> write)
    {
        AuValues? old = null;
        try
        {
            var before = read();
            old = Values(before);
            if (Decide(before, server) is { } answer) return answer;
            write("AUOptions", Wanted);
            if (old.NoAutoUpdate is not (null or 0)) write("NoAutoUpdate", 0);
            var now = Values(read());
            return now.AuOptions == Wanted && now.NoAutoUpdate is (null or 0)
                ? new("set", null, "unknown", old, now) : new("failed", "not_kept", null, old, now);
        }
        catch (Exception ex)
        {
            return new("failed", UpdateClientConfig.Clip(ex.Message), null, old, null);
        }
    }

    private static bool Is(UpdatePolicyValue p, string name) => string.Equals(p.Name, name, StringComparison.OrdinalIgnoreCase);

    private static long? Number(UpdateClientInfo info, string key, string name) =>
        info.Policies.FirstOrDefault(p => p.Key == key && Is(p, name))?.Value switch
        {
            int i => i, long l => l, string s when long.TryParse(s, out var n) => n, _ => null,
        };
}
