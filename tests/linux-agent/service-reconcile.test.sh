#!/usr/bin/env bash
# service_reconcile in the Linux agent (linux-agent/agent.sh): packages install through the package
# manager's transient unit (outside the service's sandbox) with the job's time limit; "already installed"
# comes from the package database (dpkg-query, rpm, pacman), not the PATH; package names that are not
# plain names are refused and never run; a failed config file or command fails the job; the status
# report is valid JSON whatever the message; the health check needs a port and works without nc.
# Runs without network or root: curl, the package managers and systemd-run are fakes.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

# The functions under test only (sourcing agent.sh would start the agent). A function an older agent
# does not have is left out, so the checks below show what that agent does.
load() {
    eval "$(awk -v fn="$1" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /^}$/ { exit }' "$AGENT")"
}
for fn in job_time_limit limit_note detect_distro valid_package_name installed_packages install_package \
    package_manager run_package_command render_template check_service_health reconcile_fail reconcile_service; do
    load "$fn"
done
# execute_job (and report_service_status in older agents) have a JSON here-document with a "}" at the
# start of a line: then the function ends at the first "}" after "EOF"
for fn in report_service_status execute_job; do
    eval "$(awk -v fn="$fn" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /<< ?EOF/ { h = 1 }
        f && /^EOF$/ { e = 1 } f && /^}$/ && (!h || e) { exit }' "$AGENT")"
done
eval "$(awk '/^# --- systemd helpers/,/^# --- end systemd helpers ---$/' "$AGENT")"  # systemd_mode, sd_run, sd_run_wait
for fn in execute_job reconcile_service report_service_status check_service_health install_package sd_run_wait; do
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

PYTHON=$(command -v python3 || true)
WORK=$(mktemp -d)
LISTENER=""
trap '[[ -n "$LISTENER" ]] && kill "$LISTENER" 2>/dev/null; rm -rf "$WORK"' EXIT
# Only these tools: no nc, no real package manager or systemd-run of the machine running the test
TOOLS="$WORK/tools"; mkdir -p "$TOOLS"
for tool in bash sh jq timeout tail head grep sort cat sleep printf env date mktemp rm awk sed tr dirname mkdir chmod touch stat ls cut seq; do
    ln -s "$(command -v "$tool")" "$TOOLS/$tool"
done
export WORK PATH="$TOOLS" PACKAGE_OUTPUT_DIR="$WORK"
unset INVOCATION_ID  # not under systemd unless a test says so

# curl: /start answers nothing, the result and the service status POSTs are kept, localhost answers
# FAKE_HTTP_CODE (200); every localhost call is logged with its arguments
cat > "$TOOLS/curl" <<'EOF'
#!/bin/bash
args="$*" url="" data=""
while [ $# -gt 0 ]; do
  case "$1" in -d) data="$2"; shift ;; -w|-o|-H|-X|--max-time) shift ;; http*) url="$1" ;; esac
  shift
done
case "$url" in
  */result) printf '%s' "$data" > "$WORK/result" ;;
  */status) printf '%s' "$data" > "$WORK/status" ;;
  http://localhost*) echo "curl $args" >> "$WORK/calls"; printf '%s' "${FAKE_HTTP_CODE:-200}" ;;
esac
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
chmod +x "$TOOLS/curl" "$TOOLS/systemd-run"

