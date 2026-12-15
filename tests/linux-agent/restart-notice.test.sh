#!/usr/bin/env bash
# Tests for the restart notice of the Linux agent (linux-agent/agent.sh, "restart notice" block): the texts in
# English, German and Spanish, the notice per stage, the desktop sessions (loginctl), what the notification
# server can (with and without buttons, no tool at all) and the answers of the user. The session helper
# (python3) runs for real against a fake notification server on a private D-Bus that, like current GNOME,
# sends its answers only to the connection that sent the notification; that part is skipped without
# dbus-daemon or python3 with GObject (gi). Nothing is restarted: systemctl, shutdown, wall and curl are fakes.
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
DBUS_PID=""
SERVER_PID=""
cleanup() {
    [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" 2>/dev/null
    [[ -n "$DBUS_PID" ]] && kill "$DBUS_PID" 2>/dev/null
    rm -rf "$WORK"
}
trap cleanup EXIT
TOOLS="$WORK/tools"; mkdir -p "$TOOLS"
export WORK
for tool in bash sh jq tr cut cat printf rm grep head tail awk sed sort mkdir mv base64 dirname install id sleep timeout env date stat wc ln mktemp python3 gdbus; do
    command -v "$tool" >/dev/null 2>&1 && ln -s "$(command -v "$tool")" "$TOOLS/$tool"
done
for tool in systemctl shutdown wall; do
    cat > "$TOOLS/$tool" <<EOF
#!/bin/bash
printf '%s\n' "\$*" >> "\$WORK/$tool.calls"
exit 0
EOF
    chmod +x "$TOOLS/$tool"
done
cat > "$TOOLS/curl" <<'EOF'
#!/bin/bash
body="" method=GET
while [ $# -gt 0 ]; do case "$1" in -d) body="$2"; shift ;; -X) method="$2"; shift ;; esac; shift; done
[[ "$method" == POST ]] && { printf '%s\n' "$body" >> "$WORK/reports"; printf 200; exit 0; }
exit 7
EOF
# locale -k: the LC_TIME fields of a few locales (as glibc's), any other one is not installed
cat > "$TOOLS/locale" <<'EOF'
#!/bin/bash
case "${LC_ALL:-}" in
    en_US.UTF-8) t='%r' ampm='AM;PM' d='%m/%d/%Y' ;;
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
printf '%s\n' "$1" >> "$WORK/loginctl.calls"
case "$1" in
    list-sessions) printf '%s' "${FAKE_SESSIONS:-}" ;;
    show-session) printf '%s' "${FAKE_SHOW:-}" ;;
esac
EOF
# systemd-run: records its options, sets the -E variables and runs the command as this user (the test's uid)
cat > "$TOOLS/systemd-run" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "$WORK/systemd-run.calls"
while [ $# -gt 0 ]; do
    case "$1" in
        -E) export "$2"; shift ;;
        --unit|-p) shift ;;
        -*) ;;
        *) break ;;
    esac
    shift
done
exec "$@"
EOF
# busctl: the notice without python3 (records the call, answers an ID)
cat > "$TOOLS/busctl" <<'EOF'
#!/bin/bash
printf '%s\n' "$*" >> "$WORK/busctl.calls"
echo "u 41"
EOF
chmod +x "$TOOLS"/{curl,loginctl,systemd-run,busctl}

SCRIPT_DIR="$WORK/agent"; LOG_DIR="$WORK"
eval "$(awk '/^# --- restart notice \(tests load this block\) ---$/,/^# --- end restart notice ---$/' "$AGENT")"
declare -F restart_tick >/dev/null || { echo "restart notice block not found in $AGENT"; exit 2; }
info() { printf 'INFO %s\n' "$*" >> "$WORK/log"; }
warn() { printf 'WARN %s\n' "$*" >> "$WORK/log"; }
debug() { [[ "${LOG_LEVEL_UPDATES:-info}" == debug ]] && printf 'DEBUG %s\n' "$*" >> "$WORK/log"; return 0; }
error() { printf 'ERROR %s\n' "$*" >> "$WORK/log"; }
systemd_mode() { echo bus; }
API_URL="http://server.invalid"; API_KEY="test"; NODE_ID="ubuntu-laptop"
RESTART_DIR="$WORK/restart"; RESTART_PLAN_FILE="$RESTART_DIR/restart-plan.json"
NOTIFY_ICON="$WORK/icons/hicolor/128x128/apps/octofleet.png"
RN_BUS_DIR="$WORK/run"
export TZ=Europe/Berlin
LANG=C.UTF-8
ORIG_PATH=$PATH
PATH="$TOOLS"
t() { date -d "$1" +%s; }
JOB=1f0c2d3e-4b5a-6978-8a9b-0c1d2e3f4a5b
policy() {
    printf '{"action":"reboot","requested_by":"admin","notifications":{"restart":{"show":true,"text":null},"postpone_steps":[15,30,60,240,480],"max_postpones":3,"user_cancel":true,"deadline_hours":72,"final_countdown_minutes":15,"deadline_mode":"deadline","grace_hours":24,"away_hours":24%s}}' "${1:-}"
}

