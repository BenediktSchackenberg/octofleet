"""How the Windows Update client of a node is configured: the agent's raw values (UpdateClientConfig.cs in the
Windows agent: policy registry values and MDM PolicyManager values with their origin, the registered update
services, Automatic Updates' state, the client services) stored as they come (`normalize`), and translated at
read time (`translate`) into the names admins know: per registry value the setting ID, the Group Policy name
and its folder, the MDM/Intune CSP node and the meaning of each value. The texts (setting names, value
meanings, warnings) are i18n keys of the page (`updateClient.*` in frontend/src/locales/*.json); Group Policy
names and paths are Microsoft's English names, as in the administrative templates.

One maintained table, written from Microsoft's documentation (no ADMX/ADML copied), read 2026-12-01:
- Policy CSP - Update: https://learn.microsoft.com/windows/client-management/mdm/policy-csp-update
- Configure Windows Update client policies: https://learn.microsoft.com/windows/deployment/update/waas-configure-wufb
- Manage device restarts after updates: https://learn.microsoft.com/windows/deployment/update/waas-restart
- Intune update ring settings: https://learn.microsoft.com/mem/intune/protect/windows-update-settings
- Delivery Optimization (download mode): https://learn.microsoft.com/windows/client-management/mdm/policy-csp-deliveryoptimization
- "Turn off access to all Windows Update features" (Internet Communication Management): documented with the
  Windows Update client policies above.

`legacy_win11`: the setting is in Windows 11's "Legacy Policies" folder or Microsoft documents it as not
recommended/not applicable on Windows 11 (the scheduled installation options of "Configure Automatic
Updates", the restart policies replaced by deadlines, dual scan replaced by the source-per-class policy).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

DOC_CSP = "https://learn.microsoft.com/windows/client-management/mdm/policy-csp-update"
DOC_WUFB = "https://learn.microsoft.com/windows/deployment/update/waas-configure-wufb"
DOC_RESTART = "https://learn.microsoft.com/windows/deployment/update/waas-restart"
DOC_INTUNE = "https://learn.microsoft.com/mem/intune/protect/windows-update-settings"
DOC_DO = "https://learn.microsoft.com/windows/client-management/mdm/policy-csp-deliveryoptimization"
SOURCES = (DOC_CSP, DOC_WUFB, DOC_RESTART, DOC_INTUNE)

REQUIRED_AGENT = "0.9.50"

# Registry keys the agent reads (short name -> path under HKLM)
KEY_PATHS = {
    "WindowsUpdate": r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate",
    "AU": r"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU",
    "DeliveryOptimization": r"SOFTWARE\Policies\Microsoft\Windows\DeliveryOptimization",
    "MdmUpdate": r"SOFTWARE\Microsoft\PolicyManager\current\device\Update",
    "MdmDeliveryOptimization": r"SOFTWARE\Microsoft\PolicyManager\current\device\DeliveryOptimization",
    "UX": r"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings",
    # Windows Update's own values (agents from 0.9.53): what it applies and remembers, no policies
    "WuaPolicyState": r"SOFTWARE\Microsoft\WindowsUpdate\UpdatePolicy\PolicyState",
    "WuaAutoUpdate": r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update",
}
WUA_KEYS = ("WuaPolicyState", "WuaAutoUpdate")
MDM_KEYS = {"MdmUpdate": "Update", "MdmDeliveryOptimization": "DeliveryOptimization"}
POLICY_KEYS = ("WindowsUpdate", "AU", "DeliveryOptimization")
ORIGINS = ("gpo", "gpoProbable", "localGpo", "mdm", "local", "wua", "unknown")
# PolicyManager's bookkeeping values next to each MDM setting
MDM_HELPER_SUFFIXES = ("_ProviderSet", "_WinningProvider", "_LastWrite", "_ADMXInstanceData")

WU = "Computer Configuration > Administrative Templates > Windows Components > Windows Update"
WSUS_FOLDER = WU + " > Manage updates offered from Windows Server Update Service"
WUFB_FOLDER = WU + " > Manage updates offered from Windows Update"
UX_FOLDER = WU + " > Manage end user experience"
LEGACY_FOLDER = WU + " > Legacy Policies"
DO_FOLDER = "Computer Configuration > Administrative Templates > Windows Components > Delivery Optimization"
ICM_FOLDER = ("Computer Configuration > Administrative Templates > System > Internet Communication Management"
              " > Internet Communication settings")

# Value kinds: flag (0/1, generic meaning), enum (a meaning per value), days, hours (a duration), hour (hour of
# day 0-23), minutes, url, text, date, number
KINDS = ("flag", "enum", "days", "hours", "hour", "minutes", "url", "text", "date", "number")


@dataclass(frozen=True)
class Setting:
    id: str
    group: str            # source | automatic | deferral | restart | access | delivery
    reg: Optional[tuple[str, str]]   # (key short name, registry value name)
    csp: Optional[str]    # CSP node name in csp_area
    gpo: Optional[str]    # Group Policy name (English administrative templates)
    gpo_path: Optional[str]
    kind: str
    values: tuple = ()    # enum: the values with a meaning (i18n updateClient.values.<id>.<value>)
    legacy_win11: bool = False
    doc: str = DOC_CSP
    csp_area: str = "Update"


S = Setting
CATALOG: tuple[Setting, ...] = (
    # --- where the client searches: WSUS, client-side targeting, sources per class, internet locations
    S("wuServer", "source", ("WindowsUpdate", "WUServer"), "UpdateServiceUrl",
      "Specify intranet Microsoft update service location", WSUS_FOLDER, "url"),
    S("wuStatusServer", "source", ("WindowsUpdate", "WUStatusServer"), None,
      "Specify intranet Microsoft update service location", WSUS_FOLDER, "url"),
    S("updateServiceUrlAlternate", "source", ("WindowsUpdate", "UpdateServiceUrlAlternate"), "UpdateServiceUrlAlternate",
      "Specify intranet Microsoft update service location", WSUS_FOLDER, "url"),
    S("useWuServer", "source", ("AU", "UseWUServer"), None,
      "Specify intranet Microsoft update service location", WSUS_FOLDER, "enum", (0, 1)),
    S("targetGroupEnabled", "source", ("WindowsUpdate", "TargetGroupEnabled"), None,
      "Enable client-side targeting", WSUS_FOLDER, "flag"),
    S("targetGroup", "source", ("WindowsUpdate", "TargetGroup"), None,
      "Enable client-side targeting", WSUS_FOLDER, "text"),
    S("doNotConnectToWindowsUpdateInternetLocations", "source", ("WindowsUpdate", "DoNotConnectToWindowsUpdateInternetLocations"),
      "DoNotConnectToWindowsUpdateInternetLocations", "Do not connect to any Windows Update Internet locations", WSUS_FOLDER, "enum", (0, 1)),
    S("disableDualScan", "source", ("WindowsUpdate", "DisableDualScan"), "DisableDualScan",
      "Do not allow update deferral policies to cause scans against Windows Update", WU, "enum", (0, 1), legacy_win11=True, doc=DOC_WUFB),
    S("sourceQualityUpdates", "source", ("WindowsUpdate", "SetPolicyDrivenUpdateSourceForQualityUpdates"), "SetPolicyDrivenUpdateSourceForQualityUpdates",
      "Specify source service for specific classes of Windows Updates", WSUS_FOLDER, "enum", (0, 1), doc=DOC_WUFB),
    S("sourceFeatureUpdates", "source", ("WindowsUpdate", "SetPolicyDrivenUpdateSourceForFeatureUpdates"), "SetPolicyDrivenUpdateSourceForFeatureUpdates",
      "Specify source service for specific classes of Windows Updates", WSUS_FOLDER, "enum", (0, 1), doc=DOC_WUFB),
    S("sourceDriverUpdates", "source", ("WindowsUpdate", "SetPolicyDrivenUpdateSourceForDriverUpdates"), "SetPolicyDrivenUpdateSourceForDriverUpdates",
      "Specify source service for specific classes of Windows Updates", WSUS_FOLDER, "enum", (0, 1), doc=DOC_WUFB),
    S("sourceOtherUpdates", "source", ("WindowsUpdate", "SetPolicyDrivenUpdateSourceForOtherUpdates"), "SetPolicyDrivenUpdateSourceForOtherUpdates",
      "Specify source service for specific classes of Windows Updates", WSUS_FOLDER, "enum", (0, 1), doc=DOC_WUFB),
    S("detectionFrequencyEnabled", "source", ("AU", "DetectionFrequencyEnabled"), None,
      "Automatic Updates detection frequency", WSUS_FOLDER, "flag"),
    S("detectionFrequency", "source", ("AU", "DetectionFrequency"), "DetectionFrequency",
      "Automatic Updates detection frequency", WSUS_FOLDER, "hours"),
    S("acceptTrustedPublisherCerts", "source", ("WindowsUpdate", "AcceptTrustedPublisherCerts"), "AllowNonMicrosoftSignedUpdate",
      "Allow signed updates from an intranet Microsoft update service location", WSUS_FOLDER, "flag"),
    S("allowMuUpdateService", "source", ("AU", "AllowMUUpdateService"), "AllowMUUpdateService",
      "Configure Automatic Updates (Install updates for other Microsoft products)", UX_FOLDER, "enum", (0, 1)),
    S("excludeWuDriversInQualityUpdate", "source", ("WindowsUpdate", "ExcludeWUDriversInQualityUpdate"), "ExcludeWUDriversInQualityUpdate",
      "Do not include drivers with Windows Updates", WUFB_FOLDER, "enum", (0, 1), doc=DOC_WUFB),

    # --- automatic updates
    S("noAutoUpdate", "automatic", ("AU", "NoAutoUpdate"), None,
      "Configure Automatic Updates", UX_FOLDER, "enum", (0, 1)),
    S("allowAutoUpdate", "automatic", None, "AllowAutoUpdate",
      None, None, "enum", (0, 1, 2, 3, 4, 5), doc=DOC_INTUNE),
    S("auOptions", "automatic", ("AU", "AUOptions"), None,
      "Configure Automatic Updates", UX_FOLDER, "enum", (2, 3, 4, 5, 7), legacy_win11=True, doc=DOC_WUFB),
    S("scheduledInstallDay", "automatic", ("AU", "ScheduledInstallDay"), "ScheduledInstallDay",
      "Configure Automatic Updates", UX_FOLDER, "enum", (0, 1, 2, 3, 4, 5, 6, 7), legacy_win11=True),
    S("scheduledInstallTime", "automatic", ("AU", "ScheduledInstallTime"), "ScheduledInstallTime",
      "Configure Automatic Updates", UX_FOLDER, "hour", legacy_win11=True),
    S("scheduledInstallEveryWeek", "automatic", ("AU", "ScheduledInstallEveryWeek"), "ScheduledInstallEveryWeek",
      "Configure Automatic Updates", UX_FOLDER, "flag", legacy_win11=True),
    S("autoInstallMinorUpdates", "automatic", ("AU", "AutoInstallMinorUpdates"), None,
      "Allow Automatic Updates immediate installation", LEGACY_FOLDER, "flag", legacy_win11=True),
    S("allowAutoDownloadOnMetered", "automatic", ("WindowsUpdate", "AllowAutoWindowsUpdateDownloadOverMeteredNetwork"),
      "AllowAutoWindowsUpdateDownloadOverMeteredNetwork", "Allow updates to be downloaded automatically over metered connections",
      UX_FOLDER, "flag"),
    S("updateNotificationLevel", "automatic", ("WindowsUpdate", "UpdateNotificationLevel"), "UpdateNotificationLevel",
      "Display options for update notifications", UX_FOLDER, "enum", (0, 1, 2)),
    S("setUpdateNotificationLevel", "automatic", ("WindowsUpdate", "SetUpdateNotificationLevel"), None,
      "Display options for update notifications", UX_FOLDER, "flag"),

    # --- deferrals, pauses, target version, preview builds
    S("deferQualityUpdates", "deferral", ("WindowsUpdate", "DeferQualityUpdates"), None,
      "Select when Quality Updates are received", WUFB_FOLDER, "flag", doc=DOC_WUFB),
    S("deferQualityUpdatesPeriodInDays", "deferral", ("WindowsUpdate", "DeferQualityUpdatesPeriodInDays"), "DeferQualityUpdatesPeriodInDays",
      "Select when Quality Updates are received", WUFB_FOLDER, "days", doc=DOC_WUFB),
    S("pauseQualityUpdatesStartTime", "deferral", ("WindowsUpdate", "PauseQualityUpdatesStartTime"), "PauseQualityUpdatesStartTime",
      "Select when Quality Updates are received", WUFB_FOLDER, "date", doc=DOC_WUFB),
    S("deferFeatureUpdates", "deferral", ("WindowsUpdate", "DeferFeatureUpdates"), None,
      "Select when Preview Builds and Feature Updates are received", WUFB_FOLDER, "flag", doc=DOC_WUFB),
    S("deferFeatureUpdatesPeriodInDays", "deferral", ("WindowsUpdate", "DeferFeatureUpdatesPeriodInDays"), "DeferFeatureUpdatesPeriodInDays",
      "Select when Preview Builds and Feature Updates are received", WUFB_FOLDER, "days", doc=DOC_WUFB),
    S("pauseFeatureUpdatesStartTime", "deferral", ("WindowsUpdate", "PauseFeatureUpdatesStartTime"), "PauseFeatureUpdatesStartTime",
      "Select when Preview Builds and Feature Updates are received", WUFB_FOLDER, "date", doc=DOC_WUFB),
    S("branchReadinessLevel", "deferral", ("WindowsUpdate", "BranchReadinessLevel"), "BranchReadinessLevel",
      "Select when Preview Builds and Feature Updates are received", WUFB_FOLDER, "enum", (2, 4, 8, 16, 32, 64, 128), doc=DOC_WUFB),
    S("targetReleaseVersion", "deferral", ("WindowsUpdate", "TargetReleaseVersion"), None,
      "Select the target Feature Update version", WUFB_FOLDER, "flag", doc=DOC_WUFB),
    S("productVersion", "deferral", ("WindowsUpdate", "ProductVersion"), "ProductVersion",
      "Select the target Feature Update version", WUFB_FOLDER, "text", doc=DOC_WUFB),
    S("targetReleaseVersionInfo", "deferral", ("WindowsUpdate", "TargetReleaseVersionInfo"), "TargetReleaseVersion",
      "Select the target Feature Update version", WUFB_FOLDER, "text", doc=DOC_WUFB),
    S("managePreviewBuilds", "deferral", ("WindowsUpdate", "ManagePreviewBuilds"), None,
      "Manage preview builds", WUFB_FOLDER, "flag", doc=DOC_WUFB),
    S("managePreviewBuildsPolicyValue", "deferral", ("WindowsUpdate", "ManagePreviewBuildsPolicyValue"), "ManagePreviewBuilds",
      "Manage preview builds", WUFB_FOLDER, "enum", (0, 1, 2), doc=DOC_WUFB),
    S("disableWufbSafeguards", "deferral", ("WindowsUpdate", "DisableWUfBSafeguards"), "DisableWUfBSafeguards",
      "Disable safeguards for Feature Updates", WUFB_FOLDER, "enum", (0, 1), doc=DOC_WUFB),

    # --- restarts: active hours, deadlines, legacy restart policies
    S("setActiveHours", "restart", ("WindowsUpdate", "SetActiveHours"), None,
      "Turn off auto-restart for updates during active hours", UX_FOLDER, "flag", doc=DOC_RESTART),
    S("activeHoursStart", "restart", ("WindowsUpdate", "ActiveHoursStart"), "ActiveHoursStart",
      "Turn off auto-restart for updates during active hours", UX_FOLDER, "hour", doc=DOC_RESTART),
    S("activeHoursEnd", "restart", ("WindowsUpdate", "ActiveHoursEnd"), "ActiveHoursEnd",
      "Turn off auto-restart for updates during active hours", UX_FOLDER, "hour", doc=DOC_RESTART),
    S("activeHoursMaxRange", "restart", ("WindowsUpdate", "ActiveHoursMaxRange"), "ActiveHoursMaxRange",
      "Specify active hours range for auto-restarts", UX_FOLDER, "hours", doc=DOC_RESTART),
    S("setComplianceDeadline", "restart", ("WindowsUpdate", "SetComplianceDeadline"), None,
      "Specify deadlines for automatic updates and restarts", UX_FOLDER, "flag", doc=DOC_RESTART),
    S("deadlineQualityUpdates", "restart", ("WindowsUpdate", "ConfigureDeadlineForQualityUpdates"), "ConfigureDeadlineForQualityUpdates",
      "Specify deadlines for automatic updates and restarts", UX_FOLDER, "days", doc=DOC_RESTART),
    S("deadlineFeatureUpdates", "restart", ("WindowsUpdate", "ConfigureDeadlineForFeatureUpdates"), "ConfigureDeadlineForFeatureUpdates",
      "Specify deadlines for automatic updates and restarts", UX_FOLDER, "days", doc=DOC_RESTART),
    S("deadlineGracePeriod", "restart", ("WindowsUpdate", "ConfigureDeadlineGracePeriod"), "ConfigureDeadlineGracePeriod",
      "Specify deadlines for automatic updates and restarts", UX_FOLDER, "days", doc=DOC_RESTART),
    S("deadlineGracePeriodFeatureUpdates", "restart", ("WindowsUpdate", "ConfigureDeadlineGracePeriodForFeatureUpdates"),
      "ConfigureDeadlineGracePeriodForFeatureUpdates", "Specify deadlines for automatic updates and restarts", UX_FOLDER, "days", doc=DOC_RESTART),
    S("deadlineNoAutoReboot", "restart", ("WindowsUpdate", "ConfigureDeadlineNoAutoReboot"), "ConfigureDeadlineNoAutoReboot",
      "Specify deadlines for automatic updates and restarts", UX_FOLDER, "enum", (0, 1), doc=DOC_RESTART),
    S("noAutoRebootWithLoggedOnUsers", "restart", ("AU", "NoAutoRebootWithLoggedOnUsers"), None,
      "No auto-restart with logged on users for scheduled automatic updates installations", LEGACY_FOLDER, "enum", (0, 1),
      legacy_win11=True, doc=DOC_RESTART),
    S("alwaysAutoRebootAtScheduledTime", "restart", ("AU", "AlwaysAutoRebootAtScheduledTime"), None,
      "Always automatically restart at the scheduled time", LEGACY_FOLDER, "flag", legacy_win11=True, doc=DOC_RESTART),
    S("rebootRelaunchTimeout", "restart", ("AU", "RebootRelaunchTimeout"), None,
      "Re-prompt for restart with scheduled installations", LEGACY_FOLDER, "minutes", legacy_win11=True, doc=DOC_RESTART),
    S("rebootWarningTimeout", "restart", ("AU", "RebootWarningTimeout"), None,
      "Delay Restart for scheduled installations", LEGACY_FOLDER, "minutes", legacy_win11=True, doc=DOC_RESTART),
    S("noAuShutdownOption", "restart", ("AU", "NoAUShutdownOption"), None,
      "Do not display 'Install Updates and Shut Down' option in Shut Down Windows dialog box", LEGACY_FOLDER, "flag",
      legacy_win11=True, doc=DOC_RESTART),

    # --- what users may do
    S("disableWindowsUpdateAccess", "access", ("WindowsUpdate", "DisableWindowsUpdateAccess"), None,
      "Turn off access to all Windows Update features", ICM_FOLDER, "enum", (0, 1), doc=DOC_WUFB),
    S("setDisableUxWuAccess", "access", ("WindowsUpdate", "SetDisableUXWUAccess"), "SetDisableUXWUAccess",
      "Remove access to use all Windows Update features", UX_FOLDER, "enum", (0, 1)),
    S("setDisablePauseUxAccess", "access", ("WindowsUpdate", "SetDisablePauseUXAccess"), "SetDisablePauseUXAccess",
      "Remove access to \"Pause updates\" feature", UX_FOLDER, "enum", (0, 1)),
    S("elevateNonAdmins", "access", ("WindowsUpdate", "ElevateNonAdmins"), None,
      "Allow non-administrators to receive update notifications", LEGACY_FOLDER, "flag", legacy_win11=True),

    # --- Delivery Optimization
    S("doDownloadMode", "delivery", ("DeliveryOptimization", "DODownloadMode"), "DODownloadMode",
      "Download Mode", DO_FOLDER, "enum", (0, 1, 2, 3, 99, 100), doc=DOC_DO, csp_area="DeliveryOptimization"),
)

BY_REG = {(s.reg[0], s.reg[1].lower()): s for s in CATALOG if s.reg}
BY_CSP = {(s.csp_area, s.csp.lower()): s for s in CATALOG if s.csp}
BY_ID = {s.id: s for s in CATALOG}
# the Settings app's own values (UX\Settings) that mean something here
# The Settings app's values that change what the node does, by name (lower case): id, group, kind. The app
# keeps more (its own copies of deferrals, toast and flight bookkeeping): those are only in rawValues.
UX_SETTINGS = {
    "activehoursstart": ("uxActiveHoursStart", "restart", "hour"),
    "activehoursend": ("uxActiveHoursEnd", "restart", "hour"),
    "pauseupdatesexpirytime": ("uxPauseUpdatesUntil", "automatic", "datetime"),
    "iscontinuousinnovationoptedin": ("uxLatestAsSoonAsAvailable", "automatic", "flag"),
    "allowautowindowsupdatedownloadovermeterednetwork": ("uxMeteredDownload", "delivery", "flag"),
    "allowmuupdateservice": ("uxOtherMicrosoftProducts", "source", "flag"),
}
# Windows Update's policy state: how Windows itself applies Windows Update for Business (no policy)
WUA_WUFB = {"iswufbconfigured": "configured", "iswufbdualscanactive": "dualScan"}


def _until(value) -> Optional[datetime]:
    """A Settings-app time ("2026-12-09T10:21:04Z") as UTC; None when it is not one"""
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)

# Update services by ServiceID (IUpdateService; Microsoft's well-known IDs)
SERVICE_KINDS = {
    "9482f4b4-e343-43b6-b170-9a65bc822c77": "windowsUpdate",
    "7971f918-a847-4430-9279-4a52d1efe18d": "microsoftUpdate",
    "3da21691-e39d-4da6-8a4b-b43877bcb1b7": "wsus",
    "855e8a7c-ecb4-4ca3-b045-1dfa50104289": "store",
    "117cab2d-82b1-4b5a-a08c-4d62dbee7782": "store",
}
DEFERRAL_IDS = ("deferQualityUpdates", "deferQualityUpdatesPeriodInDays", "deferFeatureUpdates",
                "deferFeatureUpdatesPeriodInDays", "branchReadinessLevel", "pauseQualityUpdatesStartTime",
                "pauseFeatureUpdatesStartTime", "targetReleaseVersion", "targetReleaseVersionInfo", "productVersion")
SOURCE_CLASS_IDS = {"sourceQualityUpdates": "quality", "sourceFeatureUpdates": "feature",
                    "sourceDriverUpdates": "driver", "sourceOtherUpdates": "other"}
CLIENT_SERVICES = ("wuauserv", "UsoSvc", "BITS", "DoSvc")

MAX_POLICIES = 600
MAX_TEXT = 512


# ----------------------------------------------------------------------------------------------- storage

def _text(value, limit: int = MAX_TEXT) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.replace("\x00", "").strip()
    return value[:limit] or None


def _int(value) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _bool(value) -> Optional[bool]:
    return value if isinstance(value, bool) else None


def _scalar(value):
    """A registry value as the agent sends it: a number or a text"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value if -(2 ** 63) <= value < 2 ** 63 else str(value)
    return _text(value)


