# A Samba AD domain controller for the AD discovery integration test (tests/samba-ad-agent/run.sh): Debian's maintained
# samba-ad-dc package on a pinned Debian 13 image. The domain is provisioned when the container starts.
# Carried over from the Samba test of the LDAPS mode (fix/discovery-setup, c1489ebd7).
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update && apt-get install -y --no-install-recommends \
        samba-ad-dc samba-ad-provision samba-dsdb-modules samba-vfs-modules ldb-tools \
    && rm -rf /var/lib/apt/lists/* /etc/samba/smb.conf
COPY provision.sh /provision.sh
ENTRYPOINT ["bash", "/provision.sh"]
