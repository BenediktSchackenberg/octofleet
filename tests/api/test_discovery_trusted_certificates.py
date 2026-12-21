"""Settings -> Discovery -> Active Directory -> Trusted certificates: the CA certificates the domain controllers'
LDAPS certificates chain to (an internal CA), or a DC's own self-signed certificate (no CA), pinned. A certificate
is added from PEM text, listed with its kind, subject, DNS names, expiry and fingerprint (never its PEM), and
removed; a server certificate from a CA, an expired one and text that is no certificate are refused with the
reason."""
import json
import os
from pathlib import Path

import pytest
import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
API_KEY = os.getenv("INVENTORY_API_KEY")
TOKEN = os.getenv("TEST_ADMIN_TOKEN", "")
HEADERS = {"X-API-Key": API_KEY or "", "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}
BASE = f"{API_URL}/api/v1/discovery/trusted-certificates"
CERTS = json.loads((Path(__file__).parent / "fixtures" / "discovery_certificates.json").read_text())
TEST_CA = "O=Example,CN=Example API Test CA"


def listed():
    r = requests.get(BASE, headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()["certificates"]


@pytest.fixture
def no_test_certificates():
    def remove():
        for cert in listed():
            if cert["subject"].startswith("O=Example,") or cert["subject"].endswith(".example.com"):
                requests.delete(f"{BASE}/{cert['id']}", headers=HEADERS, timeout=10)
    remove()
    yield
    remove()


def test_add_list_and_remove_a_trusted_ca(no_test_certificates):
    r = requests.post(BASE, headers=HEADERS, timeout=10, json={"pem": CERTS["ca"]})
    assert r.status_code == 201, r.text
    added = r.json()["added"]
    assert [a["subject"] for a in added] == [TEST_CA]
    assert added[0]["notAfter"].startswith("2046-")
    cert = next(c for c in listed() if c["id"] == added[0]["id"])
    assert cert["issuer"] == cert["subject"] and len(cert["fingerprint"]) == 64 and cert["createdBy"]
    assert cert["kind"] == "ca" and cert["expiring"] is False
    assert "pem" not in cert

    # the same certificate again is already trusted, not a second row
    again = requests.post(BASE, headers=HEADERS, timeout=10, json={"pem": CERTS["ca"]})
    assert again.status_code == 201 and again.json() == {"added": [], "alreadyTrusted": 1}
    assert sum(c["subject"] == TEST_CA for c in listed()) == 1

    r = requests.delete(f"{BASE}/{cert['id']}", headers=HEADERS, timeout=10)
    assert r.status_code == 200, r.text
    assert all(c["id"] != cert["id"] for c in listed())
    assert requests.delete(f"{BASE}/{cert['id']}", headers=HEADERS, timeout=10).status_code == 404


def test_a_self_signed_dc_certificate_is_pinned(no_test_certificates):
    r = requests.post(BASE, headers=HEADERS, timeout=10, json={"pem": CERTS["self_signed"]})
    assert r.status_code == 201, r.text
    (cert,) = r.json()["added"]
    assert cert["kind"] == "server" and cert["subject"] == cert["issuer"] == "CN=dc02.example.com"
    assert cert["names"] == ["dc02.example.com", "DC02"] and cert["notAfter"].startswith("2046-")
    assert len(cert["fingerprint"]) == 64


@pytest.mark.parametrize("pem, reason", [
    (CERTS["server"], "Not a CA and not self-signed: O=Example,CN=dc01.example.com"),
    (CERTS["expired"], "Expired on"),
    (CERTS["self_signed_expired"], "Expired on 2026-01-01: CN=dc03.example.com"),
    ("dc01.example.com", "No certificate found"),
])
def test_unusable_certificates_are_refused(pem, reason):
    r = requests.post(BASE, headers=HEADERS, timeout=10, json={"pem": pem})
    assert r.status_code == 400, r.text
    assert reason in r.json()["detail"]


def test_trusted_certificates_need_settings_write():
    r = requests.post(BASE, timeout=10, json={"pem": CERTS["ca"]},
                      headers={"X-API-Key": API_KEY or "", "Content-Type": "application/json"})
    assert r.status_code in (401, 403), r.text
