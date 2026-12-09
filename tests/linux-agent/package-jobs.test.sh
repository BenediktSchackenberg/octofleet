#!/usr/bin/env bash
# The package jobs in the Linux agent (linux-agent/agent.sh): install_package, update_package and
# uninstall_package with {"source": "repository", "packageNames": [...], "allowDependents": bool}.
# Each action with apt, dnf, yum and pacman; the package-manager calls go through the transient unit
# (run_package_command) with the job's time limit; installed / not installed comes from the package
# database; bad names, an empty list and another source are refused before anything runs; a removal
# runs a dry run first and is refused when it would remove more than the named packages (unless
# allowDependents), a package the agent needs or the package manager itself, or one the package manager
# marks essential, protected or held.
# Runs without network or root: curl, the package managers and systemd-run are fakes over a small
# package database in a file.
# The checks pass their conditions in single quotes to eval (expanded when they run), and the agent's
# functions read API_URL, API_KEY and NODE_ID:
# shellcheck disable=SC2016,SC2034
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

# The functions under test only (sourcing agent.sh would start the agent). A function an older agent
# does not have is left out, so the checks below show what that agent does.
load() {
    eval "$(awk -v fn="$1" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /^}$/ { exit }' "$AGENT")"
}
for fn in job_time_limit limit_note valid_package_name installed_packages package_manager run_package_command \
    package_job_names package_versions package_job_left package_job_dry_run pacman_hold_packages \
    package_base_name package_job_list run_package_job; do
    load "$fn"
done
# execute_job has a JSON here-document with a "}" at the start of a line: the function ends at the
# first "}" after "EOF"
eval "$(awk '$0 ~ "^execute_job\\(\\) \\{" { f = 1 } f { print } f && /<< ?EOF/ { h = 1 }
    f && /^EOF$/ { e = 1 } f && /^}$/ && (!h || e) { exit }' "$AGENT")"
eval "$(awk '/^# --- systemd helpers/,/^# --- end systemd helpers ---$/' "$AGENT")"  # systemd_mode, sd_run, sd_run_wait
# the list of refused packages and the most names per job (agent.sh's globals)
eval "$(grep -E '^(PACKAGE_JOB_REFUSED|PACKAGE_JOB_MAX_NAMES)=' "$AGENT")"
for fn in execute_job run_package_command sd_run_wait; do
    declare -F "$fn" >/dev/null || { echo "$fn not found in $AGENT"; exit 2; }
done
info() { :; }; warn() { :; }
API_URL="http://server.invalid"; API_KEY="test"; NODE_ID="n-1"

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}
contains() { [[ "$1" == *"$2"* ]]; }
lacks() { [[ "$1" != *"$2"* ]]; }

LN=$(command -v ln)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
# Only these tools: no real package manager or systemd-run of the machine running the test
TOOLS="$WORK/tools"; mkdir -p "$TOOLS"
for tool in bash sh jq timeout tail head grep sort cat sleep printf env date mktemp rm awk sed tr dirname \
    mkdir chmod touch stat ls cut seq paste mv; do
    ln -s "$(command -v "$tool")" "$TOOLS/$tool"
done
export WORK PATH="$TOOLS" PACKAGE_OUTPUT_DIR="$WORK" PACMAN_CONF="$WORK/pacman.conf"
unset INVOCATION_ID  # not under systemd unless a test says so

# curl: /start answers nothing, the result POST is kept
cat > "$TOOLS/curl" <<'EOF'
#!/bin/bash
url="" data=""
while [ $# -gt 0 ]; do
  case "$1" in -d) data="$2"; shift ;; -w|-o|-H|-X|--max-time) shift ;; http*) url="$1" ;; esac
  shift
