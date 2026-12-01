using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using OctofleetAgent.Service.Inventory;

// The Secure Boot certificate rollout (2011 CAs expire in 2026): the firmware stores as EFI_SIGNATURE_LISTs,
// as Get-SecureBootUEFI returns them, built here from self-signed certificates with the real names.

var microsoft = SecureBootCertificates.MicrosoftOwner;
var sha256Type = new Guid("c1c41626-504c-4092-aca9-41f936934328");

byte[] Cert(string cn, int years)
{
    using var key = RSA.Create(2048);
    var request = new CertificateRequest($"CN={cn}, O=Microsoft Corporation, C=US", key, HashAlgorithmName.SHA256, RSASignaturePadding.Pkcs1);
    var from = new DateTimeOffset(2023, 6, 13, 0, 0, 0, TimeSpan.Zero);
    return request.CreateSelfSigned(from, from.AddYears(years)).Export(X509ContentType.Cert);
}

// One EFI_SIGNATURE_LIST: type, list size, header size 0, signature size, then owner + data per entry
byte[] List(Guid type, Guid owner, params byte[][] entries)
{
    var size = 16 + entries[0].Length;
    using var ms = new MemoryStream();
    using var w = new BinaryWriter(ms);
    w.Write(type.ToByteArray());
    w.Write((uint)(28 + size * entries.Length));
    w.Write(0u);
    w.Write((uint)size);
    foreach (var e in entries) { w.Write(owner.ToByteArray()); w.Write(e); }
    return ms.ToArray();
}
byte[] X509(string cn, int years = 12, Guid? owner = null) => List(SecureBootCertificates.X509Type, owner ?? microsoft, Cert(cn, years));
byte[] Hashes(int n) => List(sha256Type, microsoft, Enumerable.Range(0, n).Select(i => SHA256.HashData(BitConverter.GetBytes(i))).ToArray());
byte[] Concat(params byte[][] parts) => parts.SelectMany(p => p).ToArray();

// Fully switched, like both test servers on 2026-11-29: KEK 2011 + 2K 2023, db Windows UEFI CA 2023 + PCA 2011,
// dbx with the PCA 2011 certificate and the hash revocations
var updated = new Dictionary<string, byte[]?>
{
    ["PK"] = X509("Microsoft Hyper-V Firmware PK", 1),
    ["KEK"] = Concat(X509("Microsoft Corporation KEK CA 2011", 3), X509("Microsoft Corporation KEK 2K CA 2023", 15)),
    ["db"] = Concat(X509("Windows UEFI CA 2023", 12), X509("Microsoft Windows Production PCA 2011", 3)),
    ["dbx"] = Concat(X509("Microsoft Windows Production PCA 2011", 3), Hashes(5)),
};
var info = new SecureBootCertificatesInfo();
SecureBootCertificates.Evaluate(info, updated);
Assert(info.Certificates.Count == 6, $"six certificates in PK, KEK, db and dbx (got {info.Certificates.Count})");
Assert(info.HashCounts.TryGetValue("dbx", out var h) && h == 5 && !info.HashCounts.ContainsKey("db"), "dbx: five hashes counted, not listed");
Assert(info.Kek2023 == true && info.WindowsUefiCa2023 == true && info.MicrosoftUefiCa2023 == false, "2023 KEK and Windows UEFI CA in place; no third-party 2023 CA");
Assert(info.Pca2011Revoked == true, "PCA 2011 in dbx: the 2011 boot managers are revoked");
var db2023 = info.Certificates.Single(c => c.Store == "db" && c.Name == "Windows UEFI CA 2023");
Assert(db2023.Owner == microsoft.ToString() && db2023.NotAfter == "2035-06-13", "name, Microsoft owner and expiry date of a certificate");
Assert(info.Errors.Count == 0, "no errors");
// the expiry date is written with the invariant calendar: a Thai default calendar wrote 2578
var culture = System.Globalization.CultureInfo.CurrentCulture;
System.Globalization.CultureInfo.CurrentCulture = System.Globalization.CultureInfo.GetCultureInfo("th-TH");
var thai = new SecureBootCertificatesInfo();
SecureBootCertificates.Evaluate(thai, updated);
System.Globalization.CultureInfo.CurrentCulture = culture;
Assert(thai.Certificates.Single(c => c.Store == "db" && c.Name == "Windows UEFI CA 2023").NotAfter == "2035-06-13", "expiry date under a Thai culture: Gregorian year");


