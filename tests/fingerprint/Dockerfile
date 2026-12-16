# Stand-in services for the fingerprinting integration test (tests/fingerprint/run.sh): net-snmp's snmpd with a
# test community and two SNMPv3 users, and small Python services (services.py) - a TLS web server with a BMC-like
# certificate, a Redfish service root, a redirect on port 80, a listener on 9100 and an RMCP pong on 623/udp.
# Everything here is invented and test-only.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update && apt-get install -y --no-install-recommends snmpd openssl python3 \
    && rm -rf /var/lib/apt/lists/*
COPY snmpd.conf /etc/snmp/snmpd.conf
COPY services.py start.sh /
ENTRYPOINT ["bash", "/start.sh"]