done
case "$url" in */result) printf '%s' "$data" > "$WORK/result" ;; esac
EOF
# systemd-run as the package jobs use it: runs the command with the --setenv variables, output to the
# StandardOutput=file: file; logs its arguments
cat > "$TOOLS/systemd-run" <<'EOF'
#!/bin/bash
echo "systemd-run $*" >> "$WORK/calls"
env=() out=/dev/stdout
while [ $# -gt 0 ]; do
  case "$1" in
    --setenv=*) env+=("${1#--setenv=}") ;;
    -p) shift; case "$1" in StandardOutput=file:*) out="${1#StandardOutput=file:}" ;; esac ;;
    --unit) shift ;;
    --*) ;;
    *) break ;;
  esac
  shift
done
env "${env[@]}" "$@" > "$out" 2>&1
EOF

# The package managers: one fake for all of them over $WORK/db ("name version", installed), $WORK/repo
# ("name version", what the repositories offer) and $WORK/deps ("package dependent": dependent needs
# package). FAKE_DRY_FAIL: the dry run fails (protected / essential); FAKE_ESSENTIAL: apt's dry run warns
# that this package is essential; FAKE_SLEEP: seconds before an install, update or removal.
cat > "$TOOLS/fakepm" <<'EOF'
#!/bin/bash
me=${0##*/}
echo "$me $* [LC_ALL=${LC_ALL:-} DEBIAN_FRONTEND=${DEBIAN_FRONTEND:-}]" >> "$WORK/calls"
db="$WORK/db"; touch "$db" "$WORK/repo" "$WORK/deps"
has() { grep -q "^$1 " "$db"; }
ver() { awk -v n="$1" '$1 == n { print $2 }' "$db"; }
repo_ver() { awk -v n="$1" '$1 == n { print $2 }' "$WORK/repo"; }
dependents() { local n; for n; do awk -v n="$n" '$1 == n { print $2 }' "$WORK/deps"; done | while read -r d; do has "$d" && echo "$d"; done; }
del() { grep -v "^$1 " "$db" > "$db.new"; mv "$db.new" "$db"; }
put() { del "$1"; echo "$1 $2" >> "$db"; }
work() { [ -n "${FAKE_SLEEP:-}" ] && sleep "$FAKE_SLEEP"; return 0; }
names=()
for a in "$@"; do
  case "$a" in -*|*=*|*::*|*%*|install|remove|upgrade|update) ;; *) names+=("$a") ;; esac
