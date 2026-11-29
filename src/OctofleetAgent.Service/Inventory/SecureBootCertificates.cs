using System.Security.Cryptography.X509Certificates;

namespace OctofleetAgent.Service.Inventory;

/// <summary>One X.509 certificate of a Secure Boot store (PK, KEK, db, dbx).</summary>
public class SecureBootCertificate
{
    public string Store { get; set; } = "";
    /// <summary>The common name ("Windows UEFI CA 2023"); the full subject when it has none</summary>
    public string Name { get; set; } = "";
    /// <summary>EFI_SIGNATURE_DATA owner GUID; Microsoft's is 77fa9abd-0359-4d32-bd60-28f4e78f784b</summary>
    public string Owner { get; set; } = "";
    /// <summary>yyyy-MM-dd</summary>
    public string? NotAfter { get; set; }
}

/// <summary>The Windows boot manager the OS keeps for the ESP (%windir%\boot\EFI\bootmgfw.efi) and who signed it.</summary>
public class SecureBootBootManager
{
    public string? Version { get; set; }
    /// <summary>Common name of the signing certificate's issuer, e.g. "Microsoft Windows Production PCA 2011"</summary>
    public string? Issuer { get; set; }
    /// <summary>The issuer is the 2011 Windows Production PCA, which the 2023 rollout revokes</summary>
    public bool? Signed2011 { get; set; }
    public string? Error { get; set; }
}

/// <summary>The Secure Boot certificate rollout (2011 CAs expire in 2026): what the firmware stores hold,
/// Windows' servicing state of the update and the boot manager. Mirrors Microsoft TSS (DND
/// Get-DNDSecureBootSvc / Get-UEFIX509Certificates) without mounting the ESP.</summary>
public class SecureBootCertificatesInfo
{
    public List<SecureBootCertificate> Certificates { get; set; } = new();
    /// <summary>Hash entries (not certificates) per store, e.g. the dbx revocations</summary>
    public Dictionary<string, int> HashCounts { get; set; } = new();
    /// <summary>KEK holds "Microsoft Corporation KEK 2K CA 2023" from Microsoft; null when KEK was unreadable</summary>
    public bool? Kek2023 { get; set; }
    /// <summary>db holds "Windows UEFI CA 2023" from Microsoft (signs the Windows boot manager)</summary>
    public bool? WindowsUefiCa2023 { get; set; }
    /// <summary>db holds "Microsoft UEFI CA 2023" (third-party loaders, e.g. Linux shim)</summary>
    public bool? MicrosoftUefiCa2023 { get; set; }
    /// <summary>dbx holds "Microsoft Windows Production PCA 2011": the 2011 boot managers are revoked</summary>
    public bool? Pca2011Revoked { get; set; }
    /// <summary>HKLM\SYSTEM\CurrentControlSet\Control\SecureBoot\Servicing UEFICA2023Status: NotStarted, InProgress, Updated</summary>
    public string? UefiCa2023Status { get; set; }
    /// <summary>Servicing UEFICA2023Error; absent or 0 when no error is pending</summary>
    public long? UefiCa2023Error { get; set; }
    public long? WindowsUefiCa2023Capable { get; set; }
    public string? ConfidenceLevel { get; set; }
    /// <summary>SecureBoot AvailableUpdates: the steps still pending (0x5944 starts the rollout; 0 = nothing pending)</summary>
    public long? AvailableUpdates { get; set; }
    public SecureBootBootManager? BootManager { get; set; }
    /// <summary>Stores or values that could not be read ("db: ...")</summary>
    public List<string> Errors { get; set; } = new();
}

/// <summary>Parses the firmware's signature lists and evaluates them - no Windows API here, so the rules
/// can be tested anywhere.</summary>
public static class SecureBootCertificates
{
    public static readonly Guid X509Type = new("a5c059a1-94e4-4aa7-87b5-ab155c2bf072");
    public static readonly Guid MicrosoftOwner = new("77fa9abd-0359-4d32-bd60-28f4e78f784b");
    public const string Kek2023Name = "Microsoft Corporation KEK 2K CA 2023";
    public const string WindowsUefiCa2023Name = "Windows UEFI CA 2023";
    public const string MicrosoftUefiCa2023Name = "Microsoft UEFI CA 2023";
    public const string Pca2011Name = "Microsoft Windows Production PCA 2011";

