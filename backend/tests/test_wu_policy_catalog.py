"""The Windows Update client translation table (wu_policy_catalog): every entry names its Group Policy or CSP,
enumerated values have a meaning in every language, and the four configurations seen on real nodes
(2 WSUS servers, one the WSUS server itself; 2 Windows 11 workstations with automatic updates off) are
translated as an admin would describe them. All names and addresses are invented."""
import json
from pathlib import Path

import pytest

import wu_policy_catalog as cat

LOCALES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "locales"
WU, MU, WSUS = ("9482f4b4-e343-43b6-b170-9a65bc822c77", "7971f918-a847-4430-9279-4a52d1efe18d",
                "3da21691-e39d-4da6-8a4b-b43877bcb1b7")


def pol(key, name, value, origin="gpo"):
    return {"key": key, "name": name, "value": value, "origin": origin}


def svc(name, sid, default=False, managed=False):
    return {"name": name, "serviceId": sid, "isDefaultAUService": default, "isManaged": managed,
            "isRegisteredWithAU": True, "serviceUrl": ""}


def services(start="Manual"):
    return [{"name": n, "installed": True, "state": "Running", "startType": start} for n in cat.CLIENT_SERVICES]


def agent(policies, svcs, **extra):
    return {"updateClient": {"policies": policies, "services": svcs, "windowsServices": services(),
                             "autoUpdate": {"serviceEnabled": True, "notificationLevel": 4,
                                            "lastSearchSuccess": "2026-12-01T03:00:00Z", "lastInstallSuccess": None},
                             "rebootPending": False, **extra}}


def view(sec, os_name="Microsoft Windows Server 2022 Standard", os_build="20348.2849"):
    return cat.translate(cat.normalize(sec), os_name, os_build)


# ---------------------------------------------------------------- the table itself

def test_every_entry_names_its_group_policy_or_csp():
    ids = [s.id for s in cat.CATALOG]
    assert len(ids) == len(set(ids)), "setting IDs are unique"
    for s in cat.CATALOG:
        assert s.reg or s.csp, s.id
        assert s.gpo and s.gpo_path if s.reg else s.csp, s.id
        assert s.gpo_path is None or s.gpo_path.startswith("Computer Configuration > Administrative Templates"), s.id
        assert s.kind in cat.KINDS, s.id
        assert s.doc.startswith("https://learn.microsoft.com/"), s.id
        assert s.reg is None or s.reg[0] in cat.POLICY_KEYS, s.id
        if s.kind == "enum":
            assert s.values, f"{s.id}: an enum lists its values"
        else:
            assert not s.values, s.id
    assert len(cat.BY_REG) == sum(1 for s in cat.CATALOG if s.reg), "one entry per registry value"
    assert len(cat.BY_CSP) == sum(1 for s in cat.CATALOG if s.csp), "one entry per CSP node"


def test_the_settings_the_brief_names_are_in_the_table():
    names = {s.reg[1] for s in cat.CATALOG if s.reg}
    for name in ("WUServer", "WUStatusServer", "UpdateServiceUrlAlternate", "UseWUServer", "TargetGroupEnabled", "TargetGroup",
                 "DoNotConnectToWindowsUpdateInternetLocations", "DisableDualScan",
                 "SetPolicyDrivenUpdateSourceForQualityUpdates", "SetPolicyDrivenUpdateSourceForFeatureUpdates",
                 "SetPolicyDrivenUpdateSourceForDriverUpdates", "SetPolicyDrivenUpdateSourceForOtherUpdates",
                 "ExcludeWUDriversInQualityUpdate", "DeferQualityUpdates", "DeferQualityUpdatesPeriodInDays",
                 "DeferFeatureUpdates", "DeferFeatureUpdatesPeriodInDays", "TargetReleaseVersion", "ProductVersion",
                 "TargetReleaseVersionInfo", "NoAutoUpdate", "AUOptions", "ScheduledInstallDay", "ScheduledInstallTime",
                 "NoAutoRebootWithLoggedOnUsers", "ActiveHoursStart", "ActiveHoursEnd", "DisableWindowsUpdateAccess",
                 "DetectionFrequency", "DODownloadMode"):
        assert name in names, name
    assert cat.BY_ID["auOptions"].legacy_win11 and cat.BY_ID["scheduledInstallTime"].legacy_win11
    assert not cat.BY_ID["noAutoUpdate"].legacy_win11 and not cat.BY_ID["wuServer"].legacy_win11
    assert set(cat.BY_ID["allowAutoUpdate"].values) == {0, 1, 2, 3, 4, 5}
    assert set(cat.BY_ID["auOptions"].values) == {2, 3, 4, 5, 7}