done
removal() {  # the named installed packages and their installed dependents, each once
  { for n in "${names[@]}"; do has "$n" && echo "$n"; done; dependents "${names[@]}"; } | awk '!s[$0]++'
}
case "$me" in
  dpkg-query)
    rc=0
    for n in "${names[@]}"; do
      if ! has "$n"; then :
      elif [[ "$*" == *Version* ]]; then printf '%s\t%s\tinstall ok installed\n' "$n" "$(ver "$n")"
      else printf '%s\tinstall ok installed\n' "$n"; fi
      if has "$n"; then :; else echo "dpkg-query: no packages found matching $n" >&2; rc=1; fi
    done
    exit $rc ;;
  rpm)
    rc=0
    for n in "${names[@]}"; do
      if ! has "$n"; then echo "package $n is not installed"; rc=1
      elif [[ "$*" == *EPOCHNUM* ]]; then printf '%s\t0:%s.x86_64\n' "$n" "$(ver "$n")"
      else printf '%s\n%s.x86_64\n' "$n" "$n"; fi
    done
    exit $rc ;;
  apt-get)
    if [[ " $* " == *" -s "* ]]; then
      [ -n "${FAKE_DRY_FAIL:-}" ] && { echo "E: Removing essential system-critical packages is not permitted. This might break the system."; exit 100; }
      list=$(removal)
      for n in "${names[@]}"; do has "$n" || echo "Package '$n' is not installed, so not removed"; done
      [ -n "$list" ] && { echo "The following packages will be REMOVED:"; echo "  $(echo $list)"; }
      if [ -n "${FAKE_ESSENTIAL:-}" ] && grep -qx "$FAKE_ESSENTIAL" <<< "$list"; then
        echo "WARNING: The following essential packages will be removed."
        echo "This should NOT be done unless you know exactly what you are doing!"
        echo "  $FAKE_ESSENTIAL"
      fi
      echo "0 upgraded, 0 newly installed, $(grep -c . <<< "$list") to remove and 0 not upgraded."
      for n in $list; do echo "Remv $n [$(ver "$n")]"; done
      exit 0
    fi
    case " $* " in
      *" update "*) echo "Hit:1 http://deb.example stable InRelease"; exit "${FAKE_UPDATE_RC:-0}" ;;
      *" --only-upgrade "*)
        work
        for n in "${names[@]}"; do v=$(repo_ver "$n"); has "$n" && [ -n "$v" ] && { put "$n" "$v"; echo "Setting up $n ($v) ..."; }; done
        exit 0 ;;
      *" install "*)
        work
        for n in "${names[@]}"; do [ -n "$(repo_ver "$n")" ] || { echo "E: Unable to locate package $n"; exit 100; }; done
        for n in "${names[@]}"; do put "$n" "$(repo_ver "$n")"; echo "Setting up $n ($(repo_ver "$n")) ..."; done
        exit 0 ;;
      *" remove "*)
        work
        for n in $(removal); do del "$n"; echo "Removing $n ..."; done
        exit 0 ;;
    esac
    exit 1 ;;
  dnf|yum)
    if [[ " $* " == *" --assumeno "* ]]; then
      [ -n "${FAKE_DRY_FAIL:-}" ] && { echo "Error: "; echo " Problem: The operation would result in removing the following protected packages: ${names[*]}"; exit 1; }
      list=$(removal)
      [ -n "$list" ] || { echo "No packages marked for removal."; echo "Dependencies resolved."; echo "Nothing to do."; echo "Complete!"; exit 0; }
      echo "Dependencies resolved."
      echo "================================================================================"
      echo " Package        Architecture     Version                Repository         Size"
      echo "================================================================================"
      echo "Removing:"
      for n in "${names[@]}"; do has "$n" && echo " $n           x86_64           $(ver "$n")           @baseos           113 k"; done
      deps=$(dependents "${names[@]}")
      if [ -n "$deps" ]; then
        echo "Removing dependent packages:"
        for n in $deps; do
          # a long name stands alone, its row continues on the next line
          if (( ${#n} > 14 )); then echo " $n"; echo "                x86_64           $(ver "$n")           @appstream        3.8 M"
          else echo " $n           x86_64           $(ver "$n")           @appstream        3.8 M"; fi
        done
      fi
      echo ""; echo "Transaction Summary"; echo "================================================================================"
      echo "Remove  $(grep -c . <<< "$list") Packages"; echo ""; echo "Operation aborted."
      exit 1
    fi
    case " $* " in
      *" install "*)
        work
        for n in "${names[@]}"; do [ -n "$(repo_ver "$n")" ] || { echo "Error: Unable to find a match: $n"; exit 1; }; done
        for n in "${names[@]}"; do put "$n" "$(repo_ver "$n")"; echo "Installed: $n"; done; echo "Complete!"; exit 0 ;;
      *" upgrade "*)
        work
        for n in "${names[@]}"; do v=$(repo_ver "$n"); has "$n" && [ -n "$v" ] && { put "$n" "$v"; echo "Upgraded: $n"; }; done; echo "Complete!"; exit 0 ;;
      *" remove "*)
        work
        for n in $(removal); do del "$n"; echo "Removed: $n"; done; echo "Complete!"; exit 0 ;;
    esac
    exit 1 ;;
  pacman)
    case "$1" in
      -Q)
        rc=0
        for n in "${names[@]}"; do if has "$n"; then echo "$n $(ver "$n")"; else echo "error: package '$n' was not found" >&2; rc=1; fi; done
        exit $rc ;;
      -S)
        work
        for n in "${names[@]}"; do [ -n "$(repo_ver "$n")" ] || { echo "error: target not found: $n"; exit 1; }; done
        for n in "${names[@]}"; do
          if [[ " $* " == *" --needed "* ]] && [ "$(ver "$n")" = "$(repo_ver "$n")" ]; then echo "warning: $n is up to date -- skipping"
          else put "$n" "$(repo_ver "$n")"; echo "installing $n..."; fi
        done
        exit 0 ;;
      -R|-Rc)
        if [[ " $* " == *" --print "* ]]; then
          [ -n "${FAKE_DRY_FAIL:-}" ] && { echo "error: failed to prepare transaction (could not satisfy dependencies)"; exit 1; }
          [ "$1" = -Rc ] || [ -z "$(dependents "${names[@]}")" ] || { echo "error: failed to prepare transaction (could not satisfy dependencies)"; exit 1; }
          removal; exit 0
        fi
        work
        if [ "$1" = -R ] && [ -n "$(dependents "${names[@]}")" ]; then echo "error: failed to prepare transaction (could not satisfy dependencies)"; exit 1; fi
        for n in $(removal); do del "$n"; echo "removing $n..."; done
        exit 0 ;;
    esac
    exit 1 ;;
