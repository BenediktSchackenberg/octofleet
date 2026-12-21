"""Writes the test PKI for the Samba AD integration test into <dir>: a test CA (ca.pem) and the DC's LDAPS
certificate it signed for dc1.example.test (dc.pem, dc.key). Made per run; nothing is kept."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

out = Path(sys.argv[1])
now = datetime.now(timezone.utc)
ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ca_name = x509.Name([x509.NameAttribute(NameOID.DOMAIN_COMPONENT, "test"),
                     x509.NameAttribute(NameOID.DOMAIN_COMPONENT, "example"),
                     x509.NameAttribute(NameOID.COMMON_NAME, "Example Test CA")])
ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
      .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(hours=1))
      .not_valid_after(now + timedelta(days=2))
      .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
      .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True)
      .sign(ca_key, hashes.SHA256()))
dc_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
dc = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "dc1.example.test")]))
      .issuer_name(ca_name).public_key(dc_key.public_key()).serial_number(x509.random_serial_number())
      .not_valid_before(now - timedelta(hours=1)).not_valid_after(now + timedelta(days=1))
      .add_extension(x509.SubjectAlternativeName([x509.DNSName("dc1.example.test"), x509.DNSName("dc1")]),
                     critical=False)
      .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
      .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
      .sign(ca_key, hashes.SHA256()))
(out / "ca.pem").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
(out / "dc.pem").write_bytes(dc.public_bytes(serialization.Encoding.PEM))
(out / "dc.key").write_bytes(dc_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
for path in out.iterdir():
    path.chmod(0o644)