# --- texts ---
NOW=$(t "2026-12-14 09:00")
rn_plan_create "$JOB" "$(t "2026-12-14 10:14")" "$(policy)" job "$NOW"
eq "en: planned for today with the time left" "$(rn_planned_for "$P_RESTART_AT" "$NOW" en)" "Restart planned for 10:14 (in 1 h 14 min)"
eq "de: planned for today" "$(rn_planned_for "$P_RESTART_AT" "$NOW" de)" "Neustart geplant für 10:14 (in 1 Std. 14 Min.)"
eq "es: planned for today" "$(rn_planned_for "$P_RESTART_AT" "$NOW" es)" "Reinicio previsto para las 10:14 (en 1 h 14 min)"
eq "en_US: 12-hour clock" "$(rn_planned_for "$(t "2026-12-14 22:00")" "$NOW" en en_US.UTF-8)" "Restart planned for 10:00 PM (in 13 h)"
eq "within a week: the weekday" "$(rn_planned_for "$(t "2026-12-15 22:00")" "$NOW" de)" "Neustart geplant für Di. 22:00 (in 1 Tag 13 Std.)"
eq "later: the date" "$(rn_planned_for "$(t "2026-12-24 08:00")" "$NOW" es)" "Reinicio previsto para las 24/12/2026 08:00 (en 9 días 23 h)"
eq "en: at the latest" "$(rn_at_the_latest "$(t "2026-12-17 10:14")" deadline en)" "Your PC restarts on December 17 at 10:14 at the latest."
eq "de: at the latest, at the deadline" "$(rn_at_the_latest "$(t "2026-12-17 17:00")" deadline de)" "Ihr PC startet spätestens am 17. Dezember um 17:00 neu."
eq "es: at the latest, in the maintenance window" "$(rn_at_the_latest "$(t "2026-12-17 21:00")" maintenance_window es)" \
    "Su PC se reiniciará como muy tarde el 17 de diciembre a las 21:00 (en la ventana de mantenimiento)."
eq "en: grace period" "$(rn_at_the_latest "$(t "2026-12-17 21:00")" grace en)" "Your PC restarts on December 17 at 21:00 (grace period after your return) at the latest."
eq "countdown: whole minutes" "$(rn_restarting_in "$(t "2026-12-14 09:15")" $(( NOW + 6 )) en)" "Restart in 15 min (at 09:15)"
eq "countdown: the last minute in seconds (de)" "$(rn_restarting_in "$(t "2026-12-14 09:15")" $(( $(t "2026-12-14 09:15") - 50 )) de)" "Neustart in 50 Sek. (um 09:15)"
eq "durations: days" "$(rn_duration 180000 en) | $(rn_duration 86400 de) | $(rn_duration 90000 es)" "2 days 2 h | 1 Tag | 1 día 1 h"
eq "durations: never 0 min" "$(rn_duration 20 en)" "1 min"
eq "postpone buttons" "$(rn_step_label 15 en) | $(rn_step_label 240 de) | $(rn_step_label 480 es)" "Later (15 min) | Später (4 Std.) | Más tarde (8 h)"
eq "the language of a session" "$(rn_lang de_AT.UTF-8) $(rn_lang es_MX) $(rn_lang fr_FR.UTF-8) $(rn_lang C.UTF-8) $(rn_lang '')" "de es en en en"
# times and dates as the session's LC_TIME writes them; the words in its language (LC_MESSAGES / LANG)
AT=$(t "2026-12-16 10:40")
eq "en_US / en_US: 12-hour clock, the month's name" "$(rn_planned_for "$(t "2026-12-14 10:40")" "$NOW" en en_US.UTF-8) | $(rn_at_the_latest "$AT" deadline en en_US.UTF-8)" \
    "Restart planned for 10:40 AM (in 1 h 40 min) | Your PC restarts on December 16 at 10:40 AM at the latest."
