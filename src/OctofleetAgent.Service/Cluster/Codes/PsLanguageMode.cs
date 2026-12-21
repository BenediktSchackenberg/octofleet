namespace OctofleetAgent.Service.Cluster;

/// <summary>
/// System.Management.Automation.PSLanguageMode - the language mode of a PowerShell session.
/// Doc: https://learn.microsoft.com/en-us/dotnet/api/system.management.automation.pslanguagemode (FullLanguage 0,
/// RestrictedLanguage 1, NoLanguage 2, ConstrainedLanguage 3). Read as about_Language_Modes says
/// (https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_language_modes):
/// "$ExecutionContext.SessionState.LanguageMode" in a PowerShell started exactly like the run's commands - so the value
/// is what the run's own commands get, whatever policy (AppLocker, WDAC) put it there. PowerShell prints the member's
/// name (an enum's name is never translated). "In RestrictedLanguage and NoLanguage sessions" the page says the read
/// fails with an error instead of a value: not read, the run refuses (unknown is never fine). Pinned by CodeTableChecks.
/// </summary>
public static class PsLanguageMode
{
    public const int FullLanguage = 0, RestrictedLanguage = 1, NoLanguage = 2, ConstrainedLanguage = 3;

    public static readonly IReadOnlyDictionary<int, string> Names = new Dictionary<int, string>
    {
        [FullLanguage] = "FullLanguage", [RestrictedLanguage] = "RestrictedLanguage", [NoLanguage] = "NoLanguage",
        [ConstrainedLanguage] = "ConstrainedLanguage",
    };

    /// <summary>The member a printed name stands for (exact, as PowerShell prints it); null: not a documented member</summary>
    public static int? Parse(string? name) =>
        Names.Where(kv => string.Equals(kv.Value, name?.Trim(), StringComparison.Ordinal)).Select(kv => (int?)kv.Key).FirstOrDefault();
}

/// <summary>
/// AppLocker's policy XML as "Get-AppLockerPolicy -Effective -Xml" prints it
/// (https://learn.microsoft.com/en-us/powershell/module/applocker/get-applockerpolicy: "-Effective ... the merge of the
/// local AppLocker policy and any applied AppLocker domain policies"; "-Xml ... output as an XML-formatted string").
/// RuleCollection's EnforcementMode is the policy schema's EnforcementModeType (AppLocker CSP,
/// https://learn.microsoft.com/en-us/windows/client-management/mdm/applocker-csp: enumeration NotConfigured, Enabled,
/// AuditOnly). No registry number is documented for it - the agent reads the XML, never the SrpV2 registry values.
/// The same page says the cmdlet "does not have any knowledge of the AppLocker CSP": the language mode read
/// (PsLanguageMode) is what decides in the end; AppLocker's Script mode is read as the named reason. Pinned by
/// CodeTableChecks.
/// </summary>
public static class AppLockerPolicy
{
    public const string NotConfigured = "NotConfigured", Enabled = "Enabled", AuditOnly = "AuditOnly";

    /// <summary>The documented EnforcementModeType values</summary>
    public static readonly IReadOnlyList<string> EnforcementModes = new[] { NotConfigured, Enabled, AuditOnly };

    /// <summary>The RuleCollection whose rules decide PowerShell's language mode</summary>
    public const string ScriptCollection = "Script";

    /// <summary>The Script rule collection's EnforcementMode in the policy XML: NotConfigured when the collection is not
    /// in the policy (an empty policy has none); the value as written otherwise - an undocumented one, or "" when the
    /// collection has no EnforcementMode, which the caller treats as unknown. Throws on XML that does not parse.</summary>
    public static string ScriptEnforcementMode(string xml)
    {
        var doc = System.Xml.Linq.XDocument.Parse(xml.Trim());
        if (doc.Root?.Name.LocalName != "AppLockerPolicy")
            throw new FormatException($"not an AppLocker policy: <{doc.Root?.Name.LocalName}>");
        var script = doc.Root.Elements().FirstOrDefault(e => e.Name.LocalName == "RuleCollection"
            && string.Equals((string?)e.Attribute("Type"), ScriptCollection, StringComparison.OrdinalIgnoreCase));
        return script == null ? NotConfigured : (string?)script.Attribute("EnforcementMode") ?? "";
    }
}