@pytest.mark.skipif(not LOCALES.is_dir(), reason="frontend locales not in this checkout (backend-only mount)")
@pytest.mark.parametrize("lang", ["en", "de", "es"])
def test_every_name_value_meaning_and_warning_has_a_text(lang):
    data = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    uc = data["updateClient"]
    missing = []
    for s in cat.CATALOG:
        if s.id not in uc["settings"]:
            missing.append(f"settings.{s.id}")
        for v in s.values:
            if str(v) not in uc["values"].get(s.id, {}):
                missing.append(f"values.{s.id}.{v}")
    for extra in cat.UX_SETTINGS.values():
        if extra[0] not in uc["settings"]:
            missing.append(f"settings.{extra[0]}")
    for key in ("autoUpdatesOff", "autoUpdatesOffLocal", "wuAccessDisabled", "serviceDisabled", "wsusWithoutUrl",
                "wsusWithoutStatusServer", "dualScan", "partsNotReadable", "componentsMissing"):
        if key not in uc["warnings"]:
            missing.append(f"warnings.{key}")
    for key in cat.ORIGINS:
        if key not in uc["origins"]:
            missing.append(f"origins.{key}")
    for key in ("wsus", "configMgr", "wufb", "microsoftUpdate", "windowsUpdate", "other", "unknown"):
        if key not in uc["sourceKinds"]:
            missing.append(f"sourceKinds.{key}")
    for key in ("0", "1", "2", "3", "4"):
        if key not in uc["notificationLevels"]:
            missing.append(f"notificationLevels.{key}")
    states = set(cat.AU_OPTIONS_STATE.values()) | set(cat.MDM_ALLOW_AUTO_UPDATE_STATE.values()) | set(cat.NOTIFICATION_LEVEL_STATE.values())
    for key in sorted(states):
        if key not in uc["updatingStates"]:
            missing.append(f"updatingStates.{key}")
    for key in ("0", "1"):
        if key not in uc["flag"]:
            missing.append(f"flag.{key}")
    assert not missing, missing


# ---------------------------------------------------------------- storing

def test_normalize_keeps_known_keys_and_types_only():
    sec = {"updateClient": {
        "policies": [pol("AU", "NoAutoUpdate", 1, "localGpo"), pol("Bogus", "X", 1), pol("AU", "", 1),
                     pol("WindowsUpdate", "WUServer", "x" * 2000, "evil"), {"not": "a policy"}, "text",
                     pol("AU", "Big", 2 ** 70), pol("AU", "Flag", True)],
        "services": [svc("Windows Update", WU, True), "bad"],
        "autoUpdate": {"serviceEnabled": "yes", "notificationLevel": 1},
        "groupPolicyObjects": ["Workstation baseline", 7, ""],
        "errors": ["autoUpdate: no"] * 50,
        "configMgrClient": "true",
    }}
    out = cat.normalize(sec)
    assert [(p["key"], p["name"]) for p in out["policies"]] == [("AU", "NoAutoUpdate"), ("WindowsUpdate", "WUServer"), ("AU", "Big"), ("AU", "Flag")]
    assert out["policies"][1]["origin"] == "unknown" and len(out["policies"][1]["value"]) == cat.MAX_TEXT
    assert out["policies"][2]["value"] == str(2 ** 70) and out["policies"][3]["value"] == 1
    assert out["autoUpdate"] == {"serviceEnabled": None, "notificationLevel": 1, "lastSearchSuccess": None, "lastInstallSuccess": None}
    assert out["groupPolicyObjects"] == ["Workstation baseline"] and len(out["errors"]) == 20
    assert out["configMgrClient"] is False
    assert cat.normalize({}) is None and cat.normalize({"updateClient": "x"}) is None
    big = cat.normalize({"updateClient": {"policies": [pol("WindowsUpdate", f"V{i}", i) for i in range(5000)]}})
    assert len(big["policies"]) == cat.MAX_POLICIES


