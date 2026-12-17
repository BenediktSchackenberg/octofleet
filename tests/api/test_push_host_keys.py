"""Trusted host keys over the API: one paged list of every trust decision, searched on the server (host, IPv6 address
in any notation, fingerprint, user), filtered by source; Forget and Revoke for one or many, audited; a viewer may
read the list but not change it."""
import base64
import os
import struct
import uuid

import pytest
import requests

API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
ADMIN = {"X-API-Key": os.getenv("INVENTORY_API_KEY") or "", "Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}"}


def ed25519_line() -> str:
    """A public key in the OpenSSH wire format (32 random bytes: never a private key)"""
    blob = b"".join(struct.pack(">I", len(part)) + part for part in (b"ssh-ed25519", os.urandom(32)))
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


@pytest.fixture
def imported():
    tag = uuid.uuid4().hex[:8]
    hosts = [f"srv-{tag}-{n:03}.example.com" for n in range(60)] + [f"2001:db8:{int(tag[:4], 16) or 1:x}::7"]
    text = "\n".join(f"{host} {ed25519_line()}" for host in hosts)
    r = requests.post(f"{API}/client-push/known-hosts", headers=ADMIN, json={"text": text}, timeout=30)
    assert r.status_code == 200 and r.json()["added"]["host"] == len(hosts), r.text
    yield tag, hosts
    left = requests.get(f"{API}/client-push/host-keys", headers=ADMIN, params={"search": tag, "limit": 200}, timeout=10).json()["rows"]
    left += requests.get(f"{API}/client-push/host-keys", headers=ADMIN, params={"search": hosts[-1], "limit": 200}, timeout=10).json()["rows"]
    keys = [row["key"] for row in left]
    if keys:
        requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": keys}, timeout=10)


