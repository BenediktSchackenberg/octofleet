/**
 * The OU path of an AD computer's distinguished name, top down, without the computer's own name and the domain:
 * "CN=PC-0101,OU=Workstations,OU=Units,DC=example,DC=com" -> "Units/Workstations"; a container such as
 * CN=Computers keeps its name ("Computers"). The full DN is the cell's hover text.
 */
export function ouPath(dn: string | null | undefined): string {
  if (!dn) return "";
  // split at commas that are not escaped (a name may contain "\,")
  const parts = dn.split(/(?<!\\),/).map((part) => part.trim()).filter(Boolean);
  if (parts.length && /^CN=/i.test(parts[0]) && parts.length > 1) parts.shift();
  const path = parts.filter((part) => !/^DC=/i.test(part)).map((part) => part.replace(/^(OU|CN)=/i, "").replace(/\\(.)/g, "$1"));
  return path.length ? path.reverse().join("/") : dn;
}
