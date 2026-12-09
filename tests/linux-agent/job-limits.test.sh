#!/usr/bin/env bash
# The job's time limit in the Linux agent (linux-agent/agent.sh): run, script/shell and the package
# installs of service_reconcile stop after it with a clear message, and a run the server answers
# "cancelled" on /start is skipped (not run, no result). Runs without network or root: curl, the
# package manager and the service helpers are fakes.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

# The functions under test only (sourcing agent.sh would start the agent). A function an older agent
# does not have is left out, so the checks below show what that agent does.
load() {
    eval "$(awk -v fn="$1" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /^}$/ { exit }' "$AGENT")"
}
for fn in job_time_limit limit_note valid_package_name installed_packages install_package package_manager \
    run_package_command reconcile_fail reconcile_service; do load "$fn"; done
# execute_job has a JSON here-document with a "}" at the start of a line: it ends at the first "}" after "EOF"
eval "$(awk '/^execute_job\(\) \{/ { f = 1 } f { print } f && /^EOF$/ { e = 1 } e && /^}$/ { exit }' "$AGENT")"
declare -F execute_job >/dev/null || { echo "execute_job not found in $AGENT"; exit 2; }
info() { echo "INFO $*" >> "$WORK/log"; }; warn() { echo "WARN $*" >> "$WORK/log"; }
API_URL="http://server.invalid"; API_KEY="test"

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
BIN="$WORK/bin"; mkdir -p "$BIN"
# curl: /start answers $WORK/start-answer (if any); the result POST's data is kept in $WORK/result
cat > "$BIN/curl" <<'EOF'
#!/bin/bash
url=""; data=""
while [ $# -gt 0 ]; do
  case "$1" in -d) data="$2"; shift ;; http*) url="$1" ;; esac
  shift
done
case "$url" in
  */start) [ -f "$WORK/start-answer" ] && cat "$WORK/start-answer"; echo "start" >> "$WORK/calls" ;;
  */result) printf '%s' "$data" > "$WORK/result"; echo "result" >> "$WORK/calls" ;;
