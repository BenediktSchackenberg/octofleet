using System.DirectoryServices.Protocols;
using System.Globalization;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>The directory a scan reads: one bound DC. Fakes stand in for it in the unit tests.</summary>
public interface IAdDirectory : IDisposable
{
    /// <summary>rootDSE dnsHostName and highestCommittedUSN, and the invocationId of the DC's nTDSDSA object</summary>
    DcInfo ReadDc();

    /// <summary>The computer objects under a base DN, one page at a time (pages are read when enumerated)</summary>
    IEnumerable<IReadOnlyList<AdComputer>> Search(string baseDn, string scope, string filter, int pageSize,
        CancellationToken ct);

    /// <summary>How many objects match, per page (a preview's count; the LDAP directory reads no attributes)</summary>
    IEnumerable<int> Count(string baseDn, string scope, string filter, int pageSize, CancellationToken ct) =>
        Search(baseDn, scope, filter, pageSize, ct).Select(page => page.Count);
}

/// <summary>How the agent binds: Kerberos only (never Negotiate, which may choose NTLM), LDAP signing and sealing</summary>
public sealed record AdLdapSecurity(AuthType AuthType, bool Signing, bool Sealing, int ProtocolVersion,
    ReferralChasingOptions Referrals)
{
    public static readonly AdLdapSecurity Required = new(AuthType.Kerberos, true, true, 3, ReferralChasingOptions.None);

    /// <summary>The SASL security properties the Linux test run must give libldap (LDAPSASL_SECPROPS): GSSAPI with
    /// a security strength of at least 56 bits, i.e. sealed, not only signed.</summary>
    public const string LinuxSecProps = "minssf=56";

    /// <summary>
    /// Sets the options on a connection before it binds. Windows: AuthType.Kerberos binds with Negotiate limited to
    /// the package list "Kerberos" and the process's own identity (LocalSystem = the computer account) - read from
    /// the shipped System.DirectoryServices.Protocols 10.0.16 (LdapConnection.BindHelper) - and Signing/Sealing set
    /// LDAP_OPT_SIGN/LDAP_OPT_ENCRYPT. Linux (the Samba integration test only): AuthType.Kerberos is SASL GSSAPI;
    /// libldap has no LDAP_OPT_SIGN/ENCRYPT, so sealing is required through LDAPSASL_SECPROPS, and the scan
    /// refuses to run without it.
    /// </summary>
    public void Apply(LdapConnection connection, bool windows)
    {
        connection.AuthType = AuthType;
        connection.SessionOptions.ProtocolVersion = ProtocolVersion;
        connection.SessionOptions.ReferralChasing = Referrals;
        if (windows)
        {
            connection.SessionOptions.Signing = Signing;
            connection.SessionOptions.Sealing = Sealing;
        }
        else if (!LinuxSealingRequired(Environment.GetEnvironmentVariable("LDAPSASL_SECPROPS")))
        {
            throw new AdScanException("agent_error", null,
                $"LDAP sealing cannot be required on this platform without LDAPSASL_SECPROPS={LinuxSecProps}");
        }
    }

    public static bool LinuxSealingRequired(string? secProps) =>
        (secProps ?? "").Split(',', StringSplitOptions.TrimEntries)
            .Select(p => p.Split('=', 2))
            .Any(p => p.Length == 2 && p[0] == "minssf" && int.TryParse(p[1], NumberStyles.None, CultureInfo.InvariantCulture, out var ssf) && ssf >= 56);
}

/// <summary>System.DirectoryServices.Protocols against one DC by its DNS name (Kerberos needs the name, not an address)</summary>
public sealed class LdapAdDirectory : IAdDirectory
{
    private readonly LdapConnection _connection;
    private readonly string _dc;
    private readonly TimeSpan _requestTimeout;

    private LdapAdDirectory(LdapConnection connection, string dc, TimeSpan requestTimeout)
    {
        _connection = connection;
        _dc = dc;
        _requestTimeout = requestTimeout;
    }

    /// <summary>Connects and binds to the DC; a failure is an <see cref="AdScanException"/> (dc_unreachable or kerberos_failed)</summary>
    public static LdapAdDirectory Connect(string dc, TimeSpan requestTimeout, bool? windows = null)
    {
        var onWindows = windows ?? OperatingSystem.IsWindows();
        var connection = new LdapConnection(new LdapDirectoryIdentifier(dc, 389, fullyQualifiedDnsHostName: true, connectionless: false))
        {
            Timeout = requestTimeout,
        };
        try
        {
            AdLdapSecurity.Required.Apply(connection, onWindows);
            connection.Bind();
            return new LdapAdDirectory(connection, dc, requestTimeout);
        }
        catch (Exception ex)
        {
            connection.Dispose();
            throw AdErrors.Bind(ex, dc);
        }
    }

