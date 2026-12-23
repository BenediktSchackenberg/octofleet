#!/usr/bin/env bash
# Provisions the test domain EXAMPLE.TEST and runs the DC in the foreground. Expects /tls/{ca.pem,dc.pem,dc.key}
# (made by run.sh: a test CA and the DC's LDAPS certificate it signed). Writes /ready when the directory is filled.
# Invented names and test-only passwords: nothing here is a real account.
set -euo pipefail
ADMIN_PASS='Adm1n-Test-Only-2026!'
READER_PASS='Reader-Test-Only-2026!'
IP=$(hostname -i | awk '{print $1}')
# Samba wants the key owned by root and readable only by it
install -d -m 700 /etc/samba/tls && install -m 600 /tls/dc.key /tls/dc.pem /tls/ca.pem /etc/samba/tls/
samba-tool domain provision --realm=EXAMPLE.TEST --domain=EXAMPLE --server-role=dc --dns-backend=SAMBA_INTERNAL \
  --host-name=dc1 --host-ip="$IP" --adminpass="$ADMIN_PASS" \
  --option="tls enabled = yes" --option="tls keyfile = /etc/samba/tls/dc.key" \
  --option="tls certfile = /etc/samba/tls/dc.pem" --option="tls cafile = /etc/samba/tls/ca.pem" --option="dns forwarder = 127.0.0.1" \
  --option="log level = 1 ldapsrv:5" --option="debug prefix timestamp = yes" --option="debug hires timestamp = yes" \
  --option="debug pid = yes" >/tmp/provision.log 2>&1 \
  || { tail -20 /tmp/provision.log; exit 1; }
cp /var/lib/samba/private/krb5.conf /etc/krb5.conf
samba-tool ou create "OU=Workstations,DC=example,DC=test" >/dev/null
samba-tool ou create "OU=Lab,OU=Workstations,DC=example,DC=test" >/dev/null
samba-tool ou create "OU=Servers,DC=example,DC=test" >/dev/null
# the read account: a plain domain user, no admin rights
samba-tool user create svc-octofleet "$READER_PASS" >/dev/null
# computers with the attributes discovery reads; one DC down in DNS (dc2 points nowhere) for the failover test
ldif=/tmp/computers.ldif; : > "$ldif"
add() {  # name ou os logon-filetime pwd-filetime
  cat >> "$ldif" <<LDIF
dn: CN=$1,$2,DC=example,DC=test
objectClass: computer
cn: $1
sAMAccountName: $1\$
dNSHostName: ${1,,}.example.test
operatingSystem: $3
lastLogonTimestamp: $4
userAccountControl: 4096

LDIF
}
add PC-0101 "OU=Workstations" "Windows 11 Enterprise" 134000000000000000
add PC-0102 "OU=Workstations" "Windows 11 Enterprise" 134000000000000000
add PC-0103 "OU=Workstations" "Windows 10 Enterprise" 134000000000000000
add PC-0104 "OU=Workstations" "Windows 11 Pro" 134000000000000000
add PC-0105 "OU=Workstations" "Windows 11 Enterprise" 134000000000000000
add LAB-01 "OU=Lab,OU=Workstations" "Windows 11 Enterprise" 134000000000000000
add SRV-01 "OU=Servers" "Windows Server 2025 Standard" 134000000000000000
add SRV-02 "OU=Servers" "Windows Server 2022 Standard" 134000000000000000
ldbadd -H /var/lib/samba/private/sam.ldb "$ldif" >/dev/null
# the log goes to /var/log/samba/log.samba, one line per message with time (UTC, microseconds) and pid: run.sh prints
# it when the tests fail (ldapsrv:5 logs each search with the client's address, TLS errors, the serving worker)
samba --foreground --no-process-group >/tmp/samba.log 2>&1 &
pid=$!
for _ in $(seq 1 60); do
  if samba-tool dns query 127.0.0.1 example.test @ A -U Administrator --password="$ADMIN_PASS" >/dev/null 2>&1; then break; fi
  sleep 1
done
samba-tool dns add 127.0.0.1 example.test dc2 A 127.0.0.1 -U Administrator --password="$ADMIN_PASS" >/dev/null
samba-tool dns add 127.0.0.1 _msdcs.example.test _ldap._tcp.dc SRV "dc2.example.test 389 0 100" \
  -U Administrator --password="$ADMIN_PASS" >/dev/null
touch /ready
wait $pid