esac
exit 1
EOF
chmod +x "$TOOLS/curl" "$TOOLS/systemd-run" "$TOOLS/fakepm"

# use apt|dnf|yum|pacman: that package manager (and its database tools) only
use() {
    rm -f "$TOOLS"/{apt-get,dpkg-query,dnf,yum,rpm,pacman}
    case "$1" in
        apt) "$LN" -s fakepm "$TOOLS/apt-get"; "$LN" -s fakepm "$TOOLS/dpkg-query" ;;
        dnf|yum) "$LN" -s fakepm "$TOOLS/$1"; "$LN" -s fakepm "$TOOLS/rpm" ;;
        pacman) "$LN" -s fakepm "$TOOLS/pacman" ;;
    esac
}
# state "DB lines" "REPO lines" ["DEPS lines"]: the package database, the repositories, the dependents
state() {
    printf '%s\n' "$1" | grep -v '^$' > "$WORK/db"
    printf '%s\n' "$2" | grep -v '^$' > "$WORK/repo"
    printf '%s\n' "${3:-}" | grep -v '^$' > "$WORK/deps"
    printf 'HoldPkg     = %s\n' "${HOLD:-pacman glibc}" > "$WORK/pacman.conf"
}

# job TYPE PAYLOAD_JSON [JOB_TIMEOUT]: a package job through execute_job; OUT is its output, RC its
# exit code, CALLS the package-manager calls
job() {
    rm -f "$WORK/result" "$WORK/calls"
    execute_job "$(jq -cn --arg t "$1" --arg p "$2" --argjson s "${3:-300}" \
        '{instanceId: "i-1", jobName: "test", commandType: $t, commandPayload: $p, timeoutSeconds: $s}')"
    OUT=$(jq -r '.stdout' "$WORK/result" 2>/dev/null)
    RC=$(jq -r '.exitCode' "$WORK/result" 2>/dev/null)
    CALLS=$(cat "$WORK/calls" 2>/dev/null)
}
repo() { jq -cn --argjson n "$1" '{source: "repository", packageNames: $n}'; }
installed() { grep -q "^$1 " "$WORK/db"; }
not_installed() { ! installed "$1"; }
no_calls() { [[ -z "$CALLS" ]]; }
no_change_call() { ! grep -qE '^(apt-get -q -y |(dnf|yum) -y |pacman -(S|R|Rc) --noconfirm)' <<< "$CALLS"; }
called() { grep -qE -- "$1" <<< "$CALLS"; }
succeeded() { [[ "$RC" == 0 ]]; }
failed() { [[ "$RC" != 0 && -n "$RC" ]]; }

