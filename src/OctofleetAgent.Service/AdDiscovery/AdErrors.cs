using System.ComponentModel;
using System.DirectoryServices.Protocols;
using System.Globalization;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>A scan that failed, with the kind the server shows (backend ERROR_KINDS), the code and a readable text</summary>
public sealed class AdScanException : Exception
{
    public AdScanException(string kind, string? code, string message, string? dc = null, Exception? inner = null,
        bool? nodeLocal = null)
        : base(message, inner)
    {
        Kind = kind;
        Code = code;
        Dc = dc;
        NodeLocal = nodeLocal ?? kind != "size_limit";
    }

    public string Kind { get; }
    public string? Code { get; }
    public string? Dc { get; }

    /// <summary>True when the cause is local to this node - its Kerberos, its way to a DC, its time limit, its own
    /// error - so the other discovery node may succeed; false when every node would get the same answer (the DC's
    /// size limit, a base DN that does not exist, a bad filter, no access): then the server does not fail over.</summary>
    public bool NodeLocal { get; }

    /// <summary>The scope the server takes (backend ScanFailure.scope)</summary>
    public string Scope => NodeLocal ? "node" : "domain";
}

/// <summary>
/// What an error code means. Every code here is taken from the vendor's table (URL at each table) and pinned by
/// tests/OctofleetAgent.AdDiscovery.Tests, whose data is that table copied from the page - never these constants.
/// </summary>
public static class AdErrors
{
    /// <summary>LDAP result codes, RFC 4511 section 4.1.9 (https://www.rfc-editor.org/rfc/rfc4511.txt): what the DC answered</summary>
    public static readonly IReadOnlyDictionary<int, string> LdapResultCodes = new Dictionary<int, string>
    {
        [0] = "success", [1] = "operationsError", [2] = "protocolError", [3] = "timeLimitExceeded",
        [4] = "sizeLimitExceeded", [5] = "compareFalse", [6] = "compareTrue", [7] = "authMethodNotSupported",
        [8] = "strongerAuthRequired", [10] = "referral", [11] = "adminLimitExceeded",
        [12] = "unavailableCriticalExtension", [13] = "confidentialityRequired", [14] = "saslBindInProgress",
        [16] = "noSuchAttribute", [17] = "undefinedAttributeType", [18] = "inappropriateMatching",
        [19] = "constraintViolation", [20] = "attributeOrValueExists", [21] = "invalidAttributeSyntax",
        [32] = "noSuchObject", [33] = "aliasProblem", [34] = "invalidDNSyntax", [36] = "aliasDereferencingProblem",
        [48] = "inappropriateAuthentication", [49] = "invalidCredentials", [50] = "insufficientAccessRights",
        [51] = "busy", [52] = "unavailable", [53] = "unwillingToPerform", [54] = "loopDetect",
        [64] = "namingViolation", [65] = "objectClassViolation", [66] = "notAllowedOnNonLeaf",
        [67] = "notAllowedOnRDN", [68] = "entryAlreadyExists", [69] = "objectClassModsProhibited",
        [71] = "affectsMultipleDSAs", [80] = "other",
    };

    /// <summary>Client-side codes of the Windows LDAP library (wldap32), Microsoft "Return Values"
    /// (https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ldap/return-values)</summary>
    public static readonly IReadOnlyDictionary<int, string> WindowsClientCodes = new Dictionary<int, string>
    {
        [0x51] = "LDAP_SERVER_DOWN", [0x52] = "LDAP_LOCAL_ERROR", [0x53] = "LDAP_ENCODING_ERROR",
        [0x54] = "LDAP_DECODING_ERROR", [0x55] = "LDAP_TIMEOUT", [0x56] = "LDAP_AUTH_UNKNOWN",
        [0x57] = "LDAP_FILTER_ERROR", [0x58] = "LDAP_USER_CANCELLED", [0x59] = "LDAP_PARAM_ERROR",
        [0x5a] = "LDAP_NO_MEMORY", [0x5b] = "LDAP_CONNECT_ERROR", [0x5c] = "LDAP_NOT_SUPPORTED",
        [0x5d] = "LDAP_CONTROL_NOT_FOUND", [0x5e] = "LDAP_NO_RESULTS_RETURNED", [0x5f] = "LDAP_MORE_RESULTS_TO_RETURN",
        [0x60] = "LDAP_CLIENT_LOOP", [0x61] = "LDAP_REFERRAL_LIMIT_EXCEEDED",
    };

