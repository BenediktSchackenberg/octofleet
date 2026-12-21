# The agent side of the Samba AD test (tests/samba-ad-agent/run.sh): the .NET SDK with MIT Kerberos (kinit with the machine
# account's keytab), Cyrus SASL's GSSAPI module for libldap, ldap-utils for the unsealed control query and tcpdump
# for the capture that proves the agent's LDAP traffic is sealed.
FROM mcr.microsoft.com/dotnet/sdk:10.0@sha256:aff8e56307cc2389d1b07d60a2d9512402361d445be6e24630e1edf89ae50bcd
RUN apt-get update && apt-get install -y --no-install-recommends \
        krb5-user libsasl2-modules-gssapi-mit ldap-utils tcpdump \
    && rm -rf /var/lib/apt/lists/*
ENV DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1
