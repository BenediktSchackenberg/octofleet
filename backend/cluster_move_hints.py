"""Why a virtual machine did not move: short hints for the reasons Hyper-V names most often.

A hint is found by the error code in the event's text (the same in every language) or by the event's ID, never by its
words. Its cause and what to do come from Microsoft's page "Troubleshoot live migration issues" (SOURCE, CC BY 4.0), told in
our own words. A code without a clear answer there has no hint: the event itself is shown.
"""
import re
from typing import Optional

SOURCE = "https://learn.microsoft.com/en-us/troubleshoot/windows-server/virtualization/troubleshoot-live-migration-issues"
VMMS = "Microsoft-Windows-Hyper-V-VMMS"
HIGH_AVAILABILITY = "Microsoft-Windows-Hyper-V-High-Availability"

# key -> (error codes, events, cause, what to do); the same words as clusterRuns.moveHints in the locales (a test compares)
HINTS = {
    "not_owner": ((0x80071398,), (),
                  "The other node is not a possible owner of the virtual machine.",
                  "Allow every node as possible owner of the virtual machine and of its configuration resource."),
    "cluster_network": ((0x000013AB,), (),
                        "No cluster network was available for the move.",
                        "Check with Get-ClusterNetwork that a network allows cluster communication."),
    "blocked": ((0x8007271D,), (),
                "Windows was not allowed to open the connection.",
                "Check the firewall and the antivirus exclusions, and that TCP ports 6600 and 3343 listen on both nodes."),
    "refused": ((0x8007274D, 0x80072746), (),
                "The other node refused or closed the connection.",
                "Check that TCP ports 6600 and 3343 listen on both nodes, and the cluster networks with Get-ClusterNetwork."),
    "memory": ((0x800705AA, 0x8007000E), (),
               "The other node did not have enough free memory.",
               "Free memory there: turn off virtual machines or give this one less."),
    "iso": ((0xC03A0014,), (),
            "An ISO file is still attached to the virtual machine and cannot be opened on the other node.",
            "Set the virtual machine's DVD drive to None."),
    "credentials": ((0x8009030D, 0x8009030E), (),
                    "The nodes could not sign in to each other for the move.",
                    "Use Kerberos for live migrations on both nodes and set up constrained delegation for them in Active Directory."),
    "no_switch": ((), ((HIGH_AVAILABILITY, 21159), (HIGH_AVAILABILITY, 21125)),
                  "A virtual switch of the virtual machine does not exist on the other node.",
                  "Give the virtual switch the same name on every node, then refresh the virtual machine's configuration in the cluster."),
    "processor": ((), ((VMMS, 24004), (VMMS, 24016), (VMMS, 24018)),
                  "The virtual machine uses processor features that the other node does not have.",
                  "Turn on processor compatibility in the virtual machine's settings and compare the BIOS settings of the nodes."),
    "limit": ((), ((VMMS, 21000), (VMMS, 21001)),
              "Too many moves ran at the same time.",
              "Wait for the other moves, or allow more simultaneous live migrations in the Hyper-V settings."),
}
_BY_CODE = {code: key for key, (codes, _, _, _) in HINTS.items() for code in codes}
_BY_EVENT = {event: key for key, (_, events, _, _) in HINTS.items() for event in events}
CODE = re.compile(r"\b0x([0-9A-Fa-f]{4,8})\b")


def hint(event: dict) -> Optional[str]:
    """The hint of one event (its key), None: the page has no clear answer for it"""
    if (key := _BY_EVENT.get((event.get("provider"), event.get("id")))) is not None:
        return key
    for code in CODE.findall(str(event.get("text") or "")):
        if (key := _BY_CODE.get(int(code, 16))) is not None:
            return key
    return None


def text(key: str) -> str:
    _, _, cause, todo = HINTS[key]
    return f"{cause} {todo}"
