# LDAPS on the domain controllers

[Discovery](README.md) › [Active Directory](active-directory.md) › LDAPS

If the Octofleet server reads AD itself, it uses LDAPS (port 636) and checks the certificate of the domain controller (DC). You do not need this page if [an agent reads AD](ad-agent.md).

## Set up

1. [Find your case](#find-your-case).
2. Prepare the certificate: [(a) public CA](#a-a-public-ca), [(b) your own CA](#b-an-internal-ca-ad-cs---recommended) or [(c) no CA](#c-no-ca-a-self-signed-certificate-per-dc).
3. For (b) and (c), paste it under **Settings → Discovery → Active Directory → Trusted certificates → Add certificate**.
4. Press **Preview** on the AD source.

## Find your case

Run this on the Octofleet server:

```bash
openssl s_client -connect dc01.example.com:636 -servername dc01.example.com -showcerts </dev/null
```

| Output | Case |
|---|---|
| `Verify return code: 0 (ok)` | (a) Public CA. Nothing to add. |
| `unable to get local issuer certificate`, and the issuer is your CA | (b) Your own CA |
| `self-signed certificate` (`verify error:num=18`), issuer and subject are the same | (c) No CA |
| `Connection reset by peer` or `no peer certificate available` | The DC has no certificate yet. Set up (b) or (c). |

| Case | Use it if | In Octofleet | Renewal |
|---|---|---|---|
| **(b) Your own CA (AD CS) - recommended** | You have an Enterprise CA or plan one | Paste the CA certificate once, for all DCs | Automatic |
| (c) No CA | You have a few DCs, or for a test | Paste one certificate per DC | By hand on each DC, every 2 years |
| (a) Public CA | Rare for DCs | Nothing | By your CA |

Do not set up a CA only for Octofleet. Without one, use (c) or [read AD through an agent](ad-agent.md).

## (a) A public CA

There is nothing to add. In the AD source, use the DC names as they are in the certificate. For the requirements, see [Enable LDAP over SSL with a third-party certification authority](https://learn.microsoft.com/en-us/troubleshoot/windows-server/active-directory/enable-ldap-over-ssl-3rd-certification-authority).

## (b) An internal CA (AD CS) - recommended

The DCs renew their certificates by themselves, and one CA certificate in Octofleet covers all of them.

1. On the CA, publish a certificate template for DCs: *Kerberos Authentication* or *Domain Controller Authentication*. Allow *Autoenroll* for *Domain Controllers*.
2. In a Group Policy for the DCs, open *Computer Configuration → Policies → Windows Settings → Security Settings → Public Key Policies → Certificate Services Client - Auto-Enrollment*. Set it to *Enabled* and tick *Renew expired certificates...* and *Update certificates that use certificate templates*.
3. Run `gpupdate /force` on the DCs or wait for the next refresh. No restart is needed.
4. Export the CA certificate on the CA:

   ```powershell
   certutil -ca.cert ca.cer
   certutil -encode ca.cer ca.pem
   ```

   Or take it from the output of a DC. The last certificate is usually the issuing CA. If you have a root CA and an issuing CA, paste both.

   ```bash
   openssl s_client -connect dc01.example.com:636 -showcerts </dev/null
   ```

5. Under **Trusted certificates**, press **Add certificate** and paste the text from `-----BEGIN CERTIFICATE-----` to `-----END CERTIFICATE-----`.

> [!WARNING]
> A CA must be well secured. Put it on its own server, not on a DC, and check its templates: wrong template settings (ESC1, ESC2 and others) can let an attacker take over the domain.

Microsoft guides:

- [What is AD CS](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/active-directory-certificate-services-overview)
- [The Certification Authority role](https://learn.microsoft.com/en-us/windows-server/identity/ad-cs/certification-authority-role)
- [Install the Certification Authority](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/install-the-certification-authority)
- [Configure certificate autoenrollment](https://learn.microsoft.com/en-us/windows-server/networking/core-network-guide/cncg/server-certs/configure-server-certificate-autoenrollment). It is written for NPS servers. Use the DC template and the *Domain Controllers* group instead.
- [Securing PKI](https://learn.microsoft.com/en-us/previous-versions/windows/it-pro/windows-server-2012-r2-and-2012/dn786443(v=ws.11))
- [Find misconfigured templates with Defender for Identity](https://learn.microsoft.com/en-us/defender-for-identity/security-posture-assessments/certificates)

## (c) No CA: a self-signed certificate per DC

Each DC gets its own certificate, and Octofleet trusts exactly this one. For production with more than a few DCs, use (b).

### What the script changes on the DC

| Change | Details |
|---|---|
| New certificate in `Cert:\LocalMachine\My` | For the full and short name of the DC, purpose *Server Authentication*, private key not exportable, valid 2 years ([New-SelfSignedCertificate](https://learn.microsoft.com/en-us/powershell/module/pki/new-selfsignedcertificate)) |
| The same certificate in `Cert:\LocalMachine\Root` | Only this DC trusts it. It is not published to the domain. |
| `renewServerCertificate` | The directory service loads the certificate without a restart ([MS-ADTS](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-adts/4cf26e43-ae0b-4823-b00c-18205ab78065)). |

| Affected | Not affected |
|---|---|
| LDAPS (636) and the global catalog over TLS (3269). Without a certificate, neither worked before. | LDAP (389), Kerberos, replication, DNS, logons, Group Policy, RDP. WinRM over HTTPS only if you assign this certificate to its listener. |

### Create the certificate

1. Make a backup of the DC, or a production checkpoint if it is virtual. To undo the change later, [remove the certificate](#remove-the-certificate-again) instead of reverting the checkpoint.
2. On **each DC**, run this in PowerShell as administrator:

   ```powershell
   $fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
   $cert = New-SelfSignedCertificate -DnsName $fqdn, $env:COMPUTERNAME -CertStoreLocation Cert:\LocalMachine\My -KeyAlgorithm RSA -KeyLength 3072 -KeyExportPolicy NonExportable -NotAfter (Get-Date).AddYears(2) -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.1")
   Export-Certificate -Cert $cert -FilePath "C:\Windows\Temp\$fqdn.cer" | Out-Null
   Import-Certificate -FilePath "C:\Windows\Temp\$fqdn.cer" -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
   certutil -encode "C:\Windows\Temp\$fqdn.cer" "C:\Windows\Temp\$fqdn.pem"
   "dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
   ldifde -i -f C:\Windows\Temp\renew.ldf
   ```

   `ldifde` must answer *1 entry modified successfully*.
3. Under **Trusted certificates**, press **Add certificate** and paste the content of `C:\Windows\Temp\<fqdn>.pem`.
4. Compare the fingerprint in Octofleet with *Cert Hash(sha256)* on the DC:

   ```powershell
   certutil -dump C:\Windows\Temp\<fqdn>.cer
   ```

5. Check from the Octofleet server. The output now shows the name of the DC and `self-signed certificate`:

   ```bash
   openssl s_client -connect dc01.example.com:636 -showcerts </dev/null
   ```

6. Press **Preview** on the AD source.

A DC without a certificate is skipped and named on the source (*skipped: dc01.example.com - closed the TLS handshake*). If you prepare only one DC, choose it in **Pin one domain controller**. Scans then depend on it.

## Renew the certificate

**Trusted certificates** shows *Octofleet warns from* with a date, 30 days before the expiry. From then on, the certificate and its source are marked amber.

> [!IMPORTANT]
> To get a message, create a rule with a channel under **Alerts** for *AD discovery: trusted certificate expires within 30 days*. It is sent once per certificate. After the expiry, scans of this DC fail with *certificate expired*.

| Case | What to do |
|---|---|
| (b) Your own CA | The DCs renew by themselves. Only when the CA certificate expires, paste the new one. |
| (c) No CA | The steps below, on each DC |

1. Run the script on the DC again.
2. Paste the new `<fqdn>.pem` and press **Preview** on the source.
3. [Remove the old certificate](#remove-the-certificate-again) from the DC and delete it in Octofleet.

## Remove the certificate again

> [!NOTE]
> These steps have not been tested on a real DC yet. Try them on a test DC first.

1. On the DC, in PowerShell as administrator, list the certificates:

   ```powershell
   $fqdn = ("$env:COMPUTERNAME.$env:USERDNSDOMAIN").ToLower()
   Get-ChildItem Cert:\LocalMachine\My | Where-Object Subject -eq "CN=$fqdn" | Format-List Thumbprint, NotAfter
   ```

2. Remove the certificate. If several are listed, choose the thumbprint by its `NotAfter` date.

   ```powershell
   $thumbprint = "<thumbprint from the line above>"
   Remove-Item "Cert:\LocalMachine\My\$thumbprint"
   Remove-Item "Cert:\LocalMachine\Root\$thumbprint"
   "dn:`nchangetype: modify`nadd: renewServerCertificate`nrenewServerCertificate: 1`n-" | Set-Content C:\Windows\Temp\renew.ldf
   ldifde -i -f C:\Windows\Temp\renew.ldf
   ```

3. Delete the certificate under **Trusted certificates** in Octofleet.

Without another certificate, LDAPS on this DC is off again. Octofleet skips it and uses another DC.

## Which certificates are accepted

Octofleet checks a certificate when you save it:

- It is a CA, or a self-signed certificate with at least one DNS name.
- It has not expired.

The DC's certificate must contain the name Octofleet connects to, as a DNS name. For messages, see [Troubleshooting](active-directory.md#certificates).
