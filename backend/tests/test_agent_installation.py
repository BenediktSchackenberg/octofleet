"""agent_installation.normalize: the agent's report kept with known keys, values and lengths only."""
import agent_installation as ai

CODE = "{ACE97BAD-499A-4AEC-9057-CCAC812CE31E}"


def test_msi_with_deployments():
    out = ai.normalize({
        "method": "msi", "productCode": CODE, "msiVersion": "0.9.4",
        "deployedBy": [
            {"kind": "gpoSoftwareInstallation", "name": "Agent", "gpo": "Agents", "comesBack": True},
            {"kind": "gppScheduledTask", "name": "Install once", "gpo": "{AAA}", "applyOnce": True, "comesBack": False},
            {"kind": "somethingElse", "name": "dropped"},
            "not a dict",
        ],
        "evidence": ["Windows Installer has the agent MSI", 5, ""],
        "errors": [],
    })
    assert out["method"] == "msi" and out["productCode"] == CODE and out["msiVersion"] == "0.9.4"
    assert [d["kind"] for d in out["deployedBy"]] == ["gpoSoftwareInstallation", "gppScheduledTask"]
    assert out["deployedBy"][1] == {"kind": "gppScheduledTask", "name": "Install once", "gpo": "{AAA}", "applyOnce": True, "comesBack": False}
    assert out["evidence"] == ["Windows Installer has the agent MSI"]
    assert [d["name"] for d in ai.reinstalls(out)] == ["Agent"]


def test_unknown_values_are_not_kept():
    out = ai.normalize({"method": "exe", "productCode": "not-a-guid", "msiVersion": "0.9.4; rm -rf",
                        "deployedBy": [{"kind": "intune", "name": "x" * 1000, "comesBack": "yes"}]})
    assert out["method"] == "unknown" and out["productCode"] is None and out["msiVersion"] is None
    assert len(out["deployedBy"][0]["name"]) == ai.MAX_TEXT and out["deployedBy"][0]["comesBack"] is None


def test_bounds_and_missing_report():
    many = [{"kind": "gppFile", "name": str(i)} for i in range(100)]
    assert len(ai.normalize({"method": "script", "deployedBy": many})["deployedBy"]) == ai.MAX_DEPLOYMENTS
    assert len(ai.normalize({"method": "script", "evidence": ["e"] * 50})["evidence"]) == ai.MAX_LINES
    assert ai.normalize(None) is None and ai.normalize("msi") is None
    assert ai.reinstalls(None) == []


def test_malformed_collections_do_not_reject_inventory():
    out = ai.normalize({"method": "script", "deployedBy": 42, "evidence": "not a list", "errors": {"x": 1}})
    assert out["deployedBy"] == []
    assert out["evidence"] == []
    assert out["errors"] == []


def test_self_update_known_values_only():
    raw = {"method": "msi", "selfUpdate": {"mode": "msi", "offReason": None, "version": "0.9.101", "result": "succeeded",
                                           "at": "2026-12-06T12:31:00Z", "message": None, "extra": "dropped"}}
    assert ai.normalize(raw)["selfUpdate"] == {"mode": "msi", "offReason": None, "version": "0.9.101", "result": "succeeded",
                                              "at": "2026-12-06T12:31:00+00:00", "message": None}
    bad = ai.normalize({"method": "msi", "selfUpdate": {"mode": "off", "version": "x", "result": "done", "at": "soon", "message": 5}})
    assert bad["selfUpdate"] == {"mode": "off", "offReason": None, "version": None, "result": None, "at": None, "message": None}
    assert ai.normalize({"method": "msi", "selfUpdate": {"mode": "auto"}})["selfUpdate"] is None
    assert ai.normalize({"method": "msi", "selfUpdate": "msi"})["selfUpdate"] is None
    assert ai.normalize({"method": "msi"})["selfUpdate"] is None
