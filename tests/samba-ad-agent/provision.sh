#!/usr/bin/env bash
# Provisions the test domain EXAMPLE.TEST and runs the DC in the foreground; writes /ready when the directory is
# filled. COMPUTERS (default 25) computer objects in OU=Workstations (one in OU=Lab below it), two in OU=Servers,
# and the discovery nodes' machine accounts WS-A$ and WS-B$, whose keys are exported to /shared/ws-a.keytab and
# /shared/ws-b.keytab (the agent's computer account, as LocalSystem has it on a Windows member). One computer has
# the operatingSystem MARKER-OS-7F3A9C, which the test looks for in the captured LDAP traffic (it must not be there:
# the traffic is sealed). dc2.example.test is in DNS but answers nowhere (a DC that is down).
# Invented names and test-only passwords: nothing here is a real account.
set -euo pipefail
ADMIN_PASS='Adm1n-Test-Only-2026!'
COMPUTERS=${COMPUTERS:-25}
IP=$(hostname -i | awk '{print $1}')
start=$(date +%s)
samba-tool domain provision --realm=EXAMPLE.TEST --domain=EXAMPLE --server-role=dc --dns-backend=SAMBA_INTERNAL \
  --host-name=dc1 --host-ip="$IP" --adminpass="$ADMIN_PASS" --option="dns forwarder = 127.0.0.1" \
  >/tmp/provision.log 2>&1 || { tail -20 /tmp/provision.log; exit 1; }
cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
samba-tool ou create "OU=Workstations,DC=example,DC=test" >/dev/null
samba-tool ou create "OU=Lab,OU=Workstations,DC=example,DC=test" >/dev/null
samba-tool ou create "OU=Servers,DC=example,DC=test" >/dev/null
# the discovery nodes: domain members with a machine account and its keys
for ws in WS-A WS-B; do
  samba-tool computer create "$ws" >/dev/null
  # a machine password (random, kept only as keys in the keytab), as a domain join sets one
  samba-tool user setpassword "$ws\$" --newpassword="$(head -c 24 /dev/urandom | base64)Aa1!" >/dev/null
  samba-tool domain exportkeytab "/shared/${ws,,}.keytab" --principal="$ws\$" -H /var/lib/samba/private/sam.ldb >/dev/null
done
chmod 644 /shared/*.keytab
# computers with the attributes discovery reads (lastLogonTimestamp and pwdLastSet as FILETIME)
ldif=/tmp/computers.ldif
awk -v n="$COMPUTERS" 'BEGIN {
  for (i = 1; i <= n; i++) {
    name = sprintf("PC-%05d", i); ou = (i == 1) ? "OU=Lab,OU=Workstations" : "OU=Workstations";
    os = (i == 2) ? "MARKER-OS-7F3A9C" : (i % 3 ? "Windows 11 Enterprise" : "Windows 10 Enterprise");
    printf "dn: CN=%s,%s,DC=example,DC=test\nobjectClass: computer\ncn: %s\nsAMAccountName: %s$\n", name, ou, name, name;
    printf "dNSHostName: %s.example.test\noperatingSystem: %s\nlastLogonTimestamp: 134100000000000000\n", tolower(name), os;
    printf "userAccountControl: 4096\n\n";
  }
  for (i = 1; i <= 2; i++) {
    name = sprintf("SRV-%02d", i);
    printf "dn: CN=%s,OU=Servers,DC=example,DC=test\nobjectClass: computer\ncn: %s\nsAMAccountName: %s$\n", name, name, name;
    printf "dNSHostName: %s.example.test\noperatingSystem: Windows Server 2025 Standard\nuserAccountControl: 4096\n\n", tolower(name);
  }
}' > "$ldif"
# in chunks of 5,000 objects: one ldbadd transaction of 50,000 objects runs out of memory
awk -v RS= -v ORS='\n\n' -v base="$ldif" '{ print > (base "." int((NR - 1) / 5000)) }' "$ldif"
for part in "$ldif".*; do ldbadd -H /var/lib/samba/private/sam.ldb "$part" >/dev/null; rm -f "$part"; done
echo "provisioned with $COMPUTERS computers in $(( $(date +%s) - start )) s"
samba -i --debug-stdout >/tmp/samba.log 2>&1 &
pid=$!
for _ in $(seq 1 120); do
  if samba-tool dns query 127.0.0.1 example.test @ A -U Administrator --password="$ADMIN_PASS" >/dev/null 2>&1; then break; fi
  sleep 1
done
samba-tool dns add 127.0.0.1 example.test dc2 A 127.0.0.1 -U Administrator --password="$ADMIN_PASS" >/dev/null
touch /ready
wait $pid
