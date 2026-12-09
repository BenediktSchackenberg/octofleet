"""SQL Server assignment creation, API shape and credential redaction."""

import os
import uuid

import requests


API = os.getenv("API_URL", "http://localhost:8080") + "/api/v1"
HEADERS = {"Authorization": f"Bearer {os.getenv('TEST_ADMIN_TOKEN', '')}",
           "Content-Type": "application/json"}


def call(method, path, *, expected=200, **kwargs):
    response = requests.request(method, API + path, headers=HEADERS, timeout=15, **kwargs)
    assert response.status_code == expected, response.text
    return response


def test_assignment_and_profile_contract_without_credential_exposure():
    tag = uuid.uuid4().hex[:8]
    profile = call("POST", "/mssql/configs", json={
        "name": f"SQL profile {tag}", "edition": "developer", "version": "2022",
        "diskConfigs": [{"purpose": "data", "diskNumber": 1, "driveLetter": "D", "folder": "Data"}],
    }).json()["id"]
    group = call("POST", "/groups", json={"name": f"sql-group-{tag}"}).json()["group"]["id"]
    assignment = None
    password = f"Only-for-this-test-{tag}!"
    try:
        created = call("POST", "/mssql/assignments", json={
            "configId": profile, "groupId": group, "saPassword": password,
        })
        assignment = created.json()["id"]
        assert password not in created.text
        assert "encrypted" not in created.text

        configs = call("GET", "/mssql/configs").json()["configs"]
        saved = next(config for config in configs if config["id"] == profile)
        assert saved["diskConfigs"][0]["driveLetter"] == "D"
        assert saved["diskConfigs"][0]["folder"] == "Data"
        assert "password" not in str(saved).lower()
        assert call("GET", f"/mssql/configs/{profile}").json()["diskConfigs"] == saved["diskConfigs"]

        listed = call("GET", "/mssql/assignments")
        assert password not in listed.text
        assert "sa_password_encrypted" not in listed.text
        assert "license_key_encrypted" not in listed.text
        item = next(row for row in listed.json()["assignments"] if row["id"] == assignment)
        assert item["configName"] == f"SQL profile {tag}"
        assert item["groupName"] == f"sql-group-{tag}"
        assert item["memberCount"] == 0

        detail = call("GET", f"/mssql/assignments/{assignment}")
        assert detail.json()["summary"]["total"] == 0
        assert password not in detail.text

        call("POST", "/mssql/assignments", expected=409, json={
            "configId": profile, "groupId": group, "saPassword": password,
        })
        call("POST", "/mssql/assignments", expected=422, json={
            "configId": "not-a-uuid", "groupId": group, "saPassword": password,
        })
    finally:
        if assignment:
            call("DELETE", f"/mssql/assignments/{assignment}")
        call("DELETE", f"/mssql/configs/{profile}")
        call("DELETE", f"/groups/{group}")
