#!/usr/bin/env bash
# Test-only accounts: octo-test-admin (password, sudo) and legacy-push (password, the old way of pushing).
set -euo pipefail
useradd --create-home --shell /bin/bash octo-test-admin
echo 'octo-test-admin:octo-test-admin-password' | chpasswd
echo 'octo-test-admin ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/octo-test-admin
useradd --create-home --shell /bin/bash legacy-push
echo 'legacy-push:octo-test-legacy-password' | chpasswd
ssh-keygen -A >/dev/null
# a test host CA (@cert-authority): it signs the Ed25519 host key for this container's address and a test name;
# only its public key stays (/etc/ssh/test-host-ca.pub), the CA's private key is removed right away
ssh-keygen -q -t ed25519 -N '' -C test-host-ca -f /tmp/test-host-ca
ssh-keygen -q -s /tmp/test-host-ca -h -I test-host -n "$(hostname -i | awk '{print $1}'),srv-ca.example.com" -V -5m:+1d \
  /etc/ssh/ssh_host_ed25519_key.pub
cp /tmp/test-host-ca.pub /etc/ssh/test-host-ca.pub && rm -f /tmp/test-host-ca /tmp/test-host-ca.pub
mkdir -p /run/sshd
cat > /etc/ssh/sshd_config.d/test.conf <<'CONF'
PasswordAuthentication yes
KbdInteractiveAuthentication no
UseDNS no
LogLevel VERBOSE
# the test fails logins on purpose; OpenSSH 9.8+ would then refuse this address for a while
PerSourcePenalties no
HostCertificate /etc/ssh/ssh_host_ed25519_key-cert.pub
CONF
touch /ready
exec /usr/sbin/sshd -D -e