eq "en_US / de_DE: English words, 24 h and the German date" "$(rn_planned_for "$(t "2026-12-14 10:40")" "$NOW" en de_DE.UTF-8) | $(rn_at_the_latest "$AT" deadline en de_DE.UTF-8)" \
    "Restart planned for 10:40 (in 1 h 40 min) | Your PC restarts on 16.12.2026 at 10:40 at the latest."
eq "de_DE / de_DE" "$(rn_planned_for "$(t "2026-12-14 10:40")" "$NOW" de de_DE.UTF-8) | $(rn_at_the_latest "$AT" deadline de de_DE.UTF-8)" \
    "Neustart geplant für 10:40 (in 1 Std. 40 Min.) | Ihr PC startet spätestens am 16. Dezember um 10:40 neu."
eq "en_GB: 24 h, day before month" "$(rn_at_the_latest "$(t "2026-12-16 22:40")" deadline en en_GB.UTF-8) | $(rn_planned_for "$(t "2026-12-24 08:00")" "$NOW" en en_GB.UTF-8)" \
    "Your PC restarts on 16 December at 22:40 at the latest. | Restart planned for 24/12/2026 08:00 (in 9 days 23 h)"
eq "a locale without its character set: the UTF-8 one" "$(rn_when t "$(t "2026-12-16 22:40")" en en_US)" "10:40 PM"
eq "a locale not installed here: 24 h and ISO dates" "$(rn_at_the_latest "$(t "2026-12-16 22:40")" deadline en fr_FR.UTF-8) | $(rn_planned_for "$(t "2026-12-24 08:00")" "$NOW" en fr_FR.UTF-8)" \
    "Your PC restarts on 2026-12-16 at 22:40 at the latest. | Restart planned for 2026-12-24 08:00 (in 9 days 23 h)"
env -i LANG=en_US.UTF-8 LC_MESSAGES=en_US LC_TIME=de_DE.UTF-8 "$(PATH=$ORIG_PATH command -v sleep)" 5 & LEADER=$!; sleep 0.3
eq "a session's language and time locale from its leader's environment" "$(rn_session_lang "$LEADER") $(rn_session_lang "$LEADER" LC_TIME)" "en_US de_DE.UTF-8"
kill "$LEADER" 2>/dev/null; wait "$LEADER" 2>/dev/null

# --- the notice per stage ---
content=$(rn_content 0 "$NOW" de de_DE.UTF-8)
eq "notice (reboot job): heading, urgency normal, the server's default time-out" "${content%%$'\n'*}" $'Neustart geplant\t1\t-1'
eq "notice: the text, the planned time, the deadline" "${content#*$'\n'}" \
    "Ihr Administrator hat einen Neustart dieses Computers geplant.
Neustart geplant für 10:14 (in 1 Std. 14 Min.).
Ihr PC startet spätestens am 17. Dezember um 10:14 neu."
content=$(rn_content 2 $(( P_RESTART_AT - 840 )) en en_GB.UTF-8)
eq "final countdown: critical, never expires" "${content%%$'\n'*}" $'Restart planned\t2\t0'
eq "final countdown: the time left and save your work" "${content#*$'\n'}" \
    "Your administrator has planned a restart of this computer.
Restart in 14 min (at 10:14).
Save your work. The restart cannot be postponed any further."
P_REASON=updates P_TEXT="Patch day - please save" P_POSTPONES_USED=3
content=$(rn_content 0 "$NOW" es)
eq "after updates, the admin's text, postpones used up" "$content" \
    "Actualizaciones instaladas	1	-1
