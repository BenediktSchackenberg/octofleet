#!/usr/bin/env bash
# Tests for setup.sh: creates .env with three random secrets (mode 600), changes nothing on a
# second run, completes a partial .env without touching what is set, and refuses to invent a
# DB_PASSWORD when a database already exists. Runs without docker (SETUP_DOCKER is a fake).
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SETUP="$REPO/setup.sh"
KEYS="DB_PASSWORD JWT_SECRET API_KEY"

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}
value() { awk -v k="$1" -F= '$1 == k { sub("^[^=]*=", ""); v = $0 } END { print v }' "$2"; }
count() { grep -cE "^$1=" "$2"; }
mode() { stat -c %a "$1"; }
hex64() { [[ "$1" =~ ^[0-9a-f]{64}$ ]]; }

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
run() {  # run DIR [VAR=VALUE...]: setup.sh with ENV_FILE in DIR, prints output to DIR/out
    local dir="$1"; shift
    (cd "$dir" && env -u DB_PASSWORD -u JWT_SECRET -u API_KEY ENV_FILE="$dir/.env" \
        ENV_EXAMPLE="$REPO/.env.example" SETUP_DOCKER="${FAKE_DOCKER:-none}" "$@" bash "$SETUP") > "$dir/out" 2>&1
}

# 1. Fresh: .env from .env.example, three values, mode 600, no value printed
D="$T/fresh"; mkdir -p "$D"
run "$D"; rc=$?
check "fresh: exit 0" [ "$rc" -eq 0 ]
check "fresh: .env exists" [ -f "$D/.env" ]
check "fresh: mode 600" [ "$(mode "$D/.env")" = 600 ]
for k in $KEYS; do
    check "fresh: $k is 64 hex characters" hex64 "$(value "$k" "$D/.env")"
    check "fresh: $k once" [ "$(count "$k" "$D/.env")" -eq 1 ]
    check "fresh: $k value not printed" bash -c "! grep -qF '$(value "$k" "$D/.env")' '$D/out'"
done
check "fresh: values differ" [ "$(for k in $KEYS; do value "$k" "$D/.env"; done | sort -u | wc -l)" -eq 3 ]
check "fresh: optional settings from .env.example kept" grep -q "^# ADMIN_PASSWORD=" "$D/.env"
check "fresh: says where" grep -qF "$D/.env" "$D/out"

# 2. Second run changes nothing (content and mode)
before=$(sha256sum "$D/.env"); chmod 640 "$D/.env"
run "$D"; rc=$?
check "rerun: exit 0" [ "$rc" -eq 0 ]
check "rerun: file unchanged" [ "$(sha256sum "$D/.env")" = "$before" ]
check "rerun: mode not touched" [ "$(mode "$D/.env")" = 640 ]
check "rerun: says nothing changed" grep -q "nothing changed" "$D/out"

# 3. Partial .env: set values, comments and other settings stay; empty and missing ones filled
D="$T/partial"; mkdir -p "$D"
printf '# my comment\nDB_PASSWORD=keep-this-password\nJWT_SECRET=\nCORS_ORIGINS=https://fleet.example.com' > "$D/.env"
chmod 644 "$D/.env"
run "$D"; rc=$?
check "partial: exit 0" [ "$rc" -eq 0 ]
check "partial: DB_PASSWORD kept" [ "$(value DB_PASSWORD "$D/.env")" = keep-this-password ]
check "partial: empty JWT_SECRET filled in place" hex64 "$(value JWT_SECRET "$D/.env")"
check "partial: JWT_SECRET once" [ "$(count JWT_SECRET "$D/.env")" -eq 1 ]
check "partial: missing API_KEY appended" hex64 "$(value API_KEY "$D/.env")"
check "partial: comment kept" grep -qx "# my comment" "$D/.env"
check "partial: last line without newline kept intact" grep -qx "CORS_ORIGINS=https://fleet.example.com" "$D/.env"
check "partial: mode 600" [ "$(mode "$D/.env")" = 600 ]
check "partial: names only the generated ones" bash -c "grep -q 'JWT_SECRET API_KEY' '$D/out' && ! grep -q 'Generated.*DB_PASSWORD' '$D/out'"

# 4. Quoted values count as set; quoted empty values as empty
D="$T/quoted"; mkdir -p "$D"
printf 'DB_PASSWORD="quoted pw"\nJWT_SECRET=""\nexport API_KEY='"'"'k3y'"'"'\n' > "$D/.env"
run "$D"
check "quoted: DB_PASSWORD kept" grep -qx 'DB_PASSWORD="quoted pw"' "$D/.env"
check "quoted: API_KEY kept" grep -qx "export API_KEY='k3y'" "$D/.env"
check "quoted: empty \"\" filled" hex64 "$(value JWT_SECRET "$D/.env")"

# 5. A value set in the shell wins in docker compose: setup.sh does not write another one
D="$T/env"; mkdir -p "$D"
(cd "$D" && env -u DB_PASSWORD -u JWT_SECRET ENV_FILE="$D/.env" ENV_EXAMPLE=/nonexistent SETUP_DOCKER=none \
    API_KEY=from-shell bash "$SETUP") > "$D/out" 2>&1
check "shell value: API_KEY not written" [ "$(value API_KEY "$D/.env")" = "" ]
check "shell value: the others written" hex64 "$(value JWT_SECRET "$D/.env")"
check "shell value: no template is fine" [ "$(mode "$D/.env")" = 600 ]

# 6. An existing database without DB_PASSWORD in .env: refused, nothing written
D="$T/existingdb"; mkdir -p "$D"
printf '#!/bin/sh\n[ "$1 $2" = "volume inspect" ] && exit 0\nexit 1\n' > "$T/fake-docker"; chmod +x "$T/fake-docker"
FAKE_DOCKER="$T/fake-docker" run "$D"; rc=$?
check "existing database: exit 1" [ "$rc" -eq 1 ]
check "existing database: no .env written" [ ! -e "$D/.env" ]
check "existing database: explains" grep -q "database already exists" "$D/out"
check "existing database: no temporary file left" [ -z "$(ls -A "$D" | grep -v '^out$')" ]
# ... but with DB_PASSWORD present, the other values are still generated
printf 'DB_PASSWORD=the-old-one\n' > "$D/.env"
FAKE_DOCKER="$T/fake-docker" run "$D"; rc=$?
check "existing database with password: exit 0" [ "$rc" -eq 0 ]
check "existing database with password: kept" [ "$(value DB_PASSWORD "$D/.env")" = the-old-one ]
check "existing database with password: API_KEY generated" hex64 "$(value API_KEY "$D/.env")"

# 7. Without openssl: /dev/urandom fallback
D="$T/noopenssl"; mkdir -p "$D/bin"
for c in awk grep cp mv mktemp chmod tail head od tr dirname basename cat; do ln -s "$(command -v $c)" "$D/bin/$c"; done
(cd "$D" && env -i PATH="$D/bin" ENV_FILE="$D/.env" ENV_EXAMPLE=/nonexistent SETUP_DOCKER=none "$(command -v bash)" "$SETUP") > "$D/out" 2>&1
for k in $KEYS; do check "no openssl: $k is 64 hex characters" hex64 "$(value "$k" "$D/.env")"; done

echo
[ "$failures" -eq 0 ] && echo "all setup.sh tests passed" || echo "$failures setup.sh test(s) failed"
exit $((failures > 0))
