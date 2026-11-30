#!/usr/bin/env bash
# Octofleet first-start setup: creates .env with random secrets for docker compose.
#
#   ./setup.sh          then   docker compose up -d
#
# Writes DB_PASSWORD, JWT_SECRET and API_KEY when they are missing or empty (32 random bytes,
# hex). Never changes a value that is already set: run it as often as you like. The file is
# created from .env.example (so the optional settings stay documented) with mode 600.
# It prints which values it generated and where they are, never the values.
# The same idea as the first-start secret generation of Nextcloud AIO, Mattermost and
# GitLab Omnibus. docker-compose.yml still refuses to start without the three values.
#
# Environment (for tests and special layouts):
#   ENV_FILE       file to write        (default: .env next to this script)
#   ENV_EXAMPLE    template for a new file (default: .env.example next to this script)
#   SETUP_DOCKER   docker command used to look for an existing database (default: docker;
#                  "none" skips the check)
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-$DIR/.env}"
ENV_EXAMPLE="${ENV_EXAMPLE:-$DIR/.env.example}"
SETUP_DOCKER="${SETUP_DOCKER:-docker}"
KEYS=(DB_PASSWORD JWT_SECRET API_KEY)

random_hex() {
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex 32
    else
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
        echo
    fi
}

# current_value KEY: the value of the last KEY= line in ENV_FILE (quotes removed), empty if none
current_value() {
    [ -f "$ENV_FILE" ] || return 0
    awk -v k="$1" '
        { sub(/\r$/, "") }
        $0 ~ "^[[:space:]]*(export[[:space:]]+)?" k "[[:space:]]*=" {
            v = $0; sub("^[^=]*=[[:space:]]*", "", v); sub(/[[:space:]]+$/, "", v)
            if (v ~ /^".*"$/ || v ~ /^\x27.*\x27$/) v = substr(v, 2, length(v) - 2)
            last = v
        }
        END { print last }' "$ENV_FILE"
}

# An existing database keeps the password it was created with: a new DB_PASSWORD would lock
# the backend out. Look for the database container or its volume before generating one.
database_exists() {
    [ "$SETUP_DOCKER" = "none" ] && return 1
    command -v "${SETUP_DOCKER%% *}" >/dev/null 2>&1 || return 1
    local project="${COMPOSE_PROJECT_NAME:-$(basename "$DIR" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}"
    $SETUP_DOCKER container inspect octofleet-inventory-db >/dev/null 2>&1 && return 0
    $SETUP_DOCKER volume inspect "${project}_postgres_data" >/dev/null 2>&1 && return 0
    return 1
}

missing=()
for key in "${KEYS[@]}"; do
    if [ -n "${!key:-}" ]; then
        # docker compose prefers the shell's value over .env: writing another one would mislead
        echo "$key is set in the environment - docker compose uses that value, .env is left alone for it"
        continue
    fi
    [ -z "$(current_value "$key")" ] && missing+=("$key")
done

if [ "${#missing[@]}" -eq 0 ]; then
    echo "$ENV_FILE already has DB_PASSWORD, JWT_SECRET and API_KEY - nothing changed"
    exit 0
fi

for key in "${missing[@]}"; do
    if [ "$key" = DB_PASSWORD ] && database_exists; then
        echo "DB_PASSWORD is missing in $ENV_FILE, but a database already exists (container" >&2
        echo "octofleet-inventory-db or its volume). Put the password it was created with into" >&2
        echo "$ENV_FILE and run ./setup.sh again - a new one would lock the backend out." >&2
        exit 1
    fi
done

umask 077
tmp="$(mktemp "$(dirname "$ENV_FILE")/.env.setup.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
if [ -f "$ENV_FILE" ]; then
    cp "$ENV_FILE" "$tmp"
elif [ -f "$ENV_EXAMPLE" ]; then
    cp "$ENV_EXAMPLE" "$tmp"
fi
[ -s "$tmp" ] && [ -n "$(tail -c1 "$tmp")" ] && echo >> "$tmp"

for key in "${missing[@]}"; do
    value="$(random_hex)"
    [ "${#value}" -eq 64 ] || { echo "could not generate a random value for $key" >&2; exit 1; }
    # Fill an empty KEY= line in place (keeps the comments around it), otherwise append one
    if grep -qE "^[[:space:]]*(export[[:space:]]+)?${key}[[:space:]]*=" "$tmp"; then
        awk -v k="$key" -v v="$value" '
            !done && $0 ~ "^[[:space:]]*(export[[:space:]]+)?" k "[[:space:]]*=[[:space:]]*(\"\"|\x27\x27)?[[:space:]]*\r?$" {
                print k "=" v; done = 1; next }
            { print }' "$tmp" > "$tmp.new"
        mv "$tmp.new" "$tmp"
    fi
    if [ -z "$(ENV_FILE="$tmp" current_value "$key")" ]; then
        printf '%s=%s\n' "$key" "$value" >> "$tmp"
    fi
done

chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"
trap - EXIT
echo "Generated ${missing[*]} in $ENV_FILE (mode 600). Keep the file private: API_KEY is the agents' key."
echo "Next: docker compose up -d"
