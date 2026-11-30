using OctofleetAgent.Service.Inventory;

// The local Administrators group by its well-known SIDs (LocalAdminRules): built-in accounts by RID, the account
// types, DOMAIN\name - in every Windows language.

var failures = 0;

// members as a German Windows 11 lists them (Get-LocalGroupMember -SID S-1-5-32-544); example SIDs
const string domainAdmins = "S-1-5-21-1000000001-2000000002-3000000003-512";
const string workstationAdmins = "S-1-5-21-1000000001-2000000002-3000000003-1693";
const string localAdministrator = "S-1-5-21-4000000004-5000000005-6000000006-500";
Assert(LocalAdminRules.AdministratorsSid == "S-1-5-32-544", "the group: BUILTIN\\Administrators by SID");
Assert(LocalAdminRules.IsBuiltIn(localAdministrator), "the built-in Administrator (RID 500), however it is named or renamed");
Assert(LocalAdminRules.IsBuiltIn(domainAdmins), "Domain Admins (RID 512), also as \"Domänen-Admins\"");
Assert(!LocalAdminRules.IsBuiltIn(workstationAdmins), "a domain group of the organization is not built in");
Assert(!LocalAdminRules.IsBuiltIn("S-1-5-21-1-2-3-5000") && !LocalAdminRules.IsBuiltIn("S-1-5-21-1-2-3-1512"), "RID 5000 or 1512 is not 500/512");
Assert(!LocalAdminRules.IsBuiltIn("S-1-5-32-544") && !LocalAdminRules.IsBuiltIn("S-1-12-1-111-222-333-500") && !LocalAdminRules.IsBuiltIn(null),
    "only account SIDs (S-1-5-21-...): not a builtin group, not an Entra ID SID, not nothing");

Assert(LocalAdminRules.AccountType(1) == "User" && LocalAdminRules.AccountType(2) == "Group" && LocalAdminRules.AccountType(4) == "Group"
    && LocalAdminRules.AccountType(5) == "Group", "users and groups as before (also local and well-known groups)");
Assert(LocalAdminRules.AccountType(6) == "Deleted" && LocalAdminRules.AccountType(9) == "Computer" && LocalAdminRules.AccountType(8) == "Unknown",
    "a deleted account, a computer, an unknown one");

Assert(LocalAdminRules.Split("CONTOSO\\Domain Admins", domainAdmins) == ("CONTOSO", "Domain Admins"), "DOMAIN\\name");
Assert(LocalAdminRules.Split("wks-01\\Administrator", localAdministrator) == ("wks-01", "Administrator"), "a local account: the machine as its domain");
Assert(LocalAdminRules.Split(null, "S-1-12-1-111-222-333-444") == (null, "S-1-12-1-111-222-333-444"), "not resolvable: the SID as the name");
Assert(LocalAdminRules.Split("Everyone", "S-1-1-0") == (null, "Everyone"), "a name without a domain");

if (failures > 0) { Console.Error.WriteLine($"{failures} local admin check(s) failed."); return 1; }
Console.WriteLine("All local admin checks passed.");
return 0;

void Assert(bool condition, string message)
{
    if (condition) { Console.WriteLine($"PASS  {message}"); return; }
    failures++;
    Console.Error.WriteLine($"FAILED: {message}");
}