esac
EOF
# a package manager that takes 5 s
cat > "$BIN/apt-get" <<'EOF'
#!/bin/bash
sleep 5; echo "Setting up $*"
EOF
printf '#!/bin/bash\nexit 1\n' > "$BIN/dpkg-query"  # nothing is installed
chmod +x "$BIN"/*
export WORK PATH="$BIN:$PATH"
unset INVOCATION_ID  # not under systemd: run_package_command calls the package manager directly
report_service_status() { echo "status $*" >> "$WORK/service-status"; }
render_template() { echo "$1"; }
check_service_health() { echo healthy; }

# run_job TYPE PAYLOAD [JOB_TIMEOUT]: execute_job with that job (timeoutSeconds as the server sends it);
# RESULT holds the reported result, SECS the time it took
run_job() {
    rm -f "$WORK/result" "$WORK/calls"
    local started=$SECONDS
    execute_job "$(jq -cn --arg t "$1" --arg p "$2" --argjson s "${3:-300}" \
        '{instanceId: "i-1", jobName: "test", commandType: $t, commandPayload: $p, timeoutSeconds: $s}')"
    SECS=$(( SECONDS - started ))
    RESULT=$(cat "$WORK/result" 2>/dev/null)
}
field() { jq -r "$1" <<< "$RESULT" 2>/dev/null; }
contains() { [[ "$1" == *"$2"* ]]; }

# -- the limit rule: commandData.timeout, else the job's timeoutSeconds, else 300; 1..86400 only ----------
limit() { declare -F job_time_limit >/dev/null && job_time_limit "$@"; }
check "limit: the payload's timeout" [ "$(limit '{"timeoutSeconds": 900}' '{"timeout": 60}')" = 60 ]
check "limit: the payload's timeout as a string of digits" [ "$(limit '{"timeoutSeconds": 900}' '{"timeout": "120"}')" = 120 ]
check "limit: the job's timeoutSeconds without one" [ "$(limit '{"timeoutSeconds": 900}' '{"script": "x"}')" = 900 ]
check "limit: the job's timeout_seconds" [ "$(limit '{"timeout_seconds": 45}' '{}')" = 45 ]
check "limit: 300 without either" [ "$(limit '{}' '{}')" = 300 ]
check "limit: another default" [ "$(limit '{}' '{}' 600)" = 600 ]
check "limit: at most 86400" [ "$(limit '{"timeoutSeconds": 900}' '{"timeout": 86400}')" = 86400 ]
for bad in '"abc"' 0 -5 86401 1e9 600.5 '""' '{"a": 1}' '[1]' null true '"99999999999999999999"' '" 60"'; do
    check "limit: payload timeout $bad is skipped" [ "$(limit '{"timeoutSeconds": 900}' "{\"timeout\": $bad}")" = 900 ]
done
check "limit: a payload that is not an object" [ "$(limit '{"timeoutSeconds": 900}' '"text"')" = 900 ]
check "limit: a payload that is not JSON" [ "$(limit '{"timeoutSeconds": 900}' 'not json')" = 900 ]
check "limit: a bad job timeout too gives the default" [ "$(limit '{"timeoutSeconds": "soon"}' '{"timeout": -1}')" = 300 ]
check "limit: leading zeros" [ "$(limit '{}' '{"timeout": "0090"}')" = 90 ]

# -- script / shell: stopped by the job's limit, with a clear message ------------------------------------
run_job script '{"script": "echo begun; sleep 5; echo never"}' 1
check "script: stopped by the job's time limit (exit 124)" [ "$(field .exitCode)" = 124 ]
check "script: a failed run" [ "$(field .status)" = failed ]
check "script: says why" contains "$(field .stdout)" "Stopped after 1 s (job time limit)"
check "script: keeps the output before" contains "$(field .stdout)" "begun"
check "script: did not run to its end" [ "$SECS" -lt 5 ]
run_job shell '{"command": "sleep 5"}' 1
check "shell: stopped by the job's time limit" [ "$(field .exitCode)" = 124 ]
run_job script '{"script": "sleep 5", "timeout": 1}' 900
check "script: the payload's timeout wins" [ "$(field .exitCode)" = 124 ]
run_job script '{"script": "trap \"\" TERM; sleep 30"}' 1
check "script: one that ignores TERM is killed 10 s later" [ "$SECS" -lt 20 ]
run_job script '{"script": "echo quick; exit 124"}' 60
check "script: exit code 124 of its own is not the limit" [ "$(field .exitCode)" = 124 ]
check "script: ... and gets no limit message" bash -c '! [[ "$1" == *"job time limit"* ]]' _ "$(field .stdout)"
run_job script '{"script": "echo ok"}' 1
check "script: inside the limit as before" [ "$(field .stdout)" = ok ]
run_job run '{"command": ["sleep", "5"]}' 1
check "run: the job's timeoutSeconds is its limit too" [ "$(field .exitCode)" = 124 ]
check "run: says why" contains "$(field .stdout)" "Stopped after 1 s (job time limit)"

# -- service_reconcile: each package install is bounded by the job's limit -------------------------------
rm -f "$WORK/service-status"
run_job service_reconcile '{"serviceDefinition": {"serviceId": "s-1", "serviceName": "web", "className": "custom",
  "requiredPackages": ["slowpkg"], "configTemplate": null, "healthCheck": null}, "role": "web", "assignmentId": "a-1"}' 1
check "reconcile: the install stopped after the limit" [ "$SECS" -lt 5 ]
check "reconcile: a failed run" [ "$(field .status)" = failed ]
check "reconcile: names the package and the limit" contains "$(field .stdout)" "FAILED to install slowpkg"
check "reconcile: ... with the limit's message" contains "$(field .stdout)" "Stopped after 1 s (job time limit)"
check "reconcile: the service is reported failed" grep -q "status s-1 failed" "$WORK/service-status"
run_job service_reconcile '{"serviceDefinition": {"serviceId": "s-2", "serviceName": "web", "className": "custom",
  "requiredPackages": ["slowpkg"], "configTemplate": null, "healthCheck": null}, "role": "web", "assignmentId": "a-2"}' 30
check "reconcile: an install inside the limit succeeds" [ "$(field .status)" = success ]
check "reconcile: ... and is not stopped" contains "$(field .stdout)" "Installed: slowpkg"

# -- a run cancelled before it started is skipped ----------------------------------------------------------
echo '{"status": "cancelled", "instanceId": "i-1"}' > "$WORK/start-answer"
rm -f "$WORK/ran"
: > "$WORK/log"
run_job script "{\"script\": \"touch $WORK/ran\"}" 60
check "cancelled: the job is not run" [ ! -e "$WORK/ran" ]
check "cancelled: no result is sent" [ -z "$RESULT" ]
check "cancelled: one log line says so" grep -q "INFO Jobs Job i-1 (script) was cancelled before it started: skipped" "$WORK/log"
check "cancelled: no line says it started" bash -c "! grep -q 'Job i-1 started' '$WORK/log'"
for answer in '{"status": "running", "instanceId": "i-1"}' '{"detail": "Not found"}' '' 'not json' '"cancelled"' \
              '{"status": "failed"}'; do
    printf '%s' "$answer" > "$WORK/start-answer"
    rm -f "$WORK/ran"
    : > "$WORK/log"
    run_job script "{\"script\": \"touch $WORK/ran\"}" 60
    check "start answer '${answer:-<none>}': the job runs and reports" bash -c '[ -e "$1" ] && [ -n "$2" ]' _ "$WORK/ran" "$RESULT"
    check "start answer '${answer:-<none>}': the log says it started" grep -q "Job i-1 started" "$WORK/log"
done
rm -f "$WORK/start-answer"

echo
if (( failures )); then echo "$failures job limit test(s) failed"; exit 1; fi
echo "All job limit tests passed"
