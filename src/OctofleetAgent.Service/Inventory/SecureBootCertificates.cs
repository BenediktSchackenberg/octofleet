using System.Security.Cryptography.X509Certificates;
using Org.BouncyCastle.Asn1;
using Org.BouncyCastle.Cms;
using BcX509 = Org.BouncyCastle.X509;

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
    /// <summary>Which file was read: "ESP: EFI\Microsoft\Boot\bootmgfw.efi" (the one that boots), else the copy
    /// Windows keeps (boot\EFI_EX\bootmgfw_EX.efi, then boot\EFI\bootmgfw.efi)</summary>
    public string? Path { get; set; }
    public string? Version { get; set; }
    /// <summary>Common name of the issuer of the newest signature (the last one that is not the 2011 PCA,
    /// else the 2011 PCA), e.g. "Microsoft Windows Production PCA 2026 RSA2048-SHA256"</summary>
    public string? Issuer { get; set; }
    /// <summary>The issuers of all signatures of the file, nested ones included: a boot manager can carry
    /// the 2011 signature and a newer one, and .NET's CreateFromSignedFile shows only the first</summary>
    public List<string> Issuers { get; set; } = new();
    /// <summary>Every signature is from the 2011 Windows Production PCA, which the 2023 rollout revokes</summary>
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
                // An EFI_CERT_X509 entry holds exactly one DER certificate (the loader replaces the obsolete constructor)
                var certificate = X509CertificateLoader.LoadCertificate(payload);
                certificates.Add(new SecureBootCertificate
                {
                    Store = store,
                    Name = CommonName(certificate.Subject) ?? certificate.Subject,
                    Owner = owner.ToString(),
                    NotAfter = certificate.NotAfter.ToUniversalTime().ToString("yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture),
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

    /// <summary>The boot manager's version and the issuers of all its signatures.</summary>
    public static SecureBootBootManager BootManager(string? version, IReadOnlyList<string> issuers)
    {
        var newer = issuers.LastOrDefault(i => i != Pca2011Name);
        return new SecureBootBootManager
        {
            Version = version,
            Issuers = issuers.ToList(),
            Issuer = newer ?? issuers.FirstOrDefault(),
            Signed2011 = issuers.Count == 0 ? null : issuers.All(i => i == Pca2011Name),
        };
    }

    /// <summary>Microsoft's nested signature attribute (szOID_NESTED_SIGNATURE)</summary>
    public const string NestedSignatureOid = "1.3.6.1.4.1.311.2.4.1";

    /// <summary>The issuers (common names) of all Authenticode signatures of a PE file, nested ones
    /// included, in file order: the attribute certificate table of the security data directory, each
    /// WIN_CERTIFICATE a PKCS#7 SignedData (PE/COFF spec, "The Attribute Certificate Table").</summary>
    public static List<string> SignatureIssuers(byte[] pe)
    {
        var issuers = new List<string>();
        if (pe.Length < 0x40 || pe[0] != (byte)'M' || pe[1] != (byte)'Z') throw new InvalidDataException("not a PE file");
        var peOffset = BitConverter.ToInt32(pe, 0x3C);
        if (peOffset < 0 || peOffset + 24 + 2 > pe.Length || BitConverter.ToUInt32(pe, peOffset) != 0x00004550)
            throw new InvalidDataException("no PE header");
        var optional = peOffset + 24;
        var magic = BitConverter.ToUInt16(pe, optional);
        var directories = optional + (magic == 0x20b ? 112 : magic == 0x10b ? 96 : throw new InvalidDataException("unknown optional header"));
        var security = directories + 4 * 8;   // IMAGE_DIRECTORY_ENTRY_SECURITY: a file offset, not an RVA
        if (security + 8 > pe.Length) return issuers;
        var tableOffset = BitConverter.ToInt32(pe, security);
        var tableSize = BitConverter.ToInt32(pe, security + 4);
        if (tableOffset <= 0 || tableSize <= 0 || (long)tableOffset + tableSize > pe.Length) return issuers;
        for (var p = tableOffset; p + 8 <= tableOffset + tableSize;)
        {
            var length = BitConverter.ToInt32(pe, p);
            var type = BitConverter.ToUInt16(pe, p + 6);
            if (length < 8 || p + length > tableOffset + tableSize) break;
            if (type == 2)   // WIN_CERT_TYPE_PKCS_SIGNED_DATA
                AddIssuers(pe[(p + 8)..(p + length)], issuers, 0);
            p += (length + 7) & ~7;   // entries are 8-byte aligned
        }
        return issuers;
    }

    private static void AddIssuers(byte[] signedData, List<string> issuers, int depth)
    {
        if (depth > 4) return;   // nested signatures nest one level in practice
        var cms = new CmsSignedData(signedData);
        var certificates = cms.GetCertificates();
        foreach (var signer in cms.GetSignerInfos().GetSigners())
        {
            var certificate = certificates.EnumerateMatches(signer.SignerID).FirstOrDefault();
            if (certificate != null)
            {
                var cn = certificate.IssuerDN.GetValueList(Org.BouncyCastle.Asn1.X509.X509Name.CN).LastOrDefault();
                issuers.Add(cn ?? certificate.IssuerDN.ToString());
            }
            var nested = signer.UnsignedAttributes?[new DerObjectIdentifier(NestedSignatureOid)];
            if (nested == null) continue;
            foreach (var value in nested.AttrValues)
                AddIssuers(value.GetEncoded(), issuers, depth + 1);
        }
    }
}