def test_old_agents_need_the_new_one():
    assert cat.translate(None) == {"available": False, "requiredAgent": "0.9.50"}


# ---------------------------------------------------------------- the four real configurations (invented names)

def wsus_server(itself: bool):
    return agent([
        pol("WindowsUpdate", "WUServer", "https://updates.example.test:8531"),
        pol("WindowsUpdate", "WUStatusServer", "https://updates.example.test:8531"),
        pol("WindowsUpdate", "TargetGroupEnabled", 1), pol("WindowsUpdate", "TargetGroup", "server"),
        pol("AU", "UseWUServer", 1), pol("AU", "AUOptions", 7), pol("AU", "ScheduledInstallDay", 0),
        pol("AU", "ScheduledInstallTime", 3), pol("AU", "DetectionFrequencyEnabled", 1), pol("AU", "DetectionFrequency", 6),
        pol("DeliveryOptimization", "DODownloadMode", 1),
    ], [svc("Windows Server Update Service", WSUS, default=True, managed=True), svc("Microsoft Update", MU)],
        wsusServer=itself, groupPolicyObjects=["Server updates"], groupPolicyCacheRead=True, osBuild=20348, osEdition="ServerStandard")


def workstation():
    sec = agent([pol("AU", "NoAutoUpdate", 1, "localGpo"), pol("WindowsUpdate", "DisableWindowsUpdateAccess", 1, "localGpo")],
                [svc("Microsoft Update", MU, default=True), svc("Windows Update", WU)],
                osBuild=26100, osDisplayVersion="24H2", osEdition="Professional")
    sec["updateClient"]["autoUpdate"]["notificationLevel"] = 1
    return sec


@pytest.mark.parametrize("itself", [False, True])
def test_wsus_servers(itself):
    v = view(wsus_server(itself))
    assert v["available"] and v["source"]["kind"] == "wsus"
    assert v["source"]["url"] == "https://updates.example.test:8531" and v["source"]["fallback"] == "none"
    assert v["source"]["targetGroup"] == "server" and v["source"]["alsoMicrosoftProducts"]
    assert v["services"][0]["kind"] == "wsus" and v["services"][0]["isDefaultAUService"]
    assert v["warnings"] == [], v["warnings"]
    by = {s["id"]: s for s in v["settings"]}
    assert by["auOptions"]["value"] == 7 and by["auOptions"]["kind"] == "enum" and by["auOptions"]["legacyWin11"]
    assert by["auOptions"]["gpo"]["name"] == "Configure Automatic Updates" and by["auOptions"]["origin"] == "gpo"
    assert by["auOptions"]["registry"] == r"HKLM\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU\AUOptions"
    assert by["wuServer"]["csp"] == "./Device/Vendor/MSFT/Policy/Config/Update/UpdateServiceUrl"
    assert by["detectionFrequency"]["kind"] == "hours" and by["scheduledInstallTime"]["kind"] == "hour"
    assert by["doDownloadMode"]["csp"].endswith("/DeliveryOptimization/DODownloadMode")
    assert v["state"]["deliveryOptimization"] == 1 and v["state"]["wsusServer"] is itself
    assert v["os"]["name"] == "Windows Server 2022" and not v["windows11"]
    # source settings first, then automatic updates, delivery optimization last
    groups = [s["group"] for s in v["settings"]]
    assert groups == sorted(groups, key=["source", "automatic", "deferral", "restart", "access", "delivery", "other"].index)