    /// <summary>OpenLDAP's client-side codes (libldap, used on Linux - only by the Samba integration test): include/ldap.h
    /// "API Error Codes" (https://raw.githubusercontent.com/openldap/openldap/master/include/ldap.h), -1..-17 with the
    /// same names as Microsoft's 0x51..0x61. System.DirectoryServices.Protocols 10.0.16 reports them as 80 - code
    /// (LdapErrorMappings.NormalizeResultCode), i.e. as the Windows numbers; a raw one is normalised the same way.</summary>
    public static int Normalize(int code) => code is >= -17 and <= -1 ? 80 - code : code;

    /// <summary>SSPI (Kerberos) results that the Windows LDAP library puts into its error text, Microsoft "COM Error
    /// Codes (Security and Setup)" (https://learn.microsoft.com/en-us/windows/win32/com/com-error-codes-4)</summary>
    public static readonly IReadOnlyDictionary<uint, (string Name, string Text)> SspiCodes = new Dictionary<uint, (string, string)>
    {
        [0x80090302] = ("SEC_E_UNSUPPORTED_FUNCTION", "The function requested is not supported"),
        [0x80090303] = ("SEC_E_TARGET_UNKNOWN", "The specified target is unknown or unreachable"),
        [0x80090304] = ("SEC_E_INTERNAL_ERROR", "The Local Security Authority cannot be contacted"),
        [0x8009030C] = ("SEC_E_LOGON_DENIED", "The logon attempt failed"),
        [0x8009030E] = ("SEC_E_NO_CREDENTIALS", "No credentials are available in the security package"),
        [0x80090311] = ("SEC_E_NO_AUTHENTICATING_AUTHORITY", "No authority could be contacted for authentication."),
        [0x80090322] = ("SEC_E_WRONG_PRINCIPAL", "The target principal name is incorrect."),
        [0x80090324] = ("SEC_E_TIME_SKEW", "The clocks on the client and server machines are skewed."),
        [0x80090342] = ("SEC_E_KDC_UNKNOWN_ETYPE", "The encryption type requested is not supported by the KDC."),
        [0x80090350] = ("SEC_E_DOWNGRADE_DETECTED", "The system cannot contact a domain controller to service the authentication request. Please try again later."),
    };

    /// <summary>Win32 errors of the DC locator, Microsoft "System Error Codes"
    /// (https://learn.microsoft.com/en-us/windows/win32/debug/system-error-codes--0-499-, --1000-1299-, --1300-1699-)</summary>
    public static readonly IReadOnlyDictionary<int, (string Name, string Text)> Win32Codes = new Dictionary<int, (string, string)>
    {
        [5] = ("ERROR_ACCESS_DENIED", "Access is denied."),
        [1212] = ("ERROR_INVALID_DOMAINNAME", "The format of the specified domain name is invalid."),
        [1231] = ("ERROR_NETWORK_UNREACHABLE", "The network location cannot be reached."),
        [1311] = ("ERROR_NO_LOGON_SERVERS", "There are currently no logon servers available to service the logon request."),
        [1355] = ("ERROR_NO_SUCH_DOMAIN", "The specified domain either does not exist or could not be contacted."),
        [1398] = ("ERROR_TIME_SKEW", "There is a time and/or date difference between the client and server."),
    };

    /// <summary>The name of an LDAP error code: a DC result (RFC 4511) or a client code of the LDAP library</summary>
    public static string? LdapName(int code)
    {
        code = Normalize(code);
        if (LdapResultCodes.TryGetValue(code, out var name)) return name;
        return WindowsClientCodes.TryGetValue(code, out name) ? name : null;
    }

    /// <summary>"LDAP 49 invalidCredentials" style code text</summary>
    public static string LdapCode(int code)
    {
        code = Normalize(code);
        var name = LdapName(code);
        var number = code is >= 0x51 and <= 0x61
            ? "0x" + code.ToString("x2", CultureInfo.InvariantCulture)
            : code.ToString(CultureInfo.InvariantCulture);
        return name == null ? $"LDAP {number}" : $"LDAP {number} {name}";
    }

    private static readonly Regex Hresult = new("\\b(8009[0-9A-Fa-f]{4})\\b", RegexOptions.Compiled);

    /// <summary>An SSPI code named in an error text (the Windows LDAP library reports a failed Kerberos bind so)</summary>
    public static (string Name, string Text)? SspiIn(string? text)
    {
        var match = Hresult.Match(text ?? "");
        if (!match.Success) return null;
        var value = uint.Parse(match.Groups[1].Value, NumberStyles.HexNumber, CultureInfo.InvariantCulture);
        return SspiCodes.TryGetValue(value, out var known) ? known : null;
    }

