#!/usr/bin/env bash
# A self-signed certificate with a BMC-like subject (invented), snmpd (users in snmpd.conf) and the Python services
set -euo pipefail
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 30 -keyout /key.pem -out /cert.pem \
  -subj "/CN=bmc-srv-01.example.com/OU=iLO/O=Example Server Vendor" -addext "subjectAltName=DNS:bmc-srv-01.example.com" 2>/dev/null
/usr/sbin/snmpd -f -Lf /var/log/snmpd.log -C -c /etc/snmp/snmpd.conf &
python3 /services.py &
for i in $(seq 1 50); do
  if python3 - <<'PY' 2>/dev/null; then break; fi
import socket
for port in (80, 443, 9100):
    socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
PY
  sleep 0.2
done
touch /ready
wait -n