def test_windows_11_workstations_with_automatic_updates_off():
    v = view(workstation(), "Microsoft Windows 10 Pro", "26100.4351")
    assert v["source"]["kind"] == "microsoftUpdate" and v["source"]["fallback"] is None
    assert v["os"]["name"] == "Windows 11" and v["windows11"], "named by build, not by the product name"
    ids = [w["id"] for w in v["warnings"]]
    assert ids[:2] == ["autoUpdatesOff", "wuAccessDisabled"], "the warnings come first, most severe first"
    assert v["warnings"][0]["origins"] == ["localGpo"] and v["warnings"][0]["severity"] == "bad"
    assert v["warnings"][1]["settings"] == ["disableWindowsUpdateAccess"]
    by = {s["id"]: s for s in v["settings"]}
    assert by["noAutoUpdate"]["value"] == 1 and by["noAutoUpdate"]["kind"] == "enum"
    assert by["disableWindowsUpdateAccess"]["gpo"]["path"].endswith("Internet Communication settings")


def test_automatic_updates_off_without_a_policy_is_still_a_warning():
    sec = agent([], [svc("Windows Update", WU, default=True)])
    sec["updateClient"]["autoUpdate"]["notificationLevel"] = 1
    v = view(sec, "Microsoft Windows 10 Pro", "19045.1")
    assert [w["id"] for w in v["warnings"]] == ["autoUpdatesOffLocal"]
    assert v["source"]["kind"] == "windowsUpdate" and v["os"]["name"] == "Windows 10"


# ---------------------------------------------------------------- automatic updating: one answer per switch

def _statements(v):
    """What the view says about automatic updating being on or off (the effective state and the warnings)"""
    said = set()
    if v["state"]["automaticUpdating"]:
        said.add("off" if v["state"]["automaticUpdating"]["state"] == "off" else "on")
    ids = {w["id"] for w in v["warnings"]}
    if ids & {"autoUpdatesOff", "autoUpdatesOffLocal"}:
        said.add("off")
    return said


def test_workstation_today_says_off_by_policy_and_nothing_else():
    """WKS data of 2026-12-01: NoAutoUpdate=1 (local Group Policy), NotificationLevel=1, ServiceEnabled=true.
    The section said "Automatic Updates: Enabled" (ServiceEnabled) next to "turned off by policy"."""
    sec = workstation()
    assert sec["updateClient"]["autoUpdate"]["serviceEnabled"] is True
    v = view(sec, "Microsoft Windows 10 Pro", "26100.4351")
    assert v["state"]["automaticUpdating"] == {"state": "off", "setting": "noAutoUpdate", "value": 1, "origin": "localGpo"}
    assert _statements(v) == {"off"}, "the section never says two different things about the same switch"
    assert "componentsMissing" not in {w["id"] for w in v["warnings"]}, "ServiceEnabled=true: the components are there"


@pytest.mark.parametrize("itself", [False, True])
def test_servers_today_say_on_notify_by_group_policy(itself):
    """The servers' data: AUOptions=7 by domain Group Policy, NotificationLevel=3"""
    sec = wsus_server(itself)
    sec["updateClient"]["autoUpdate"]["notificationLevel"] = 3
    v = view(sec)
    assert v["state"]["automaticUpdating"] == {"state": "notifyRestart", "setting": "auOptions", "value": 7, "origin": "gpo"}
    assert _statements(v) == {"on"}


@pytest.mark.parametrize("policies,level,expected", [
    ([pol("AU", "AUOptions", 4)], 1, ("scheduled", "auOptions", "gpo")),           # the policy, not a stale local level
    ([pol("AU", "AUOptions", 5)], 2, ("notifyDownload", "notificationLevel", None)),  # local admin chooses: the level
    ([pol("AU", "NoAutoUpdate", 0), pol("AU", "AUOptions", 3)], 3, ("notifyInstall", "auOptions", "gpo")),
    ([pol("MdmUpdate", "AllowAutoUpdate", 2, "mdm")], 0, ("automatic", "allowAutoUpdate", "mdm")),
    ([pol("MdmUpdate", "AllowAutoUpdate", 5, "mdm"), pol("AU", "AUOptions", 4)], 4, ("off", "allowAutoUpdate", "mdm")),
    ([], 1, ("off", "notificationLevel", None)),
    ([], 0, ("notConfigured", "notificationLevel", None)),
    ([pol("AU", "AUOptions", "4")], 4, ("scheduled", "notificationLevel", None)),    # a text value decides nothing
])
def test_effective_state_cases(policies, level, expected):
    sec = agent(policies, [svc("Windows Update", WU, default=True)])
    sec["updateClient"]["autoUpdate"]["notificationLevel"] = level
    v = view(sec, "Microsoft Windows 10 Pro", "19045.1")
    u = v["state"]["automaticUpdating"]
    assert (u["state"], u["setting"], u["origin"]) == expected
    assert len(_statements(v)) == 1