Patch day - please save.
Reinicio previsto para las 10:14 (en 1 h 14 min).
Su PC se reiniciará como muy tarde el 17 de diciembre a las 10:14.
3 de 3 aplazamientos usados.
No es posible posponer más."
P_LEFT_TO_USER=1
eq "left to the user" "$(rn_content 0 "$NOW" en | tail -n +2)" "No restart is planned any more. Restart the computer yourself when it suits you.
Your PC restarts on December 17 at 10:14 at the latest."
P_FAILED_AT=$NOW
eq "failed" "$(rn_content 0 "$NOW" de)" "Neustart fehlgeschlagen	1	-1
Der geplante Neustart konnte nicht gestartet werden. Wenden Sie sich an Ihren Administrator."

# --- sessions ---
export FAKE_SESSIONS=$'2 1000 anna seat0 tty2\n5 1001 bob - pts/0\nc1 120 gdm seat0 tty1\n9 1002 carl seat0 tty3\n'
export FAKE_SHOW=$'Id=2\nUser=1000\nName=anna\nType=wayland\nRemote=no\nClass=user\nState=active\nLeader=1200\n\nId=5\nUser=1001\nName=bob\nType=tty\nRemote=yes\nClass=user\nState=active\nLeader=1300\n\nId=c1\nUser=120\nName=gdm\nType=wayland\nRemote=no\nClass=greeter\nState=online\nLeader=900\n\nId=9\nUser=1002\nName=carl\nType=x11\nRemote=no\nClass=user\nState=closing\nLeader=1400\n'
eq "sessions: the desktop for notices, SSH for wall; no greeter, no closing session" "$(rn_sessions | tr '\n' '|')" "2 1000 anna graphical 1200|5 1001 bob terminal 1300|"

# --- no python3: a notice without buttons through busctl ---
mkdir -p "$RN_BUS_DIR/$(id -u)"; python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$RN_BUS_DIR/$(id -u)/bus" 2>/dev/null
rm -f "$TOOLS/python3"; hash -r
export FAKE_SESSIONS="2 $(id -u) anna seat0 tty2"$'\n' FAKE_SHOW=$'Id=2\nUser='"$(id -u)"$'\nName='"$(id -un)"$'\nType=wayland\nRemote=no\nClass=user\nState=active\nLeader=1\n'
rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"; rn_plan_save; rn_mark_changed
restart_tick "$NOW"
eq "no python3: busctl as the user, without buttons (no actions: 0), urgency normal" \
    "$(tr '\n' ' ' < "$WORK/busctl.calls" | grep -o '^--user call org.freedesktop.Notifications /org/freedesktop/Notifications org.freedesktop.Notifications Notify susssasa{sv}i Octofleet 0 .* 0 2 urgency y 1 category s system -1')" \
    "$(tr '\n' ' ' < "$WORK/busctl.calls" | sed 's/ $//')"
check "no python3: said in the log" grep -q "no python3 - session 2 ($(id -un)) gets a notice without buttons (busctl)" "$WORK/log"
check "no python3: through systemd-run as the session's user" grep -q -- "--uid=$(id -u) --pipe --wait" "$WORK/systemd-run.calls"
check "the icon is installed with the first notice" test -s "$NOTIFY_ICON"
eq "the icon is the octopus PNG" "$(head -c 4 "$NOTIFY_ICON" | tail -c 3)" "PNG"
# the service sees /usr read-only (ProtectSystem=strict): the folder exists, install fails - a transient unit installs it
saved_icon=$NOTIFY_ICON; NOTIFY_ICON="$WORK/ro-icons/octofleet.png"
mkdir -p "$WORK/ro-icons"
# install fails there like on a read-only /usr (chmod would not stop root, as in CI)
mv "$TOOLS/install" "$TOOLS/install.real"
printf '#!/bin/bash\nfor a; do [[ "$a" == */ro-icons/* ]] && { echo "install: Read-only file system" >&2; exit 1; }; done\nexec "%s" "$@"\n' "$TOOLS/install.real" > "$TOOLS/install"
PATH=$ORIG_PATH chmod +x "$TOOLS/install"
sd_run_wait() { printf '%s\n' "$*" > "$WORK/sd_run_wait.calls"; "$TOOLS/install.real" "${@:3}"; }
rn_ensure_icon
mv -f "$TOOLS/install.real" "$TOOLS/install"
eq "read-only icon folder: installed through a transient unit" \
    "$(cut -d' ' -f2- "$WORK/sd_run_wait.calls" 2>/dev/null | sed "s|$RESTART_DIR/icon\.[A-Za-z0-9]*|STAGED|") $(head -c 4 "$NOTIFY_ICON" 2>/dev/null | tail -c 3)" \
    "/usr/bin/install -D -m 644 STAGED $WORK/ro-icons/octofleet.png PNG"
