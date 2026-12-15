#!/usr/bin/env bash
# Tests for the restart plan of the Linux agent (linux-agent/agent.sh, "restart notice" block): the policy,
# the deadline modes, postpone, "Restart later myself", the reminder and the final countdown, a missed restart
# (grace period), the kept plan after an agent restart, the reports, cancel and the forced restart's command
# line. Runs without root: PATH holds fakes for date (the current time), systemctl, shutdown, curl, loginctl
# and wall, so the machine is never restarted and no server is called.
set -u

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
AGENT="${AGENT:-$REPO/linux-agent/agent.sh}"
command -v jq >/dev/null 2>&1 || { echo "jq is required"; exit 2; }

failures=0
check() {  # check DESCRIPTION CONDITION...
    local description="$1"; shift
    if "$@"; then echo "PASS  $description"; else echo "FAIL  $description"; failures=$((failures + 1)); fi
}
eq() {  # eq DESCRIPTION ACTUAL EXPECTED
    if [[ "$2" == "$3" ]]; then echo "PASS  $1"; else echo "FAIL  $1"; echo "      expected: $3"; echo "      actual:   $2"; failures=$((failures + 1)); fi
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
TOOLS="$WORK/tools"; mkdir -p "$TOOLS"
REAL_DATE=$(command -v date)
for tool in bash sh jq tr cut cat printf rm grep head tail awk sed sort mkdir mv base64 dirname install tee id sleep timeout env stat wc cp; do
    ln -s "$(command -v "$tool")" "$TOOLS/$tool"
done
export WORK REAL_DATE
# date: "+%s" answers FAKE_NOW (the test's clock); everything else is the real date
cat > "$TOOLS/date" <<'EOF'
#!/bin/bash
if [[ $# -eq 1 && "$1" == "+%s" && -n "${FAKE_NOW:-}" ]]; then echo "$FAKE_NOW"; exit 0; fi
exec "$REAL_DATE" "$@"
EOF
# systemctl and shutdown: record each call (one line of arguments), answer FAKE_<tool>_OUT / _RC
for tool in systemctl shutdown wall; do
    cat > "$TOOLS/$tool" <<EOF
#!/bin/bash
printf '%s\n' "\$*" >> "\$WORK/$tool.calls"
[[ -n "\${FAKE_${tool}_OUT:-}" ]] && printf '%s\n' "\$FAKE_${tool}_OUT" >&2
exit \${FAKE_${tool}_RC:-0}
EOF
done
# systemctl reboot with an older systemd: --check-inhibitors is unknown, -i works
cat > "$TOOLS/systemctl-old" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "$WORK/systemctl.calls"
for a in "$@"; do [[ "$a" == --check-inhibitors=* ]] && { echo "systemctl: unrecognized option '--check-inhibitors=no'" >&2; exit 1; }; done
exit 0
EOF
# curl: POST bodies to $WORK/reports (one per line), GET answers FAKE_STATUS (empty: not reachable)
cat > "$TOOLS/curl" <<'EOF'
#!/bin/bash
body="" url="" method=GET
while [ $# -gt 0 ]; do
    case "$1" in
        -d) body="$2"; shift ;;
        -X) method="$2"; shift ;;
        -H|-o|-w|--max-time) shift ;;
        http*) url="$1" ;;
    esac
    shift
done
if [[ "$method" == POST ]]; then
    printf '%s\n' "$body" >> "$WORK/reports"
    printf '%s' "${FAKE_REPORT_CODE:-200}"
    exit 0
fi
printf '%s\n' "$url" >> "$WORK/checks"
[[ -n "${FAKE_STATUS:-}" ]] || exit 7
printf '{"status":"%s"}' "$FAKE_STATUS"
EOF
# locale -k: the LC_TIME fields of a few locales (as glibc's), any other one is not installed
cat > "$TOOLS/locale" <<'EOF'
#!/bin/bash
case "${LC_ALL:-}" in
    en_US*) t='%r' ampm='AM;PM' d='%m/%d/%Y' ;;
    en_GB*) t='%T' ampm='am;pm' d='%d/%m/%y' ;;
    de_DE*) t='%T' ampm=';' d='%d.%m.%Y' ;;
    es_ES*) t='%T' ampm=';' d='%d/%m/%y' ;;
    *) echo "locale: Cannot set LC_ALL to default locale: No such file or directory" >&2; t='%H:%M:%S' ampm='AM;PM' d='%m/%d/%y' ;;
esac
printf 't_fmt="%s"\nam_pm="%s"\nd_fmt="%s"\n' "$t" "$ampm" "$d"
EOF
chmod +x "$TOOLS/locale"
cat > "$TOOLS/loginctl" <<'EOF'
#!/bin/bash
case "$1" in
    list-sessions) printf '%s' "${FAKE_SESSIONS:-}" ;;
    show-session) printf '%s' "${FAKE_SHOW:-}" ;;
esac
EOF
chmod +x "$TOOLS"/{date,systemctl,shutdown,wall,systemctl-old,curl,loginctl}