def _items(value, limit: int) -> list:
    """Use only JSON arrays; malformed collection fields must not reject the inventory report."""
    return value[:limit] if isinstance(value, list) else []


def normalize(sec: dict) -> Optional[dict]:
    """The `updateClient` part of the Windows agent's security section, kept with known keys and types only and
    bounded (MAX_POLICIES values, texts clipped); None from agents that do not report it (before 0.9.50)."""
    info = sec.get("updateClient") if isinstance(sec, dict) else None
    if not isinstance(info, dict):
        return None
    policies = []
    for p in _items(info.get("policies"), MAX_POLICIES):
        if not isinstance(p, dict):
            continue
        key, name = p.get("key"), _text(p.get("name"), 256)
        if not isinstance(key, str) or key not in KEY_PATHS or not name:
            continue
        origin = p.get("origin")
        policies.append({"key": key, "name": name, "value": _scalar(p.get("value")),
                         "origin": origin if origin in ORIGINS else "unknown"})
    services = []
    for s in _items(info.get("services"), 20):
        if isinstance(s, dict):
            services.append({"name": _text(s.get("name"), 128), "serviceId": _text(s.get("serviceId"), 64),
                             "isDefaultAUService": _bool(s.get("isDefaultAUService")), "isManaged": _bool(s.get("isManaged")),
                             "isRegisteredWithAU": _bool(s.get("isRegisteredWithAU")), "serviceUrl": _text(s.get("serviceUrl"))})
    au = info.get("autoUpdate")
    auto = None
    if isinstance(au, dict):
        auto = {"serviceEnabled": _bool(au.get("serviceEnabled")), "notificationLevel": _int(au.get("notificationLevel")),
                "lastSearchSuccess": _text(au.get("lastSearchSuccess"), 40), "lastInstallSuccess": _text(au.get("lastInstallSuccess"), 40)}
    win_services = []
    for s in _items(info.get("windowsServices"), 10):
        if isinstance(s, dict) and _text(s.get("name"), 64):
            win_services.append({"name": _text(s.get("name"), 64), "installed": s.get("installed") is True,
                                 "state": _text(s.get("state"), 32), "startType": _text(s.get("startType"), 32)})
    return {
        "policies": policies, "services": services, "autoUpdate": auto, "windowsServices": win_services,
        "rebootPending": _bool(info.get("rebootPending")),
        "configMgrClient": info.get("configMgrClient") is True, "wsusServer": info.get("wsusServer") is True,
        "groupPolicyObjects": [t for t in (_text(g, 256) for g in _items(info.get("groupPolicyObjects"), 50)) if t],
        "groupPolicyCacheRead": info.get("groupPolicyCacheRead") is True,
        "osBuild": _int(info.get("osBuild")), "osDisplayVersion": _text(info.get("osDisplayVersion"), 32),
        "osEdition": _text(info.get("osEdition"), 64),
        "errors": [t for t in (_text(e, 300) for e in _items(info.get("errors"), 20)) if t],
    }