// Only the 2011 certificates: nothing of the rollout yet
var old = new Dictionary<string, byte[]?>
{
    ["KEK"] = X509("Microsoft Corporation KEK CA 2011", 3),
    ["db"] = Concat(X509("Microsoft Windows Production PCA 2011", 3), X509("Microsoft Corporation UEFI CA 2011", 3)),
    ["dbx"] = Hashes(3),
};
info = new SecureBootCertificatesInfo();
SecureBootCertificates.Evaluate(info, old);
Assert(info.Kek2023 == false && info.WindowsUefiCa2023 == false && info.Pca2011Revoked == false, "2011 only: no 2023 KEK, no 2023 CA, PCA 2011 not revoked");

// A "Windows UEFI CA 2023" that does not come from Microsoft does not count (TSS checks the owner too)
info = new SecureBootCertificatesInfo();
SecureBootCertificates.Evaluate(info, new Dictionary<string, byte[]?> { ["db"] = X509("Windows UEFI CA 2023", owner: Guid.NewGuid()) });
Assert(info.WindowsUefiCa2023 == false && info.Certificates.Count == 1, "a lookalike 2023 CA with another owner: listed, but not the Microsoft one");

// Unreadable stores are unknown, never "no"
info = new SecureBootCertificatesInfo();
SecureBootCertificates.Evaluate(info, new Dictionary<string, byte[]?> { ["KEK"] = null, ["db"] = new byte[] { 1, 2, 3 } });
Assert(info.Kek2023 == null && info.WindowsUefiCa2023 == null && info.Pca2011Revoked == null, "unreadable or missing stores: null, not false");
info = new SecureBootCertificatesInfo();
var broken = X509("Windows UEFI CA 2023");
BitConverter.GetBytes(999_999u).CopyTo(broken, 16);   // list size beyond the data
SecureBootCertificates.Evaluate(info, new Dictionary<string, byte[]?> { ["db"] = broken });
Assert(info.WindowsUefiCa2023 == null && info.Errors.Count == 1 && info.Errors[0].StartsWith("db:"), "a malformed list: an error for the store and no answer");

// Names and the boot manager
Assert(SecureBootCertificates.CommonName("CN=Windows UEFI CA 2023, O=Microsoft Corporation, C=US") == "Windows UEFI CA 2023", "common name of a subject");
Assert(SecureBootCertificates.CommonName("O=Something") == null && SecureBootCertificates.CommonName(null) == null, "no common name: null");
var pca2011 = "Microsoft Windows Production PCA 2011";
var pca2026 = "Microsoft Windows Production PCA 2026 RSA2048-SHA256";
// Both test servers: the file's first signature is from the 2011 PCA, a nested one from the 2026 PCA -
// .NET's CreateFromSignedFile showed only the first, Get-AuthenticodeSignature the newer one
var bm = SecureBootCertificates.BootManager("10.0.28000.352", new[] { pca2011, pca2026 });
Assert(bm.Signed2011 == false && bm.Issuer == pca2026 && bm.Issuers.Count == 2, "2011 plus a newer signature: not a 2011-only boot manager, the newer issuer shown");
bm = SecureBootCertificates.BootManager("10.0.26100.1", new[] { pca2011 });
Assert(bm.Signed2011 == true && bm.Issuer == pca2011, "only the 2011 signature");
Assert(SecureBootCertificates.BootManager(null, Array.Empty<string>()).Signed2011 == null, "no signature read: unknown");

// Reading the signatures of a PE file: a minimal PE whose certificate table holds a SignedData from a
// "PCA 2011" signer with a nested SignedData from a "PCA 2026" signer
var pe = PeWithSignatures(pca2011, pca2026);
var found = SecureBootCertificates.SignatureIssuers(pe);
Assert(found.SequenceEqual(new[] { pca2011, pca2026 }), $"the outer and the nested signature's issuers, in order (got {string.Join(" | ", found)})");
Assert(SecureBootCertificates.SignatureIssuers(PeWithSignatures(pca2011, null)).SequenceEqual(new[] { pca2011 }), "a file with one signature");
var unsigned = PeWithSignatures(null, null);
Assert(SecureBootCertificates.SignatureIssuers(unsigned).Count == 0, "an unsigned file: no issuers");
var notPe = false;
try { SecureBootCertificates.SignatureIssuers(new byte[100]); } catch (InvalidDataException) { notPe = true; }
Assert(notPe, "not a PE file: an error, not an empty answer");