    /// <summary>The certificates and the number of other entries (hashes) of one store's
    /// EFI_SIGNATURE_LIST sequence (UEFI spec 32.4.1).</summary>
    public static (List<SecureBootCertificate> Certificates, int Hashes) ParseSignatureLists(string store, byte[] data)
    {
        var certificates = new List<SecureBootCertificate>();
        var hashes = 0;
        using var reader = new BinaryReader(new MemoryStream(data));
        var stream = reader.BaseStream;
        while (stream.Length - stream.Position >= 28)
        {
            var listStart = stream.Position;
            var type = new Guid(reader.ReadBytes(16));
            var listSize = reader.ReadUInt32();
            var headerSize = reader.ReadUInt32();
            var signatureSize = reader.ReadUInt32();
            if (listSize < 28 || listStart + listSize > stream.Length || signatureSize <= 16)
                throw new InvalidDataException($"{store}: signature list at {listStart} is malformed");
            stream.Position += headerSize;
            var count = (listSize - 28 - headerSize) / signatureSize;
            for (var i = 0; i < count; i++)
            {
                var owner = new Guid(reader.ReadBytes(16));
                var payload = reader.ReadBytes((int)signatureSize - 16);
                if (type != X509Type)
                {
                    hashes++;
                    continue;
                }
                var certificate = new X509Certificate2(payload);
                certificates.Add(new SecureBootCertificate
                {
                    Store = store,
                    Name = CommonName(certificate.Subject) ?? certificate.Subject,
                    Owner = owner.ToString(),
                    NotAfter = certificate.NotAfter.ToUniversalTime().ToString("yyyy-MM-dd"),
                });
            }
            stream.Position = listStart + listSize;
        }
        if (stream.Position != stream.Length)
            throw new InvalidDataException($"{store}: {stream.Length - stream.Position} bytes after the last signature list");
        return (certificates, hashes);
    }

    /// <summary>"CN=Windows UEFI CA 2023, O=Microsoft Corporation, C=US" -> "Windows UEFI CA 2023"</summary>
    public static string? CommonName(string? distinguishedName)
    {
        if (string.IsNullOrWhiteSpace(distinguishedName)) return null;
        foreach (var part in distinguishedName.Split(','))
        {
            var item = part.Trim();
            if (item.StartsWith("CN=", StringComparison.OrdinalIgnoreCase)) return item[3..].Trim().Trim('"');
        }
        return null;
    }

    /// <summary>Adds the stores' certificates and sets the yes/no answers. A store that could not be read
    /// (null) leaves its answers null (unknown), never false.</summary>
    public static void Evaluate(SecureBootCertificatesInfo info, IReadOnlyDictionary<string, byte[]?> stores)
    {
        var readable = new HashSet<string>();
        foreach (var (store, data) in stores)
        {
            if (data == null) continue;
            try
            {
                var (certificates, hashes) = ParseSignatureLists(store, data);
                info.Certificates.AddRange(certificates);
                if (hashes > 0) info.HashCounts[store] = hashes;
                readable.Add(store);
            }
            catch (Exception ex)
            {
                info.Errors.Add($"{store}: {ex.Message}");
            }
        }

        var microsoft = MicrosoftOwner.ToString();
        bool? Has(string store, string name) => readable.Contains(store)
            ? info.Certificates.Any(c => c.Store == store && c.Name == name && c.Owner == microsoft)
            : null;

        info.Kek2023 = Has("KEK", Kek2023Name);
        info.WindowsUefiCa2023 = Has("db", WindowsUefiCa2023Name);
        info.MicrosoftUefiCa2023 = Has("db", MicrosoftUefiCa2023Name);
        // A revoked CA in dbx carries the owner of whoever pushed the revocation; the name is enough
        info.Pca2011Revoked = readable.Contains("dbx")
            ? info.Certificates.Any(c => c.Store == "dbx" && c.Name == Pca2011Name)
            : null;
    }

    /// <summary>The boot manager's version and its signer's issuer.</summary>
    public static SecureBootBootManager BootManager(string? version, string? issuerDistinguishedName)
    {
        var issuer = CommonName(issuerDistinguishedName) ?? issuerDistinguishedName;
        return new SecureBootBootManager
        {
            Version = version,
            Issuer = issuer,
            Signed2011 = issuer == null ? null : issuer == Pca2011Name,
        };
    }
}
