"""Trust and error texts for the LDAPS connections of AD discovery.

Domain controllers usually have certificates from an internal CA (AD CS), which the backend's public CA list
does not contain. An administrator adds the CA certificates they chain to under Settings -> Discovery -> Active
Directory -> Trusted certificates - or, in a domain without a CA, each DC's self-signed certificate, pinned as
that DC's trust anchor (stored in discovery_trusted_certificates: public certificates, no secrets). Every LDAPS
connection trusts them in addition to the system CA list, and still checks the host name against the
certificate's subject alternative names.

A failed connection is described by what failed - DNS, the port, the TLS handshake, the certificate (with its
issuer or names), the bind, the base DN - never by the raw exception text, which can carry a bind identity."""

import os
import random
import re
import socket
import ssl
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization

MAX_PEM_BYTES = 64 * 1024
MAX_CERTIFICATES = 20

# OpenSSL's X509_V_ERR_* codes in ssl.SSLCertVerificationError.verify_code
CERT_HAS_EXPIRED = 10
HOSTNAME_MISMATCH = 62
IP_ADDRESS_MISMATCH = 64  # the server was reached by an IP address its certificate does not carry
# AD's reason in a failed bind's message ("AcceptSecurityContext error, data 52e")
AD_BIND_REASONS = {
    "525": "the account does not exist",
    "52e": "invalid credentials",
    "530": "the account may not log on at this time",
    "531": "the account may not log on from this computer",
    "532": "the password has expired",
    "533": "the account is disabled",
    "701": "the account has expired",
    "773": "the password must be changed",
    "775": "the account is locked out",
}


class DiscoveryConnectionError(Exception):
    """A connection failure whose message is safe to show and store: no secret, no bind identity."""


EXPIRY_WARNING_DAYS = 30  # a trusted certificate that expires within this is shown amber and raises an alert once


def is_self_signed(certificate: x509.Certificate) -> bool:
    """Issued by itself: the issuer is the subject and its own key verifies the signature."""
    if certificate.issuer != certificate.subject:
        return False
    try:
        certificate.verify_directly_issued_by(certificate)
        return True
    except (ValueError, TypeError, InvalidSignature):
        return False


def dns_names(certificate: x509.Certificate) -> list[str]:
    try:
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    except x509.ExtensionNotFound:
        return []
    return [str(name) for name in san.get_values_for_type(x509.DNSName)]


def certificate_kind(certificate: x509.Certificate) -> str:
    """'ca': a CA the DCs' certificates chain to. 'server': a DC's own self-signed certificate, pinned as its trust
    anchor (a domain without a CA). Anything else is refused with what to add instead."""
    subject = certificate.subject.rfc4514_string() or "(no subject)"
    if is_ca(certificate):
        return "ca"
    if not is_self_signed(certificate):
        raise ValueError(f"Not a CA and not self-signed: {subject} (issued by {certificate.issuer.rfc4514_string()}) "
                         "- add the CA that issued it instead")
    if not dns_names(certificate):
        raise ValueError(f"The self-signed certificate {subject} names no host (no DNS subject alternative name): "
                         "the host name cannot be checked against it - create it with -DnsName")
    return "server"


def parse_certificates(pem: str) -> list[x509.Certificate]:
    """The certificates in a PEM text - CAs, or DCs' self-signed certificates; ValueError with a message for the
    admin if one is not usable (no PEM, not readable, a server certificate from a CA, no host name, expired)."""
    if len(pem.encode("utf-8")) > MAX_PEM_BYTES:
        raise ValueError(f"The PEM text is larger than {MAX_PEM_BYTES // 1024} KiB")
    if "-----BEGIN CERTIFICATE-----" not in pem:
        raise ValueError("No certificate found: paste the certificate in PEM format (-----BEGIN CERTIFICATE-----)")
    try:
        certificates = x509.load_pem_x509_certificates(pem.encode("utf-8"))
    except ValueError:
        raise ValueError("The certificate cannot be read: paste it in PEM format (Base-64 encoded X.509)") from None
    if len(certificates) > MAX_CERTIFICATES:
        raise ValueError(f"At most {MAX_CERTIFICATES} certificates at a time")
    now = datetime.now(timezone.utc)
    for certificate in certificates:
        subject = certificate.subject.rfc4514_string() or "(no subject)"
        certificate_kind(certificate)
        if certificate.not_valid_after_utc < now:
            raise ValueError(f"Expired on {certificate.not_valid_after_utc.date().isoformat()}: {subject}")
    return certificates


