# LDAPS on the domain controllers

[Discovery](README.md) › LDAPS on the domain controllers

Octofleet reads AD only over LDAPS (port 636) and checks the domain controller's certificate. This page is the
one place that explains it; [Active Directory](active-directory.md) links here.

## Quick start

1. From the Octofleet server: `openssl s_client -connect dc01.example.com:636 -servername dc01.example.com </dev/null`.
2. Find your case in the table below: (a) public CA - nothing to do, (b) your AD CS - paste the CA certificate once,
   (c) no CA - a self-signed certificate per DC, pinned.
3. Paste the certificate under **Settings → Discovery → Active Directory → Trusted certificates**, then **Preview**
   the source.

## Setup

Which way fits - decide before running anything on a DC:

| Case | When | In Octofleet | Renewal |
|------|------|--------------|---------|
| **(b) Your own AD CS PKI - recommended** | The domain has an Enterprise CA, or you plan one anyway | Paste the CA certificate once: it covers every DC | The DCs renew by autoenrollment |
| (c) No CA - a workaround | A few DCs, or a test | Paste one self-signed certificate per DC (a pin per DC) | By hand on each DC, every 2 years |
| (a) Public CA | Rare for DCs | Nothing to do | By your CA's process |

A PKI is a project of its own (see (b)): do not set up a CA just for Octofleet. Without one, (c)
works for a few DCs.

Octofleet connects to port 636 and checks the DC's certificate: it must be trusted - by a public
CA in the image's CA list, or by a certificate under **Settings → Discovery → Active Directory →
Trusted certificates** - and it must name the host Octofleet connects to (a DNS subject alternative
name). Find out which case your domain is from the Octofleet server:

```bash
openssl s_client -connect dc01.example.com:636 -servername dc01.example.com -showcerts </dev/null
```

| What `openssl s_client` shows | Case |
|-------------------------------|------|
| `Verify return code: 0 (ok)` | (a) public CA - nothing to add |
| `unable to get local issuer certificate`, issuer is your CA | (b) internal CA (AD CS) |
| `self-signed certificate` (`verify error:num=18`), issuer = subject | (c) no CA - pin each DC's certificate |
| `Connection reset by peer`, `no peer certificate available` | The DC has no LDAPS certificate yet: set up (b) or (c) |

Each certificate you paste is checked on save - a CA, or a self-signed certificate with at least
one DNS name; not expired - and listed with its type, subject, host names, expiry, the date
Octofleet starts warning (*Octofleet warns from ...*: expiry minus 30 days) and SHA-256
fingerprint. **From 30 days before it expires** it is shown amber, a source whose DC uses an
expiring pinned certificate says so in its status, and the alert event *AD discovery: trusted
certificate expires within 30 days* is raised once per certificate - it reaches someone only
through an alert rule with a channel (**Alerts → rules**); set one up when you add the first
certificate.

## (a) A public CA