def listing(**params):
    r = requests.get(f"{API}/client-push/host-keys", headers=ADMIN, params=params, timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def test_paging_search_and_filters(imported):
    tag, hosts = imported
    first = listing(search=tag, sort="host", limit=50)
    second = listing(search=tag, sort="host", limit=50, offset=50)
    assert first["total"] == second["total"] == 60
    assert [row["aliases"] for row in first["rows"] + second["rows"]] == [[host] for host in sorted(hosts[:60])]
    assert {row["source"] for row in first["rows"]} == {"imported"}
    assert first["rows"][0]["fingerprint"].startswith("SHA256:")
    # an IPv6 address in another notation finds the stored compressed form
    ipv6 = listing(search=hosts[-1].upper().replace("::", ":0:0:0:0:"))
    assert [row["aliases"] for row in ipv6["rows"]] == [[hosts[-1]]]
    by_fingerprint = listing(search=first["rows"][0]["fingerprint"][7:30])
    assert [row["aliases"] for row in by_fingerprint["rows"]] == [first["rows"][0]["aliases"]]
    assert listing(search=tag, source="revoked")["total"] == 0
    assert listing(search=tag, key_type="ssh-rsa")["total"] == 0
    bad = requests.get(f"{API}/client-push/host-keys", headers=ADMIN, params={"source": "other"}, timeout=10)
    assert bad.status_code == 400
    summary = requests.get(f"{API}/client-push/host-keys/summary", headers=ADMIN, timeout=10).json()
    assert summary["counts"]["imported"] >= 61 and summary["mismatchDays"] == 7


def test_forget_and_revoke_one_or_many(imported):
    tag, hosts = imported
    rows = listing(search=tag, sort="host", limit=3)["rows"]
    forgotten = requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": [r["key"] for r in rows[:2]]}, timeout=10)
    assert forgotten.status_code == 200 and forgotten.json() == {"forgotten": 2}
    assert listing(search=tag)["total"] == 58
    revoked = requests.post(f"{API}/client-push/host-keys/revoke", headers=ADMIN, json={"keys": [rows[2]["key"]]}, timeout=10)
    assert revoked.status_code == 200 and revoked.json() == {"revoked": 1}
    # the revoked entry keeps the host it was trusted for and who imported it - found by that host, matching none
    assert listing(search=tag)["total"] == 58 and listing(search=tag, source="revoked")["total"] == 1
    entry = listing(search=rows[2]["fingerprint"], source="revoked")["rows"]
    assert [(r["aliases"], r["by"]) for r in entry] == [(["*"], entry[0]["by"])] and entry[0]["by"]
    assert entry[0]["former"]["hosts"] == rows[2]["aliases"]
    assert [(w["source"], bool(w["by"])) for w in entry[0]["former"]["trustedBy"]] == [("imported", True)]
    audit = requests.get(f"{API}/audit", headers=ADMIN, params={"resource_type": "client_push_host_key", "limit": 20}, timeout=10)
    assert audit.status_code == 200, audit.text
    actions = {(e["action"], rows[2]["fingerprint"] in str(e["details"])) for e in audit.json()["entries"]}
    assert ("client_push.revoke_host_key", True) in actions and ("client_push.forget_host_key", False) in actions
    requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": [entry[0]["key"]]}, timeout=10)
    bad = requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": ["nothing:1"]}, timeout=10)
    assert bad.status_code == 400


def test_one_entry_per_key_and_host():
    """Two lines naming one host (by name and address, and by the address alone) are one entry with both aliases; the
    same key under another name (a cloned VM) is an entry of its own. Forget removes the whole entry."""
    tag, key = uuid.uuid4().hex[:8], ed25519_line()
    address = f"2001:db8:{int(tag[:4], 16) or 1:x}::96"
    text = f"srv-{tag}-a.example.com,{address} {key}\n{address} {key}\nsrv-{tag}-b.example.com {key}\n"
    r = requests.post(f"{API}/client-push/known-hosts", headers=ADMIN, json={"text": text}, timeout=30)
    assert r.status_code == 200 and r.json()["added"]["host"] == 3, r.text
    rows = listing(search=tag, sort="host")["rows"]
    try:
        assert [row["aliases"] for row in rows] == [[f"srv-{tag}-a.example.com", address], [f"srv-{tag}-b.example.com"]]
        assert [len(row["decisions"]) for row in rows] == [2, 1]
        fingerprint = rows[0]["fingerprint"]
        assert {row["key"] for row in listing(search=fingerprint)["rows"]} == {row["key"] for row in rows}
        forgotten = requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": [rows[0]["key"]]}, timeout=10)
        assert forgotten.json() == {"forgotten": 1}
        assert [row["aliases"] for row in listing(search=fingerprint)["rows"]] == [[f"srv-{tag}-b.example.com"]]
    finally:
        left = [row["key"] for row in listing(search=tag)["rows"]]
        if left:
            requests.post(f"{API}/client-push/host-keys/forget", headers=ADMIN, json={"keys": left}, timeout=10)


def test_a_viewer_reads_but_does_not_change():
    name, password = f"keys-viewer-{uuid.uuid4().hex[:8]}", f"Keys-{uuid.uuid4().hex[:10]}9!"
    r = requests.post(f"{API}/users", headers=ADMIN, json={"username": name, "password": password}, timeout=10)
    assert r.status_code in (200, 201), r.text
    user_id = r.json()["id"]
    try:
        assert requests.post(f"{API}/users/{user_id}/roles/viewer", headers=ADMIN, timeout=10).status_code == 200
        token = requests.post(f"{API}/auth/login", json={"username": name, "password": password}, timeout=10).json()["access_token"]
        viewer = {"X-API-Key": ADMIN["X-API-Key"], "Authorization": f"Bearer {token}"}
        assert requests.get(f"{API}/client-push/host-keys", headers=viewer, timeout=10).status_code == 200
        for action in ("forget", "revoke"):
            refused = requests.post(f"{API}/client-push/host-keys/{action}", headers=viewer,
                                    json={"keys": [f"group:{uuid.uuid4()}"]}, timeout=10)
            assert refused.status_code == 403, (action, refused.text)
    finally:
        requests.delete(f"{API}/users/{user_id}", headers=ADMIN, timeout=10)