# ----------------------------------------------------------------------------------------------- translation

def windows_name(build: Optional[int], edition: Optional[str] = None, os_name: Optional[str] = None) -> Optional[str]:
    """The Windows release by build (Windows 11 still reports ProductName "Windows 10 ..."): servers by their
    release build, clients from 22000 on Windows 11"""
    if not build:
        return None
    server = "server" in (edition or "").lower() or "server" in (os_name or "").lower()
    if server:
        for b, name in ((26100, "Windows Server 2025"), (20348, "Windows Server 2022"), (17763, "Windows Server 2019"),
                        (14393, "Windows Server 2016")):
            if build >= b:
                return name
        return "Windows Server"
    return "Windows 11" if build >= 22000 else "Windows 10"


def _setting_for(key: str, name: str) -> Optional[Setting]:
    if key in MDM_KEYS:
        return BY_CSP.get((MDM_KEYS[key], name.lower()))
    return BY_REG.get((key, name.lower()))


def _registry_path(key: str, name: str) -> str:
    return f"HKLM\\{KEY_PATHS[key]}\\{name}"


def _entry(p: dict, s: Optional[Setting]) -> dict:
    value = p["value"]
    known_value = True
    if s and s.kind == "enum":
        known_value = value in s.values
    elif s and s.kind in ("flag",):
        known_value = value in (0, 1)
    elif s and s.kind in ("days", "hours", "hour", "minutes", "number"):
        known_value = isinstance(value, int) and (s.kind != "hour" or 0 <= value <= 23)
    return {
        "id": s.id if s else None, "group": s.group if s else "other",
        "key": p["key"], "name": p["name"], "value": value, "origin": p["origin"],
        "kind": s.kind if s and known_value else "raw",
        "registry": _registry_path(p["key"], p["name"]),
        "gpo": {"name": s.gpo, "path": s.gpo_path} if s and s.gpo else None,
        "csp": f"./Device/Vendor/MSFT/Policy/Config/{s.csp_area}/{s.csp}" if s and s.csp else None,
        "legacyWin11": bool(s and s.legacy_win11), "doc": s.doc if s else None,
    }