# The block under test, with the agent's log functions writing to a file
SCRIPT_DIR="$WORK/agent"; LOG_DIR="$WORK"
eval "$(awk '/^# --- restart notice \(tests load this block\) ---$/,/^# --- end restart notice ---$/' "$AGENT")"
declare -F restart_tick >/dev/null || { echo "restart notice block not found in $AGENT"; exit 2; }
# the jobs that plan a restart: the reboot job and the installation's reboot
eval "$(grep -E '^LOGGED_ON_(INTERVAL|USERS|AT)=' "$AGENT")"
for fn in refresh_logged_on_users logged_on_users_now logged_on_user_names run_reboot schedule_system_reboot; do
    eval "$(awk -v fn="$fn" '$0 ~ "^" fn "\\(\\) \\{" { f = 1 } f { print } f && /^}$/ { exit }' "$AGENT")"
    declare -F "$fn" >/dev/null || { echo "$fn not found in $AGENT"; exit 2; }
done
info() { printf 'INFO %s\n' "$*" >> "$WORK/log"; }
warn() { printf 'WARN %s\n' "$*" >> "$WORK/log"; }
error() { printf 'ERROR %s\n' "$*" >> "$WORK/log"; }
debug() { printf 'DEBUG %s\n' "$*" >> "$WORK/log"; }
systemd_mode() { echo bus; }
API_URL="http://server.invalid"; API_KEY="test"; NODE_ID="ubuntu-laptop"
RESTART_DIR="$WORK/restart"; RESTART_PLAN_FILE="$RESTART_DIR/restart-plan.json"; NOTIFY_ICON=""
PROC_DIR="$WORK/proc"; mkdir -p "$PROC_DIR"
export TZ=Europe/Berlin
LANG=C.UTF-8
PATH="$TOOLS"

reset() {
    rm -rf "$RESTART_DIR" "$WORK"/*.calls "$WORK/reports" "$WORK/checks" "$WORK/log"
    RN_PLANNED=0 RN_SHOWN=-1 RN_DUE=0 RN_COUNT_NEXT=0 RN_RESTART_NOW=0 RN_RESTART_NOW_BY="" RN_STARTED=0
    RN_LAST_TICK=0 RN_GAP_FROM=0 RN_GAP_TO=0 RN_WALLED=""
    unset FAKE_STATUS FAKE_systemctl_RC FAKE_systemctl_OUT FAKE_shutdown_RC FAKE_shutdown_OUT FAKE_SESSIONS FAKE_SHOW
}
t() { "$REAL_DATE" -d "$1" +%s; }  # a local time (Europe/Berlin) as epoch seconds
iso() { "$REAL_DATE" -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }
policy() {  # policy JSON-FIELDS: a reboot payload with the notification policy
    printf '{"action":"reboot","requested_by":"admin","notifications":{"restart":{"show":true,"text":null},"postpone_steps":[15,30,60,240,480],"max_postpones":3,"user_cancel":true,"deadline_hours":72,"final_countdown_minutes":15,"deadline_mode":"deadline","grace_hours":24,"away_hours":24%s}}' "${1:-}"
}
JOB=1f0c2d3e-4b5a-6978-8a9b-0c1d2e3f4a5b

# --- the policy ---
reset
NOW=$(t "2026-12-12 10:00")
rn_plan_create "$JOB" "$NOW" '{"action":"reboot"}' job "$NOW"; rc=$?
eq "no policy in the payload: rn_plan_create fails" "$rc" 1
rn_plan_create "$JOB" "$NOW" '{"notifications":{}}' job "$NOW"
eq "an empty policy: the built-in defaults (steps, 3 postpones, 15 min countdown, user cancel, shown)" \
    "$P_STEPS|$P_MAX_POSTPONES|$P_FINAL_COUNTDOWN_MINUTES|$P_USER_CANCEL|$P_SHOW|$P_DEADLINE_MODE|$P_GRACE_HOURS|$P_AWAY_HOURS" \
    "15 30 60 240 480|3|15|1|1|deadline|24|24"
eq "at the earliest in a minute, so the job result reaches the server first" "$P_RESTART_AT" "$(( NOW + 60 ))"
eq "deadline 72 h after the first planned time" "$P_DEADLINE $P_DEADLINE_REASON" "$(( NOW + 60 + 72 * 3600 )) deadline"
rn_plan_create "$JOB" "$NOW" '{"notifications":{"postpone_steps":[480,60,7,"x",60],"max_postpones":99,"final_countdown_minutes":1,"deadline_hours":1000,"user_cancel":false,"restart":{"show":false,"text":"  Save\nyour work  "},"deadline_mode":"bogus"},"requested_by":"ad\tmin"}' job "$NOW"
eq "out-of-range values are clamped, unknown steps dropped, texts made one line" \
    "$P_STEPS|$P_MAX_POSTPONES|$P_FINAL_COUNTDOWN_MINUTES|$(( (P_DEADLINE - P_PLANNED_AT) / 3600 ))|$P_USER_CANCEL|$P_SHOW|$P_TEXT|$P_DEADLINE_MODE|$P_REQUESTED_BY" \
    "60 480|20|5|336|0|0|Save your work|deadline|ad min"
rn_plan_create "$JOB" "$NOW" "$(policy)" job "$NOW" "Updates tonight - please save"
eq "the reboot job's own message replaces the policy's text" "$P_TEXT" "Updates tonight - please save"
rn_plan_create "$JOB" "$NOW" "$(policy)" job "$NOW" "Octofleet: this machine restarts"
eq "the job's default message does not" "$P_TEXT" ""
rn_plan_create "not-a-job" "$NOW" "$(policy)" job "$NOW"
eq "a job ID that is not one is left out" "$P_JOB_ID" ""

# --- the deadline modes (the Windows example: planned Saturday 19:39, deadline 1 hour) ---
reset
SAT=$(t "2026-12-12 19:39")   # a Saturday
rn_plan_create "$JOB" "$SAT" "$(policy ',"deadline_hours":1')" job "$(( SAT - 3600 ))"
eq "at the deadline: Saturday 20:39" "$(iso "$P_DEADLINE") $P_DEADLINE_REASON" "$(iso "$(t "2026-12-12 20:39")") deadline"
rn_plan_create "$JOB" "$SAT" "$(policy ',"deadline_hours":1,"deadline_mode":"active_hours"')" job "$(( SAT - 3600 ))"
eq "outside active hours (a group's Windows setting): Linux has none - at the deadline" "$(iso "$P_DEADLINE") $P_DEADLINE_REASON $P_DEADLINE_MODE" "$(iso "$(t "2026-12-12 20:39")") deadline deadline"
WIN='[{"days":[1,2,3,4,5],"start":"21:00","end":"22:00","timezone":"Europe/Berlin"}]'
rn_plan_create "$JOB" "$SAT" "$(policy ',"deadline_hours":1,"deadline_mode":"maintenance_window","maintenance_windows":'"$WIN")" job "$(( SAT - 3600 ))"
eq "in a maintenance window Mon-Fri 21:00-22:00: Monday 21:00" "$(iso "$P_DEADLINE") $P_DEADLINE_REASON" "$(iso "$(t "2026-12-14 21:00")") maintenance_window"
rn_plan_create "$JOB" "$SAT" "$(policy ',"deadline_hours":1,"deadline_mode":"maintenance_window","maintenance_windows":[]')" job "$(( SAT - 3600 ))"
eq "maintenance window mode without a window: at the deadline (no_window)" "$(iso "$P_DEADLINE") $P_DEADLINE_REASON" "$(iso "$(t "2026-12-12 20:39")") no_window"
eq "inside an open window: that moment" \
    "$(rn_next_window "$(t "2026-12-14 21:30")" "$WIN")" "$(t "2026-12-14 21:30")"
eq "a window past midnight (Sun 23:00-02:00) open on Monday 01:00: that moment" \
    "$(rn_next_window "$(t "2026-12-14 01:00")" '[{"days":[7],"start":"23:00","end":"02:00","timezone":"Europe/Berlin"}]')" "$(t "2026-12-14 01:00")"
eq "a window in another time zone (UTC 02:00) counts in its zone" \
    "$(rn_next_window "$(t "2026-12-14 10:00")" '[{"days":[2],"start":"02:00","end":"03:00","timezone":"UTC"}]')" "$("$REAL_DATE" -u -d "2026-12-15 02:00" +%s)"
eq "of two windows the earlier" \
    "$(rn_next_window "$(t "2026-12-14 10:00")" '[{"days":[5],"start":"20:00","end":"21:00","timezone":"Europe/Berlin"},{"days":[3],"start":"01:00","end":"02:00","timezone":"Europe/Berlin"}]')" \
    "$(t "2026-12-16 01:00")"
rn_plan_create "$JOB" "$SAT" "$(policy ',"maintenance_windows":[{"days":[9],"start":"21:00","end":"22:00"},{"days":[1],"start":"25:00","end":"22:00"},{"days":[2],"start":"21:00","end":"22:00","timezone":"Mars/Base; rm -rf /"}]')" job "$SAT"
eq "invalid windows are left out (day 9, hour 25), an invalid zone is kept as text only" "$(jq -c 'map(.days)' <<< "$P_WINDOWS")" '[[2]]'
eq "an invalid time zone counts as UTC" \
    "$(rn_next_window "$(t "2026-12-14 10:00")" '[{"days":[2],"start":"02:00","end":"03:00","timezone":"Mars/Base; rm -rf /"}]')" "$("$REAL_DATE" -u -d "2026-12-15 02:00" +%s)"
eq "a start the clock change skips counts an hour later (Berlin 2027-03-28 02:30 -> 03:30)" \
    "$(rn_local_time 2027-03-28 02:30 Europe/Berlin)" "$(t "2027-03-28 03:30")"

# --- stages: the notice, the reminder 60 min before, the final countdown ---
reset
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"
eq "3 h ahead: the notice, next step the reminder 60 min before" "$(rn_stage "$NOW") $(rn_next_wake "$NOW")" "0 $(( P_RESTART_AT - 3600 ))"
eq "50 min ahead: the reminder, next step the final countdown" "$(rn_stage $(( P_RESTART_AT - 3000 ))) $(rn_next_wake $(( P_RESTART_AT - 3000 )))" "1 $(( P_RESTART_AT - 900 ))"
eq "15 min ahead: the final countdown, next step the restart" "$(rn_stage $(( P_RESTART_AT - 900 ))) $(rn_next_wake $(( P_RESTART_AT - 900 )))" "2 $P_RESTART_AT"
rn_plan_create "$JOB" "$(( NOW + 120 ))" "$(policy)" job "$NOW"
eq "a plan shorter than the final countdown starts in the countdown, the restart stays at its time" "$(rn_stage "$NOW") $P_RESTART_AT" "2 $(( NOW + 120 ))"
rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy ',"final_countdown_minutes":60')" job "$NOW"
eq "a 60 min countdown: no separate reminder" "$(rn_stage $(( P_RESTART_AT - 3000 ))) $(rn_next_wake "$NOW")" "2 $(( P_RESTART_AT - 3600 ))"
eq "countdown updates on the minute" "$(P_RESTART_AT=1000 rn_count_next 101)" "160"
eq "countdown updates every 10 s in the last minute" "$(P_RESTART_AT=1000 rn_count_next 945)" "950"

# --- postpone, Restart later myself ---
reset
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy ',"deadline_hours":4')" job "$NOW"
eq "the steps that end by the deadline (4 h after the planned time): 15 30 60 240" "$(rn_available_steps "$NOW")" "15 30 60 240"
rn_postpone 60 anna "$NOW"
eq "postpone 1 h moves the planned time 1 h later" "$P_RESTART_AT $P_POSTPONES_USED $P_POSTPONED_BY $P_POSTPONED_AT" "$(( NOW + 7200 )) 1 anna $NOW"
rn_postpone 240 anna "$NOW"; rc=$?
eq "a step past the deadline is refused" "$rc $P_RESTART_AT" "1 $(( NOW + 7200 ))"
rn_postpone 15 anna $(( P_RESTART_AT + 600 )); rc=$?
eq "once the planned time has passed (the final countdown): no postpone" "$rc" 1
rn_postpone 15 bob "$NOW"; rn_postpone 15 bob "$NOW"
eq "after the last postpone (3 of 3): none left" "$P_POSTPONES_USED [$(rn_available_steps "$NOW")]" "3 []"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
eq "in the final countdown: no steps" "[$(rn_available_steps $(( P_RESTART_AT - 600 )))]" "[]"
rn_leave_to_user anna "$NOW"
eq "Restart later myself: the restart at the deadline" "$P_RESTART_AT $P_LEFT_TO_USER $P_POSTPONED_BY" "$P_DEADLINE 1 anna"
rn_leave_to_user anna "$NOW"; rc=$?
eq "Restart later myself only once" "$rc" 1
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy ',"user_cancel":false')" job "$NOW"
rn_leave_to_user anna "$NOW"; rc=$?
eq "Restart later myself not offered when the policy says no" "$rc" 1
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
rn_leave_to_user anna $(( P_RESTART_AT - 300 )); rc=$?
eq "Restart later myself not in the final countdown" "$rc" 1

# --- buttons ---
rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"
eq "GNOME (3 buttons): Restart now, Later (1 h), Restart later myself" \
    "$(rn_buttons "$NOW" en 3 | cut -f1 | tr '\n' ' ')" "restart-now postpone-60 later-myself "
eq "4 buttons: Restart now, 1 h, 4 h, Restart later myself" \
    "$(rn_buttons "$NOW" en 4 | cut -f1 | tr '\n' ' ')" "restart-now postpone-60 postpone-240 later-myself "
P_USER_CANCEL=0
eq "without Restart later myself: two steps on GNOME" "$(rn_buttons "$NOW" en 3 | cut -f1 | tr '\n' ' ')" "restart-now postpone-60 postpone-240 "
P_USER_CANCEL=1 P_STEPS="15 30"
eq "short steps only: the longer first" "$(rn_buttons "$NOW" en 3 | cut -f1 | tr '\n' ' ')" "restart-now postpone-30 later-myself "
eq "labels in German" "$(rn_buttons "$NOW" de 3 | cut -f2 | tr '\n' '|')" "Jetzt neu starten|Später (30 Min.)|Selbst später neu starten|"
eq "the final countdown: Restart now only" "$(rn_buttons $(( P_RESTART_AT - 60 )) en 3 | cut -f1 | tr '\n' ' ')" "restart-now "
P_FAILED_AT=$NOW
eq "a failed restart: no buttons" "$(rn_buttons "$NOW" en 3)" ""

# --- a missed restart (suspended), the kept plan ---
reset
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
BACK=$(( P_RESTART_AT + 1800 ))
rn_after_absence "$(( P_RESTART_AT + 60 ))" ""; rc=$?
eq "late by less than 2 min: not moved (the restart happens now)" "$rc" 1
rn_after_absence "$BACK" ""
eq "missed before the deadline: as soon as it is back, after the full countdown" "$P_RESTART_AT $P_RETURNED $P_DEADLINE_REASON" "$(( BACK + 900 )) 1 deadline"
rn_after_absence "$(( BACK + 3600 ))" ""; rc=$?
eq "moved once only" "$rc" 1
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
DL=$P_DEADLINE; BACK=$(( DL + 5 * 86400 ))
rn_after_absence "$BACK" "$(( DL - 3 * 86400 ))"
eq "away for 3 days at the deadline: the grace period (24 h) from its return" "$P_RESTART_AT $P_DEADLINE $P_DEADLINE_REASON" "$(( BACK + 86400 )) $(( BACK + 86400 )) grace"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
DL=$P_DEADLINE; BACK=$(( DL + 7200 ))
rn_after_absence "$BACK" "$(( DL - 3600 ))"
eq "online 1 h before the deadline: no grace, back online - after the full countdown" "$P_RESTART_AT $P_DEADLINE_REASON" "$(( BACK + 900 )) back_online"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy ',"deadline_mode":"maintenance_window","maintenance_windows":'"$WIN")" job "$NOW"
DL=$P_DEADLINE; BACK=$(t "2026-12-28 10:00")   # a Monday, the window at 21:00 is within the grace period
rn_after_absence "$BACK" "$(t "2026-12-15 10:00")"
eq "grace period in mode maintenance window: the first window within it" "$(iso "$P_RESTART_AT") $P_DEADLINE_REASON" "$(iso "$(t "2026-12-28 21:00")") grace"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy ',"grace_hours":0')" job "$NOW"
DL=$P_DEADLINE; BACK=$(( DL + 5 * 86400 ))
rn_after_absence "$BACK" "$(( DL - 3 * 86400 ))"
eq "grace period 0: back online, after the countdown" "$P_RESTART_AT $P_DEADLINE_REASON" "$(( BACK + 900 )) back_online"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
rn_resumed_overdue $(( P_RESTART_AT + 30 ))
eq "a kept plan that became overdue: the full final countdown from now" "$P_RESTART_AT" "$(( NOW + 3600 + 30 + 900 ))"
eq "resume: current keeps it" "$(rn_resume_decision current "$NOW")" keep
eq "resume: cancelled on the server" "$(rn_resume_decision cancelled "$NOW")" "cancelled on the server"
eq "resume: superseded" "$(rn_resume_decision superseded "$NOW")" "superseded by a newer reboot job"
eq "resume: unknown job" "$(rn_resume_decision unknown "$NOW")" "the job is unknown to the server"
eq "resume: server not reachable, before the deadline: kept" "$(rn_resume_decision "" "$NOW")" keep
eq "resume: server not reachable, past the deadline: stale" "$(rn_resume_decision "" $(( P_DEADLINE + 1 )))" "stale plan file past its deadline (server not reachable)"

# --- the comment (journal), the report ---
reset
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
eq "comment: planned by the console user" "$(rn_comment "$NOW")" "Octofleet: restart planned by admin (job $JOB)"
rn_postpone 60 anna "$NOW"
eq "comment: postponed" "$(rn_comment "$NOW")" "Octofleet: restart planned by admin (job $JOB), postponed 1 time"
eq "comment: Restart now chosen" "$(rn_comment "$NOW" anna)" "Octofleet: Restart now chosen by anna - restart planned by admin (job $JOB), postponed 1 time"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" updates "$NOW" ; P_TEXT="Patch day"
rn_leave_to_user anna "$NOW"
eq "comment: deadline reached, left to the user, the admin's text" "$(rn_comment "$P_DEADLINE")" \
    "Octofleet: deadline reached - restart after update installation (job $JOB), left to anna - Patch day"
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
rn_postpone 240 'anna' "$NOW"
rn_report postponed
eq "report postponed: the Windows agent's fields" \
    "$(jq -c '[.state, .job_id, .restart_at, .deadline, .deadline_reason, .postpones_used, .postpones_max, .postponed_by, .left_to_user, .error]' "$WORK/reports")" \
    "[\"postponed\",\"$JOB\",\"$(iso $(( NOW + 3600 + 4 * 3600 )))\",\"$(iso "$P_DEADLINE")\",\"deadline\",1,3,\"anna\",false,null]"
rm -f "$WORK/reports"; rn_leave_to_user anna "$NOW"; rn_report postponed
eq "report: Restart later myself is postponed with left_to_user and the deadline" "$(jq -c '[.state, .left_to_user, .restart_at == .deadline]' "$WORK/reports")" '["postponed",true,true]'
rm -f "$WORK/reports"; P_FAILED_AT=$NOW P_FAILED_CODE=1 P_FAILED_ERROR="Access denied"; rn_report failed
eq "report failed: the error, its code and when" "$(jq -c '[.state, .error, .error_code, .failed_at]' "$WORK/reports")" "[\"failed\",\"Access denied\",1,\"$(iso "$NOW")\"]"
rm -f "$WORK/reports"; rn_report cancelled "cancelled on the server"
eq "report cancelled with the reason" "$(jq -c '[.state, .reason, .error]' "$WORK/reports")" '["cancelled","cancelled on the server",null]'
FAKE_REPORT_CODE=000 rn_report planned; rc=$?
eq "report: server not reachable - fails (retried by the caller where it matters)" "$rc" 1

# --- the forced restart ---
reset
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
rn_restart_exec "$P_RESTART_AT"; rc=$?
eq "restart: systemctl reboot ignoring inhibitors, the comment in the journal" "$rc|$(cat "$WORK/systemctl.calls")" \
    "0|reboot --check-inhibitors=no --message=Octofleet: restart planned by admin (job $JOB)"
reset; rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
cp "$TOOLS/systemctl" "$WORK/systemctl.new"; cp "$TOOLS/systemctl-old" "$TOOLS/systemctl"
rn_restart_exec "$P_RESTART_AT"; rc=$?
cp "$WORK/systemctl.new" "$TOOLS/systemctl"
eq "restart: systemd before 248 - systemctl reboot -i" "$rc|$(tail -1 "$WORK/systemctl.calls")" "0|reboot -i"
reset; rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
FAKE_systemctl_RC=1 FAKE_systemctl_OUT="Access denied" rn_restart_exec "$P_RESTART_AT"; rc=$?
eq "restart: systemctl refused - shutdown -r now" "$rc|$(cat "$WORK/shutdown.calls")" "0|-r now Octofleet: restart planned by admin (job $JOB)"
reset; rn_plan_create "$JOB" "$(( NOW + 3600 ))" "$(policy)" job "$NOW"
FAKE_systemctl_RC=1 FAKE_systemctl_OUT="Access denied" FAKE_shutdown_RC=1 FAKE_shutdown_OUT="Failed to talk to init" rn_restart_exec "$P_RESTART_AT"; rc=$?
eq "restart: both refuse - fails with both errors and the code" "$rc|$RN_ERROR_CODE|$RN_ERROR" \
    "1|1|systemctl reboot: Access denied; shutdown -r now: Failed to talk to init"

# --- the jobs: plan, cancel; the service loop: notice, restart, failure ---
reset
export FAKE_NOW=$(t "2026-12-14 09:00")
out=$(restart_plan_from_job "$JOB" "$(( FAKE_NOW + 300 ))" "$(policy)" job "")
eq "reboot job: the plan file, root only" "$(stat -c %a "$RESTART_PLAN_FILE" 2>&1) $(stat -c %a "$RESTART_DIR")" "600 700"
eq "reboot job: the output names the time, the postpones and the deadline" "$out" \
    "Reboot planned for $("$REAL_DATE" -u -d "@$(( FAKE_NOW + 300 ))" '+%Y-%m-%d %H:%M') UTC (in 5 min); signed-on users see the restart notice and may postpone it 3 time(s), at the latest $("$REAL_DATE" -u -d "@$(( FAKE_NOW + 300 + 72 * 3600 ))" '+%Y-%m-%d %H:%M') UTC"
eq "reboot job: reported planned" "$(jq -r .state "$WORK/reports")" planned
check "reboot job: the plan line names the policy (notice on), not a notice shown" grep -q "postpone(s), notice on$" "$WORK/log"
check "reboot job: the service loop is told (changed marker)" test -e "$RESTART_DIR/changed"
FAKE_SESSIONS="" restart_tick "$FAKE_NOW"
eq "service loop: loads the plan" "$RN_PLANNED $P_RESTART_AT" "1 $(( FAKE_NOW + 300 ))"
check "service loop: no desktop session - one Information line, the restart stays" grep -q "^INFO Updates No restart notice: nobody signed on at a desktop" "$WORK/log"
check "service loop: the log line's time is local with its offset, not UTC Z" \
    grep -qE "the restart stays at [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2} [+-][0-9]{2}:[0-9]{2}$" "$WORK/log"
eq "service loop: the node page is told the notice reached nobody (state notice)" \
    "$(jq -c 'select(.state == "notice") | [.job_id, .notice]' "$WORK/reports")" "[\"$JOB\",\"nobody_signed_on\"]"
eq "service loop: a plan shorter than the countdown shows the countdown at once" "$RN_SHOWN" 2
RN_DUE_BEFORE=$RN_DUE; restart_tick $(( FAKE_NOW + 10 ))
check "service loop: nothing to do between the plan's steps (no restart before its time)" test ! -e "$WORK/systemctl.calls"
restart_tick $(( FAKE_NOW + 70 ))
eq "service loop: still nobody - the notice state is not reported again (only on a change)" "$(grep -c '"notice"' "$WORK/reports")" 1
restart_tick $(( FAKE_NOW + 300 ))
check "service loop: the restart at its time" grep -q "^reboot --check-inhibitors=no" "$WORK/systemctl.calls"
eq "service loop: one restart call per restart" "$(restart_tick $(( FAKE_NOW + 301 )); wc -l < "$WORK/systemctl.calls")" 1

reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 300 ))" "$(policy)" job "" >/dev/null
restart_tick "$FAKE_NOW"
rm -f "$WORK/reports"
FAKE_systemctl_RC=1 FAKE_systemctl_OUT="Access denied" FAKE_shutdown_RC=1 restart_tick $(( FAKE_NOW + 300 ))
eq "restart refused: the plan stays, marked failed, and is reported" "$(jq -r '[.failed_at != "0", .failed_code] | join(" ")' "$RESTART_PLAN_FILE") $(jq -r .state "$WORK/reports")" "true 1 failed"
check "restart refused: logged as an error" grep -q "^ERROR Updates Restart failed" "$WORK/log"
restart_tick $(( FAKE_NOW + 400 ))
eq "restart refused: not tried again by itself" "$(grep -c '^reboot' "$WORK/systemctl.calls")" 1

reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null
restart_tick "$FAKE_NOW"
rm -f "$WORK/reports"
out=$(restart_cancel_plan admin)
eq "cancel job: the plan withdrawn, its job named" "$out" "Planned restart (job $JOB) cancelled"
check "cancel job: the log names who cancelled (the job's requested_by)" grep -q "Planned restart withdrawn by admin (job $JOB, it was due " "$WORK/log"
eq "cancel job: reported cancelled" "$(jq -r .state "$WORK/reports")" cancelled
restart_tick $(( FAKE_NOW + 1 ))
eq "cancel job: the service loop drops the plan" "$RN_PLANNED" 0
restart_cancel_plan; rc=$?
eq "cancel job without a plan: nothing withdrawn" "$rc" 1

# --- answers from the session helper (run by the session's user): only what the plan offers ---
reset
rn_plan_create "$JOB" "$(( FAKE_NOW + 3 * 3600 ))" "$(policy)" job "$FAKE_NOW"
for key in '*' '[0-9]*' '1[5]' '15 ' 'a[$(touch '"$WORK"'/pwned)]' '-15' '9999'; do
    rn_postpone "$key" anna "$FAKE_NOW" && echo "postpone $key accepted"
done > "$WORK/odd.out" 2>&1
eq "postpone: odd step values refused, nothing run" "$(cat "$WORK/odd.out")|$P_POSTPONES_USED|$([[ -e "$WORK/pwned" ]] && echo pwned)" "|0|"

# --- one answer per notice: two sessions of the same user, each with its notice; the click counts once ---
reset
out=$(
    rn_plan_create "$JOB" "$(( FAKE_NOW + 3 * 3600 ))" "$(policy)" job "$FAKE_NOW"
    RN_REV=4 RN_USER[a]=anna RN_USER[b]=anna RN_NID[a]=7 RN_NID[b]=8 RN_MODE[a]=test RN_MODE[b]=test
    rn_report() { :; }
    rn_notify() { :; }
    rn_event a '{"event":"action","id":7,"key":"postpone-60","rev":4}' "$FAKE_NOW"
    rn_event a '{"event":"action","id":7,"key":"postpone-60","rev":4}' "$FAKE_NOW"
    rn_event b '{"event":"action","id":8,"key":"postpone-60","rev":4}' "$FAKE_NOW"
    rn_event a '{"event":"action","id":6,"key":"postpone-60","rev":5}' "$FAKE_NOW"
    echo "$P_POSTPONES_USED $RN_REV $(grep -c '^DEBUG Updates Restart notice answer postpone-60 dropped' "$WORK/log")"
    rn_event b '{"event":"shown","id":9,"rev":5}' "$FAKE_NOW"
    rn_event b '{"event":"action","id":9,"key":"postpone-60","rev":5}' "$FAKE_NOW"
    echo "$P_POSTPONES_USED ${RN_NID[b]}"
)
eq "answers: a repeat, the other session's older notice and an old id count nothing (dropped at debug)" "$(head -1 <<< "$out")" "1 5 3"
eq "answers: a click on the updated notice counts" "$(tail -1 <<< "$out")" "2 9"

# --- the reboot job and the installation's reboot with the policy ---
reset
unset INVOCATION_ID
RN_JOB_ID=$JOB
out=$(run_reboot "$(policy | jq -c --arg at "$(iso $(( FAKE_NOW + 600 )))" '.at = $at | .message = "Kernel update"')"); rc=$?
eq "reboot job with the policy: planned by the agent, not by shutdown -r" "$rc $([[ -e "$WORK/shutdown.calls" ]] && echo shutdown || echo none)" "0 none"
check "reboot job with the policy: the output says when and how often it may be postponed" grep -q "^Reboot planned for .* UTC (in 10 min); signed-on users see the restart notice and may postpone it 3 time(s)" <<< "$out"
eq "reboot job with the policy: the job's message is the notice's text, the job is the plan's" "$(jq -r '[.text, .job_id, .reason] | join("|")' "$RESTART_PLAN_FILE")" "Kernel update|$JOB|job"
check "reboot job with the policy: a reboot timer of an installation is replaced" grep -q "^stop octofleet-reboot-\*.timer$" "$WORK/systemctl.calls"
out=$(run_reboot '{"action":"cancel"}'); rc=$?
eq "cancel job: the planned restart withdrawn" "$rc|$out" "0|Planned restart (job $JOB) cancelled"
check "cancel job: shutdown -c still runs (a restart an older agent scheduled)" grep -q "^-c " "$WORK/shutdown.calls"
out=$(run_reboot '{"action":"cancel"}')
eq "cancel job without a plan: as before" "$out" "Reboot cancelled"
reset
out=$(run_reboot '{"action":"reboot"}')
eq "reboot job without the policy (older server): shutdown -r as before" "$(cat "$WORK/shutdown.calls")" "-r +1 Octofleet: this machine restarts"
reset
out=$(schedule_system_reboot force "" "$(policy | jq -c '.reboot_policy = "force"')")
eq "installation with the policy: the restart plan (after updates) in a minute" \
    "$(jq -r '[.reason, (.restart_at | tonumber) - '"$FAKE_NOW"'] | join(" ")' "$RESTART_PLAN_FILE") $([[ -e "$WORK/shutdown.calls" ]] && echo shutdown || echo none)" "updates 60 none"
reset
out=$(schedule_system_reboot schedule "$(iso $(( FAKE_NOW + 7200 )))" "$(policy | jq -c '.reboot_policy = "schedule"')")
eq "installation at a time with the policy: planned for that time" "$(jq -r '(.restart_at | tonumber) - '"$FAKE_NOW" "$RESTART_PLAN_FILE")" 7200
reset
out=$(schedule_system_reboot force "" '{"reboot_policy":"force"}')
eq "installation without the policy: shutdown -r as before" "$(cat "$WORK/shutdown.calls" 2>/dev/null) $([[ -e "$RESTART_PLAN_FILE" ]] && echo plan || echo none)" "-r +1 Octofleet: reboot after updates none"
unset RN_JOB_ID

# --- the kept plan after an agent restart ---
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null
printf 'btime %s\n' "$(( FAKE_NOW + 7200 ))" > "$PROC_DIR/stat"; rm -f "$WORK/reports"
restart_resume; wait
eq "resume after a boot: restarted reported, the plan file deleted" "$(jq -r .state "$WORK/reports") $([[ -e "$RESTART_PLAN_FILE" ]] && echo kept || echo deleted)" "restarted deleted"
reset
printf 'btime %s\n' "$(( FAKE_NOW - 86400 ))" > "$PROC_DIR/stat"
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null; rm -f "$WORK/reports"
FAKE_STATUS=cancelled restart_resume
eq "resume: cancelled on the server - dropped and reported with the reason" \
    "$(jq -r '.state + ": " + .reason' "$WORK/reports") $([[ -e "$RESTART_PLAN_FILE" ]] && echo kept || echo deleted) $RN_PLANNED" "cancelled: cancelled on the server deleted 0"
check "resume: the server is asked by the plan's job" grep -q "/api/v1/agent/restart/ubuntu-laptop?job_id=$JOB$" "$WORK/checks"
eq "a cancel job after the drop names it" "$(restart_cancel_plan)" "Planned restart (job $JOB) dropped: cancelled on the server"
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null
FAKE_NOW=$(( FAKE_NOW + 7200 )) FAKE_STATUS=current restart_resume
eq "resume: current and overdue - the full countdown from now, reported planned" \
    "$RN_PLANNED $P_RESTART_AT $(jq -r .state <<< "$(tail -1 "$WORK/reports")")" "1 $(( FAKE_NOW + 7200 + 900 )) planned"
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null
restart_resume
eq "resume: server not reachable, before the deadline - kept as it was" "$RN_PLANNED $P_RESTART_AT" "1 $(( FAKE_NOW + 3600 ))"

# --- suspended over the restart time (the service loop's silence) ---
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy)" job "" >/dev/null
restart_tick "$FAKE_NOW"
restart_tick $(( FAKE_NOW + 100 ))
WAKE=$(( FAKE_NOW + 3 * 3600 ))
restart_tick "$WAKE"
eq "suspended over the restart time: no restart at once, the full countdown from the return" \
    "$([[ -e "$WORK/systemctl.calls" ]] && echo restarted || echo waits) $P_RESTART_AT $(jq -r .state <<< "$(tail -1 "$WORK/reports")")" "waits $(( WAKE + 900 )) planned"

# --- hidden notices ---
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3600 ))" "$(policy | jq -c '.notifications.restart.show = false')" job "" >/dev/null
FAKE_SESSIONS=$'3 1000 anna seat0 tty2\n' FAKE_SHOW=$'Id=3\nUser=1000\nName=anna\nType=wayland\nRemote=no\nClass=user\nState=active\nLeader=1\n'
restart_tick "$FAKE_NOW"; restart_tick $(( FAKE_NOW + 1000 ))
check "notices hidden: no notice and no wall before the final countdown" test ! -e "$WORK/wall.calls"
restart_tick $(( FAKE_NOW + 2700 ))
eq "notices hidden: one wall line when the final countdown begins" "$(cat "$WORK/wall.calls")" "Octofleet: This computer restarts at $(rn_when t $(( FAKE_NOW + 3600 )) en)"

# --- terminals only: wall like shutdown -r ---
reset
restart_plan_from_job "$JOB" "$(( FAKE_NOW + 3 * 3600 ))" "$(policy)" job "" >/dev/null
export FAKE_SESSIONS=$'7 1001 bob - pts/0\n' FAKE_SHOW=$'Id=7\nUser=1001\nName=bob\nType=tty\nRemote=yes\nClass=user\nState=active\nLeader=1\n'
restart_tick "$FAKE_NOW"
check "SSH only: a wall message when the plan is made" grep -q "^Octofleet: Restart planned - Your administrator has planned a restart of this computer. Restart planned for .* (in 3 h)" "$WORK/wall.calls"
restart_tick $(( FAKE_NOW + 2 * 3600 ))
eq "SSH only: the reminder 60 min before" "$(wc -l < "$WORK/wall.calls")" 2
restart_tick $(( FAKE_NOW + 3 * 3600 - 900 ))
for left in 840 780 720 660 600 540 300 60 50; do restart_tick $(( FAKE_NOW + 3 * 3600 - left )); done
eq "SSH only: the final countdown at 15, 10, 5 and 1 min" "$(wc -l < "$WORK/wall.calls")" 6

check "SSH only: the countdown's wall says the time left" grep -q "Restart in 1 min (at" "$WORK/wall.calls"
check "SSH only: no notification helper started" test -z "${!RN_MODE[*]}"

echo
if (( failures )); then echo "$failures test(s) failed"; exit 1; fi
echo "All restart plan tests passed"