def is_ca(certificate: x509.Certificate) -> bool:
    try:
        return certificate.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    except x509.ExtensionNotFound:
        return False


def describe(certificate: x509.Certificate) -> dict:
    """What the page shows of a trusted certificate (and the PEM the connections use)."""
    return {
        "kind": certificate_kind(certificate),
        "subject": certificate.subject.rfc4514_string(),
        "issuer": certificate.issuer.rfc4514_string(),
        "names": dns_names(certificate),
        "not_after": certificate.not_valid_after_utc,
        "fingerprint": certificate.fingerprint(hashes.SHA256()).hex(),
        "pem": certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"),
    }


def expiring(not_after: datetime, now: datetime | None = None) -> bool:
    return not_after - (now or datetime.now(timezone.utc)) <= timedelta(days=EXPIRY_WARNING_DAYS)


def system_ca_file() -> str | None:
    """The CA list the backend trusts anyway (the image's ca-certificates)."""
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile, "/etc/ssl/certs/ca-certificates.crt"):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def ssl_context(trusted_pem: str | None) -> ssl.SSLContext:
    """The system CA list plus the trusted certificates, host names checked."""
    context = ssl.create_default_context()
    if trusted_pem:
        context.load_verify_locations(cadata=trusted_pem)
    return context


def ldap_tls(trusted_pem: str | None):
    """ldap3's TLS settings: both CA lists. ldap3 loads only the CA locations it is given (no default list
    then), so the system list is passed as a file next to the trusted certificates."""
    import ldap3
    return ldap3.Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=system_ca_file(), ca_certs_data=trusted_pem or None)


def peer_certificate(host: str, port: int, timeout: float = 10) -> x509.Certificate | None:
    """The certificate a server presents, read without checking it - only to name its issuer or names in an
    error message."""
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), timeout=timeout) as sock, \
                context.wrap_socket(sock, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    except (OSError, ssl.SSLError):
        return None
    return x509.load_der_x509_certificate(der) if der else None


def certificate_names(certificate: x509.Certificate) -> list[str]:
    try:
        san = certificate.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        names = [str(name) for name in san.get_values_for_type(x509.DNSName)]
        names += [str(address) for address in san.get_values_for_type(x509.IPAddress)]
    except x509.ExtensionNotFound:
        names = []
    if not names:
        names = [attribute.value for attribute in certificate.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)]
    return [str(name) for name in names]


# the way without a CA, named wherever a DC has no LDAPS certificate; the UI links it to the docs section (c)
NO_CA_HINT = "create a self-signed certificate on the DC and pin it under Trusted certificates"