unset -f sd_run_wait; NOTIFY_ICON=$saved_icon
rn_tick_countdown() { restart_tick $(( P_RESTART_AT - 900 )); }
rn_tick_countdown
check "no python3: the countdown replaces the notice (ID 41), critical, never expires" grep -q " Octofleet 41 .* urgency y 2 category s system 0 *$" <(tr '\n' ' ' < "$WORK/busctl.calls")

# --- a user who signs on after the notice went out gets it then, not only at the next stage ---
rn_helpers_stop; rm -f "$WORK/busctl.calls" "$WORK/log" "$WORK/reports"
ME=$(id -u); MY_NAME=$(id -un)
RN_SESSIONS_DIR="$WORK/sessions"; mkdir -p "$RN_SESSIONS_DIR"; : > "$RN_SESSIONS_DIR/2"
PATH=$ORIG_PATH mkfifo "$RN_SESSIONS_DIR/2.ref"
rn_plan_create "$JOB" "$(t "2026-12-14 10:00")" "$(policy "")" job "$NOW"; rn_plan_save; rn_mark_changed
restart_tick "$NOW"
eq "in 60 min, one user signed on: one notice" "$(grep -c Notify "$WORK/busctl.calls")" 1
eq "the node page is told it was shown" "$(jq -c 'select(.state == "notice") | .notice' "$WORK/reports")" '"shown"'
rm -f "$WORK/loginctl.calls"
restart_tick $(( NOW + 1 )); restart_tick $(( NOW + 2 ))
check "nobody signed on since: no loginctl, no notice" test ! -e "$WORK/loginctl.calls"
eq "nobody signed on since: still one notice" "$(grep -c Notify "$WORK/busctl.calls")" 1
export FAKE_SESSIONS="2 $ME anna seat0 tty2"$'\n'"7 $ME bob seat0 tty3"$'\n'
export FAKE_SHOW=$'Id=2\nUser='"$ME"$'\nName='"$MY_NAME"$'\nType=wayland\nRemote=no\nClass=user\nState=active\nLeader=1\n\nId=7\nUser='"$ME"$'\nName='"$MY_NAME"$'\nType=x11\nRemote=no\nClass=user\nState=active\nLeader=1\n'
: > "$RN_SESSIONS_DIR/7"
restart_tick $(( NOW + 120 ))
eq "a second user signs on 2 min later: the notice in that session at once, not at the reminder; the first gets none again" \
    "$(grep -c Notify "$WORK/busctl.calls")" 2
check "said in the log, with the user, first shown and the time left" grep -q "User signed on (session 7, $MY_NAME) - showing the restart notice (first shown, restart in 58 min)" "$WORK/log"
eq "one line: the session that already had it is not named" "$(grep -c "User signed on" "$WORK/log")" 1
eq "already shown at this stage: no second notice report" "$(grep -c '"notice"' "$WORK/reports")" 1
rm -f "$WORK/loginctl.calls"; restart_tick $(( NOW + 121 ))
check "then quiet again" test ! -e "$WORK/loginctl.calls"
rm -f "$RN_SESSIONS_DIR/7"
export FAKE_SESSIONS="2 $ME anna seat0 tty2"$'\n' FAKE_SHOW=$'Id=2\nUser='"$ME"$'\nName='"$MY_NAME"$'\nType=wayland\nRemote=no\nClass=user\nState=active\nLeader=1\n'
restart_tick $(( NOW + 180 ))
eq "a user signs off: no notice, its helper is gone" "$(grep -c Notify "$WORK/busctl.calls") ${RN_MODE[7]:-none}" "2 none"
RN_SESSIONS_DIR="$WORK/no-sessions"

