# Upgrading a server

How to bring an existing Octofleet server to a newer version and keep its data. There are two ways, depending on how the server was installed:

- **From a git checkout** (installed with `git clone` and `./setup.sh`, see [Getting Started](GETTING-STARTED.md)): the images are built on the server.
- **From prebuilt release images** (Linux/amd64): download `images.tar` from the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) and use it with the matching tagged checkout as described below.

Both keep the same database volume, Compose project, `.env`, secrets and mounts. Keep `JWT_SECRET` unchanged: stored SQL Server assignment credentials are encrypted with it.

## Before the upgrade

1. **Read the release notes** of the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) and of every release you skip. They say when an upgrade needs more than these steps.
2. **Wait for running work.** Restarting the backend stops what it is doing: a running vulnerability scan ends and has to be started again, and agents cannot report job results while it is down. Check that nothing runs - **Deploy → Jobs** shows no running jobs, **Secure → Vulnerabilities** no running scan - or ask the database:

   ```bash
   docker exec -i octofleet-inventory-db psql -U octofleet inventory -At -c \
     "SELECT (SELECT count(*) FROM job_instances WHERE status IN ('queued','running'))
           + (SELECT count(*) FROM vulnerability_scans WHERE status = 'running')"
   ```

   `0` means nothing is running. Pending jobs (waiting for a node that is offline, or for their start time) do not matter: they stay in the database and are handed out after the restart.
3. **Back up** the database and the configuration (see [Configuration - Persistent Data](CONFIGURATION.md#persistent-data)):

   ```bash
   docker exec octofleet-inventory-db pg_dump -U octofleet inventory | gzip > octofleet-db-$(date +%Y%m%d-%H%M).sql.gz
   cp .env .env.backup
   ```

   Check the dump (`gunzip -t` and its size) before you go on.

## From a git checkout

In the checkout the server runs from:

```bash
printf 'Release version (without v): '
read -r version                # for example, 0.11.0
git status                     # local changes would be lost or block the update
git fetch --tags origin
git checkout "v$version"        # `git pull` on main gives unreleased changes
OCTOFLEET_VERSION=$(git describe --tags --always --dirty) docker compose up -d --build backend frontend
```

`OCTOFLEET_VERSION` is baked into the backend image when it is built: a push job's diagnostics and support then name
the server's version (`v0.12.0`, or `v0.12.0-12-gabc1234` between releases). Without it they say *not set*.

Enter the number of the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest), or of the release you chose. Only `backend` and `frontend` are rebuilt and restarted; the database container and its volume stay as they are. Never use `docker compose down -v`: `-v` deletes the volumes, and with them the database.

The backend updates the database schema itself when it starts. On a large installation this can take some minutes; the release notes say when.

## From prebuilt release images

Check out the matching release tag as above, preserving `.env`, the Compose project and its mounts. Copy the release's `images.tar` onto the server, then load it and select the imported images with a Compose override:

```bash
export OCTOFLEET_VERSION=0.11.0       # use the version of the tag you checked out
docker load -i images.tar
cat > docker-compose.release.yml <<'EOF'
services:
  backend:
    image: octofleet-backend:${OCTOFLEET_VERSION:?}
  frontend:
    image: octofleet-frontend:${OCTOFLEET_VERSION:?}
EOF
docker compose -f docker-compose.yml -f docker-compose.release.yml \
  up -d --no-build backend frontend
```

The archive also contains the separate PXE image. It does **not** contain the TimescaleDB image; an offline host needs the pinned database image from `docker-compose.yml` available separately. Keep the override when upgrading again and set `OCTOFLEET_VERSION` to the new tag before running Compose.

## Agent packages

The Windows agent packages are not part of the repository (`agent-releases/` holds only its README). Download the signed packages of the same release into it, so the server offers them to installers and agents:

```bash
release_tag=$(git describe --tags --exact-match)
cd agent-releases
for f in "OctofleetAgent-${release_tag}.zip" "OctofleetAgent-${release_tag}.sha256" \
         "OctofleetAgent-${release_tag}.msi" "OctofleetAgent-${release_tag}.msi.sha256.txt"; do
  curl -fL "https://github.com/BenediktSchackenberg/octofleet/releases/download/${release_tag}/$f" -o "$f"
done
cd ..
```

Keep older packages you still need; the newest version in the folder is offered. Agents update themselves from the server (see [agent-releases/README.md](../agent-releases/README.md)); MSI installations managed by GPO, Intune or ConfigMgr are upgraded through those tools. The Linux agent (`linux-agent/`) is part of the repository, so the checkout above already updated it.

## After the upgrade

```bash
docker compose ps                                  # backend and frontend running, backend healthy
curl -fsS http://localhost:8080/health
docker compose logs --since 10m backend | grep -E "WARNING|ERROR"
```

Then open the UI, sign in and check a node page. Agents reconnect by themselves; their versions are on **Fleet → Nodes**.

## Going back

Starting an older backend does not undo the schema changes of a newer one. To go back, restore the backup taken before the upgrade, then check out the previous release (`git checkout v<previous version>`) and run `docker compose up -d --build backend frontend` again. This is what the backup is for: test a restore before you need it.
