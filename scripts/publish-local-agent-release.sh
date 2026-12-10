#!/usr/bin/env bash
# Build the Windows agent from the committed state of this checkout and publish
# it to agent-releases/, from where the backend offers it to the installer and
# to the agents' auto-updater.
#
# Usage: bash scripts/publish-local-agent-release.sh [VERSION]
#        bash scripts/publish-local-agent-release.sh --version-only [VERSION]
#
# The version comes from git, never typed in: <newest release tag in HEAD's history>.<commits since
# that tag>, e.g. 0.10.0.12 for the 12th commit after v0.10.0. It sorts above that release, so agents
# update to it, and below the next release, so agents take that by themselves. A VERSION given by
# hand must be X.Y.Z.N with the same X.Y.Z and at least the computed N; anything else is
# refused, as is a version not above every build already in the target folder.
# A local build is a ZIP only: Windows Installer ignores a fourth version field, so no MSI.
# --version-only prints the version (after the same checks) and builds nothing.
#
# Runs scripts/Build-Release.ps1 in the .NET 10 SDK container, so only Docker is
# needed. The resulting binaries are not code-signed.

set -euo pipefail

VERSION_ONLY=false
if [[ "${1:-}" == "--version-only" ]]; then VERSION_ONLY=true; shift; fi
REQUESTED="${1:-}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TARGET="${AGENT_RELEASES_DIR:-$ROOT/agent-releases}"
refuse() { echo "❌ $*" >&2; exit 1; }
newest() { sort -V | tail -1; }

# The newest release X.Y.Z in HEAD's history and the commits since it
BASE_TAG=$(git -C "$ROOT" tag --merged HEAD --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | newest || true)
[[ -n "$BASE_TAG" ]] || refuse "No release tag vX.Y.Z in the history of HEAD (git fetch --tags)"
BASE="${BASE_TAG#v}"
COMMITS=$(git -C "$ROOT" rev-list --count "$BASE_TAG..HEAD")
((COMMITS > 0)) || refuse "HEAD is the release $BASE_TAG itself: use that release, not a local build of it"
VERSION="$BASE.$COMMITS"

if [[ -n "$REQUESTED" ]]; then
    [[ "$REQUESTED" =~ ^([0-9]+\.[0-9]+\.[0-9]+)\.([1-9][0-9]*)$ ]] \
        || refuse "VERSION $REQUESTED is not X.Y.Z.N: a local build has four parts (computed: $VERSION)"
    [[ "${BASH_REMATCH[1]}" == "$BASE" ]] \
        || refuse "VERSION $REQUESTED is not based on $BASE_TAG, the newest release in HEAD's history (computed: $VERSION)"
    ((BASH_REMATCH[2] >= COMMITS)) || refuse "VERSION $REQUESTED is below the computed $VERSION"
    VERSION="$REQUESTED"
fi

# Above every build the target already holds: the server serves the highest, agents would not move
HELD=$(find "$TARGET" -maxdepth 1 -name 'OctofleetAgent-v*.zip' -printf '%f\n' 2>/dev/null \
    | sed -nE 's/^OctofleetAgent-v([0-9]+\.[0-9]+\.[0-9]+(\.[0-9]+)?)\.zip$/\1/p' | newest || true)
if [[ -n "$HELD" ]] && { [[ "$HELD" == "$VERSION" ]] || [[ "$(printf '%s\n%s\n' "$HELD" "$VERSION" | newest)" != "$VERSION" ]]; }; then
    refuse "$TARGET already holds $HELD, not below $VERSION: agents would not update (pass a higher X.Y.Z.N, or remove the old build)"
fi
# A newer release outside HEAD's history: agents prefer it (by design, a release wins over local builds)
NEWER=$(git -C "$ROOT" tag --list 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | newest || true)
if [[ -n "$NEWER" && "$NEWER" != "$BASE_TAG" ]]; then
    echo "⚠️  $NEWER is newer than $BASE_TAG but not in HEAD's history: agents that can get $NEWER take it over $VERSION" >&2
fi

if $VERSION_ONLY; then echo "$VERSION"; exit 0; fi
SDK_IMAGE="${DOTNET_SDK_IMAGE:-mcr.microsoft.com/dotnet/sdk:10.0}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

if [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ]]; then
    echo "⚠️  Uncommitted changes are NOT included - building $(git -C "$ROOT" rev-parse --short HEAD)" >&2
fi

mkdir -p "$WORK/src" "$WORK/out"
git -C "$ROOT" archive HEAD | tar -x -C "$WORK/src"

echo "🔨 Building Octofleet Windows Agent v$VERSION ($COMMITS commits after $BASE_TAG, $(git -C "$ROOT" rev-parse --short HEAD)) in $SDK_IMAGE..."
# The SDK runs as root inside the container (it cannot create its NuGet mutex
# under an unknown UID); hand the output back to the calling user afterwards.
docker run --rm \
    -e DOTNET_CLI_TELEMETRY_OPTOUT=1 -e DOTNET_NOLOGO=1 -e EnableWindowsTargeting=true \
    -v "$WORK/src:/src" -v "$WORK/out:/out" -w /src \
    "$SDK_IMAGE" \
    sh -c "pwsh -NoProfile -File scripts/Build-Release.ps1 -Version '$VERSION' -OutputPath /out; rc=\$?; chown -R $(id -u):$(id -g) /src /out; exit \$rc"

install -d -m 755 "$TARGET"
install -m 644 "$WORK/out/OctofleetAgent-v$VERSION.zip" "$WORK/out/OctofleetAgent-v$VERSION.sha256" "$TARGET/"

echo ""
echo "✅ Published to $TARGET:"
ls -l "$TARGET/OctofleetAgent-v$VERSION.zip" "$TARGET/OctofleetAgent-v$VERSION.sha256"
echo "   SHA256: $(cat "$TARGET/OctofleetAgent-v$VERSION.sha256")"
echo ""
echo "Agents with the server-first updater pick it up within 6 hours;"
echo "older agents need the install command from \"Add Device\" once."
