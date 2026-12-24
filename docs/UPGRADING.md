# Upgrading a server

Bring an Octofleet server to a newer version and keep its data. The way depends on how it was installed:

| Installed from | Go to |
|---|---|
| A git checkout with `./setup.sh`, see [Getting started](GETTING-STARTED.md) | [From a git checkout](#from-a-git-checkout) |
| Prebuilt images of a release (Linux, amd64) | [From prebuilt release images](#from-prebuilt-release-images) |

> [!CAUTION]
> Keep `JWT_SECRET` unchanged. Stored SQL Server credentials are encrypted with it. Never run `docker compose down -v`: `-v` deletes the database.

## Before the upgrade

1. **Read the release notes** of the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) and of every release you skip.
2. **Wait for running work.** A restart of the backend ends a running vulnerability scan, and agents cannot report results. Check that **Deploy → Jobs** and **Secure → Vulnerabilities** show nothing running, or ask the database:

   ```bash
   docker exec -i octofleet-inventory-db psql -U octofleet inventory -At -c \
     "SELECT (SELECT count(*) FROM job_instances WHERE status IN ('queued','running'))
           + (SELECT count(*) FROM vulnerability_scans WHERE status = 'running')"
   ```

   `0` means nothing is running. Pending jobs do not matter; they continue after the restart.
3. **Back up** the database and the configuration, see [Data, backup and limits](configuration/data.md):

   ```bash
   docker exec octofleet-inventory-db pg_dump -U octofleet inventory | gzip > octofleet-db-$(date +%Y%m%d-%H%M).sql.gz
   cp .env .env.backup
   ```

   Check the size of the dump and test it with `gunzip -t`.

## From a git checkout

Run this in the checkout of the server. Enter the number of the [latest release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) or of the one you chose.

```bash
printf 'Release version (without v): '
read -r version
git status                     # local changes would be lost or block the update
git fetch --tags origin
git checkout "v$version"       # git pull on main gives unreleased changes
OCTOFLEET_VERSION=$(git describe --tags --always --dirty) docker compose up -d --build backend frontend
```

- Only `backend` and `frontend` are rebuilt. The database and its volume stay.
- `OCTOFLEET_VERSION` is the version that the diagnostics of push jobs show. Without it, they say *not set*.
- The backend updates the database when it starts. On a large installation, this can take some minutes.

## From prebuilt release images

1. Check out the tag of the release as above, but do not run the last command. Keep `.env`, the Compose project and its mounts.
2. Copy `images.tar` of the [release](https://github.com/BenediktSchackenberg/octofleet/releases/latest) to the server.
3. Load the images and start them:

   ```bash
   export OCTOFLEET_VERSION=<version>       # the tag you checked out, without v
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

Keep `docker-compose.release.yml` for the next upgrade and set `OCTOFLEET_VERSION` again before you use Compose.

The archive also contains the PXE image, but **not** the TimescaleDB image. A server without internet access needs the database image named in `docker-compose.yml` from another source.

## Agent packages

The Windows agent is not part of the repository. Download the packages of the same release, so that the server can offer them:

```bash
release_tag=$(git describe --tags --exact-match)
cd agent-releases
for f in "OctofleetAgent-${release_tag}.zip" "OctofleetAgent-${release_tag}.sha256" \
         "OctofleetAgent-${release_tag}.msi" "OctofleetAgent-${release_tag}.msi.sha256.txt"; do
  curl -fL "https://github.com/BenediktSchackenberg/octofleet/releases/download/${release_tag}/$f" -o "$f"
done
cd ..
```

- The server offers the newest version in the folder. You can keep older ones.
- Agents update themselves from the server, see [Agent releases](../agent-releases/README.md).
- MSI installations managed by GPO, Intune or ConfigMgr are upgraded with those tools.
- The Linux agent is part of the checkout and needs no download.

## After the upgrade

```bash
docker compose ps                                  # backend and frontend running, backend healthy
curl -fsS http://<server>:8080/health
docker compose logs --since 10m backend | grep -E "WARNING|ERROR"
```

Then sign in and open a node. The agents reconnect by themselves. **Fleet → Nodes** shows their versions.

## Going back

An older backend does not undo changes to the database. To go back:

1. Restore the backup from before the upgrade.
2. Check out the old release: `git checkout v<previous version>`.
3. Run `docker compose up -d --build backend frontend`.

Test a restore before you need it.
