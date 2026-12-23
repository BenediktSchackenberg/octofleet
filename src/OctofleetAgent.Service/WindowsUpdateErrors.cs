namespace OctofleetAgent.Service;

/// <summary>
/// Q4 (crun round 10): the Windows Update error codes the comparison search names, each from Microsoft's table - never
/// assumed. A code not listed here is "error" and shown with its code (Describe keeps "0x...: message").
/// - Windows Update: https://learn.microsoft.com/en-us/windows/deployment/update/windows-update-error-reference
///   (WU_E_WU_DISABLED; the Protocol Talker rows: WU_E_PT_SOAPCLIENT_CONNECT, WU_E_PT_WINHTTP_NAME_NOT_RESOLVED and the
///   WU_E_PT_HTTP_STATUS_* rows - "Same as HTTP status ...").
/// - WinHTTP: https://learn.microsoft.com/en-us/windows/win32/winhttp/error-messages; WinINet:
///   https://learn.microsoft.com/en-us/windows/win32/wininet/wininet-errors - Windows Update returns them as
///   HRESULT_FROM_WIN32 (0x8007xxxx with the decimal error number in hex: 12007 = 0x2EE7). Those HRESULTs are not on the
///   Windows Update page: the mapping is the documented macro, not a table row (crun report, round 10).
/// Pinned by OctofleetAgent.SearchPolicy.Tests against these tables as text.
/// </summary>
public static class WindowsUpdateErrors
{
    public const uint WuDisabled = 0x8024002E;               // WU_E_WU_DISABLED
    public const uint SoapClientConnect = 0x80244004;        // WU_E_PT_SOAPCLIENT_CONNECT
    public const uint WinHttpNameNotResolved = 0x8024402C;   // WU_E_PT_WINHTTP_NAME_NOT_RESOLVED
    public const uint HttpStatusNotMapped = 0x8024402B;      // WU_E_PT_HTTP_STATUS_NOT_MAPPED
    public const uint HttpProxyAuthRequired = 0x8024401B;    // WU_E_PT_HTTP_STATUS_PROXY_AUTH_REQ (407)

    /// <summary>WU_E_PT_HTTP_STATUS_*: the code and the HTTP status the page names ("Same as HTTP status ...")</summary>
    public static readonly IReadOnlyDictionary<uint, int> HttpStatus = new Dictionary<uint, int>
    {
        [0x80244016] = 400, [0x80244017] = 401, [0x80244018] = 403, [0x80244019] = 404, [0x8024401A] = 405,
        [0x8024401B] = 407, [0x8024401C] = 408, [0x8024401D] = 409, [0x8024401E] = 410, [0x8024401F] = 500,
        [0x80244020] = 500, [0x80244021] = 502, [0x80244022] = 503, [0x80244023] = 503, [0x80244024] = 505,
    };

    /// <summary>WinHTTP / WinINet errors that mean no connection: NAME_NOT_RESOLVED 12007, CANNOT_CONNECT 12029, TIMEOUT
    /// 12002, CONNECTION_ERROR (WinINet: CONNECTION_ABORTED) 12030, CONNECTION_RESET 12031 (WinINet)</summary>
    public static readonly IReadOnlyList<int> ConnectionErrors = new[] { 12007, 12029, 12002, 12030, 12031 };

    /// <summary>WinHTTP / WinINet errors of the secure channel or the server's certificate: SECURE_FAILURE 12175 (WinHTTP),
    /// SECURITY_CHANNEL_ERROR 12157, INVALID_CA 12045, SEC_CERT_CN_INVALID 12038, SEC_CERT_DATE_INVALID 12037,
    /// SEC_INVALID_CERT 12169, SEC_CERT_REVOKED 12170, SEC_CERT_REV_FAILED 12057 (WinINet)</summary>
    public static readonly IReadOnlyList<int> SecureChannelErrors = new[] { 12175, 12157, 12045, 12038, 12037, 12169, 12170, 12057 };

    /// <summary>HRESULT_FROM_WIN32 for a Win32 error number</summary>
    public static uint FromWin32(int error) => 0x80070000u | (uint)(error & 0xFFFF);

    /// <summary>
    /// The reason code the server and the page translate: blocked_by_policy (WU_E_WU_DISABLED), no_connection (the
    /// connection codes above and WU_E_PT_SOAPCLIENT_CONNECT, WU_E_PT_WINHTTP_NAME_NOT_RESOLVED), proxy (HTTP 407: proxy
    /// authentication required), server_error (every other WU_E_PT_HTTP_STATUS_* and HTTP_STATUS_NOT_MAPPED - the
    /// server answered with an HTTP error), tls (the secure channel or certificate errors above), error (any other code).
    /// </summary>
    public static string Reason(int hresult)
    {
        var code = unchecked((uint)hresult);
        if (code == WuDisabled) return "blocked_by_policy";
        if (code is SoapClientConnect or WinHttpNameNotResolved || ConnectionErrors.Any(e => FromWin32(e) == code)) return "no_connection";
        if (code == HttpProxyAuthRequired) return "proxy";
        if (HttpStatus.ContainsKey(code) || code == HttpStatusNotMapped) return "server_error";
        if (SecureChannelErrors.Any(e => FromWin32(e) == code)) return "tls";
        return "error";
    }
}