    public DcInfo ReadDc()
    {
        try
        {
            var root = Single("", "(objectClass=*)", SearchScope.Base, "dnsHostName", "highestCommittedUSN", "dsServiceName");
            var name = Text(root, "dnsHostName") ?? _dc;
            var usn = long.Parse(Text(root, "highestCommittedUSN") ?? "0", NumberStyles.None, CultureInfo.InvariantCulture);
            var service = Text(root, "dsServiceName")
                ?? throw new AdScanException("ldap_error", null, "The DC's rootDSE has no dsServiceName", _dc);
            var ntds = Single(service, "(objectClass=*)", SearchScope.Base, "invocationId");
            var raw = ntds.Attributes["invocationId"]?.GetValues(typeof(byte[])).OfType<byte[]>().FirstOrDefault();
            if (raw is not { Length: 16 })
                throw new AdScanException("ldap_error", null, "The DC's nTDSDSA object has no invocationId", _dc);
            return new DcInfo(name.ToLowerInvariant(), new Guid(raw).ToString(), usn);
        }
        catch (Exception ex)
        {
            throw AdErrors.Search(ex, _dc);
        }
    }

    public IEnumerable<IReadOnlyList<AdComputer>> Search(string baseDn, string scope, string filter, int pageSize,
        CancellationToken ct)
    {
        foreach (var response in Pages(baseDn, scope, filter, pageSize, AdScanPlan.Attributes, ct))
        {
            var page = new List<AdComputer>(response.Entries.Count);
            foreach (SearchResultEntry entry in response.Entries)
            {
                var computer = ToComputer(entry);
                if (computer != null) page.Add(computer);
            }
            yield return page;
        }
    }

    /// <summary>The count without reading attributes: RFC 4511 4.5.1.8, "A list containing only the OID "1.1"
    /// indicates that no attributes are to be returned" (https://www.rfc-editor.org/rfc/rfc4511.txt)</summary>
    public IEnumerable<int> Count(string baseDn, string scope, string filter, int pageSize, CancellationToken ct) =>
        Pages(baseDn, scope, filter, pageSize, NoAttributes, ct).Select(response => response.Entries.Count);

    public static readonly string[] NoAttributes = { "1.1" };

    private IEnumerable<SearchResponse> Pages(string baseDn, string scope, string filter, int pageSize, string[] attributes,
        CancellationToken ct)
    {
        var request = new SearchRequest(baseDn, filter,
            scope == "onelevel" ? SearchScope.OneLevel : SearchScope.Subtree, attributes)
        {
            TimeLimit = _requestTimeout, SizeLimit = 0,
        };
        var paging = new PageResultRequestControl(pageSize) { IsCritical = true };
        request.Controls.Add(paging);
        while (true)
        {
            ct.ThrowIfCancellationRequested();
            SearchResponse response;
            try
            {
                response = (SearchResponse)_connection.SendRequest(request, _requestTimeout);
            }
            catch (Exception ex)
            {
                throw AdErrors.Search(ex, _dc);
            }
            yield return response;
            var cookie = response.Controls.OfType<PageResultResponseControl>().FirstOrDefault()?.Cookie;
            if (cookie == null || cookie.Length == 0) yield break;
            paging.Cookie = cookie;
        }
    }

    public static AdComputer? ToComputer(SearchResultEntry entry)
    {
        var guid = entry.Attributes["objectGUID"]?.GetValues(typeof(byte[])).OfType<byte[]>().FirstOrDefault();
        if (guid is not { Length: 16 }) return null;
        return new AdComputer(new Guid(guid).ToString(), Text(entry, "name"), Text(entry, "dNSHostName"),
            Text(entry, "operatingSystem"), Number(entry, "lastLogonTimestamp"), Number(entry, "pwdLastSet"),
            Number(entry, "uSNChanged"), Text(entry, "distinguishedName") ?? entry.DistinguishedName);
    }

    private SearchResultEntry Single(string dn, string filter, SearchScope scope, params string[] attributes)
    {
        var response = (SearchResponse)_connection.SendRequest(new SearchRequest(dn, filter, scope, attributes), _requestTimeout);
        return response.Entries.Count == 1 ? response.Entries[0]
            : throw new AdScanException("ldap_error", null, $"No entry at '{(dn.Length == 0 ? "rootDSE" : dn)}'", _dc);
    }

    private static string? Text(SearchResultEntry entry, string attribute) =>
        entry.Attributes[attribute]?.GetValues(typeof(string)).OfType<string>().FirstOrDefault();

    private static long? Number(SearchResultEntry entry, string attribute) =>
        long.TryParse(Text(entry, attribute), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var value)
            ? value : null;

    public void Dispose() => _connection.Dispose();
}