// A PE32+ header (e_lfanew 0x40, "PE\0\0", COFF, optional header magic 0x20b) whose security directory
// points to one WIN_CERTIFICATE (revision 0x200, type 2) with the SignedData
static byte[] PeWithSignatures(string? outerIssuer, string? nestedIssuer)
{
    var header = new byte[0x40 + 24 + 240];
    header[0] = (byte)'M'; header[1] = (byte)'Z';
    BitConverter.GetBytes(0x40).CopyTo(header, 0x3C);
    BitConverter.GetBytes(0x00004550u).CopyTo(header, 0x40);
    var optional = 0x40 + 24;
    BitConverter.GetBytes((ushort)0x20b).CopyTo(header, optional);
    if (outerIssuer == null) return header;
    var signedData = SignedData(outerIssuer, nestedIssuer == null ? null : SignedData(nestedIssuer, null));
    var length = 8 + signedData.Length;
    var entry = new byte[(length + 7) & ~7];
    BitConverter.GetBytes(length).CopyTo(entry, 0);
    BitConverter.GetBytes((ushort)0x200).CopyTo(entry, 4);
    BitConverter.GetBytes((ushort)2).CopyTo(entry, 6);
    signedData.CopyTo(entry, 8);
    var security = optional + 112 + 4 * 8;
    BitConverter.GetBytes(header.Length).CopyTo(header, security);
    BitConverter.GetBytes(entry.Length).CopyTo(header, security + 4);
    return header.Concat(entry).ToArray();
}

// A detached-content SignedData signed by a certificate issued by "CN=<issuer>", with an optional nested
// SignedData in the signer's unsigned attributes (as Authenticode dual signing does)
static byte[] SignedData(string issuer, byte[]? nested)
{
    var keys = new Org.BouncyCastle.Crypto.Generators.RsaKeyPairGenerator();
    keys.Init(new Org.BouncyCastle.Crypto.KeyGenerationParameters(new Org.BouncyCastle.Security.SecureRandom(), 2048));
    var pair = keys.GenerateKeyPair();
    var generator = new Org.BouncyCastle.X509.X509V3CertificateGenerator();
    generator.SetSerialNumber(Org.BouncyCastle.Math.BigInteger.One);
    generator.SetIssuerDN(new Org.BouncyCastle.Asn1.X509.X509Name($"C=US, O=Microsoft Corporation, CN={issuer}"));
    generator.SetSubjectDN(new Org.BouncyCastle.Asn1.X509.X509Name("C=US, O=Microsoft Corporation, CN=Microsoft Windows"));
    generator.SetNotBefore(DateTime.UtcNow.AddDays(-1));
    generator.SetNotAfter(DateTime.UtcNow.AddYears(1));
    generator.SetPublicKey(pair.Public);
    var certificate = generator.Generate(new Org.BouncyCastle.Crypto.Operators.Asn1SignatureFactory("SHA256WITHRSA", pair.Private));
    var cms = new Org.BouncyCastle.Cms.CmsSignedDataGenerator();
    Org.BouncyCastle.Asn1.Cms.AttributeTable? unsigned = null;
    if (nested != null)
    {
        var attribute = new Org.BouncyCastle.Asn1.Cms.Attribute(
            new Org.BouncyCastle.Asn1.DerObjectIdentifier(SecureBootCertificates.NestedSignatureOid),
            new Org.BouncyCastle.Asn1.DerSet(Org.BouncyCastle.Asn1.Asn1Object.FromByteArray(nested)));
        unsigned = new Org.BouncyCastle.Asn1.Cms.AttributeTable(new Org.BouncyCastle.Asn1.Asn1EncodableVector(attribute));
    }
    cms.AddSigner(pair.Private, certificate, Org.BouncyCastle.Cms.CmsSignedGenerator.DigestSha256, null, unsigned);
    cms.AddCertificate(certificate);
    return cms.Generate(new Org.BouncyCastle.Cms.CmsProcessableByteArray(new byte[] { 1, 2, 3 }), false).GetEncoded();
}

Console.WriteLine(failures == 0 ? "All Secure Boot certificate tests passed" : $"{failures} Secure Boot certificate test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