def test_no_level_and_no_policy_says_nothing():
    sec = agent([], [svc("Windows Update", WU, default=True)])
    sec["updateClient"]["autoUpdate"]["notificationLevel"] = None
    v = view(sec)
    assert v["state"]["automaticUpdating"] is None and _statements(v) == set()


def test_missing_components_are_their_own_fact():
    sec = agent([], [svc("Windows Update", WU, default=True)])
    sec["updateClient"]["autoUpdate"]["serviceEnabled"] = False
    v = view(sec)
    ids = [w["id"] for w in v["warnings"]]
    assert "componentsMissing" in ids and "autoUpdatesOffLocal" not in ids, "missing components do not mean updating is off"
    assert v["state"]["automaticUpdating"]["state"] == "scheduled"


# ---------------------------------------------------------------- other sources and edge cases

def test_wufb_by_mdm_next_to_group_policy():
    sec = agent([
        pol("MdmUpdate", "AllowAutoUpdate", 2, "mdm"), pol("MdmUpdate", "AllowAutoUpdate_ProviderSet", 1, "mdm"),
        pol("MdmUpdate", "DeferQualityUpdatesPeriodInDays", 7, "mdm"),
        pol("WindowsUpdate", "DeferFeatureUpdatesPeriodInDays", 30, "gpoProbable"),
        pol("UX", "ActiveHoursStart", 8, "local"), pol("UX", "FlightCommitted", 0, "local"),
        pol("WuaAutoUpdate", "AUOptions", 2, "wua"), pol("WuaPolicyState", "DeferQualityUpdatesPeriodInDays", 7, "wua"),
    ], [svc("Windows Update", WU, default=True)])
    v = view(sec, "Microsoft Windows 10 Enterprise", "22631.1")
    assert v["source"]["kind"] == "wufb"
    by = {(s["id"], s["origin"]): s for s in v["settings"]}
    assert ("allowAutoUpdate", "mdm") in by and by[("allowAutoUpdate", "mdm")]["gpo"] is None
    assert by[("allowAutoUpdate", "mdm")]["csp"] == "./Device/Vendor/MSFT/Policy/Config/Update/AllowAutoUpdate"
    assert ("deferQualityUpdatesPeriodInDays", "mdm") in by and ("deferFeatureUpdatesPeriodInDays", "gpoProbable") in by
    assert ("uxActiveHoursStart", "local") in by and by[("uxActiveHoursStart", "local")]["kind"] == "hour"
    assert not any(s["name"].endswith("_ProviderSet") for s in v["settings"]), "PolicyManager's helper values are left out"
    # the Settings app's bookkeeping and Windows Update's own values are no rows: only in the raw values,
    # and a Windows Update value with a policy's name is never taken as that policy
    assert not any(s["name"] == "FlightCommitted" for s in v["settings"])
    assert [s["origin"] for s in v["settings"] if s["id"] == "deferQualityUpdatesPeriodInDays"] == ["mdm"]
    assert {(r["key"], r["name"]) for r in v["rawValues"]} >= {("UX", "FlightCommitted"), ("WuaAutoUpdate", "AUOptions"),
                                                             ("WuaPolicyState", "DeferQualityUpdatesPeriodInDays"), ("MdmUpdate", "AllowAutoUpdate_ProviderSet")}
    assert all(r["registry"].startswith("HKLM\\SOFTWARE\\") for r in v["rawValues"])
    assert v["warnings"] == []


