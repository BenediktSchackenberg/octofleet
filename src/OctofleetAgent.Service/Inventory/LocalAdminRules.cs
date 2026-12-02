namespace OctofleetAgent.Service.Inventory;

/// <summary>The local Administrators group and its members by their well-known SIDs, not by names - names are
/// localized ("Administratoren", "Administrateurs", "Domänen-Admins") and can be renamed. No Windows API here,
/// so the rules are tested anywhere (tests/OctofleetAgent.LocalAdmins.Tests).</summary>
public static class LocalAdminRules
{
    /// <summary>BUILTIN\Administrators in every language</summary>
    public const string AdministratorsSid = "S-1-5-32-544";

    /// <summary>The built-in Administrator account (local or domain: RID 500) and the domain's Domain Admins
    /// (RID 512), recognized by their SID, whatever they are called</summary>
    public static bool IsBuiltIn(string? sid)
    {
        if (string.IsNullOrEmpty(sid) || !sid.StartsWith("S-1-5-21-", StringComparison.Ordinal)) return false;
        return sid.EndsWith("-500", StringComparison.Ordinal) || sid.EndsWith("-512", StringComparison.Ordinal);
    }

    /// <summary>SID_NAME_USE as the account type the node page shows (User, Group as before)</summary>
    public static string AccountType(int sidUsage) => sidUsage switch
    {
        1 => "User",                // SidTypeUser
        2 or 4 or 5 => "Group",     // SidTypeGroup, SidTypeAlias, SidTypeWellKnownGroup
        6 => "Deleted",             // SidTypeDeletedAccount: an account that no longer exists
        9 => "Computer",            // SidTypeComputer
        _ => "Unknown",             // SidTypeUnknown (e.g. an account whose domain cannot be reached)
    };

    /// <summary>"DOMAIN\name" as (domain, name); no name (an account Windows cannot resolve, e.g. a removed one or
    /// a Microsoft Entra ID account on a machine without a connection): the SID as the name</summary>
    public static (string? Domain, string Name) Split(string? domainAndName, string sid)
    {
        if (string.IsNullOrWhiteSpace(domainAndName)) return (null, sid);
        var slash = domainAndName.IndexOf('\\');
        return slash < 0 ? (null, domainAndName) : (domainAndName[..slash], domainAndName[(slash + 1)..]);
    }
}