# fake NAME EXIT OUTPUT [SLEEP]: a command that logs its arguments (and DEBIAN_FRONTEND) to
# $WORK/calls, prints OUTPUT and exits with EXIT
fake() {
    cat > "$TOOLS/$1" <<EOF
#!/bin/bash
echo "$1 \$* [DEBIAN_FRONTEND=\${DEBIAN_FRONTEND:-}]" >> "\$WORK/calls"
${4:+sleep $4}
cat <<'OUT'
$3
OUT
exit $2
EOF
    chmod +x "$TOOLS/$1"
}
# fake_script NAME SCRIPT: a command that logs its arguments and runs SCRIPT (bash)
fake_script() {
    printf '#!/bin/bash\necho "%s $*" >> "$WORK/calls"\n%s\n' "$1" "$2" > "$TOOLS/$1"
    chmod +x "$TOOLS/$1"
}
clear_fakes() {
    rm -f "$TOOLS"/{apt-get,dpkg,dpkg-query,dnf,yum,rpm,pacman,nc,tree}
}
# Debian with nothing installed, apt-get installs
debian() { clear_fakes; fake apt-get 0 "Setting up"; fake dpkg-query 1 ""; fake dpkg 1 ""; }

# reconcile PACKAGES_JSON [JOB_TIMEOUT] [EXTRA_DEFINITION_JSON]: a service_reconcile job through
# execute_job; RESULT holds the job result, STATUS the service status POST
reconcile() {
    rm -f "$WORK/result" "$WORK/status" "$WORK/calls"
    local def extra="${3:-}"
    [[ -n "$extra" ]] || extra='{}'
    def=$(jq -cn --argjson p "$1" --argjson x "$extra" '{serviceId: "s-1", serviceName: "web", className: "custom",
        requiredPackages: $p, configTemplate: null, healthCheck: null, desiredStateVersion: 3} + $x')
    execute_job "$(jq -cn --arg p "$(jq -cn --argjson d "$def" '{type: "service_reconcile", role: "web",
        assignmentId: "a-1", serviceDefinition: $d}')" --argjson s "${2:-300}" \
        '{instanceId: "i-1", jobName: "test", commandType: "service_reconcile", commandPayload: $p, timeoutSeconds: $s}')"
    RESULT=$(cat "$WORK/result" 2>/dev/null)
    STATUS=$(cat "$WORK/status" 2>/dev/null)
}
field() { jq -r "$1" <<< "$RESULT" 2>/dev/null; }
status() { jq -r "$1" <<< "$STATUS" 2>/dev/null; }
calls() { cat "$WORK/calls" 2>/dev/null; }
no_package_manager_call() { ! grep -qE '^(apt-get|dnf|yum|pacman|systemd-run) ' "$WORK/calls" 2>/dev/null; }

# --- under systemd: the install runs through the package manager's transient unit ---------------------
debian
INVOCATION_ID=test-invocation reconcile '["tree"]' 77
check "systemd: apt-get install runs through systemd-run --wait, output through a file" \
    grep -q "^systemd-run --quiet --wait --collect --unit octofleet-packages-.* -p StandardOutput=file:.* -p StandardError=inherit " <<< "$(calls)"
check "systemd: ... with the job's time limit (timeout 77) and the patch jobs' apt options" \
    grep -q "systemd-run .* timeout 77 apt-get install -y -q -o DPkg::Lock::Timeout=120 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold tree$" <<< "$(calls)"
check "systemd: apt-get runs non-interactive in the unit" grep -q "^apt-get install .* tree \[DEBIAN_FRONTEND=noninteractive\]" <<< "$(calls)"
check "systemd: the job succeeds and says so" bash -c '[ "$1" = success ] && [[ "$2" == *"Installed: tree"* ]]' _ "$(field .status)" "$(field .stdout)"
check "systemd: the service is reported active with the desired version" bash -c '[ "$1" = active ] && [ "$2" = 3 ]' _ "$(status .status)" "$(status .stateVersion)"
fake apt-get 100 "E: Unable to locate package tree"
INVOCATION_ID=test-invocation reconcile '["tree"]' 77
check "systemd: apt-get's exit code comes back from the unit: the job fails" [ "$(field .status)" = failed ]
check "systemd: ... with apt-get's output" contains "$(field .stdout)" "E: Unable to locate package tree"
check "systemd: ... and the service is reported failed" [ "$(status .status)" = failed ]
fake apt-get 0 "Setting up" 5
INVOCATION_ID=test-invocation reconcile '["tree"]' 1
check "systemd: the job's limit stops the install in the unit, with the limit's message" \
    bash -c '[ "$1" = failed ] && [[ "$2" == *"Stopped after 1 s (job time limit)"* ]]' _ "$(field .status)" "$(field .stdout)"