# --- install_package -----------------------------------------------------------------------------------
use apt; state "htop 3.2" $'tree 2.1.0-1\nhtop 3.2'
INVOCATION_ID=test-invocation job install_package "$(repo '["tree","htop"]')" 77
check "apt install: succeeds" succeeded
check "apt install: tree is installed" installed tree
check "apt install: output says Installed: tree" contains "$OUT" "Installed: tree"
check "apt install: output says Already installed: htop" contains "$OUT" "Already installed: htop"
check "apt install: runs through the transient unit (systemd-run --wait, output through a file)" \
    called '^systemd-run --quiet --wait --collect --unit octofleet-packages-.* -p StandardOutput=file:'
check "apt install: ... with the job's time limit (timeout 77 or what is left of it) and the patch jobs' options" \
    called 'timeout 7[67] apt-get -q -y -o DPkg::Lock::Timeout=120 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install tree$'
check "apt install: only the missing name goes to apt-get (htop is installed)" \
    eval '! grep -E "^apt-get .* install .*htop" <<< "$CALLS"'
check "apt install: refreshes the package lists first" called '^apt-get -q update'
check "apt install: noninteractive, LC_ALL=C" called 'install tree \[LC_ALL=C DEBIAN_FRONTEND=noninteractive\]'

INVOCATION_ID=test-invocation job install_package "$(repo '["tree"]')"
check "apt install again: succeeds, Already installed: tree" eval '[[ $RC == 0 && $OUT == *"Already installed: tree"* ]]'
check "apt install again: no apt-get call" no_change_call

job install_package "$(repo '["nosuchpkg"]')"
check "apt install of an unknown package: fails" failed
check "apt install of an unknown package: says Not installed: nosuchpkg" contains "$OUT" "Not installed: nosuchpkg"
check "apt install of an unknown package: shows apt's message" contains "$OUT" "Unable to locate package nosuchpkg"

for pm in dnf yum; do
    use "$pm"; state "" $'tree 1.8.0-10.el9'
    INVOCATION_ID=test-invocation job install_package "$(repo '["tree"]')" 90
    check "$pm install: succeeds, Installed: tree" eval '[[ $RC == 0 && $OUT == *"Installed: tree"* ]]'
    check "$pm install: $pm -y install tree through the unit with the time limit" called "timeout (90|89) $pm -y install tree"
    job install_package "$(repo '["tree"]')"
    check "$pm install again: Already installed: tree, no install call" \
        eval '[[ $OUT == *"Already installed: tree"* ]] && ! grep -q "$pm -y install" <<< "$CALLS"'
done

use pacman; state "" $'tree 2.3.2-1'
INVOCATION_ID=test-invocation job install_package "$(repo '["tree"]')" 90
check "pacman install: succeeds, Installed: tree" eval '[[ $RC == 0 && $OUT == *"Installed: tree"* ]]'
check "pacman install: pacman -S --noconfirm --needed tree (no -y) with the time limit" called "timeout (90|89) pacman -S --noconfirm --needed tree"
check "pacman install: never refreshes the sync databases (-Sy)" eval '! grep -qE "pacman -S[a-z]*y" <<< "$CALLS"'

# --- update_package ------------------------------------------------------------------------------------
use apt; state "tree 2.0.0-1" $'tree 2.1.0-1\nhtop 3.2'
INVOCATION_ID=test-invocation job update_package "$(repo '["tree","htop"]')" 120
check "apt update: succeeds" succeeded
check "apt update: Updated: tree 2.0.0-1 -> 2.1.0-1" contains "$OUT" "Updated: tree 2.0.0-1 -> 2.1.0-1"
check "apt update: htop is not installed: reported, not installed" \
    eval '[[ $OUT == *"Not installed, not updated: htop"* ]] && ! grep -q "^htop " "$WORK/db"'
