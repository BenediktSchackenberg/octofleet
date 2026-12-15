#!/usr/bin/env bash
# The version of a local Windows agent build (scripts/publish-local-agent-release.sh --version-only):
# <newest release tag in HEAD's history>.<commits since it>, a hand-typed VERSION only at or above that,
# never at or below a build the target folder already holds. Temporary git repositories, no build.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid \
    GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

# a repository with the script, release tags v0.9.9 and v0.10.0 on main, then $1 more commits
new_repo() {
    R="$WORK/repo$RANDOM"
    mkdir -p "$R/scripts" "$WORK/target-$(basename "$R")"
    cp "$REPO/scripts/publish-local-agent-release.sh" "$R/scripts/"
    git -C "$R" init -q -b main
    git -C "$R" add -A && git -C "$R" commit -q -m script
    git -C "$R" tag v0.9.9
    git -C "$R" commit -q --allow-empty -m release && git -C "$R" tag v0.10.0
    for ((i = 0; i < $1; i++)); do git -C "$R" commit -q --allow-empty -m "change $i"; done
    export AGENT_RELEASES_DIR="$WORK/target-$(basename "$R")"
}
version() { OUT=$(bash "$R/scripts/publish-local-agent-release.sh" --version-only "$@" 2>&1); RC=$?; }
gives() { version "${@:2}"; [[ $RC -eq 0 && "${OUT##*$'\n'}" == "$1" ]] || { echo "      got rc=$RC: $OUT"; false; }; }
refuses() { version "${@:2}"; [[ $RC -ne 0 ]] && grep -qF -- "$1" <<< "$OUT" || { echo "      got rc=$RC: $OUT"; false; }; }

new_repo 12
check "computed: newest release tag . commits since it" gives 0.10.0.12
check "the newest tag by version, not by text (0.10.0 over 0.9.9)" gives 0.10.0.12
check "a hand-typed X.Y.Z.N above the computed one" gives 0.10.0.15 0.10.0.15
check "the computed one typed by hand (e.g. checked with --version-only first)" gives 0.10.0.12 0.10.0.12
check "refused: below the computed one" refuses "is below the computed 0.10.0.12" 0.10.0.3
check "refused: below the computed one, also with more digits" refuses "is below the computed" 0.10.0.11
check "refused: three parts" refuses "is not X.Y.Z.N" 0.10.1
check "refused: another release as base (would sort above the next release)" refuses "not based on v0.10.0" 0.10.1.1
check "refused: fourth part 0" refuses "is not X.Y.Z.N" 0.10.0.0
check "refused: not a version" refuses "is not X.Y.Z.N" 0.10.0.12-test

touch "$AGENT_RELEASES_DIR/OctofleetAgent-v0.10.0.20.zip" "$AGENT_RELEASES_DIR/OctofleetAgent-v0.10.0.zip"
check "refused: the target holds a higher build" refuses "already holds 0.10.0.20"
check "refused: the target holds the same build" refuses "already holds 0.10.0.20" 0.10.0.20
check "above the target's newest build" gives 0.10.0.21 0.10.0.21
rm -f "$AGENT_RELEASES_DIR"/*
touch "$AGENT_RELEASES_DIR/OctofleetAgent-v0.10.1.zip"
check "refused: the target holds the next release" refuses "already holds 0.10.1"

new_repo 0
check "refused: HEAD is the release itself" refuses "is the release v0.10.0 itself"

new_repo 2
git -C "$R" checkout -q -b side HEAD~1 && git -C "$R" commit -q --allow-empty -m next && git -C "$R" tag v0.10.1
git -C "$R" checkout -q main
check "a newer release outside HEAD's history does not change the base" gives 0.10.0.2
check "... and is named" grep -qF "v0.10.1 is newer than v0.10.0 but not in HEAD's history" <<< "$OUT"

R="$WORK/untagged"; mkdir -p "$R/scripts"; cp "$REPO/scripts/publish-local-agent-release.sh" "$R/scripts/"
git -C "$R" init -q -b main && git -C "$R" add -A && git -C "$R" commit -q -m script
check "refused: no release tag" refuses "No release tag vX.Y.Z"

echo ""
if ((failures)); then echo "$failures check(s) failed"; exit 1; fi
echo "All local build version checks passed"
