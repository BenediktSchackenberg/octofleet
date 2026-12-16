/** The grey examples (placeholders) of the discovery forms: invented names, the same in every language. */
export const EXAMPLES = {
  dc: "dc01.example.com",
  domain: "example.com",
  upn: "svc-octofleet@example.com",
  sshUser: "octo-install",
  scope: "*.example.com",
  baseDns: "OU=Workstations,DC=example,DC=com\nOU=Servers,DC=example,DC=com",
  filter: "(operatingSystem=Windows*)",
  cidr: "10.0.0.0/24",
  manualTarget: "srv-01.example.com",
  ou: "OU=Workstations",
  ignoreCidr: "10.50.0.0/16",
  ignorePattern: "lab-*",
  ruleSample: "SSH-2.0-OpenSSH_9.9",
  rulePattern: "^SSH-2\\.0-OpenSSH_9\\.9$",
  ruleOs: "Example OS 4",
  pem: "-----BEGIN CERTIFICATE-----\nMIIDdzCCAl+gAwIBAgIQ...\n-----END CERTIFICATE-----",
} as const;