rm -f "$TOOLS/busctl" "$TOOLS/gdbus"; hash -r; rn_helpers_stop; rm -f "$WORK/log"
rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"; rn_plan_save; rn_mark_changed
restart_tick "$NOW"
check "neither python3 nor busctl nor gdbus: said in the log" grep -q "neither python3 nor busctl nor gdbus - no notice for session 2" "$WORK/log"
rn_helpers_stop

# --- the helper against a notification server on a private bus ---
FAKE_SERVER="$WORK/fake-notification-server.py"
cat > "$FAKE_SERVER" <<'EOF'
import json, sys
from gi.repository import Gio, GLib

# A notification server like GNOME Shell 46+: ActionInvoked / NotificationClosed go only to the sender of the
# notification. Test.Click(id, key) and Test.Dismiss(id) stand in for the user; Test.Repeat(id, key, n) sends one
# click n times, also for a notice that is gone (to its last sender).
XML = """<node>
<interface name="org.freedesktop.Notifications">
 <method name="GetCapabilities"><arg type="as" direction="out"/></method>
 <method name="GetServerInformation"><arg type="s" direction="out"/><arg type="s" direction="out"/><arg type="s" direction="out"/><arg type="s" direction="out"/></method>
 <method name="Notify"><arg type="s"/><arg type="u"/><arg type="s"/><arg type="s"/><arg type="s"/><arg type="as"/><arg type="a{sv}"/><arg type="i"/><arg type="u" direction="out"/></method>
 <method name="CloseNotification"><arg type="u"/></method>
 <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
 <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
</interface>
<interface name="org.octofleet.Test">
 <method name="Click"><arg type="u"/><arg type="s"/></method>
 <method name="Dismiss"><arg type="u"/></method>
 <method name="Repeat"><arg type="u"/><arg type="s"/><arg type="u"/></method>
</interface>
</node>"""
log = open(sys.argv[1], "a", buffering=1)
caps = [c for c in sys.argv[2].split(",") if c]
server = sys.argv[3]
state = {"next": 1, "sender": {}, "was": {}}
conn = Gio.bus_get_sync(Gio.BusType.SESSION)


def emit(dest, name, sig, args):
    conn.emit_signal(dest, "/org/freedesktop/Notifications", "org.freedesktop.Notifications", name, GLib.Variant(sig, args))


def call(c, sender, path, iface, method, params, inv):
    p = params.unpack()
    if method == "GetCapabilities":
        inv.return_value(GLib.Variant("(as)", (caps,)))
    elif method == "GetServerInformation":
        inv.return_value(GLib.Variant("(ssss)", (server, "test", "1", "1.2")))
    elif method == "Notify":
        nid = p[1] if p[1] in state["sender"] else state["next"]
        if nid == state["next"]:
            state["next"] += 1
        state["sender"][nid] = sender
        state["was"][nid] = sender
        log.write(json.dumps({"id": nid, "replaces": p[1], "icon": p[2], "summary": p[3], "body": p[4], "actions": p[5],
                              "hints": dict(p[6]), "timeout": p[7]}) + "\n")
        inv.return_value(GLib.Variant("(u)", (nid,)))
    elif method == "CloseNotification":
        log.write(json.dumps({"closed": p[0]}) + "\n")
        if p[0] in state["sender"]:
            emit(state["sender"].pop(p[0]), "NotificationClosed", "(uu)", (p[0], 3))
        inv.return_value(None)
    elif method == "Click":
        emit(state["sender"][p[0]], "ActionInvoked", "(us)", (p[0], p[1]))
        inv.return_value(None)
    elif method == "Repeat":
        for _ in range(p[2]):
            emit(state["was"][p[0]], "ActionInvoked", "(us)", (p[0], p[1]))
        inv.return_value(None)
    elif method == "Dismiss":
        emit(state["sender"].pop(p[0]), "NotificationClosed", "(uu)", (p[0], 2))
        inv.return_value(None)


for iface in Gio.DBusNodeInfo.new_for_xml(XML).interfaces:
    conn.register_object("/org/freedesktop/Notifications", iface, call, None, None)
Gio.bus_own_name_on_connection(conn, "org.freedesktop.Notifications", 0, lambda *a: log.write('{"owned": true}\n'), None)
GLib.MainLoop().run()
EOF