check "apt update: apt-get install --only-upgrade tree (only the installed name) with the time limit" \
    called 'timeout 1(20|19) apt-get -q -y .* install --only-upgrade tree$'
job update_package "$(repo '["tree"]')"
check "apt update again: Already up to date: tree 2.1.0-1" contains "$OUT" "Already up to date: tree 2.1.0-1"
job update_package "$(repo '["htop"]')"
check "apt update of a package that is not installed: no install call, says so" \
    eval 'no_change_call && [[ $OUT == *"Not installed, not updated: htop"* ]]'

for pm in dnf yum; do
    use "$pm"; state "tree 1.8.0-9.el9" $'tree 1.8.0-10.el9'
    INVOCATION_ID=test-invocation job update_package "$(repo '["tree"]')" 120
    check "$pm update: $pm -y upgrade tree through the unit" called "timeout 1(20|19) $pm -y upgrade tree"
    check "$pm update: Updated: tree 0:1.8.0-9.el9.x86_64 -> 0:1.8.0-10.el9.x86_64" \
        contains "$OUT" "Updated: tree 0:1.8.0-9.el9.x86_64 -> 0:1.8.0-10.el9.x86_64"
done

use pacman; state "tree 2.3.1-1" $'tree 2.3.2-1'
INVOCATION_ID=test-invocation job update_package "$(repo '["tree"]')" 120
check "pacman update: pacman -S --noconfirm --needed tree, no -y (no partial upgrade from a fresh database)" \
    eval 'grep -qE "timeout 1(20|19) pacman -S --noconfirm --needed tree" <<< "$CALLS" && ! grep -qE "pacman -S[a-z]*y" <<< "$CALLS"'
check "pacman update: Updated: tree 2.3.1-1 -> 2.3.2-1" contains "$OUT" "Updated: tree 2.3.1-1 -> 2.3.2-1"

# --- uninstall_package ---------------------------------------------------------------------------------
use apt; state $'tree 2.1.0-1\ncurl 7.88' ""
INVOCATION_ID=test-invocation job uninstall_package "$(repo '["tree","htop"]')" 60
check "apt remove: succeeds, Removed: tree" eval '[[ $RC == 0 && $OUT == *"Removed: tree"* ]]'
check "apt remove: tree is gone" not_installed tree
check "apt remove: the dry run (apt-get -s remove tree) runs through the unit first" \
    eval 'grep -n "apt-get" <<< "$CALLS" | head -1 | grep -q -- "-s .*remove tree"'
check "apt remove: apt-get remove (not purge) with the time limit" \
    eval 'grep -qE "timeout (60|59) apt-get -q -y .* remove tree" <<< "$CALLS" && ! grep -q purge <<< "$CALLS"'
check "apt remove: htop is reported as not installed" contains "$OUT" "Not installed: htop"

state $'libfoo 1.0\napp 2.0' "" $'libfoo app'
job uninstall_package "$(repo '["libfoo"]')"
check "apt remove with dependents: refused" failed
check "apt remove with dependents: lists them" contains "$OUT" "would also remove 1 package(s) that depend on them: app"
check "apt remove with dependents: nothing removed" eval 'installed libfoo && installed app && no_change_call'
job uninstall_package '{"source":"repository","packageNames":["libfoo"],"allowDependents":true}'
check "apt remove with dependents and allowDependents: succeeds" succeeded
check "apt remove with dependents and allowDependents: both are gone, the dependent is reported" \
    eval 'not_installed libfoo && not_installed app && [[ $OUT == *"Also removed (they depend on them): app"* ]]'

state "tree 2.1.0-1" ""
FAKE_ESSENTIAL=tree job uninstall_package "$(repo '["tree"]')"
check "apt remove of an Essential package (dry-run warning): refused, nothing removed" \
    eval 'failed && installed tree && no_change_call && [[ $OUT == *"essential"* ]]'
