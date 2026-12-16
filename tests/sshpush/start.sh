#!/usr/bin/env bash
# Test-only accounts: octo-test-admin (password, sudo) and legacy-push (password, the old way of pushing).
set -euo pipefail
useradd --create-home --shell /bin/bash octo-test-admin
echo 'octo-test-admin:octo-test-admin-password' | chpasswd
echo 'octo-test-admin ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/octo-test-admin
useradd --create-home --shell /bin/bash legacy-push
echo 'legacy-push:octo-test-legacy-password' | chpasswd
ssh-keygen -A >/dev/null
mkdir -p /run/sshd
cat > /etc/ssh/sshd_config.d/test.conf <<'CONF'
PasswordAuthentication yes
KbdInteractiveAuthentication no
UseDNS no
LogLevel VERBOSE
# the test fails logins on purpose; OpenSSH 9.8+ would then refuse this address for a while
PerSourcePenalties no
CONF
touch /ready
exec /usr/sbin/sshd -D -e