start_server() {  # start_server CAPS SERVER_NAME: a fresh bus and notification server
    [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" 2>/dev/null
    [[ -n "$DBUS_PID" ]] && kill "$DBUS_PID" 2>/dev/null
    rm -f "$RN_BUS_DIR/$(id -u)/bus" "$WORK/server.log"
    DBUS_PID=$(PATH=$ORIG_PATH dbus-daemon --session --address="unix:path=$RN_BUS_DIR/$(id -u)/bus" --fork --print-pid)
    PATH=$ORIG_PATH DBUS_SESSION_BUS_ADDRESS="unix:path=$RN_BUS_DIR/$(id -u)/bus" python3 -W ignore "$FAKE_SERVER" "$WORK/server.log" "$1" "$2" &
    SERVER_PID=$!
    for (( i = 0; i < 50; i++ )); do grep -q owned "$WORK/server.log" 2>/dev/null && return 0; sleep 0.1; done
    return 1
}
server() { jq -c "select(.id) | $1" "$WORK/server.log" | tail -1; }
user_does() {  # user_does Click ID KEY | Dismiss ID
    PATH=$ORIG_PATH DBUS_SESSION_BUS_ADDRESS="unix:path=$RN_BUS_DIR/$(id -u)/bus" gdbus call --session --dest org.freedesktop.Notifications \
        --object-path /org/freedesktop/Notifications --method "org.octofleet.Test.$1" "${@:2}" >/dev/null
    sleep 0.5
}

if ! PATH=$ORIG_PATH command -v dbus-daemon >/dev/null || ! PATH=$ORIG_PATH python3 -c 'from gi.repository import Gio' 2>/dev/null \
        || ! PATH=$ORIG_PATH command -v gdbus >/dev/null; then
    echo "SKIP  the helper on a private bus: needs dbus-daemon, gdbus and python3 with GObject (gi)"
else
    ln -sf "$(PATH=$ORIG_PATH command -v python3)" "$TOOLS/python3"; hash -r
    start_server "actions,body,body-markup" gnome-shell || echo "FAIL  the fake notification server did not start"
    rm -f "$WORK/reports" "$WORK/log"
    rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"; rn_plan_save; rn_mark_changed
    restart_tick "$NOW"; sleep 0.5; restart_tick "$NOW"
    check "helper: started as the session's user, through systemd-run --pipe" grep -q -- "--uid=$(id -u) --pipe --quiet --collect --unit octofleet-notify-2-" "$WORK/systemd-run.calls"
    check "helper: logs what the server can" grep -q "Restart notice: session 2 ($(id -un)): gnome-shell, with buttons, language C.UTF-8" "$WORK/log"
    eq "helper: the notice with its buttons (GNOME: 3)" "$(server '[.summary, .actions, .hints.urgency, .timeout, .icon == .hints["image-path"]]')" \
        '["Restart planned",["restart-now","Restart now","postpone-60","Later (1 h)","later-myself","Restart later myself"],1,-1,true]'
    eq "helper: the body for a server with markup, escaped" "$(server '.body' | jq -r . | head -1)" "Your administrator has planned a restart of this computer."
    NID=$(server '.id')
    # one click that reaches the helper twice (seen on GNOME 50): one postpone
    user_does Repeat "$NID" postpone-60 2
    restart_tick $(( NOW + 5 ))
    eq "button Later (1 h): postponed by the session's user, saved, reported" \
        "$P_RESTART_AT $P_POSTPONES_USED $P_POSTPONED_BY $(jq -r .restart_at "$RESTART_PLAN_FILE") $(jq -r .state <<< "$(tail -1 "$WORK/reports")")" \
        "$(( NOW + 4 * 3600 )) 1 $(id -un) $(( NOW + 4 * 3600 )) postponed"
    eq "one click delivered twice: one postpone, one report" "$(grep -c '"postponed"' "$WORK/reports")" 1
    sleep 0.3
    eq "button Later: the notice shows the new time and the postpones used" "$(server '.body' | jq -r . | sed -n '2p;4p' | tr '\n' '|')" \
        "Restart planned for 13:00 (in 4 h).|1 of 3 postpones used.|"
    NID=$(server '.id')
    user_does Click "$NID" later-myself
    restart_tick $(( NOW + 10 ))
    eq "button Restart later myself: the restart at the deadline, reported left to the user" \
        "$P_RESTART_AT $(jq -c '[.state, .left_to_user]' <<< "$(tail -1 "$WORK/reports")")" "$P_DEADLINE [\"postponed\",true]"
    sleep 0.3
    eq "Restart later myself: the notice says so, only Restart now left" "$(server '[.summary, .actions]')" '["Restart when it suits you",["restart-now","Restart now"]]'
    NID=$(server '.id')
    user_does Dismiss "$NID"
    restart_tick $(( NOW + 15 ))
    check "closed by the user: logged, the restart stays" grep -q "Restart notice closed by $(id -un); the restart stays at" "$WORK/log"
    # the final countdown
    restart_tick $(( P_DEADLINE - 900 )); sleep 0.5
    eq "final countdown: critical, resident, never expires, Restart now only" "$(server '[.hints.urgency, .hints.resident, .timeout, .actions]')" '[2,true,0,["restart-now","Restart now"]]'
    restart_tick $(( P_DEADLINE - 840 )); sleep 0.5
    eq "final countdown: updated each minute in the same notice" "$(server '[.replaces == .id, (.body | split("\n")[1])]')" "[true,\"Restart in 14 min (at $(date -d "@$P_DEADLINE" +%H:%M)).\"]"
    OLD_NID=$NID NID=$(server '.id')
    # a click on the notice that was dismissed before (an old id): nothing happens
    LOG_LEVEL_UPDATES=debug
    user_does Repeat "$OLD_NID" restart-now 1
    rm -f "$WORK/systemctl.calls"
    restart_tick $(( P_DEADLINE - 835 ))
    LOG_LEVEL_UPDATES=info
    eq "an answer for an old notice: dropped, no restart" "$NID!=$OLD_NID $RN_RESTART_NOW $(cat "$WORK/systemctl.calls" 2>/dev/null | grep -c reboot)" "$NID!=$OLD_NID 0 0"
    check "an answer for an old notice: logged at debug" grep -q "Restart notice answer restart-now dropped: notice $OLD_NID of session 2 was replaced (now $NID)" "$WORK/log"
    user_does Click "$NID" restart-now
    rm -f "$WORK/systemctl.calls"
    restart_tick $(( P_DEADLINE - 830 ))
    check "button Restart now: the forced restart at once, the user in the journal comment" \
        grep -q "^reboot --check-inhibitors=no --message=Octofleet: Restart now chosen by $(id -un) - restart planned by admin (job $JOB), left to $(id -un)$" "$WORK/systemctl.calls"
    # cancel: the notice closes, the helper ends
    out=$(restart_cancel_plan)
    restart_tick $(( P_DEADLINE - 820 )); sleep 0.5
    check "cancel: the notice is closed" grep -q '"closed"' "$WORK/server.log"
    eq "cancel: no helper left" "${!RN_MODE[*]}" ""

    # a server without actions (e.g. a minimal daemon): a plain notice with the time and the deadline
    start_server "body" notify-osd
    rm -f "$WORK/log"
    rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" updates "$NOW"; rn_plan_save; rn_mark_changed
    restart_tick "$NOW"; sleep 0.5
    check "without actions: logged" grep -q "notify-osd, without buttons (the server has no actions)" "$WORK/log"
    eq "without actions: no buttons, the body not escaped (no markup)" "$(server '[.summary, .actions, (.body | split("\n") | length)]')" '["Updates installed",[],3]'
    rn_helpers_stop
    # a server with 4 buttons and German
    start_server "actions,body" plasma
    rn_plan_create "$JOB" "$(( NOW + 3 * 3600 ))" "$(policy)" job "$NOW"; rn_plan_save; rn_mark_changed
    RN_LANG_SAVE=$LANG; LANG=de_DE.UTF-8
    restart_tick "$NOW"; sleep 0.5
    LANG=$RN_LANG_SAVE
    eq "KDE Plasma: 4 buttons, German texts from the session's language" "$(server '.actions | [.[1], .[3], .[5], .[7]]')" \
        '["Jetzt neu starten","Später (1 Std.)","Später (4 Std.)","Selbst später neu starten"]'
    rn_helpers_stop
    sleep 2.5
fi

echo
if (( failures )); then echo "$failures test(s) failed"; exit 1; fi
echo "All restart notice tests passed"
