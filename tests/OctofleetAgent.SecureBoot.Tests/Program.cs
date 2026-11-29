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
var bm = SecureBootCertificates.BootManager("10.0.28000.352", "CN=Microsoft Windows Production PCA 2026 RSA2048-SHA256, O=Microsoft Corporation, C=US");
Assert(bm.Issuer == "Microsoft Windows Production PCA 2026 RSA2048-SHA256" && bm.Signed2011 == false, "a boot manager from the new PCA (as on the test servers) is not the 2011 one");
bm = SecureBootCertificates.BootManager("10.0.26100.1", "CN=Microsoft Windows Production PCA 2011, O=Microsoft Corporation, L=Redmond, S=Washington, C=US");
Assert(bm.Signed2011 == true, "a boot manager issued by Windows Production PCA 2011");
Assert(SecureBootCertificates.BootManager(null, null).Signed2011 == null, "no signature read: unknown");

Console.WriteLine(failures == 0 ? "All Secure Boot certificate tests passed" : $"{failures} Secure Boot certificate test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

partial class Program { static int failures; }