def _first(entries: list, setting_id: str) -> Optional[dict]:
    """The value of a setting as in effect: a policy before the Settings app; between Group Policy and MDM the
    first one listed (each row keeps its own origin)"""
    return next((e for e in entries if e["id"] == setting_id), None)


def _origins(entries: list, *ids: str) -> list:
    return sorted({e["origin"] for e in entries if e["id"] in ids})


# Automatic updating in effect, per value of the setting that decides it. AUOptions 5 ("allow local admin to
# choose") decides nothing itself: then the client's notification level says what the admin chose.
AU_OPTIONS_STATE = {2: "notifyDownload", 3: "notifyInstall", 4: "scheduled", 7: "notifyRestart"}
MDM_ALLOW_AUTO_UPDATE_STATE = {0: "notifyDownload", 1: "automatic", 2: "automatic", 3: "scheduled", 4: "automatic", 5: "off"}
# IAutomaticUpdates.Settings.NotificationLevel: 0 not configured, 1 disabled, 2 notify before download,
# 3 notify before installation, 4 scheduled installation
NOTIFICATION_LEVEL_STATE = {0: "notConfigured", 1: "off", 2: "notifyDownload", 3: "notifyInstall", 4: "scheduled"}


def automatic_updating(policies: list, au: dict) -> Optional[dict]:
    """Whether the node updates itself, as in effect - one answer for the section, so it never says two things
    about the same switch. IAutomaticUpdates.ServiceEnabled is NOT this: it only says that the components
    automatic updating needs are present and usable (it is true while a policy turns updating off).
    Order: a policy that turns it off (NoAutoUpdate=1, MDM AllowAutoUpdate=5), the Group Policy AUOptions,
    MDM AllowAutoUpdate, else the client's NotificationLevel (which also reflects the policies). `setting`
    is the value that decides, `origin` where a policy comes from (None for the client's own level)."""
    def first(setting_id, wanted=None):
        return next((e for e in policies if e["id"] == setting_id and isinstance(e["value"], int)
                     and (wanted is None or e["value"] in wanted)), None)

    off = first("noAutoUpdate", (1,)) or first("allowAutoUpdate", (5,))
    if off:
        return {"state": "off", "setting": off["id"], "value": off["value"], "origin": off["origin"]}
    for setting_id, table in (("auOptions", AU_OPTIONS_STATE), ("allowAutoUpdate", MDM_ALLOW_AUTO_UPDATE_STATE)):
        e = first(setting_id, tuple(table))
        if e:
            return {"state": table[e["value"]], "setting": setting_id, "value": e["value"], "origin": e["origin"]}
    level = (au or {}).get("notificationLevel")
    if level in NOTIFICATION_LEVEL_STATE:
        return {"state": NOTIFICATION_LEVEL_STATE[level], "setting": "notificationLevel", "value": level, "origin": None}
    return None