# --- installed or not: the package database decides, not the PATH ---------------------------------------
debian; fake_script tree 'exit 0'   # a command named like the package, the package is not installed
reconcile '["tree"]'
check "debian: a binary named tree in the PATH does not count as the package" grep -q "^apt-get install .* tree " <<< "$(calls)"
fake_script dpkg-query 'printf "tree\tinstall ok installed\n"'
reconcile '["tree"]'
check "debian: dpkg-query 'install ok installed': Already installed, no apt-get" \
    bash -c '[[ "$1" == *"Already installed: tree"* ]] && ! grep -q "^apt-get" <<< "$2"' _ "$(field .stdout)" "$(calls)"
fake_script dpkg-query 'printf "tree\tdeinstall ok config-files\n"'
reconcile '["tree"]'
check "debian: only the config files left (deinstall ok config-files): installed again" grep -q "^apt-get install .* tree " <<< "$(calls)"
fake_script dpkg-query 'printf "tree\tinstall ok installed\n"; exit 1'
reconcile '["tree", "nano"]'
check "debian: one query for all packages, the installed one skipped, the other installed" \
    bash -c '[ "$(grep -c "^dpkg-query" <<< "$1")" = 1 ] && [[ "$2" == *"Already installed: tree"* ]] && grep -q "^apt-get install .* nano " <<< "$1" && ! grep -q "^apt-get install .* tree " <<< "$1"' \
    _ "$(calls)" "$(field .stdout)"

clear_fakes; fake dnf 0 "Complete!"; fake_script rpm 'for p; do case "$p" in -*|*%*) ;; tree) printf "tree\ntree.x86_64\n" ;; *) echo "package $p is not installed" ;; esac; done; exit 1'
reconcile '["tree", "nano"]'
check "rhel: rpm -q says tree is installed: Already installed" contains "$(field .stdout)" "Already installed: tree"
check "rhel: nano (not installed) installs with dnf install -y" grep -q "^dnf install -y nano " <<< "$(calls)"
check "rhel: tree is not installed again" bash -c '! grep -q "^dnf install -y tree" <<< "$1"' _ "$(calls)"
check "rhel: dpkg is never asked" bash -c '! grep -q "^dpkg" <<< "$1"' _ "$(calls)"
INVOCATION_ID=test-invocation reconcile '["nano"]' 90
check "rhel, systemd: rpm -q runs through the transient unit too (read-only rpmdb in the sandbox)" \
    grep -q "^systemd-run .* timeout 120 rpm -q " <<< "$(calls)"
check "rhel, systemd: dnf install through the unit with the job's limit" grep -q "^systemd-run .* timeout 90 dnf install -y nano$" <<< "$(calls)"
rm -f "$TOOLS/dnf"; fake yum 0 "Complete!"
reconcile '["nano"]'
check "rhel without dnf: yum install -y (the patch jobs' detection)" grep -q "^yum install -y nano " <<< "$(calls)"

clear_fakes; fake_script pacman 'if [ "$1" = -Q ]; then shift; for p; do [ "$p" = tree ] && echo "tree 2.2.1-1" || echo "error: package '"'"'$p'"'"' was not found" >&2; done; exit 1; fi'
reconcile '["tree", "nano"]'
check "arch: pacman -Q says tree is installed: Already installed" contains "$(field .stdout)" "Already installed: tree"
check "arch: nano installs with pacman -S --noconfirm --needed" grep -q "^pacman -S --noconfirm --needed nano$" <<< "$(calls)"
check "arch: tree is not installed again" bash -c '! grep -q "^pacman -S.* tree" <<< "$1"' _ "$(calls)"

