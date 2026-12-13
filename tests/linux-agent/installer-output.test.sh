#!/usr/bin/env bash
# Plain ASCII output unless the terminal is UTF-8 (and never emoji: plain text lines like the Windows
# installer's), and quiet package installs, in
# linux-agent/install.sh, uninstall.sh and agent.sh. The installer printed emoji and box lines in every
# terminal - garbage in PuTTY set to Latin-1 or a C locale - and apt asked debconf/needrestart questions
# or printed debconf notes during the install and in remediation jobs.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
LA="${LINUX_AGENT_DIR:-$REPO/linux-agent}"

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}
ascii_only() { ! LC_ALL=C grep -q $'[\x80-\xff]' <<<"$1"; }
has_utf8() { LC_ALL=C grep -q $'[\x80-\xff]' <<<"$1"; }

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
BIN="$WORK/bin"; mkdir -p "$BIN"
# locale: prints $FAKE_CHARMAP for "locale charmap"
printf '#!/bin/sh\n[ "$1" = charmap ] && echo "$FAKE_CHARMAP"\n' > "$BIN/locale"; chmod +x "$BIN/locale"

run_installer() {  # run_installer CHARMAP [ENV=VALUE...] -- ARGS...: the installer's output (stdout + stderr)
    local charmap="$1"; shift
    local -a envs=()
    while [[ $# -gt 0 && "$1" != -- ]]; do envs+=("$1"); shift; done
    shift
    env -i PATH="$BIN:/usr/bin:/bin" FAKE_CHARMAP="$charmap" LANG=C "${envs[@]}" bash "$LA/install.sh" "$@" 2>&1
}

# 1. Installer: an unknown option (prints an error before anything else, also as non-root)
out=$(run_installer ANSI_X3.4-1968 -- --no-such-option)
check "C locale: the installer's output is plain ASCII" ascii_only "$out"
check "... and still says what is wrong" grep -q '^ERROR: Unknown option: --no-such-option' <<<"$out"
out=$(run_installer ISO-8859-1 -- --no-such-option)
check "Latin-1 terminal: plain ASCII" ascii_only "$out"
out=$(run_installer UTF-8 -- --no-such-option)
check "UTF-8 terminal: an error line is plain text too (no emoji)" grep -q '^ERROR: Unknown option: --no-such-option' <<<"$out"
out=$(run_installer UTF-8 -- --ascii --no-such-option)
check "UTF-8 terminal with --ascii: plain ASCII" ascii_only "$out"
out=$(run_installer UTF-8 OCTOFLEET_ASCII=1 -- --no-such-option)
check "UTF-8 terminal with OCTOFLEET_ASCII=1: plain ASCII" ascii_only "$out"
if [[ $EUID -ne 0 ]]; then
    out=$(run_installer ANSI_X3.4-1968 -- --api-url http://server.invalid --api-key k)
    check "C locale, not root: header and error in plain ASCII" ascii_only "$out"
    check "... with the header line" grep -q '^=\{20,\}$' <<<"$out"
    out=$(run_installer UTF-8 -- --api-url http://server.invalid --api-key k)
    check "UTF-8, not root: the header keeps its box lines" grep -qF '══════════' <<<"$(head -1 <<<"$out")"
    check "... and the error has no emoji" grep -q '^ERROR: Please run as root' <<<"$out"
    out=$(env -i PATH="$BIN:/usr/bin:/bin" FAKE_CHARMAP=ANSI_X3.4-1968 bash "$LA/uninstall.sh" 2>&1)
    check "uninstaller, not root: plain ASCII" ascii_only "$out"
fi
# The installer's lines are plain text like the Windows installer's: no emoji in any terminal (box
# lines only). Checked in the file, as the install itself runs only as root.
# (grep -P needs a UTF-8 locale for code points; exit 1 = no match, 2 = grep could not check)
emoji=$(LC_ALL=C.UTF-8 grep -nP '[\x{2190}-\x{24FF}\x{2600}-\x{27BF}\x{2B00}-\x{2BFF}\x{FE0F}\x{1F000}-\x{1FAFF}]' \
    "$LA/install.sh" "$LA/uninstall.sh" "$LA/agent.sh" 2>&1); emoji_rc=$?
check "installer, uninstaller and agent: no emoji" [ "$emoji_rc" -eq 1 ]
[ "$emoji_rc" -eq 1 ] || echo "$emoji"
for line in 'Using agent v$(jq -r '"'"'.version'"'"' <<< "$release") from the Octofleet server' \
            'Installing agent to $INSTALL_DIR...' 'Installing systemd service...' '   Octofleet Linux Agent installed ('; do
    check "installer says: $line" grep -qF "echo \"$line" "$LA/install.sh"
done
# The unit's Documentation= is this repository's Linux agent README (it named the Windows agent's repo)
doc=$(sed -n 's/^Documentation=//p' "$LA/octofleet-agent.service")
check "unit: Documentation= is the Linux agent README of the octofleet repo" \
    [ "$doc" = "https://github.com/BenediktSchackenberg/octofleet/blob/main/linux-agent/README.md" ]
check "... and that file exists" [ -f "$LA/README.md" ]
check "--ascii is in the usage" grep -q -- '--ascii' <<<"$(bash "$LA/install.sh" --help)"

# 2. How the character set is found: locale charmap, else LC_ALL, LC_CTYPE, LANG
eval "$(awk '/^utf8_terminal\(\) \{/ { f = 1 } f { print } f && /^}$/ { exit }' "$LA/install.sh")"
declare -F utf8_terminal >/dev/null || { echo "utf8_terminal not found in install.sh"; exit 2; }
locale() { return 127; }  # no locale command: the variables decide
charset() { ( unset LC_ALL LC_CTYPE LANG OCTOFLEET_ASCII; export "$@"; utf8_terminal ) && echo utf8 || echo ascii; }
check "LANG=de_DE.UTF-8: UTF-8" [ "$(charset LANG=de_DE.UTF-8)" = utf8 ]
check "LANG=en_US.utf8: UTF-8" [ "$(charset LANG=en_US.utf8)" = utf8 ]
check "LANG=de_DE.UTF-8@euro: UTF-8" [ "$(charset LANG=de_DE.UTF-8@euro)" = utf8 ]
check "LANG=de_DE.ISO-8859-1: ASCII" [ "$(charset LANG=de_DE.ISO-8859-1)" = ascii ]
check "LANG=C: ASCII" [ "$(charset LANG=C)" = ascii ]
check "nothing set: ASCII" [ "$(charset X=1)" = ascii ]
check "LC_ALL=C wins over LANG=...UTF-8" [ "$(charset LANG=de_DE.UTF-8 LC_ALL=C)" = ascii ]
check "LC_CTYPE=C.UTF-8 wins over LANG=C" [ "$(charset LANG=C LC_CTYPE=C.UTF-8)" = utf8 ]
unset -f locale

# 3. The agent's start banner: ASCII unless UTF-8, no colour codes outside a terminal (the journal)
eval "$(awk '/^(utf8_output|show_banner)\(\) \{/ { f = 1 } f { print } f && /^}$/ { f = 0 }' "$LA/agent.sh")"
declare -F show_banner >/dev/null && declare -F utf8_output >/dev/null || { echo "show_banner/utf8_output not found in agent.sh"; exit 2; }
PURPLE='\033[0;35m' CYAN='\033[0;36m' WHITE='\033[1;37m' GRAY='\033[0;90m' NC='\033[0m' VERSION=9.9.9-linux
out=$(PATH="$BIN:$PATH" FAKE_CHARMAP=ANSI_X3.4-1968 show_banner)
check "agent banner, C locale: plain ASCII" ascii_only "$out"
check "... with the version" grep -q 'v9.9.9-linux' <<<"$out"
check "... without colour codes outside a terminal" bash -c '! grep -q $'"'"'\033'"'"' <<<"$1"' _ "$out"
out=$(PATH="$BIN:$PATH" FAKE_CHARMAP=UTF-8 show_banner)
check "agent banner, UTF-8: the block letters stay" has_utf8 "$out"

# 4. Quiet package installs: remediation's install_package (patch jobs already run this way)
for fn in valid_package_name install_package package_manager run_package_command; do
    eval "$(awk -v fn="$fn" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /^}$/ { exit }' "$LA/agent.sh")"
done
declare -F install_package >/dev/null || { echo "install_package not found in agent.sh"; exit 2; }
unset INVOCATION_ID  # not under systemd: run_package_command calls apt-get directly
info() { :; }
cat > "$BIN/apt-get" <<'APT'
#!/bin/sh
echo "env DEBIAN_FRONTEND=${DEBIAN_FRONTEND:-} NEEDRESTART_MODE=${NEEDRESTART_MODE:-}"
echo "args $*"
APT
chmod +x "$BIN/apt-get"
out=$(PATH="$BIN:$PATH" install_package nginx)
check "remediation install: no debconf questions" grep -q 'DEBIAN_FRONTEND=noninteractive' <<<"$out"
check "... needrestart only lists, never asks" grep -q 'NEEDRESTART_MODE=l' <<<"$out"
check "... keeps changed config files without asking" grep -q -- '-o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold' <<<"$out"
check "... waits for a busy dpkg lock instead of failing" grep -q -- '-o DPkg::Lock::Timeout=120' <<<"$out"
check "... installs the package" grep -q 'install -y .*nginx$' <<<"$out"

# The installer's apt call (runs only as root with curl/jq/bc missing: checked in the file)
apt_block=$(awk '/command -v apt-get >\/dev\/null/ { f = 1 } f { print } f && /^    elif / { exit }' "$LA/install.sh")
check "installer: apt-get install without debconf questions" grep -q 'DEBIAN_FRONTEND=noninteractive' <<<"$apt_block"
check "installer: needrestart only lists" grep -q 'NEEDRESTART_MODE=l' <<<"$apt_block"
check "installer: keeps changed config files" grep -q 'force-confold' <<<"$apt_block"
check "installer: apt output only on failure" grep -q '>"$apt_log" 2>&1' <<<"$apt_block"

echo
if [ "$failures" -eq 0 ]; then echo "All installer output tests passed"; else echo "$failures installer output test(s) failed"; fi
exit $(( failures > 0 ))