FAKE_DRY_FAIL=1 job uninstall_package "$(repo '["tree"]')"
check "apt remove where the dry run fails (Protected): refused, nothing removed" \
    eval 'failed && installed tree && no_change_call && [[ $OUT == *"system-critical"* ]]'

for pm in dnf yum; do
    use "$pm"; state $'tree 1.8.0\nvim-common 8.2\nvim-enhanced-with-a-long-name 8.2' "" $'vim-common vim-enhanced-with-a-long-name'
    INVOCATION_ID=test-invocation job uninstall_package "$(repo '["tree"]')" 60
    check "$pm remove: Removed: tree" eval '[[ $RC == 0 && $OUT == *"Removed: tree"* ]]'
    check "$pm remove: dry run $pm remove --assumeno without unused dependencies, then $pm -y remove" \
        eval 'grep -q "$pm remove --assumeno --setopt=clean_requirements_on_remove=False tree" <<< "$CALLS" &&
              grep -qE "timeout (60|59) $pm -y remove --setopt=clean_requirements_on_remove=False tree" <<< "$CALLS"'
    job uninstall_package "$(repo '["vim-common"]')"
    check "$pm remove with a dependent (long name, wrapped row): refused, names it" \
        eval 'failed && installed vim-common && no_change_call && [[ $OUT == *"depend on them: vim-enhanced-with-a-long-name"* ]]'
    job uninstall_package '{"source":"repository","packageNames":["vim-common"],"allowDependents":true}'
    check "$pm remove with a dependent and allowDependents: both are gone" \
        eval 'succeeded && not_installed vim-common && not_installed vim-enhanced-with-a-long-name'
    state "tree 1.8.0" ""
    FAKE_DRY_FAIL=1 job uninstall_package "$(repo '["tree"]')"
    check "$pm remove where the dry run fails (protected_packages): refused, nothing removed" \
        eval 'failed && installed tree && no_change_call && [[ $OUT == *"protected packages"* ]]'
done

use pacman; state $'tree 2.3\nvim-runtime 9.2\nvim 9.2' "" $'vim-runtime vim'
INVOCATION_ID=test-invocation job uninstall_package "$(repo '["tree"]')" 60
check "pacman remove: Removed: tree, pacman -R --noconfirm tree after the dry run (-Rc --print)" \
    eval 'succeeded && [[ $OUT == *"Removed: tree"* ]] && grep -q "pacman -Rc --print --print-format %n tree" <<< "$CALLS" &&
             grep -qE "timeout (60|59) pacman -R --noconfirm tree" <<< "$CALLS"'
job uninstall_package "$(repo '["vim-runtime"]')"
check "pacman remove with a dependent: refused, names it" \
    eval 'failed && installed vim-runtime && no_change_call && [[ $OUT == *"depend on them: vim"* ]]'
job uninstall_package '{"source":"repository","packageNames":["vim-runtime"],"allowDependents":true}'
check "pacman remove with a dependent and allowDependents: pacman -Rc, both gone" \
    eval 'succeeded && not_installed vim-runtime && not_installed vim && grep -q "pacman -Rc --noconfirm vim-runtime" <<< "$CALLS"'
HOLD="glibc tree" state "tree 2.3" ""
HOLD="glibc tree" job uninstall_package '{"source":"repository","packageNames":["tree"],"allowDependents":true}'
check "pacman remove of a HoldPkg package: refused even with allowDependents" \
    eval 'failed && installed tree && no_change_call && [[ $OUT == *"never removes"* ]]'

# --- the packages the agent never removes ---------------------------------------------------------------
use apt; state $'curl 7.88\njq 1.6\napt 2.6\nlibcurl4 7.88\nbash 5.2' "" $'libcurl4 curl'
for name in curl jq apt bash; do
    job uninstall_package "{\"source\":\"repository\",\"packageNames\":[\"$name\"],\"allowDependents\":true}"
    check "apt remove $name: refused even with allowDependents, nothing removed" \
        eval 'failed && installed "$name" && no_change_call && [[ $OUT == *"never removes"* ]]'
