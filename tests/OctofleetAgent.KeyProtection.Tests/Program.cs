using System.Security.AccessControl;
using System.Security.Principal;
using OctofleetAgent.Service;

// In-memory ACLs and synthetic DPAPI data only: never opens a real agent config or changes ACLs.
var failures = 0;
void Check(bool condition, string name)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")} {name}");
    if (!condition) failures++;
}

var security = ConfigProtection.FolderSecurity();
var rules = security.GetAccessRules(true, true, typeof(SecurityIdentifier)).Cast<FileSystemAccessRule>().ToArray();
Check(security.AreAccessRulesProtected, "ProgramData permissions cannot be inherited");
Check(rules.Length == 2 && rules.Select(r => r.IdentityReference.Value).ToHashSet().SetEquals(
    new[] { "S-1-5-18", "S-1-5-32-544" }), "only SYSTEM and local Administrators receive access");
Check(rules.All(r => r.AccessControlType == AccessControlType.Allow && r.FileSystemRights == FileSystemRights.FullControl
    && r.InheritanceFlags == (InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit)
    && r.PropagationFlags == PropagationFlags.None), "rules cover files and nested directories");

using var identity = WindowsIdentity.GetCurrent();
Check(AgentKeyProtection.CanProtect == identity.IsSystem, "automatic key encryption is limited to SYSTEM");
var secret = "synthetic-test-key-" + Guid.NewGuid();
var encrypted = AgentKeyProtection.Protect(secret);
Check(encrypted.StartsWith(AgentKeyProtection.Prefix) && !encrypted.Contains(secret)
    && AgentKeyProtection.Unprotect(encrypted) == secret, "synthetic key survives DPAPI round trip");
var corrupted = Convert.FromBase64String(encrypted[AgentKeyProtection.Prefix.Length..]);
corrupted[^1] ^= 1;
Check(AgentKeyProtection.Unprotect(AgentKeyProtection.Prefix + Convert.ToBase64String(corrupted)) is null,
    "modified ciphertext is rejected");
Check(new string?[] { null, "", secret, "dpapi:not-base64", "dpapi:AAAA" }
    .All(value => AgentKeyProtection.Unprotect(value) is null), "plain, missing and malformed values are rejected");
return failures == 0 ? 0 : 1;