def translate(stored: Optional[dict], os_name: Optional[str] = None, os_build: Optional[str] = None,
              now: Optional[datetime] = None) -> dict:
    """The page's view of a node's update client: where it searches (in words), warnings first, the settings
    with their Group Policy / CSP names and value meanings, the state. `stored` is `normalize`'s output (None:
    the agent does not report it yet)."""
    if not stored:
        return {"available": False, "requiredAgent": REQUIRED_AGENT}
    now = now or datetime.now(timezone.utc)
    policies = []
    other = []
    wufb = {}
    # every value as the agent read it, for "Copy raw values" (support, a ticket): bounded by the agent
    raw = [{"key": p["key"], "name": p["name"], "value": p["value"], "origin": p["origin"],
            "registry": _registry_path(p["key"], p["name"])} for p in stored.get("policies") or []]
    for p in stored.get("policies") or []:
        if p["key"] in MDM_KEYS and p["name"].endswith(MDM_HELPER_SUFFIXES):
            continue  # PolicyManager's bookkeeping next to each value
        if p["key"] in WUA_KEYS:
            # Windows Update's own values are never read as a policy (some share a policy's name)
            part = WUA_WUFB.get(p["name"].lower()) if p["key"] == "WuaPolicyState" else None
            if part and isinstance(p["value"], int):
                wufb[part] = bool(p["value"])
            continue
        if p["key"] == "UX":
            ux = UX_SETTINGS.get(p["name"].lower())
            if ux:
                sid, group, kind = ux
                ok = ((kind == "hour" and isinstance(p["value"], int) and 0 <= p["value"] <= 23)
                      or (kind == "flag" and p["value"] in (0, 1))
                      or (kind == "datetime" and _until(p["value"]) is not None))
                policies.append({**_entry(p, None), "id": sid, "group": group, "kind": kind if ok else "raw"})
            continue  # the app's other values: only in rawValues
        s = _setting_for(p["key"], p["name"])
        (policies if s else other).append(_entry(p, s))
    # unknown policy values are shown raw with the settings (never dropped)
    policies += other

    def val(setting_id):
        e = _first(policies, setting_id)
        return e["value"] if e else None

    # ---- where it searches
    service_list = []
    for s in stored.get("services") or []:
        service_list.append({**s, "kind": SERVICE_KINDS.get((s.get("serviceId") or "").lower(), "other")})
    default = next((s for s in service_list if s.get("isDefaultAUService")), None)
    wsus_url = val("wuServer")
    mdm_url = next((e["value"] for e in policies if e["id"] == "wuServer" and e["origin"] == "mdm"), None)
    use_wsus = val("useWuServer") == 1 or mdm_url is not None
    deferrals = [e for e in policies if e["id"] in DEFERRAL_IDS and e["value"] not in (None, 0, "")]
    mdm_update = any(e["origin"] == "mdm" and e["key"] == "MdmUpdate" for e in policies)
    classes = {SOURCE_CLASS_IDS[e["id"]]: ("wsus" if e["value"] == 1 else "windowsUpdate")
               for e in policies if e["id"] in SOURCE_CLASS_IDS and e["value"] in (0, 1)}
    no_internet = val("doNotConnectToWindowsUpdateInternetLocations") == 1
    build = stored.get("osBuild")
    if build is None and os_build:
        m = re.match(r"^(?:10\.0\.)?(\d{5})", os_build.strip())
        build = int(m.group(1)) if m else None
    windows11 = bool(build and build >= 22000 and "server" not in ((stored.get("osEdition") or "") + (os_name or "")).lower())
    # dual scan (WSUS + deferral policies -> also Windows Update) exists on Windows 10 and Windows Server only:
    # Windows 11 keeps WSUS as the source unless the source per update class says otherwise (Microsoft, wufb-wsus)
    dual_scan = bool(use_wsus and wsus_url and deferrals and val("disableDualScan") != 1 and not classes and not windows11)

    if stored.get("configMgrClient"):
        kind = "configMgr"
    elif use_wsus and wsus_url:
        kind = "wsus"
    elif default and default["kind"] == "wsus":
        kind = "wsus"
    elif deferrals or mdm_update or classes:
        kind = "wufb"
    elif default and default["kind"] in ("microsoftUpdate", "windowsUpdate"):
        kind = default["kind"]
    elif default:
        kind = "other"
    else:
        kind = "unknown"
    fallback = None
    if kind in ("wsus", "configMgr"):
        fallback = "blocked" if no_internet else "dualScan" if dual_scan else "none"
    source = {"kind": kind, "url": wsus_url if kind in ("wsus", "configMgr") else None,
              "defaultService": default.get("name") if default else None, "fallback": fallback,
              "classes": classes or None, "targetGroup": val("targetGroup") if val("targetGroupEnabled") == 1 else None,
              "alsoMicrosoftProducts": any(s["kind"] == "microsoftUpdate" for s in service_list)}

    # ---- warnings (most severe first)
    au = stored.get("autoUpdate") or {}
    updating = automatic_updating(policies, au)
    warnings = []
    if updating and updating["state"] == "off" and updating["origin"]:
        warnings.append({"id": "autoUpdatesOff", "severity": "bad",
                         "origins": [e["origin"] for e in policies if (e["id"] == "noAutoUpdate" and e["value"] == 1) or (e["id"] == "allowAutoUpdate" and e["value"] == 5)]})
    elif updating and updating["state"] == "off":
        warnings.append({"id": "autoUpdatesOffLocal", "severity": "bad", "origins": ["local"]})
    if au.get("serviceEnabled") is False:
        warnings.append({"id": "componentsMissing", "severity": "bad", "origins": []})
    access = [e for e in policies if e["id"] in ("disableWindowsUpdateAccess", "setDisableUxWuAccess") and e["value"] == 1]
    if access:
        warnings.append({"id": "wuAccessDisabled", "severity": "bad", "origins": sorted({e["origin"] for e in access}),
                         "settings": sorted({e["id"] for e in access})})
    wuauserv = next((s for s in stored.get("windowsServices") or [] if s.get("name") == "wuauserv"), None)
    if wuauserv and (wuauserv.get("startType") or "").lower() == "disabled":
        warnings.append({"id": "serviceDisabled", "severity": "bad", "origins": [], "service": "wuauserv"})
    if use_wsus and not wsus_url:
        warnings.append({"id": "wsusWithoutUrl", "severity": "warn", "origins": _origins(policies, "useWuServer")})
    if wsus_url and val("wuStatusServer") is None and not mdm_url:
        warnings.append({"id": "wsusWithoutStatusServer", "severity": "warn", "origins": _origins(policies, "wuServer")})
    if dual_scan:
        warnings.append({"id": "dualScan", "severity": "warn", "origins": sorted({e["origin"] for e in deferrals})})
    pause = next((e for e in policies if e["id"] == "uxPauseUpdatesUntil"), None)
    until = _until(pause["value"]) if pause else None
    if until and until > now:
        warnings.append({"id": "updatesPaused", "severity": "warn", "origins": ["local"], "until": until.isoformat()})
    if stored.get("errors"):
        warnings.append({"id": "partsNotReadable", "severity": "info", "origins": [], "errors": stored["errors"]})

    group_order = ("source", "automatic", "deferral", "restart", "access", "delivery", "other")
    policies.sort(key=lambda e: (group_order.index(e["group"]) if e["group"] in group_order else 99,
                                 _CATALOG_ORDER.get(e["id"], 999), e["name"].lower(), e["origin"]))
    do = next((e for e in policies if e["id"] == "doDownloadMode"), None)
    return {
        "available": True,
        "source": source,
        "warnings": warnings,
        "services": service_list,
        "settings": policies,
        "rawValues": raw,
        "state": {
            "wufbApplied": wufb or None,
            "automaticUpdates": au or None,
            "automaticUpdating": updating,
            "windowsServices": stored.get("windowsServices") or [],
            "deliveryOptimization": do["value"] if do else None,
            "rebootPending": stored.get("rebootPending"),
            "configMgrClient": bool(stored.get("configMgrClient")),
            "wsusServer": bool(stored.get("wsusServer")),
            "groupPolicyObjects": stored.get("groupPolicyObjects") or [],
            "groupPolicyCacheRead": bool(stored.get("groupPolicyCacheRead")),
        },
        "os": {"name": windows_name(build, stored.get("osEdition"), os_name), "build": build,
               "displayVersion": stored.get("osDisplayVersion"), "edition": stored.get("osEdition")},
        "windows11": windows11,
        "sources": list(SOURCES),
    }


_CATALOG_ORDER = {s.id: i for i, s in enumerate(CATALOG)}
_CATALOG_ORDER.update({"uxActiveHoursStart": _CATALOG_ORDER["activeHoursEnd"] + 0.1, "uxActiveHoursEnd": _CATALOG_ORDER["activeHoursEnd"] + 0.2,
                       "uxPauseUpdatesUntil": 900, "uxLatestAsSoonAsAvailable": 901, "uxMeteredDownload": 902, "uxOtherMicrosoftProducts": 903})


def source_kind(stored: Optional[dict]) -> Optional[str]:
    """The update source in one word (wsus, configMgr, wufb, microsoftUpdate, windowsUpdate, other, unknown),
    stored next to the data for the nodes list's filter; None without data"""
    return translate(stored)["source"]["kind"] if stored else None