    /// <summary>A DC's refusal that every node gets alike (no failover): the base DN does not exist or is no DN
    /// (RFC 4511 4.1.9 noSuchObject, invalidDNSyntax), the computer account may not read it (insufficientAccessRights),
    /// the filter is bad (Microsoft "Return Values" LDAP_FILTER_ERROR; OpenLDAP's LDAP_FILTER_ERROR normalised).
    /// Names, not numbers: each is pinned to its table by the tests.</summary>
    public static readonly IReadOnlySet<string> DomainWide = new HashSet<string>(StringComparer.Ordinal)
    {
        "noSuchObject", "invalidDNSyntax", "insufficientAccessRights", "LDAP_FILTER_ERROR",
    };

    private static bool IsUnreachable(string? name) =>
        name is "LDAP_SERVER_DOWN" or "LDAP_CONNECT_ERROR" or "LDAP_TIMEOUT" or "busy" or "unavailable";

    /// <summary>
    /// The failure of the bind (connect + Kerberos): a DC that cannot be reached is <c>dc_unreachable</c>, the rest
    /// of a failed bind <c>kerberos_failed</c> - with the SSPI code when the error text names one.
    /// </summary>
    public static AdScanException Bind(Exception ex, string dc)
    {
        if (ex is AdScanException scan) return scan;
        var code = (ex as LdapException)?.ErrorCode ?? (int?)(ex as DirectoryOperationException)?.Response?.ResultCode;
        var name = code is int c ? LdapName(c) : null;
        var text = ex is LdapException le ? Join(le.Message, le.ServerErrorMessage) : ex.Message;
        if (code is int unreachable && IsUnreachable(name))
            return new AdScanException("dc_unreachable", LdapCode(unreachable), text, dc, ex);
        var sspi = SspiIn(text);
        if (sspi is { } s)
            return new AdScanException("kerberos_failed", $"{s.Name} (0x{SspiHex(s.Name)})", s.Text + " " + text, dc, ex);
        return new AdScanException("kerberos_failed", code is int k ? LdapCode(k) : ex.GetType().Name, text, dc, ex);
    }

    /// <summary>The failure of a search: limits get their own kind; an unreachable DC; else the DC's LDAP result</summary>
    public static AdScanException Search(Exception ex, string dc)
    {
        if (ex is AdScanException scan) return scan;
        int? code = ex switch
        {
            DirectoryOperationException d when d.Response != null => (int)d.Response.ResultCode,
            LdapException l => l.ErrorCode,
            _ => null,
        };
        var name = code is int c ? LdapName(c) : null;
        var text = ex is LdapException le ? Join(le.Message, le.ServerErrorMessage)
            : ex is DirectoryOperationException de ? Join(de.Message, de.Response?.ErrorMessage) : ex.Message;
        var codeText = code is int n ? LdapCode(n) : ex.GetType().Name;
        var kind = name switch
        {
            "sizeLimitExceeded" or "adminLimitExceeded" => "size_limit",
            "timeLimitExceeded" => "time_limit",
            _ when IsUnreachable(name) => "dc_unreachable",
            _ => "ldap_error",
        };
        return new AdScanException(kind, codeText, text, dc, ex,
            nodeLocal: kind != "size_limit" && !(name != null && DomainWide.Contains(name)));
    }

    /// <summary>The DC locator's failure: not in a domain or no DC found is <c>no_domain</c></summary>
    public static AdScanException Locate(Exception ex)
    {
        if (ex is AdScanException scan) return scan;
        var win32 = ex as Win32Exception ?? ex.InnerException as Win32Exception;
        if (win32 != null && Win32Codes.TryGetValue(win32.NativeErrorCode, out var known))
            return new AdScanException(win32.NativeErrorCode is 1231 ? "dc_unreachable" : "no_domain",
                $"{known.Name} ({win32.NativeErrorCode.ToString(CultureInfo.InvariantCulture)})", known.Text, null, ex);
        return new AdScanException("no_domain", ex.GetType().Name, ex.Message, null, ex);
    }

    /// <summary>The library's text and the DC's, once each (they are often the same)</summary>
    public static string Join(string message, string? server)
    {
        message = message.Trim();
        server = server?.Trim();
        if (string.IsNullOrEmpty(server) || message.Contains(server, StringComparison.Ordinal)) return message;
        return server.Contains(message, StringComparison.Ordinal) ? server : message + " " + server;
    }

    private static string SspiHex(string name) =>
        SspiCodes.First(kv => kv.Value.Name == name).Key.ToString("X8", CultureInfo.InvariantCulture);
}
