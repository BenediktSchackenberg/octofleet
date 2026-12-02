using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;

namespace OctofleetAgent.Service.Inventory;

/// <summary>The members of the local Administrators group: the group by its well-known SID (S-1-5-32-544), its
/// members through NetLocalGroupGetMembers (the API behind "net localgroup") - with their SID, in every Windows
/// language, without WMI. Until 0.8.44 the agent asked WMI for a group named "Administrators" and found nothing
/// on a German, French or other localized Windows (and no error either).</summary>
public static class LocalAdmins
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct LocalGroupMembersInfo2
    {
        public IntPtr Sid;
        public int SidUsage;
        public IntPtr DomainAndName;
    }

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    private static extern int NetLocalGroupGetMembers(string? server, string group, int level, out IntPtr buffer,
        int maxLength, out int entriesRead, out int totalEntries, ref IntPtr resume);

    [DllImport("netapi32.dll")]
    private static extern int NetApiBufferFree(IntPtr buffer);

    private const int MaxPreferredLength = -1;
    private const int ErrorMoreData = 234;

    /// <summary>The group's name in this Windows' language ("Administrators", "Administratoren", ...)</summary>
    public static string GroupName()
    {
        var account = new SecurityIdentifier(LocalAdminRules.AdministratorsSid).Translate(typeof(NTAccount)).Value;
        var slash = account.IndexOf('\\');
        return slash < 0 ? account : account[(slash + 1)..];
    }

    public static LocalAdminsResult Read()
    {
        var result = new LocalAdminsResult();
        var skipped = new List<string>();
        try
        {
            var group = GroupName();
            var resume = IntPtr.Zero;
            int status;
            do
            {
                status = NetLocalGroupGetMembers(null, group, 2, out var buffer, MaxPreferredLength, out var read, out _, ref resume);
                if (status != 0 && status != ErrorMoreData) throw new Win32Exception(status);
                try
                {
                    var size = Marshal.SizeOf<LocalGroupMembersInfo2>();
                    for (var i = 0; i < read; i++)
                    {
                        // one member that cannot be read does not cost the others: it is named in the error
                        try
                        {
                            var entry = Marshal.PtrToStructure<LocalGroupMembersInfo2>(buffer + i * size);
                            var sid = new SecurityIdentifier(entry.Sid).Value;
                            var (domain, name) = LocalAdminRules.Split(Marshal.PtrToStringUni(entry.DomainAndName), sid);
                            result.Members.Add(new LocalAdminInfo
                            {
                                Name = name,
                                Domain = domain,
                                AccountType = LocalAdminRules.AccountType(entry.SidUsage),
                                Sid = sid,
                                IsBuiltIn = LocalAdminRules.IsBuiltIn(sid),
                            });
                        }
                        catch (Exception ex)
                        {
                            skipped.Add(ex.Message);
                        }
                    }
                }
                finally
                {
                    if (buffer != IntPtr.Zero) NetApiBufferFree(buffer);
                }
            } while (status == ErrorMoreData);
        }
        catch (Exception ex)
        {
            result.Error = ex.Message;
        }
        if (skipped.Count > 0)
            result.Error ??= $"{skipped.Count} member(s) not readable: {string.Join("; ", skipped.Distinct())}";
        result.Count = result.Members.Count;
        return result;
    }
}