done
job uninstall_package '{"source":"repository","packageNames":["tree","curl-minimal"]}'
check "apt remove of a refused name that is not installed (curl-minimal): refused before any dry run" \
    eval 'failed && ! called "^apt-get" && [[ $OUT == *"curl-minimal"*"never removes"* ]]'
job uninstall_package '{"source":"repository","packageNames":["libcurl4"],"allowDependents":true}'
check "apt remove libcurl4 (curl depends on it): refused even with allowDependents" \
    eval 'failed && installed libcurl4 && installed curl && no_change_call && [[ $OUT == *"curl"*"never removes"* ]]'
use dnf; state $'dnf 4.14\nrpm 4.16' ""
job uninstall_package '{"source":"repository","packageNames":["dnf"],"allowDependents":true}'
check "dnf remove dnf (the package manager): refused even with allowDependents" eval 'failed && installed dnf && no_change_call'
use pacman; HOLD="glibc" state $'pacman 7.1' ""
HOLD="glibc" job uninstall_package '{"source":"repository","packageNames":["pacman"],"allowDependents":true}'
check "pacman remove pacman: refused even with allowDependents" eval 'failed && installed pacman && no_change_call'

# --- refused before anything runs -----------------------------------------------------------------------
use apt; state "tree 2.1" "tree 2.1"
for bad in '["tree; rm -rf /"]' '["-y"]' '["tree","a b"]' '["$(id)"]' '["../x"]'; do
    for type in install_package update_package uninstall_package; do
        job "$type" "$(repo "$bad")"
        check "$type $bad: refused, nothing run" eval 'failed && no_calls && [[ $OUT == *"not a plain package name"* ]]'
    done
done
for payload in '{"source":"repository","packageNames":[]}' '{"source":"repository"}' '{"source":"repository","packageNames":null}'; do
    job install_package "$payload"
    check "install_package $payload: refused (no package names), nothing run" \
        eval 'failed && no_calls && [[ $OUT == *"no package names"* ]]'
done
job install_package '{"source":"repository","packageNames":"tree"}'
check "install_package with a string instead of a list: refused, nothing run" \
    eval 'failed && no_calls && [[ $OUT == *"must be a list"* ]]'
job install_package '{"source":"repository","packageNames":["tree",1]}'
check "install_package with a number in the list: refused, nothing run" eval 'failed && no_calls'
job install_package "$(repo "$(jq -cn '[range(51) | "p\(.)"]')")"
check "install_package with 51 names: refused (at most 50), nothing run" \
    eval 'failed && no_calls && [[ $OUT == *"at most 50"* ]]'
for payload in '{"packageId":"p-1","versionId":"v-1","packageName":"7-Zip"}' '{"source":"library","packageNames":["tree"]}'; do
    for type in install_package update_package uninstall_package; do
        job "$type" "$payload"
        check "$type $payload: refused (software library installers are Windows only), nothing run" \
            eval 'failed && no_calls && [[ $OUT == *"Windows only"* ]]'
    done
done
use none; state "" ""
job install_package "$(repo '["tree"]')"
check "no package manager: fails with a clear message" eval 'failed && [[ $OUT == *"No supported package manager"* ]]'

# --- the job's time limit -------------------------------------------------------------------------------
use apt; state "" "tree 2.1"
FAKE_SLEEP=5 job install_package "$(repo '["tree"]')" 2
check "a package job stopped by its time limit: exit code 124" eval '[[ $RC == 124 ]]'
check "... and says so" contains "$OUT" "Stopped after 2 s (job time limit)"

echo
if (( failures )); then echo "$failures check(s) failed"; exit 1; fi
echo "All checks passed"
