"""Secure Boot certificate rollout (2011 -> 2023) as readiness issues.

Microsoft's 2011 Secure Boot CAs expired in 2026 (KEK CA 2011 and UEFI CA 2011 in June, Windows
Production PCA 2011 in October). A device without the 2023 certificates still boots and gets normal
updates, but no new boot manager and no new revocations (dbx). The Windows agent reads the firmware
stores, Windows' servicing state and the boot manager's signer (SecureBootCertificates.cs) and sends
them as `secureBoot.certificates`; they are stored in security_current.secure_boot_certs.
"""

from typing import Any, Optional


def secure_boot_issues(enabled: Optional[bool], certs: Any) -> list[dict]:
    """Issues of one node, as structured dicts (kind, severity, details):

    - secureBootCerts2011: the KEK or db lacks the 2023 certificate (warning)
    - secureBootUpdatePending: both are there, but Windows' servicing status is not Updated yet (info)
    - secureBootUpdateError: Windows reports an error for the rollout (warning)
    - bootManager2011: the 2023 CA is in db, but the boot manager is still signed with the 2011 PCA (warning).
      Not when the 2011 PCA is revoked (in dbx): a device that boots with Secure Boot on then cannot be
      running a 2011-signed boot manager - the file the agent reads is the one Windows keeps, and
      Windows keeps the 2011 one in boot\\EFI next to the 2023 one in boot\\EFI_EX

    Nothing when Secure Boot is off or unknown, or the agent sends no certificate data (older agents):
    an unknown answer (null) never counts as missing.
    """
    if enabled is not True or not isinstance(certs, dict):
        return []
    issues = []
    kek, db = certs.get("kek2023"), certs.get("windowsUefiCa2023")
    status = certs.get("uefiCa2023Status")
    if kek is False or db is False:
        missing = [name for name, present in (("Microsoft Corporation KEK 2K CA 2023", kek),
                                              ("Windows UEFI CA 2023", db)) if present is False]
        issues.append({"kind": "secureBootCerts2011", "missing": missing, "status": status, "severity": "warning"})
    elif kek is True and db is True and status and status != "Updated":
        issues.append({"kind": "secureBootUpdatePending", "status": status, "severity": "info"})
    error = certs.get("uefiCa2023Error")
    if isinstance(error, int) and error != 0:
        issues.append({"kind": "secureBootUpdateError", "error": f"0x{error & 0xFFFFFFFF:08X}", "severity": "warning"})
    boot_manager = certs.get("bootManager") if isinstance(certs.get("bootManager"), dict) else {}
    if db is True and certs.get("pca2011Revoked") is not True and boot_manager.get("signed2011") is True:
        issues.append({"kind": "bootManager2011", "issuer": boot_manager.get("issuer"), "severity": "warning"})
    return issues


ISSUE_TEXTS = {
    "secureBootCerts2011": "Secure Boot has only the 2011 certificates (expired 2026): no new boot manager or revocation updates",
    "secureBootUpdatePending": "Secure Boot certificate update: {status}",
    "secureBootUpdateError": "Secure Boot certificate update failed ({error})",
    "bootManager2011": "Boot manager still signed with the 2011 certificate",
}