# --- package names: only plain names, refused before anything runs -------------------------------------
debian
for bad in '"bad;touch PWNED"' '"-oDebug::pkgProblemResolver=1"' '"$(touch PWNED)"' '"a/b"' '"x`touch PWNED`"' \
           '"with space"' '"tree nano"' '"tree\nnano"' '"q\"uote"' '"back\\\\slash"' '"a&b"' '""' '5' '{"a": 1}' '["tree"]' null; do
    reconcile "[\"tree\", $bad]"
    check "name $bad: refused, the job fails" bash -c '[ "$1" = failed ] && [[ "$2" == *"Refused package name"* ]]' _ "$(field .status)" "$(field .stdout)"
    check "name $bad: nothing installed, not even the valid one" no_package_manager_call
    check "name $bad: the service is reported failed, valid JSON" bash -c '[ "$(jq -r .status <<< "$1")" = failed ] && jq -e ".message | test(\"Refused package name\")" <<< "$1" >/dev/null' _ "$STATUS"
done
check "names: no command from a name ever ran" [ ! -e PWNED ] && [ ! -e "$WORK/PWNED" ]
reconcile '"tree"'
check "requiredPackages that is not a list: refused" bash -c '[ "$1" = failed ] && [[ "$2" == *"Refused"* ]]' _ "$(field .status)" "$(field .stdout)"
check "... and nothing installed" no_package_manager_call
reconcile '["lib.x+y_z:amd64", "python3.11", "g++", "@group"]'
check "names with . + - _ : @ are accepted and installed one by one" \
    bash -c '[ "$1" = success ] && [ "$(grep -c "^apt-get install" <<< "$2")" = 4 ] && grep -q " g++ \[" <<< "$2"' _ "$(field .status)" "$(calls)"
name_rule() { declare -F valid_package_name >/dev/null && ! valid_package_name -x && ! valid_package_name "a b" && valid_package_name nginx; }
check "valid_package_name: refuses a leading - and spaces" name_rule
reconcile '[]'
check "no packages: nothing installed, the job succeeds" bash -c '[ "$1" = success ] && ! grep -q "^dpkg-query" <<< "$2"' _ "$(field .status)" "$(calls)"

# --- config files and post-config commands: no silent success -----------------------------------------
debian
touch "$WORK/a-file"
reconcile '[]' 300 "$(jq -cn --arg p "$WORK/a-file/sub/app.conf" '{configTemplate: {files: [{path: $p, content: "x"}]}}')"
check "config: mkdir fails (a file in the way): the job fails" [ "$(field .status)" = failed ]
check "config: ... names the path and the error" bash -c '[[ "$1" == *"$2"* ]] && [[ "$1" == *"Not a directory"* || "$1" == *"File exists"* ]]' _ "$(field .stdout)" "$WORK/a-file/sub"
check "config: ... no 'Reconciliation complete'" lacks "$(field .stdout)" "Reconciliation complete"
check "config: ... the service is reported failed with the path" \
    bash -c '[ "$(jq -r .status <<< "$1")" = failed ] && jq -e --arg p "$2" ".message | contains(\$p)" <<< "$1" >/dev/null' _ "$STATUS" "$WORK/a-file/sub/app.conf"
mkdir -p "$WORK/a-dir"
reconcile '[]' 300 "$(jq -cn --arg p "$WORK/a-dir" '{configTemplate: {files: [{path: $p, content: "x"}]}}')"
check "config: the write fails (the path is a directory): the job fails, service failed" \
    bash -c '[ "$1" = failed ] && [ "$(jq -r .status <<< "$2")" = failed ] && [[ "$3" == *"Is a directory"* ]]' _ "$(field .status)" "$STATUS" "$(field .stdout)"