def diagnose_tls(host: str, port: int, trusted_pem: str | None, service: str = "LDAPS",
                 timeout: float = 10) -> str | None:
    """What fails when connecting to host:port with TLS, in words; None when the handshake and the certificate
    are fine (then the failure was later, e.g. the bind)."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except socket.gaierror:
        return f"{host} cannot be resolved (DNS)"
    except OSError:
        return f"{service} port {port} not reachable on {host}"
    context = ssl_context(trusted_pem)
    try:
        with sock, context.wrap_socket(sock, server_hostname=host):
            return None
    except ssl.SSLCertVerificationError as error:
        certificate = peer_certificate(host, port, timeout)
        if error.verify_code in (HOSTNAME_MISMATCH, IP_ADDRESS_MISMATCH):
            names = ", ".join(certificate_names(certificate)[:5]) if certificate else "-"
            return f"host name does not match the certificate ({host}; the certificate is for {names})"
        if error.verify_code == CERT_HAS_EXPIRED:
            return f"certificate expired on {certificate.not_valid_after_utc.date().isoformat()}" if certificate \
                else "certificate expired"
        issuer = certificate.issuer.rfc4514_string() if certificate else "-"
        if certificate and is_self_signed(certificate):
            return (f"certificate not trusted (self-signed: {issuer}) - paste this DC's certificate under Trusted "
                    "certificates")
        return (f"certificate not trusted (issuer: {issuer}) - add the CA that issued it under Trusted "
                "certificates")
    except (ConnectionResetError, ssl.SSLEOFError, ssl.SSLZeroReturnError):
        if service != "LDAPS":
            return f"{host}:{port} closed the TLS handshake - the server has no certificate for {service}"
        return (f"{host}:{port} closed the TLS handshake - the server has no certificate for LDAPS "
                f"(a domain controller needs one from a Domain Controller or Kerberos Authentication template of "
                f"AD CS, or, without a CA, {NO_CA_HINT})")
    except TimeoutError:
        return f"TLS handshake with {host}:{port} timed out"
    except ssl.SSLError as error:
        return f"TLS handshake with {host}:{port} failed ({error.reason or 'SSL error'})"
    except OSError:
        return f"{service} connection to {host}:{port} failed"


DOMAIN_NAME = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{1,63}$", re.IGNORECASE)


def srv_order(records: list[tuple[int, int, str]], rng: random.Random | None = None) -> list[str]:
    """SRV targets in the order to try them (RFC 2782): lowest priority first; within a priority a weighted random
    order, so the load spreads over the DCs as with Windows clients."""
    rng = rng or random.Random()
    ordered: list[str] = []
    for priority in sorted({priority for priority, _, _ in records}):
        group = [(weight, target) for p, weight, target in records if p == priority]
        while group:
            total = sum(weight for weight, _ in group)
            pick = rng.uniform(0, total) if total else 0
            index = 0
            if total:
                running = 0
                for index, (weight, _) in enumerate(group):
                    running += weight
                    if running >= pick:
                        break
            else:
                index = rng.randrange(len(group))
            ordered.append(group.pop(index)[1])
    return list(dict.fromkeys(ordered))


def domain_controllers(domain: str, timeout: float = 5.0) -> list[str]:
    """The domain controllers of an AD domain from DNS, as Windows and ConfigMgr's AD discovery find them:
    the SRV records _ldap._tcp.dc._msdcs.<domain>, in the order to try them."""
    import dns.exception
    import dns.resolver
    name = f"_ldap._tcp.dc._msdcs.{domain}"
    try:
        answer = dns.resolver.resolve(name, "SRV", lifetime=timeout)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        raise DiscoveryConnectionError(f"no domain controllers found in DNS for {domain} ({name})") from None
    except dns.exception.Timeout:
        raise DiscoveryConnectionError(f"DNS lookup of {name} timed out") from None
    except dns.exception.DNSException:
        raise DiscoveryConnectionError(f"DNS lookup of {name} failed") from None
    records = [(record.priority, record.weight, str(record.target).rstrip(".")) for record in answer
               if str(record.target) not in (".", "")]
    if not records:
        raise DiscoveryConnectionError(f"no domain controllers found in DNS for {domain} ({name})")
    return srv_order(records)


def bind_failure(text: str) -> str:
    """A failed bind in words, from the result code name and AD's data code - nothing else of the message."""
    reason = re.search(r"data ([0-9a-f]{3})\b", text, re.IGNORECASE)
    if reason and reason.group(1).lower() in AD_BIND_REASONS:
        return f"bind failed: {AD_BIND_REASONS[reason.group(1).lower()]}"
    if "strongerauthrequired" in text.lower():
        return "bind failed: the domain controller requires a stronger authentication (signing or channel binding)"
    return "bind failed: invalid credentials"


def ldap_error_message(error: Exception, host: str, port: int, trusted_pem: str | None) -> str:
    """A failed LDAPS connection, bind or search in words (the Preview's and account Test's answer, the source's
    last error)."""
    from ldap3.core import exceptions as ldap_errors
    if isinstance(error, DiscoveryConnectionError):
        return str(error)
    if type(error).__name__ == "HTTPException":  # no OCTOFLEET_DISCOVERY_KEY: the server's own message
        return str(getattr(error, "detail", "")) or "AD connection failed"
    if isinstance(error, ValueError) and "user@domain" in str(error):
        return str(error)
    if isinstance(error, ldap_errors.LDAPInvalidFilterError):
        return "invalid LDAP filter"
    if isinstance(error, (ldap_errors.LDAPInvalidCredentialsResult, ldap_errors.LDAPBindError)):
        return bind_failure(str(error))
    if isinstance(error, ldap_errors.LDAPStrongerAuthRequiredResult):
        return bind_failure("strongerAuthRequired")
    if isinstance(error, ldap_errors.LDAPNoSuchObjectResult):
        return "base DN not found"
    if isinstance(error, ldap_errors.LDAPInsufficientAccessRightsResult):
        return "the account may not read this base DN"
    if isinstance(error, ldap_errors.LDAPOperationResult):
        return f"LDAP search failed ({getattr(error, 'description', None) or 'error'})"
    if isinstance(error, (ldap_errors.LDAPCommunicationError, ldap_errors.LDAPCertificateError,
                          ldap_errors.LDAPSSLConfigurationError, ssl.SSLError, OSError)):
        return diagnose_tls(host, port, trusted_pem) or f"LDAPS connection to {host}:{port} failed"
    return f"AD connection failed ({type(error).__name__})"
