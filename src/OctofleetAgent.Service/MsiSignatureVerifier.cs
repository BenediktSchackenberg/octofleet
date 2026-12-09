using System;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;

namespace OctofleetAgent.Service;

/// <summary>
/// An MSI update must have a valid Windows code-signing signature from the same
/// publisher as the installed agent. The SHA256 sidecar only detects corruption;
/// it cannot authenticate a package when both files come from the same server.
/// </summary>
public static class MsiSignatureVerifier
{
    private static readonly Guid GenericVerifyV2 = new("00aac56b-cd44-11d0-8cc2-00c04fc295ee");

    public static bool Verify(string installedAgentPath, string msiPath, out string reason)
    {
        if (!OperatingSystem.IsWindows())
        {
            reason = "Windows signature verification is unavailable";
            return false;
        }

        if (!TrustedSignature(installedAgentPath, out var agentError))
        {
            reason = $"installed agent signature is not trusted (0x{agentError:X8})";
            return false;
        }
        if (!TrustedSignature(msiPath, out var msiError))
        {
            reason = $"MSI signature is not trusted (0x{msiError:X8})";
            return false;
        }

        try
        {
            // CreateFromSignedFile is obsolete since .NET 9 (SYSLIB0057), but X509CertificateLoader cannot read the
            // signer of an Authenticode-signed file; both signatures were verified by WinVerifyTrust above.
#pragma warning disable SYSLIB0057
            using var agentSigner = new X509Certificate2(X509Certificate.CreateFromSignedFile(installedAgentPath));
            using var msiSigner = new X509Certificate2(X509Certificate.CreateFromSignedFile(msiPath));
#pragma warning restore SYSLIB0057
            if (!SamePublisher(agentSigner.Subject, msiSigner.Subject))
            {
                reason = "MSI signer differs from the installed agent's publisher";
                return false;
            }
        }
        catch (Exception ex) when (ex is CryptographicException or System.IO.IOException)
        {
            reason = $"could not read a code-signing certificate ({ex.GetType().Name})";
            return false;
        }

        reason = "";
        return true;
    }

    public static bool SamePublisher(string? installedSubject, string? msiSubject) =>
        !string.IsNullOrWhiteSpace(installedSubject) &&
        string.Equals(installedSubject, msiSubject, StringComparison.OrdinalIgnoreCase);

    private static bool TrustedSignature(string path, out uint error)
    {
        var pathPtr = Marshal.StringToCoTaskMemUni(path);
        var filePtr = Marshal.AllocHGlobal(Marshal.SizeOf<WintrustFileInfo>());
        try
        {
            var file = new WintrustFileInfo
            {
                Size = (uint)Marshal.SizeOf<WintrustFileInfo>(),
                FilePath = pathPtr,
            };
            Marshal.StructureToPtr(file, filePtr, false);
            var data = new WintrustData
            {
                Size = (uint)Marshal.SizeOf<WintrustData>(),
                UiChoice = 2,                  // WTD_UI_NONE
                RevocationChecks = 1,          // WTD_REVOKE_WHOLECHAIN
                UnionChoice = 1,               // WTD_CHOICE_FILE
                FileInfo = filePtr,
                ProviderFlags = 0x80,          // WTD_REVOCATION_CHECK_CHAIN_EXCLUDE_ROOT
                UiContext = 1,                 // WTD_UICONTEXT_INSTALL
            };
            var action = GenericVerifyV2;
            error = unchecked((uint)WinVerifyTrust(IntPtr.Zero, ref action, ref data));
            return error == 0;
        }
        finally
        {
            Marshal.FreeHGlobal(filePtr);
            Marshal.FreeCoTaskMem(pathPtr);
        }
    }

    [DllImport("wintrust.dll", CharSet = CharSet.Unicode, ExactSpelling = true, PreserveSig = true)]
    private static extern int WinVerifyTrust(IntPtr window, ref Guid action, ref WintrustData data);

    [StructLayout(LayoutKind.Sequential)]
    private struct WintrustFileInfo
    {
        public uint Size;
        public IntPtr FilePath;
        public IntPtr FileHandle;
        public IntPtr KnownSubject;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct WintrustData
    {
        public uint Size;
        public IntPtr PolicyCallbackData;
        public IntPtr SipClientData;
        public uint UiChoice;
        public uint RevocationChecks;
        public uint UnionChoice;
        public IntPtr FileInfo;
        public uint StateAction;
        public IntPtr StateData;
        public IntPtr UrlReference;
        public uint ProviderFlags;
        public uint UiContext;
        public IntPtr SignatureSettings;
    }
}
