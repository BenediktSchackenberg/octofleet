# Fingerprinting

[Discovery](README.md) › Fingerprinting

With fingerprinting, a [subnet probe](subnet-probe.md) also asks other ports and reads what answers. This finds devices without SSH, such as printers, and helps to [recognize their kind](classification.md). It is off by default.

> [!IMPORTANT]
> This is a port scan of every address in the subnet. Give your security team the source address of the Octofleet server (behind NAT, the NAT address), the ports, the subnets and the speed. Leave out medical and industrial (OT) devices and old printers.

## Turn it on

1. Open **Settings → Discovery → Active subnet probe → Fingerprinting**.
2. Turn on **Fingerprint probed subnets** and check the ports and the speed.
3. Optional: add an [SNMP account](#snmp-account).
4. [Start a probe](subnet-probe.md#probe-a-subnet) as usual.

| Setting | Default | Meaning |
|---|---|---|
| **Ports** | See below | Up to 32 ports, for example `443` or `443/tcp`. The only UDP port is 623. |
| **Connections per second** | 50 | 1 to 1000, for all addresses together. A /24 with the default ports takes about a minute. |
| **Read the TLS certificate** | on | Read the certificate on port 443 |
| **GET / and /redfish/v1** | on | Read the web page and the Redfish information |

## What is asked

| Method | Port | What is read |
|---|---|---|
| Port check | TCP 9100, 631, 515, 443, 80, 445, 3389, 902, 8006, 2049 (default) | Open, closed or filtered |
| IPMI ping | UDP 623 (default) | Whether a server management board (BMC) answers and speaks IPMI |
| TLS certificate | TCP 443 | Subject, issuer, host names, expiry. The certificate is not checked. |
| Web page | TCP 80, 443 | Page title and `Server` header of `/`. Redirects are not followed. |
| Redfish | TCP 443 | Vendor and product from `/redfish/v1`, readable without a login |
| SNMP | UDP 161 | sysDescr, sysObjectID and sysName. Only with an SNMP account. |

Fingerprinting never logs in, tries passwords, follows links or writes anything. It sends at most one request per method and address.

## SNMP account

You need an account with read-only access to the *system* group:

| Version | Data |
|---|---|
| v2c | Community |
| v3 | User and authentication password (SHA-1 or SHA-256), optionally a privacy password (AES-128) |

It is stored encrypted with [the discovery key](operations.md#the-discovery-key) (`OCTOFLEET_DISCOVERY_KEY`) and never shown again. Without an account, SNMP is not asked.

## Read the result

A device shows its open ports, one line per method that answered (for example *IPMI: a BMC answered the presence ping*) and one line per method that failed. **Status** shows an error only if a method failed on every address where it was tried, for example *SNMP: failed on all 30 addresses*.

| Method | Message | Cause and fix |
|---|---|---|
| SNMP | *no answer on 161/udp within 2 s (2 tries)* | No SNMP, a firewall or a wrong community. Check the community and that the device allows the address of the Octofleet server. |
| SNMP | *unknown user name*, *wrong digest (authentication password)*, *decryption error (privacy password)* | The SNMPv3 account does not match the device. Correct the user, the protocol or the password. |
| SNMP | *the SNMP account cannot be decrypted with the configured OCTOFLEET_DISCOVERY_KEY* | The key was changed. Enter the account again. |
| TLS certificate | *handshake failed* | Port 443 does not use TLS, or only old versions. Nothing to do. |
| Redfish | *HTTP 404*, *not a Redfish service root* | The device has no Redfish. Nothing to do. |
| Web page | *timeout*, *ConnectError* | The port is open but does not answer HTTP. Nothing to do. |

## Turn it off

Turn off **Fingerprint probed subnets**. The next probes only ask SSH and WinRM. Remove the SNMP account, also on the devices if you created it only for Octofleet.