def test_settings_app_values_that_change_behaviour_are_named():
    from datetime import datetime, timezone
    sec = agent([
        pol("UX", "PauseUpdatesExpiryTime", "2026-12-09T10:21:04Z", "local"), pol("UX", "IsContinuousInnovationOptedIn", 1, "local"),
        pol("UX", "AllowAutoWindowsUpdateDownloadOverMeteredNetwork", 0, "local"), pol("UX", "AllowMUUpdateService", 1, "local"),
        pol("UX", "LastToastAction", 947, "local"),
        pol("WuaPolicyState", "IsWUfBConfigured", 1, "wua"), pol("WuaPolicyState", "IsWUfBDualScanActive", 0, "wua"),
    ], [svc("Windows Update", WU, default=True)])
    v = cat.translate(cat.normalize(sec), "Microsoft Windows 11 Pro", "26100.1", now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    by = {s["id"]: s for s in v["settings"] if s["id"]}
    assert (by["uxPauseUpdatesUntil"]["group"], by["uxPauseUpdatesUntil"]["kind"]) == ("automatic", "datetime")
    assert (by["uxLatestAsSoonAsAvailable"]["kind"], by["uxMeteredDownload"]["group"], by["uxOtherMicrosoftProducts"]["group"]) == ("flag", "delivery", "source")
    assert not any(s["name"] == "LastToastAction" for s in v["settings"])
    paused = [w for w in v["warnings"] if w["id"] == "updatesPaused"]
    assert paused and paused[0]["until"].startswith("2026-12-09T10:21:04") and paused[0]["severity"] == "warn"
    assert v["state"]["wufbApplied"] == {"configured": True, "dualScan": False}
    # a pause that has ended is no warning
    later = cat.translate(cat.normalize(sec), "Microsoft Windows 11 Pro", "26100.1", now=datetime(2026, 12, 10, tzinfo=timezone.utc))
    assert not any(w["id"] == "updatesPaused" for w in later["warnings"])
    # a value that is not a time stays raw
    odd = view(agent([pol("UX", "PauseUpdatesExpiryTime", "soon", "local")], [svc("Windows Update", WU, default=True)]))
    assert [s["kind"] for s in odd["settings"] if s["id"] == "uxPauseUpdatesUntil"] == ["raw"] and odd["warnings"] == []


def test_mdm_turning_automatic_updates_off():
    v = view(agent([pol("MdmUpdate", "AllowAutoUpdate", 5, "mdm")], [svc("Windows Update", WU, default=True)]))
    assert v["warnings"][0] == {"id": "autoUpdatesOff", "severity": "bad", "origins": ["mdm"]}


def test_unknown_values_are_shown_raw_never_dropped():
    sec = agent([pol("AU", "AUOptions", 9), pol("WindowsUpdate", "SomethingNew", "x"), pol("AU", "ScheduledInstallTime", 30)],
                [svc("Windows Update", WU, default=True)])
    by = {s["name"]: s for s in view(sec)["settings"]}
    assert by["AUOptions"]["kind"] == "raw" and by["AUOptions"]["value"] == 9 and by["AUOptions"]["id"] == "auOptions"
    assert by["SomethingNew"]["id"] is None and by["SomethingNew"]["kind"] == "raw" and by["SomethingNew"]["group"] == "other"
    assert by["ScheduledInstallTime"]["kind"] == "raw", "an hour out of range is shown as it is"


def test_wsus_warnings_status_server_url_and_dual_scan():
    sec = agent([pol("WindowsUpdate", "WUServer", "http://updates.example.test:8530"), pol("AU", "UseWUServer", 1),
                 pol("WindowsUpdate", "DeferQualityUpdates", 1), pol("WindowsUpdate", "DeferQualityUpdatesPeriodInDays", 7)],
                [svc("Windows Server Update Service", WSUS, default=True)])
    v = view(sec)
    assert [w["id"] for w in v["warnings"]] == ["wsusWithoutStatusServer", "dualScan"]
    assert v["source"]["fallback"] == "dualScan"
    # dual scan off, or the source per class set: no dual scan
    sec["updateClient"]["policies"].append(pol("WindowsUpdate", "DisableDualScan", 1))
    assert view(sec)["source"]["fallback"] == "none"
    sec["updateClient"]["policies"].append(pol("WindowsUpdate", "DoNotConnectToWindowsUpdateInternetLocations", 1))
    assert view(sec)["source"]["fallback"] == "blocked"
    only_flag = agent([pol("AU", "UseWUServer", 1)], [])
    assert [w["id"] for w in view(only_flag)["warnings"]] == ["wsusWithoutUrl"]


def test_source_per_class_configmgr_and_disabled_service():
    sec = agent([pol("WindowsUpdate", "WUServer", "https://sup.example.test:8531"), pol("WindowsUpdate", "WUStatusServer", "https://sup.example.test:8531"),
                 pol("AU", "UseWUServer", 1, "unknown"),
                 pol("WindowsUpdate", "SetPolicyDrivenUpdateSourceForQualityUpdates", 1),
                 pol("WindowsUpdate", "SetPolicyDrivenUpdateSourceForFeatureUpdates", 0)],
                [svc("Windows Server Update Service", WSUS, default=True)], configMgrClient=True)
    sec["updateClient"]["windowsServices"][0]["startType"] = "Disabled"
    v = view(sec)
    assert v["source"]["kind"] == "configMgr" and v["source"]["url"] == "https://sup.example.test:8531"
    assert v["source"]["classes"] == {"quality": "wsus", "feature": "windowsUpdate"}
    assert [w["id"] for w in v["warnings"]] == ["serviceDisabled"]


def test_nothing_reported_but_errors():
    v = view({"updateClient": {"errors": ["updateServices: Microsoft.Update.ServiceManager not available"]}})
    assert v["source"]["kind"] == "unknown" and v["settings"] == []
    assert v["warnings"][-1]["id"] == "partsNotReadable"


def test_windows_names_by_build():
    assert cat.windows_name(22000) == "Windows 11" and cat.windows_name(19045) == "Windows 10"
    assert cat.windows_name(26100, "ServerDatacenter") == "Windows Server 2025"
    assert cat.windows_name(17763, None, "Microsoft Windows Server 2019 Standard") == "Windows Server 2019"
    assert cat.windows_name(None) is None


def test_malformed_collections_do_not_reject_inventory():
    stored = cat.normalize({"updateClient": {
        "policies": [{"key": ["AU"], "name": "NoAutoUpdate", "value": 1}],
        "services": 42,
        "windowsServices": "wuauserv",
        "groupPolicyObjects": {"unexpected": "object"},
        "errors": True,
    }})
    assert stored is not None
    assert stored["policies"] == []
    assert stored["services"] == []
    assert stored["windowsServices"] == []
    assert stored["groupPolicyObjects"] == []
    assert stored["errors"] == []


def test_no_dual_scan_on_windows_11():
    # Microsoft: dual scan is not supported on Windows 11 - WSUS stays the source unless the source per
    # update class says otherwise; Windows 10 and Windows Server with WSUS + deferral policies still dual scan
    pols = [pol("WindowsUpdate", "WUServer", "http://updates.example.test:8530"), pol("AU", "UseWUServer", 1),
            pol("WindowsUpdate", "WUStatusServer", "http://updates.example.test:8530"),
            pol("WindowsUpdate", "DeferQualityUpdates", 1), pol("WindowsUpdate", "DeferQualityUpdatesPeriodInDays", 7)]
    win11 = agent(pols, [svc("Windows Server Update Service", WSUS, default=True)], osBuild=26100, osEdition="Professional")
    v = view(win11, "Microsoft Windows 11 Pro", "26100.2605")
    assert v["windows11"] is True
    assert "dualScan" not in [w["id"] for w in v["warnings"]]
    assert v["source"]["fallback"] == "none"
    win10 = agent(pols, [svc("Windows Server Update Service", WSUS, default=True)], osBuild=19045, osEdition="Professional")
    v = view(win10, "Microsoft Windows 10 Pro", "19045.5247")
    assert v["windows11"] is False
    assert [w["id"] for w in v["warnings"]] == ["dualScan"]
    assert v["source"]["fallback"] == "dualScan"
    # the build from the OS string when the agent does not send one
    no_build = agent(pols, [svc("Windows Server Update Service", WSUS, default=True)])
    assert "dualScan" not in [w["id"] for w in view(no_build, "Microsoft Windows 11 Pro", "10.0.26100")["warnings"]]