reconcile '[]' 300 "$(jq -cn --arg p "$WORK/conf/app.conf" '{configTemplate: {files: [{path: $p, content: "x", mode: "99z"}]}}')"
check "config: chmod fails (invalid mode): the job fails, service failed" \
    bash -c '[ "$1" = failed ] && [ "$(jq -r .status <<< "$2")" = failed ]' _ "$(field .status)" "$STATUS"
reconcile '[]' 300 "$(jq -cn --arg p "$WORK/conf/ok.conf" '{configTemplate: {files: [{path: $p, content: "listen 80;\nname a b\\tc", mode: "0600"}],
    commands: {linux: ["echo hello world > \($p).cmd"]}}}')"
check "config: a file with spaces and a backslash is written as given" \
    bash -c '[ "$1" = success ] && [ "$(cat "$2")" = "$(printf "listen 80;\nname a b\\\\tc")" ]' _ "$(field .status)" "$WORK/conf/ok.conf"
check "config: ... with its mode" bash -c '[ "$(stat -c %a "$1" 2>/dev/null || ls -l "$1" | cut -c1-10)" = 600 ] || [ "$(ls -l "$1" | cut -c1-10)" = "-rw-------" ]' _ "$WORK/conf/ok.conf"
check "config: a command with spaces runs as one command" bash -c '[ "$(cat "$1" 2>/dev/null)" = "hello world" ]' _ "$WORK/conf/ok.conf.cmd"
reconcile '[]' 300 '{"configTemplate": {"commands": {"linux": ["echo broken >&2; exit 3"]}}}'
check "config: a failing command fails the job with its exit code and output" \
    bash -c '[ "$1" = failed ] && [[ "$2" == *"exit 3"* && "$2" == *"broken"* ]] && [ "$(jq -r .status <<< "$3")" = failed ]' _ "$(field .status)" "$(field .stdout)" "$STATUS"
reconcile '[]' 1 '{"configTemplate": {"commands": {"linux": ["sleep 5"]}}}'
check "config: a command is stopped by the job's limit" \
    bash -c '[ "$1" = failed ] && [[ "$2" == *"Stopped after 1 s (job time limit)"* ]]' _ "$(field .status)" "$(field .stdout)"

# --- the status report: JSON built by jq --------------------------------------------------------------
rm -f "$WORK/status"
report_service_status s-1 failed unhealthy 'He said "no" \ C:\path\n end' 7
valid_json() { jq -e . "$1" >/dev/null 2>&1; }
check "status: a message with \" and \\ gives valid JSON" valid_json "$WORK/status"
check "status: ... with the message unchanged" [ "$(jq -r .message "$WORK/status" 2>/dev/null)" = 'He said "no" \ C:\path\n end' ]
check "status: ... and the version as a number" [ "$(jq -r '.stateVersion | type' "$WORK/status" 2>/dev/null)" = number ]
rm -f "$WORK/status"
report_service_status s-1 active unknown "no version" ""
check "status: no version: null" [ "$(jq -r '.stateVersion' "$WORK/status" 2>/dev/null)" = null ]
check "status: active without a health check (unknown): result success, not warning" [ "$(jq -r .result "$WORK/status" 2>/dev/null)" = success ]
rm -f "$WORK/status"
report_service_status s-1 active unhealthy "Health check failed" 3
check "status: active but unhealthy: result warning" [ "$(jq -r .result "$WORK/status" 2>/dev/null)" = warning ]
rm -f "$WORK/status"
report_service_status s-1 active healthy "Reconciliation completed" 3
check "status: healthy: result success" [ "$(jq -r .result "$WORK/status" 2>/dev/null)" = success ]
rm -f "$WORK/status"
report_service_status s-1 failed unhealthy "Package installation failed: tree"
check "status: a failed reconcile: result failed" [ "$(jq -r .result "$WORK/status" 2>/dev/null)" = failed ]
debian
reconcile '["tree"]'
check "status: a reconcile without a health check that installed its packages is reported active, unknown, success" \
    bash -c '[ "$(jq -r "[.status, .healthStatus, .result] | join(\" \")" <<< "$1")" = "active unknown success" ]' _ "$STATUS"

