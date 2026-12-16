"""SSH keys of the installation (client push) accounts.

Each SSH account has its own Ed25519 key pair. The private key is stored encrypted with OCTOFLEET_DISCOVERY_KEY and
never leaves the server; the admin puts the public key on the targets as one authorized_keys line that names the
account (comment `octofleet-push-<account uuid>`), limits it to the server's addresses (`from=`) and forbids
forwarding. After a successful install the server can remove exactly that line again (by its comment).
"""
import ipaddress
import os
import shlex
from uuid import UUID

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

# the dedicated account and where it stages the installer; the sudoers line names this path
PUSH_USER = "octofleet-push"
STAGE_DIR = "octofleet-stage"
OPTIONS = "no-agent-forwarding,no-port-forwarding,no-X11-forwarding"
MAX_FROM = 32


async def ensure_schema(pool):
    async with pool.acquire() as conn:
        await conn.execute("""
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS auth text NOT NULL DEFAULT 'password'
                CHECK (auth IN ('password', 'key'));
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS public_key text;
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS previous_public_key text;
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS key_from text[];
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS key_created_at timestamptz;
            ALTER TABLE discovery_credentials ADD COLUMN IF NOT EXISTS remove_after_install boolean NOT NULL DEFAULT true;
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS access_removal text;
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS access_error text;
            ALTER TABLE client_push_jobs ADD COLUMN IF NOT EXISTS access_removed_at timestamptz;
        """)


def generate() -> tuple[bytes, str]:
    """A new Ed25519 key pair: the private key (OpenSSH format, unencrypted - the caller encrypts it) and the
    public key as `ssh-ed25519 AAAA...`."""
    key = ed25519.Ed25519PrivateKey.generate()
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                                serialization.NoEncryption())
    public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    return private, public.decode("ascii")


def comment(account_id: UUID | str) -> str:
    return f"octofleet-push-{UUID(str(account_id))}"


def check_from(entries: list[str] | None) -> list[str]:
    """The `from=` list: IPv4/IPv6 addresses or networks only (sshd would also take host names, but those need a
    reverse lookup the target trusts). Raises ValueError with what is wrong."""
    result: list[str] = []
    for entry in entries or []:
        entry = entry.strip()
        if not entry:
            continue
        try:
            network = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            raise ValueError(f"{entry!r} is not an IP address or network (e.g. 192.0.2.10 or 192.0.2.0/24)") from None
        text = str(network.network_address) if network.num_addresses == 1 else str(network)
        if text not in result:
            result.append(text)
    if len(result) > MAX_FROM:
        raise ValueError(f"at most {MAX_FROM} addresses or networks")
    return result


def authorized_line(public_key: str, account_id: UUID | str, addresses: list[str] | None) -> str:
    """The authorized_keys line for the targets. Without addresses no `from=` (the UI warns)."""
    options = (f'from="{",".join(addresses)}",' if addresses else "") + OPTIONS
    return f"{options} {public_key} {comment(account_id)}"


def outbound_addresses() -> list[str]:
    """The default from= of a new key: OCTOFLEET_PUSH_FROM, else nothing (from= left out, and the account warns).
    Never a guess from this server's own addresses: in the standard install the backend runs in a container, and
    the targets see the Docker host's address, never the container's - a line limited to that could never log in.
    The account's Test reads the address the target really sees ($SSH_CLIENT) and offers it."""
    configured = os.getenv("OCTOFLEET_PUSH_FROM", "").strip()
    if not configured:
        return []
    try:
        return check_from(configured.split(","))
    except ValueError:
        return []


def in_container() -> bool:
    """Whether this process runs in a container (Docker, containerd, Kubernetes, Podman)."""
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    try:
        with open("/proc/1/cgroup", encoding="ascii", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return False
    return any(word in text for word in ("docker", "containerd", "kubepods", "libpod"))


def container_networks(route_file: str = "/proc/net/route", contained: bool | None = None) -> list[str]:
    """The IPv4 networks this container is attached to (its directly connected routes): addresses there are the
    container's own, which targets outside never see. Empty when not in a container."""
    if not (in_container() if contained is None else contained):
        return []
    found: list[str] = []
    try:
        with open(route_file, encoding="ascii") as handle:
            lines = handle.read().splitlines()[1:]
    except OSError:
        return []
    for line in lines:
        fields = line.split()
        if len(fields) < 8 or fields[2] != "00000000" or fields[1] == "00000000":
            continue  # only directly connected networks, not the default route
        address = ipaddress.IPv4Address(int(fields[1], 16).to_bytes(4, "little"))
        mask = ipaddress.IPv4Address(int(fields[7], 16).to_bytes(4, "little"))
        network = str(ipaddress.IPv4Network(f"{address}/{mask}", strict=False))
        if network not in found:
            found.append(network)
    return found


def container_entries(entries: list[str] | None, networks: list[str]) -> list[str]:
    """The from= entries that lie in (or contain) one of the container's own networks."""
    nets = [ipaddress.ip_network(n) for n in networks]
    hits = []
    for entry in entries or []:
        try:
            value = ipaddress.ip_network(entry, strict=False)
        except ValueError:
            continue
        if any(value.version == n.version and (value.subnet_of(n) or n.subnet_of(value)) for n in nets):
            hits.append(entry)
    return hits


def allows(entries: list[str] | None, address: str) -> bool:
    """Whether a from= list lets `address` in (an empty list: any address)."""
    if not entries:
        return True
    value = ipaddress.ip_address(address)
    return any(value in ipaddress.ip_network(entry, strict=False) for entry in entries)


def seen_from(ssh_client: str) -> str | None:
    """The address in $SSH_CLIENT ("<address> <port> <port>"): the one the target saw this connection come from."""
    first = (ssh_client or "").strip().split(" ")[0]
    try:
        return str(ipaddress.ip_address(first))
    except ValueError:
        return None


def setup_command(line: str, user: str = PUSH_USER) -> str:
    """The commands an admin runs on a Linux target (as root) for a key account: the dedicated user, the key line,
    and a sudoers line that lets it start the staged installer as root."""
    home = f"/home/{user}"
    sudoers = f"{user} ALL=(root) NOPASSWD: {home}/{STAGE_DIR}/install.sh"
    return "\n".join([
        f"id {user} >/dev/null 2>&1 || useradd --create-home --shell /bin/sh {user}",
        f"install -d -m 700 -o {user} -g {user} {home}/.ssh",
        f"echo {shlex.quote(line)} >> {home}/.ssh/authorized_keys",
        f"chown {user}: {home}/.ssh/authorized_keys && chmod 600 {home}/.ssh/authorized_keys",
        f"echo {shlex.quote(sudoers)} > /etc/sudoers.d/{user} && chmod 440 /etc/sudoers.d/{user} && visudo -cf /etc/sudoers.d/{user}",
    ])


def removal_command(account_id: UUID | str) -> str:
    """Remote shell: remove every authorized_keys line of the logged-in user whose last field is this account's
    comment (the current and a rotated key), nothing else; prints how many lines were removed. The file is
    rewritten in place (cat >), so its owner and mode stay."""
    mark = shlex.quote(comment(account_id))
    return ("f=\"$HOME/.ssh/authorized_keys\"; t=\"$f.octofleet.$$\"; "
            "before=$(awk 'END{print NR}' \"$f\") && "
            f"awk -v c={mark} '$NF != c' \"$f\" > \"$t\" && "
            "after=$(awk 'END{print NR}' \"$t\") && cat \"$t\" > \"$f\" && rm -f \"$t\" && echo $((before - after))")
