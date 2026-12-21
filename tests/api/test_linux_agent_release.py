"""Linux agent offered by the server: install.sh checks its files against /linux/latest - the agent, its unit and the
uninstaller it puts next to the agent."""
import hashlib
import os

import requests

API_URL = os.getenv("API_URL", "http://localhost:8080")
BASE = f"{API_URL}/api/v1/agent/releases/linux"


def _sha256(url: str) -> str:
    r = requests.get(url, timeout=10)
    assert r.status_code == 200, r.text
    return hashlib.sha256(r.content).hexdigest()


def test_latest_lists_checksums_of_agent_and_service():
    r = requests.get(f"{BASE}/latest", timeout=10)
    assert r.status_code == 200, r.text
    release = r.json()
    assert release["sha256"] == _sha256(f"{BASE}/agent.sh")
    # install.sh refuses to install without it ("SHA256 check of octofleet-agent.service ... failed")
    assert release.get("service_sha256") == _sha256(f"{BASE}/octofleet-agent.service")


def test_the_uninstaller_is_served_and_listed_with_its_checksum():
    # admins had to copy uninstall.sh from the repository: the server answered 404
    release = requests.get(f"{BASE}/latest", timeout=10).json()
    assert release.get("uninstall_url", "").endswith("/api/v1/agent/releases/linux/uninstall.sh")
    assert release.get("uninstall_sha256") == _sha256(f"{BASE}/uninstall.sh")
    assert requests.get(f"{BASE}/no-such-file.sh", timeout=10).status_code == 404
