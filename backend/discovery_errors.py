"""Error texts for the LDAPS connections of AD discovery.

A failed connection is described by what failed - DNS, the port, the TLS handshake, the certificate (with its
issuer or names), the bind, the base DN - never by the raw exception text, which can carry a bind identity.
The DC's certificate must chain to the backend's system CA list (the image's public CAs); a certificate from an
internal CA is reported as not trusted."""

import re
import socket
import ssl

from cryptography import x509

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


def diagnose_tls(host: str, port: int, service: str = "LDAPS", timeout: float = 10) -> str | None:
    """What fails when connecting to host:port with TLS, in words; None when the handshake and the certificate
    are fine (then the failure was later, e.g. the bind)."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except socket.gaierror:
        return f"{host} cannot be resolved (DNS)"
    except OSError:
        return f"{service} port {port} not reachable on {host}"
    context = ssl.create_default_context()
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
        return (f"certificate not trusted (issuer: {issuer}) - the DC's certificate must chain to a public CA; "
                "certificates from an internal CA are not supported yet")
    except (ConnectionResetError, ssl.SSLEOFError, ssl.SSLZeroReturnError):
        return (f"{host}:{port} closed the TLS handshake - the server has no certificate for {service} "
                "(a domain controller needs one from a Domain Controller or Kerberos Authentication template)")
    except TimeoutError:
        return f"TLS handshake with {host}:{port} timed out"
    except ssl.SSLError as error:
        return f"TLS handshake with {host}:{port} failed ({error.reason or 'SSL error'})"
    except OSError:
        return f"{service} connection to {host}:{port} failed"


def bind_failure(text: str) -> str:
    """A failed bind in words, from the result code name and AD's data code - nothing else of the message."""
    reason = re.search(r"data ([0-9a-f]{3})\b", text, re.IGNORECASE)
    if reason and reason.group(1).lower() in AD_BIND_REASONS:
        return f"bind failed: {AD_BIND_REASONS[reason.group(1).lower()]}"
    if "strongerauthrequired" in text.lower():
        return "bind failed: the domain controller requires a stronger authentication (signing or channel binding)"
    return "bind failed: invalid credentials"


def ldap_error_message(error: Exception, host: str, port: int) -> str:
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
        return diagnose_tls(host, port) or f"LDAPS connection to {host}:{port} failed"
    return f"AD connection failed ({type(error).__name__})"