# --- the health check --------------------------------------------------------------------------------
clear_fakes
rm -f "$WORK/calls"
out=$(check_service_health '{"type": "tcp"}' '{}'); rc=$?
check "health: tcp without a port: unknown, nothing probed (not port 80)" \
    bash -c '[ "$1" = 2 ] && [[ "$2" == "unknown"* ]] && [[ "$2" == *"no port"* ]]' _ "$rc" "$out"
out=$(check_service_health '{}' '{}'); rc=$?
check "health: no type, no port: unknown too" bash -c '[ "$1" = 2 ] && [[ "$2" == *"no port"* ]]' _ "$rc" "$out"
debian
reconcile '[]' 300 '{"healthCheck": {"type": "tcp"}}'
check "health: in a reconcile, no port: the job succeeds, the service active with health unknown" \
    bash -c '[ "$1" = success ] && [ "$(jq -r .status <<< "$2")" = active ] && [ "$(jq -r .healthStatus <<< "$2")" = unknown ] && jq -e ".message | test(\"no port\")" <<< "$2" >/dev/null' \
    _ "$(field .status)" "$STATUS"
clear_fakes
fake nc 0 ""
rm -f "$WORK/calls"
out=$(check_service_health '{"type": "tcp", "port": "{{port}}"}' '{"port": 8443}')
check "health: with nc: nc -z on the rendered port" bash -c '[ "$1" = healthy ] && grep -q "^nc -z localhost 8443" <<< "$2"' _ "$out" "$(calls)"
rm -f "$TOOLS/nc"
if [[ -n "$PYTHON" ]]; then
    "$PYTHON" -c 'import socket,sys,time
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1", 0)); s.listen(5)
open(sys.argv[1], "w").write(str(s.getsockname()[1])); time.sleep(60)' "$WORK/port" &
    LISTENER=$!
    for _ in $(seq 50); do [[ -s "$WORK/port" ]] && break; sleep 0.1; done
    port=$(cat "$WORK/port" 2>/dev/null)
    out=$(check_service_health "{\"type\": \"tcp\", \"port\": $port}" '{}')
    check "health: without nc: bash's /dev/tcp finds the open port" [ "$out" = healthy ]
    kill "$LISTENER" 2>/dev/null; wait "$LISTENER" 2>/dev/null; LISTENER=""
    started=$SECONDS
    out=$(check_service_health "{\"type\": \"tcp\", \"port\": $port}" '{}')
    check "health: without nc: a closed port is unhealthy, quickly" bash -c '[[ "$1" == unhealthy* ]] && (( $2 < 7 ))' _ "$out" $(( SECONDS - started ))
else
    echo "SKIP  health: without nc (python3 is needed for a listening port)"
fi
rm -f "$WORK/calls"
out=$(check_service_health '{"type": "http", "port": 8080, "path": "/health"}' '{}')
check "health: http stays as it was (status code against expectedStatus)" [ "$out" = healthy ]
check "health: ... bounded by curl --max-time" grep -q -- "--max-time [0-9]" <<< "$(calls)"
check "health: ... on the given port and path" grep -q "http://localhost:8080/health" <<< "$(calls)"
out=$(FAKE_HTTP_CODE=503 check_service_health '{"type": "http", "port": 8080}' '{}')
check "health: http 503: unhealthy" contains "$out" "unhealthy (HTTP 503, expected 200)"
out=$(check_service_health '{"type": "tcp", "port": "{{missing}}"}' '{}'); rc=$?
check "health: a port that is not a number: unknown, nothing probed" bash -c '[ "$1" = 2 ] && [[ "$2" == unknown* ]]' _ "$rc" "$out"

echo
if (( failures )); then echo "$failures service reconcile test(s) failed"; exit 1; fi
echo "All service reconcile tests passed"
