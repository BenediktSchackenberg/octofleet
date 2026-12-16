/** The device kinds of discovery_classify.KINDS, in the order the filters list them */
export const KINDS = ["linux", "windows", "storage", "appliance", "switch", "printer", "bmc", "hypervisor", "vm", "computer", "cluster",
  "unknown"] as const;

/** A device's type (discovery_classify.TYPES): the kind, with Linux/Windows (an OS) made a server or a PC */
export const TYPES = ["vm", "pc", "server", "storage", "switch", "printer", "bmc", "hypervisor", "appliance", "cluster", "unknown"] as const;
/** Its operating system family (discovery_classify.OS_FAMILIES), derived apart from the type */
export const OS_FAMILIES = ["windows", "linux", "other", "unknown"] as const;
