# An OpenSSH server for the SSH push test (tests/sshpush/run.sh): Debian 13's OpenSSH and sudo, pinned by the base
# image digest and the package versions (when Debian replaces a version with a security update, apt can no longer
# fetch it: bump OPENSSH_VERSION / SUDO_VERSION to what `apt-cache policy` shows). One admin user with a password and full sudo (stands in for the person who
# runs the setup commands) and one password account from before keys; its Ed25519 host key carries a certificate of a
# test host CA. Everything here is invented and test-only.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
ARG OPENSSH_VERSION=1:10.0p1-7+deb13u4
ARG SUDO_VERSION=1.9.16p2-3+deb13u5
RUN apt-get update && apt-get install -y --no-install-recommends "openssh-server=$OPENSSH_VERSION" "sudo=$SUDO_VERSION" \
    && rm -rf /var/lib/apt/lists/*
COPY start.sh /
ENTRYPOINT ["bash", "/start.sh"]