The DC's certificate was issued by a CA the image trusts (rare for domain controllers). Nothing to
add; enter the DC names as the certificate carries them. Microsoft's requirements for such a
certificate are in
[Enable LDAP over SSL with a third-party certification authority](https://learn.microsoft.com/en-us/troubleshoot/windows-server/active-directory/enable-ldap-over-ssl-3rd-certification-authority).

## (b) An internal CA (AD CS) - recommended

The better way for the long run: the DCs renew their certificates themselves, and one CA
certificate in Octofleet covers every DC.

Be honest about the cost: a PKI is a project of its own and must be secure. An Enterprise CA
belongs on its own hardened server, not on a domain controller; its certificate templates need a
review, because misconfigured AD CS templates are a known way to take over a domain (Microsoft
Defender for Identity checks for several of them, named ESC1, ESC2 and so on). If the domain has a CA already, use it; if it
has none, do not build one only for Octofleet - use (c) until the PKI is a project in its own
right. Microsoft's guidance:
[What is AD CS](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/active-directory-certificate-services-overview),
[the Certification Authority role](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/certification-authority-role),
[Install the Certification Authority](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/install-the-certification-authority),
[Securing PKI](https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-server-2012-r2-and-2012/dn786443(v=ws.11))
and [certificate security posture assessments (misconfigured templates)](https://learn.microsoft.com/en-us/defender-for-identity/security-posture-assessments/certificates).

1. On the CA, publish a certificate template for DCs: *Kerberos Authentication* (or *Domain
   Controller Authentication*), with *Autoenroll* allowed for *Domain Controllers*.
2. Turn on autoenrollment by group policy for the DCs: *Computer Configuration → Policies →
   Windows Settings → Security Settings → Public Key Policies → Certificate Services Client -
   Auto-Enrollment*: *Enabled*, with *Renew expired certificates...* and *Update certificates that
   use certificate templates* ticked. After `gpupdate /force` (or the next refresh) each DC enrolls
   and uses the certificate for LDAPS without a restart. Microsoft walks through the same template
   and group policy steps in
   [Configure certificate autoenrollment](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/configure-server-certificate-autoenrollment)
   (written for NPS servers; for DCs use the DC template and the *Domain Controllers* group).
3. Export the issuing CA's certificate - on the CA:

   ```powershell
   certutil -ca.cert ca.cer
   certutil -encode ca.cer ca.pem
   ```

   or from the chain a DC presents (the last certificate `-showcerts` prints is usually the issuing
   CA; with a root and an issuing CA, paste both):

   ```bash
   openssl s_client -connect dc01.example.com:636 -showcerts </dev/null
   ```

4. Paste the PEM text (`-----BEGIN CERTIFICATE-----` ... `-----END CERTIFICATE-----`) under
   **Trusted certificates** → **Add certificate**.

## (c) No CA: a self-signed certificate per DC

**A workaround - for production with more than a few DCs, use (b).**

Without a CA, each DC can get a self-signed certificate that Octofleet pins: it trusts exactly that
certificate for the names in it.

**What the script changes on the DC** - read this before running it:

- A new certificate in `Cert:\LocalMachine\My`: for the DC's FQDN and short name, purpose *Server
  Authentication* only, private key not exportable, valid 2 years
  ([New-SelfSignedCertificate](https://learn.microsoft.com/en-us/powershell/module/pki/new-selfsignedcertificate)).
- The same certificate in the DC's own `Cert:\LocalMachine\Root`: only this DC trusts it; no other
  machine does (it is not published to the domain).
- `renewServerCertificate` makes the directory service load the certificate without a restart
  ([MS-ADTS: renewServerCertificate](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-adts/4cf26e43-ae0b-4823-b00c-18205ab78065)).
- **Affected:** LDAPS on port 636 and the global catalog over TLS on 3269. Neither worked before
  (no certificate), so nothing relied on them.
- **Not affected:** LDAP on 389, Kerberos, replication, DNS, logons, group policy, RDP (it has its
  own certificate), WinRM over HTTPS (only if a listener is set to this certificate's thumbprint).

On a virtual DC, take a production checkpoint or a backup first. To go back, remove the certificate
(below) rather than revert a DC checkpoint - reverting a domain controller has its own risks.
Microsoft describes LDAPS certificates on DCs in
[Enable LDAP over SSL with a third-party certification authority](https://learn.microsoft.com/en-us/troubleshoot/windows-server/active-directory/enable-ldap-over-ssl-3rd-certification-authority)
(requirements, the *Server Authentication* purpose, 636 and 3269, `renewServerCertificate`).

On **each DC**, in PowerShell as administrator (verified 2026-12-16 on Windows Server with
PowerShell 5.1):

```powershell
$fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
$cert = New-SelfSignedCertificate -DnsName $fqdn, $env:COMPUTERNAME -CertStoreLocation Cert:\LocalMachine\My -KeyAlgorithm RSA -KeyLength 3072 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(2) -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.1")
Export-Certificate -Cert $cert -FilePath "C:\Windows\Temp\$fqdn.cer" | Out-Null
Import-Certificate -FilePath "C:\Windows\Temp\$fqdn.cer" -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
certutil -encode "C:\Windows\Temp\$fqdn.cer" "C:\Windows\Temp\$fqdn.pem"
"dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
ldifde -i -f C:\Windows\Temp\renew.ldf
```

`ldifde` answers *1 entry modified successfully*. `C:\Windows\Temp\<fqdn>.pem` is the public part
to paste: under **Trusted certificates** (one per DC). Octofleet shows the DC names, issuer =
subject (self-signed), expiry, the date it starts warning, and the fingerprint; compare the
fingerprint with `certutil -dump C:\Windows\Temp\<fqdn>.cer` (*Cert Hash(sha256)*) on the DC.

Check from the Octofleet server: `openssl s_client -connect dc01.example.com:636 -showcerts
</dev/null` now shows the DC's name as subject and issuer and `self-signed certificate`; a
**Preview** of the source then gets to the bind.

**Several DCs:** one certificate and one pin per DC. A DC without a certificate is skipped and
named on the source row (*skipped: dc01.example.com - closed the TLS handshake*); with only one DC
pinned, scans depend on that DC. To keep scans on it, pin the source to that DC (*Pin one domain
controller*).

> **Expiry: Octofleet warns 30 days before a pinned certificate - or a pasted CA certificate -
> expires.** The certificate's row under **Settings → Discovery → Active Directory → Trusted
> certificates** says from which date (*Octofleet warns from ...*) and turns amber then; the
> source's row says so too. The alert event *AD discovery: trusted certificate expires within 30
> days* is raised once per certificate - it reaches someone only if an alert rule with a channel
> exists for it (**Alerts → rules**). After expiry, scans on that DC fail with *certificate
> expired*.

**Renewal**: before the certificate expires, run the same script on the DC again, paste the new
`<fqdn>.pem`, check a Preview, then remove the old certificate on the DC (below, by its
thumbprint) and delete its pin in Octofleet. Pinned certificates are the workaround for a domain
without a CA: with more than a few DCs, or for the long run, set up (b) - one CA certificate,
renewal by autoenrollment.

### Remove the certificate again

Not yet verified on a real DC (the creation above is). On the DC, in PowerShell as administrator:

```powershell
$fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
Get-ChildItem Cert:\LocalMachine\My | Where-Object Subject -eq "CN=$fqdn" | Format-List Thumbprint, NotAfter
$thumbprint = "<thumbprint from the line above>"
Remove-Item "Cert:\LocalMachine\My\$thumbprint"
Remove-Item "Cert:\LocalMachine\Root\$thumbprint"
"dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
ldifde -i -f C:\Windows\Temp\renew.ldf
```

With several matches (a renewed certificate), pick the thumbprint by its `NotAfter`. Then delete the
pin under **Trusted certificates** in Octofleet. LDAPS on that DC is then off again as before:
Octofleet names it as skipped (*closed the TLS handshake*), and scans use another DC.
