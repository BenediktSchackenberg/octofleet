#!/usr/bin/env bash
#
# Octofleet Linux Agent
# Collects inventory and pushes to the Octofleet API
#
set -u
# Note: pipefail intentionally NOT set - it causes || fallbacks to
# duplicate output when grep/awk pipes have no matches (exit 1).

# JSON numbers need "." as decimal separator, but awk (mawk) and printf follow
# LC_NUMERIC (e.g. "2,9" with de_DE). Force the C numeric locale; LC_ALL would
# override it, so its value moves to LANG and the other categories stay as they are.
if [[ -n "${LC_ALL:-}" ]]; then
    export LANG="$LC_ALL"
    unset LC_ALL
fi
export LC_NUMERIC=C

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="${SCRIPT_DIR}/config.env"
VERSION="0.6.3-linux"

# Load config
if [[ -f "$CONFIG_FILE" ]]; then
    source "$CONFIG_FILE"
fi

# Defaults
API_URL="${API_URL:-http://localhost:8080}"
API_KEY="${API_KEY:-octofleet-inventory-dev-key}"
NODE_ID="${NODE_ID:-$(hostname)}"
# Scheduled inventory push, spread over the interval (#283): see next_push_time and run_service
PUSH_INTERVAL="${PUSH_INTERVAL:-3600}"
# After a failed push (server not reachable yet, e.g. still starting after a reboot) the first retry;
# it doubles with every further failure, up to PUSH_INTERVAL, with random jitter (see next_push_time)
PUSH_RETRY_INTERVAL="${PUSH_RETRY_INTERVAL:-60}"
JOB_POLL_INTERVAL="${JOB_POLL_INTERVAL:-60}"
# Live data: the server paces it (live_apply_pacing). While someone has the node's live view open,
# everything every 5 s; otherwise only the performance data at the node's interval (monitoring profile,
# fleet default). A server that does not pace (older version) gets everything every LIVE_DATA_INTERVAL s.
LIVE_DATA_INTERVAL="${LIVE_DATA_INTERVAL:-5}"
# Terminal commands: asked for about every POLL_IDLE_INTERVAL seconds while nothing happens, every
# second while a terminal page is open and SESSION_ACTIVE_GRACE seconds after (see poll_pace)
POLL_IDLE_INTERVAL="${POLL_IDLE_INTERVAL:-5}"
SESSION_ACTIVE_GRACE="${SESSION_ACTIVE_GRACE:-60}"
# Long-poll (#283): one request the server holds until there is something for this node (a job, a
# terminal command or session) instead of the polls above; they then only run every
# LONG_POLL_FALLBACK_INTERVAL s while idle. Servers without the route (404) keep the polls as they are.
LONG_POLL="${LONG_POLL:-true}"
LONG_POLL_SECONDS="${LONG_POLL_SECONDS:-55}"      # hold time asked for; keep below proxy idle limits
LONG_POLL_FALLBACK_INTERVAL="${LONG_POLL_FALLBACK_INTERVAL:-600}"
LONG_POLL_RETRY_INTERVAL="${LONG_POLL_RETRY_INTERVAL:-15}"  # after an error, doubled per failure, jitter
LONG_POLL_RECHECK_INTERVAL="${LONG_POLL_RECHECK_INTERVAL:-3600}"  # asks a server without the route again
# Logs (#330): one file per component in LOG_DIR (Agent.log, Inventory.log, Jobs.log, Updates.log, ...,
# see log); Agent.log also gets the warnings and errors of all components. Every line also goes to
# stdout (the journal under systemd).
LOG_DIR="${LOG_DIR:-/var/log/octofleet-agent}"
# The single log file of agents before #330: moved into LOG_DIR at the service's start (migrate_legacy_log)
LOG_FILE="${LOG_FILE:-/var/log/octofleet-agent.log}"
# Level of all components: debug, info, warn or error. LOG_LEVEL_<COMPONENT> sets one component, e.g.
# LOG_LEVEL_UPDATES=debug. debug also logs e.g. the server's raw answer to a rejected inventory push.
LOG_LEVEL="${LOG_LEVEL:-info}"
# Root-only folder for diagnosis files: the last inventory the server rejected (last-failed-push.json)
# and the output of a collector that produced invalid JSON (invalid-section-<name>.txt). Inside the
# install folder: the service may only write there and to /var/log (ProtectSystem=strict).
DIAG_DIR="${DIAG_DIR:-${SCRIPT_DIR}/diagnostics}"
# A push that keeps failing for the same reason is logged again at most every PUSH_FAIL_LOG_INTERVAL s
PUSH_FAIL_LOG_INTERVAL="${PUSH_FAIL_LOG_INTERVAL:-3600}"
# Where the collectors read meminfo, stat and diskstats (tests point it at fixed files)
PROC_DIR="${PROC_DIR:-/proc}"
# pacman: the copy of the sync databases that the update search refreshes with checkupdates
# (pacman-contrib). The live databases stay as they are: pacman -Sy without -u would leave a partially
# upgraded system. The inventory reads the pending updates from this copy.
PACMAN_CHECK_DB="${PACMAN_CHECK_DB:-${SCRIPT_DIR}/pacman-sync}"
# logrotate for LOG_DIR/*.log (see ensure_logrotate); LOGROTATE_FILE="" turns it off
LOGROTATE_FILE="${LOGROTATE_FILE-/etc/logrotate.d/octofleet-agent}"
LOG_ROTATE_COUNT="${LOG_ROTATE_COUNT:-4}"     # rotated files kept per component
LOG_ROTATE_MAXSIZE="${LOG_ROTATE_MAXSIZE:-2M}"  # rotated earlier than weekly when larger
AUTO_UPDATE="${AUTO_UPDATE:-true}"
UPDATE_CHECK_INTERVAL="${UPDATE_CHECK_INTERVAL:-21600}"  # 6 hours

# Network stats cache for rate calculation
declare -A LAST_RX_BYTES
declare -A LAST_TX_BYTES
LAST_NET_TIME=0
# Live process list (collect_live_processes): the previous CPU sample, uid -> JSON user name
LIVE_PROC_SAMPLE=""
declare -A LIVE_USER_NAMES
LIVE_PROCESSES="[]"
# Live data pacing (live_apply_pacing): the server paces this agent, someone watches the live view, and
# the seconds until the next push
LIVE_SERVER_PACES=0
LIVE_WATCHED=0
LIVE_PACE="$LIVE_DATA_INTERVAL"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
PURPLE='\033[0;35m'
CYAN='\033[0;36m'
WHITE='\033[1;37m'
GRAY='\033[0;90m'
NC='\033[0m'

# utf8_output: whether the output may use UTF-8 symbols - only when the locale's character set is
# UTF-8 (locale charmap, else LC_ALL, LC_CTYPE, LANG) and OCTOFLEET_ASCII is not 1. A terminal in
# another character set (PuTTY with Latin-1, a C/POSIX locale) showed the banner as garbage.
utf8_output() {
    [[ "${OCTOFLEET_ASCII:-0}" == 1 ]] && return 1
    local charmap
    charmap=$(locale charmap 2>/dev/null) || charmap=""
    if [[ -z "$charmap" ]]; then
        charmap="${LC_ALL:-${LC_CTYPE:-${LANG:-}}}"
        charmap="${charmap#*.}"
        charmap="${charmap%%@*}"
    fi
    [[ "${charmap^^}" == UTF-8 || "${charmap^^}" == UTF8 ]]
}

# The start banner: colours only in a terminal (the journal showed the escape codes), block
# characters only with UTF-8 (see utf8_output)
show_banner() {
    local purple="" cyan="" white="" gray="" nc=""
    [[ -t 1 ]] && purple=$PURPLE cyan=$CYAN white=$WHITE gray=$GRAY nc=$NC
    if ! utf8_output; then
        echo -e "${cyan}    +-------------------------+"
        echo -e "    |  ${white}O C T O F L E E T${cyan}      |"
        echo -e "    |  ${gray}v${VERSION}${cyan}        |"
        echo -e "    +-------------------------+${nc}"
        echo ""
        return
    fi
    echo -e "${purple}"
    cat << 'BANNER'
        ████████████        
      ██            ██      
    ██  ██      ██    ██    
    ██  ██      ██    ██    
    ██                ██    
      ██            ██      
    ██  ██  ██  ██  ██  ██  
    █    █  █    █  █    █  
    █    █  █    █  █    █  
BANNER
    echo -e "${cyan}    ╔═════════════════════════╗"
    echo -e "    ║  ${white}O C T O F L E E T${cyan}      ║"
    echo -e "    ║  ${gray}v${VERSION}${cyan}        ║"
    echo -e "    ╚═════════════════════════╝${nc}"
    echo ""
}

# log LEVEL COMPONENT MESSAGE...: one line "2026-11-15T16:26:04.561+01:00 INFO [Updates] message" to
# stdout and to LOG_DIR/COMPONENT.log; warnings and errors also to Agent.log. LEVEL: DEBUG, INFO, WARN
# or ERROR; it is written when it reaches LOG_LEVEL_<COMPONENT> (default LOG_LEVEL). Components, with
# the Windows agent's names: Agent (start, configuration, long-poll, logrotate), Inventory, Jobs,
# Updates (update search and install, reboot), Remediation (service reconciliation), Security (file
# audit), LiveData, RemoteTools (terminal), SelfUpdate.
# Bash built-ins only, no process per line. Milliseconds need bash 5 (EPOCHREALTIME); older bash
# writes whole seconds.
LOG_WRITTEN_BYTES=0
log() {
    local level="$1" comp="$2" n min var ts t line; shift 2
    case "$level" in DEBUG) n=0 ;; INFO) n=1 ;; WARN) n=2 ;; *) n=3 ;; esac
    var="LOG_LEVEL_${comp^^}"
    case "${!var:-$LOG_LEVEL}" in [Dd]ebug|DEBUG) min=0 ;; [Ww]arn*|WARN*) min=2 ;; [Ee]rror|ERROR) min=3 ;; *) min=1 ;; esac
    (( n >= min )) || return 0
    t=${EPOCHREALTIME:-}
    if [[ -n "$t" ]]; then
        t=${t/[.,]/}  # microseconds since the epoch (the separator follows the locale)
        printf -v ts '%(%Y-%m-%dT%H:%M:%S)T.%s%(%z)T' "${t:0:-6}" "${t: -6:3}" "${t:0:-6}"
    else
        printf -v ts '%(%Y-%m-%dT%H:%M:%S%z)T' -1
    fi
    line="${ts:0:${#ts}-2}:${ts:${#ts}-2} $level [$comp] $*"  # +0100 -> +01:00
    printf '%s\n' "$line"
    [[ -n "$LOG_DIR" ]] || return 0
    { printf '%s\n' "$line" >> "$LOG_DIR/$comp.log"
      (( n < 2 )) || [[ "$comp" == Agent ]] || printf '%s\n' "$line" >> "$LOG_DIR/Agent.log"; } 2>/dev/null
    # logrotate runs once a day: after LOG_ROTATE_MAXSIZE written by this process it runs now, so a
    # file stays below twice that size even with debug on
    LOG_WRITTEN_BYTES=$(( LOG_WRITTEN_BYTES + ${#line} + 1 ))
    if (( LOG_WRITTEN_BYTES >= LOG_MAX_BYTES )); then
        LOG_WRITTEN_BYTES=0
        rotate_logs_now
    fi
    return 0
}

info() { log INFO "$@"; }
warn() { log WARN "$@"; }
error() { log ERROR "$@"; }
debug() { log DEBUG "$@"; }

# LOG_ROTATE_MAXSIZE in bytes (logrotate's notation: 2M, 500k, 1G or bytes)
LOG_MAX_BYTES=${LOG_ROTATE_MAXSIZE//[!0-9]/}
case "$LOG_ROTATE_MAXSIZE" in
    *[kK]) LOG_MAX_BYTES=$(( ${LOG_MAX_BYTES:-0} * 1024 )) ;;
    *[mM]) LOG_MAX_BYTES=$(( ${LOG_MAX_BYTES:-0} * 1048576 )) ;;
    *[gG]) LOG_MAX_BYTES=$(( ${LOG_MAX_BYTES:-0} * 1073741824 )) ;;
esac
(( ${LOG_MAX_BYTES:-0} >= 4096 )) || LOG_MAX_BYTES=2097152

# Runs logrotate on the agent's configuration now (only files above maxsize are rotated). Its own
# state file in LOG_DIR: the service cannot write logrotate's (ProtectSystem=strict).
rotate_logs_now() {
    [[ -n "$LOGROTATE_FILE" && -f "$LOGROTATE_FILE" ]] && command -v logrotate &>/dev/null || return 0
    logrotate -s "$LOG_DIR/.logrotate.status" "$LOGROTATE_FILE" >/dev/null 2>&1 || true
}

# Numbers from awk: older mawk (e.g. 1.3.4 20200120 in Debian 12) prints results above 2^31 as
# "4.29497e+09" and clamps printf "%d" to 2147483647, which breaks bash arithmetic and the JSON. Print them with "%.0f".
# _meminfo_bytes FIELD: a /proc/meminfo value (kB) in bytes, 0 when missing
_meminfo_bytes() {
    awk -v k="$1:" '$1 == k { printf "%.0f", $2 * 1024; found = 1; exit } END { if (!found) printf "0" }' \
        "$PROC_DIR/meminfo" 2>/dev/null || echo 0
}

# ============================================================================
# Hardware Collection
# ============================================================================

# Size string from lscpu ("1 MiB (1 instance)", "512 KiB") -> KB
_size_to_kb() {
    awk '{v=$1; u=$2; k=0
          if (u ~ /^K/) k=v; else if (u ~ /^M/) k=v*1024; else if (u ~ /^G/) k=v*1048576
          printf "%d", k}' <<< "${1:-0}"
}

_lscpu_field() {
    jq -r --arg f "$1" '.lscpu[]? | select(.field == $f) | .data' <<< "$LSCPU_JSON" 2>/dev/null | head -1
}

_dmi() {
    local v
    v=$(cat "/sys/class/dmi/id/$1" 2>/dev/null) || v=""
    printf '%s' "$v" | sed 's/[[:space:]]*$//'
}

_mounted_filesystems() {
    # Mounted filesystems as a JSON list (source, fstype, target, size, used, avail in bytes).
    # findmnt's JSON keeps sources and mount points with spaces intact (df output would need
    # whitespace splitting). Like df, skip pseudo filesystems (size 0), bind mounts of
    # directories (FSROOT is not the filesystem root; a btrfs subvolume's root is its subvol=)
    # and further mounts of the same filesystem root (e.g. container overlays of / ).
    findmnt -J -l -b --nofsroot -o SOURCE,FSTYPE,SIZE,USED,AVAIL,TARGET,FSROOT,OPTIONS \
            -t notmpfs,nodevtmpfs,nosquashfs,nooverlay,noefivarfs,noramfs 2>/dev/null | jq -c '
        [.filesystems[]? | select(((.size // 0) | tonumber) > 0) |
         select(.fsroot == "/" or .fsroot == ([(.options // "") | match("(?:^|,)subvol=([^,]+)").captures[0].string] | first))] |
        reduce .[] as $v ([]; if any(.[]; .source == $v.source and .fsroot == $v.fsroot) then . else . + [$v] end) |
        [.[] | {source, fstype, target, size: (.size | tonumber), used: ((.used // 0) | tonumber),
                avail: ((.avail // 0) | tonumber)}]' 2>/dev/null || echo '[]'
}

# Used share of a filesystem as df shows it: used / (used + available) - the blocks reserved
# for root count as neither, so a full disk shows 100 % for normal users.
_USED_PERCENT_JQ='(if (.used + .avail) > 0 then (.used / (.used + .avail) * 1000 | round / 10) else 0 end)'

# _virt_hypervisor: the hypervisor's name, empty on a physical machine. systemd-detect-virt prints
# "none" and exits 1 there; "|| echo none" added a second "none", and the node page showed
# "Assigned by none none" with the memory modules hidden and the disks called virtual. Only its first
# line counts, and a failure without output is "none".
_virt_hypervisor() {
    local virt
    virt=$(systemd-detect-virt 2>/dev/null)
    virt="${virt%%$'\n'*}"
    virt="${virt//[[:space:]]/}"
    case "$virt" in
        microsoft) echo "Hyper-V" ;;
        kvm)       echo "KVM" ;;
        qemu)      echo "QEMU" ;;
        vmware)    echo "VMware" ;;
        oracle)    echo "VirtualBox" ;;
        xen)       echo "Xen" ;;
        amazon)    echo "AWS Nitro" ;;
        none|"")   echo "" ;;
        *)         echo "$virt" ;;
    esac
}

# Readable names for display adapters that have no PCI device, only a DRM driver
_drm_display_name() {
    case "$1" in
        hyperv_drm)       echo "Microsoft Hyper-V Video" ;;
        virtio_gpu|virtio-gpu) echo "Virtio GPU" ;;
        vmwgfx)           echo "VMware SVGA" ;;
        bochs|bochs-drm)  echo "QEMU Standard VGA (Bochs)" ;;
        qxl)              echo "QXL Paravirtual Graphics" ;;
        cirrus|cirrus-qemu) echo "Cirrus Logic VGA (emulated)" ;;
        simpledrm|simplefb|efifb) echo "Firmware framebuffer" ;;
        *)                echo "$1" ;;
    esac
}

collect_hardware() {
    # Hardware inventory in the same structure the Windows agent reports,
    # so the web UI can render it (cpu, ram.modules, disks.physical/volumes,
    # gpu, mainboard, bios, virtualization).

    local hypervisor=$(_virt_hypervisor)

    # CPU
    LSCPU_JSON=$(lscpu -J 2>/dev/null || echo '{"lscpu":[]}')
    local cpu_model=$(_lscpu_field "Model name:")
    [[ -z "$cpu_model" ]] && cpu_model=$(grep -m1 'model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2 | xargs)
    local cpu_vendor=$(_lscpu_field "Vendor ID:")
    local sockets=$(_lscpu_field "Socket(s):")
    local cores_per_socket=$(_lscpu_field "Core(s) per socket:")
    [[ "$sockets" =~ ^[0-9]+$ ]] || sockets=1
    [[ "$cores_per_socket" =~ ^[0-9]+$ ]] || cores_per_socket=$(nproc --all 2>/dev/null || echo 1)
    local cpu_cores=$((sockets * cores_per_socket))
    local cpu_threads=$(nproc --all 2>/dev/null || grep -c ^processor /proc/cpuinfo 2>/dev/null || echo 1)
    # Maximum clock only when the CPU reports one (lscpu "CPU max MHz"; virtual machines usually
    # have none). The current clock is its own field - on a VM it is often a boost clock.
    local cpu_mhz=$(_lscpu_field "CPU max MHz:")
    cpu_mhz=$(awk '{printf "%d", $1}' <<< "${cpu_mhz:-0}")
    local cpu_cur_mhz=$(awk -F: '/^cpu MHz/ {print $2; exit}' /proc/cpuinfo 2>/dev/null)
    cpu_cur_mhz=$(awk '{printf "%d", $1}' <<< "${cpu_cur_mhz:-0}")
    local l2_kb=$(_size_to_kb "$(_lscpu_field "L2 cache:")")
    local l3_kb=$(_size_to_kb "$(_lscpu_field "L3 cache:")")
    local socket_designation=""
    command -v dmidecode &>/dev/null && socket_designation=$(dmidecode -t 4 2>/dev/null | awk -F': ' '/^\tSocket Designation:/ {print $2; exit}')

    local cpu=$(jq -n \
        --arg name "${cpu_model:-Unknown}" --arg manufacturer "$cpu_vendor" --arg arch "$(uname -m)" \
        --arg socket "$socket_designation" \
        --argjson cores "$cpu_cores" --argjson threads "$cpu_threads" --argjson mhz "$cpu_mhz" \
        --argjson cur_mhz "$cpu_cur_mhz" \
        --argjson l2 "$l2_kb" --argjson l3 "$l3_kb" \
        '{name: $name, manufacturer: $manufacturer, architecture: $arch, cores: $cores,
          logicalProcessors: $threads, threads: $threads,
          maxClockSpeedMHz: (if $mhz > 0 then $mhz else null end),
          currentClockSpeedMHz: (if $cur_mhz > 0 then $cur_mhz else null end),
          l2CacheKB: $l2, l3CacheKB: $l3, socketDesignation: $socket}')

    # RAM (modules via dmidecode, requires root)
    local mem_total_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)
    local mem_available_kb=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null)
    local modules='[]'
    if command -v dmidecode &>/dev/null; then
        modules=$(dmidecode -t 17 2>/dev/null | awk -F': ' '
            function flush() { if (inrec && size != "" && size !~ /No Module|Not Installed|Unknown/) print size "\t" loc "\t" bank "\t" type "\t" speed "\t" mfr "\t" part "\t" serial "\t" ff }
            /^Memory Device/ { flush(); inrec=1; size=loc=bank=type=speed=mfr=part=serial=ff=""; next }
            inrec && /^\tSize:/           { size=$2 }
            inrec && /^\tLocator:/        { loc=$2 }
            inrec && /^\tBank Locator:/   { bank=$2 }
            inrec && /^\tType:/           { type=$2 }
            inrec && /^\tSpeed:/          { speed=$2 }
            inrec && /^\tManufacturer:/   { mfr=$2 }
            inrec && /^\tPart Number:/    { part=$2 }
            inrec && /^\tSerial Number:/  { serial=$2 }
            inrec && /^\tForm Factor:/    { ff=$2 }
            END { flush() }' | jq -R -s -c '
            [split("\n")[] | select(length > 0) | split("\t") |
             {sizeStr: .[0], deviceLocator: .[1], bankLabel: .[2], memoryType: .[3], speedStr: .[4],
              manufacturer: .[5], partNumber: .[6], serialNumber: .[7], formFactor: .[8]} |
             .capacityGB = ((.sizeStr | capture("(?<n>[0-9.]+) *(?<u>[KMGT]?B)") // {n: "0", u: "MB"}) as $s |
                            ($s.n | tonumber) * ({"KB": (1/1048576), "MB": (1/1024), "GB": 1, "TB": 1024}[$s.u] // 0) * 100 | round / 100) |
             .speedMHz = ((.speedStr | capture("(?<n>[0-9]+)") // {n: "0"}).n | tonumber) |
             del(.sizeStr, .speedStr)]' 2>/dev/null || echo '[]')
    fi
    # Installed memory, as the Windows agent reports it (sum of modules): lsmem's
    # online memory, else the dmidecode modules. MemTotal is smaller (kernel,
    # firmware and crashkernel reservations) and is reported as usableGB.
    local installed_bytes=$(lsmem -b --summary=only 2>/dev/null | awk -F: '/Total online memory/ {gsub(/[^0-9]/, "", $2); print $2}')
    [[ "$installed_bytes" =~ ^[0-9]+$ ]] || installed_bytes=0
    local ram=$(jq -n --argjson total_kb "${mem_total_kb:-0}" --argjson avail_kb "${mem_available_kb:-0}" \
        --argjson installed "$installed_bytes" --argjson modules "$modules" \
        '($modules | map(.capacityGB) | add // 0) as $module_gb |
         (if $installed > 0 then $installed / 1073741824
          elif $module_gb > 0 then $module_gb
          else $total_kb / 1048576 end) as $total_gb |
         {totalGB: ($total_gb * 10 | round / 10), totalBytes: ($total_gb * 1073741824 | round),
          usableGB: ($total_kb / 1048576 * 10 | round / 10), usableBytes: ($total_kb * 1024),
          availableBytes: ($avail_kb * 1024), modules: $modules, moduleCount: ($modules | length)}')

    # Disks: physical disks (lsblk) and mounted volumes (findmnt)
    # Virtual disks report "rotational" whatever is behind them, so no SSD/HDD on a VM
    # (the Windows agent reports none there either).
    # zram (compressed swap in RAM) and ram disks are listed as type "disk" but are not disks.
    local physical=$(lsblk -J -b -d -o NAME,MODEL,VENDOR,SIZE,TYPE,TRAN,ROTA,SERIAL 2>/dev/null | \
        jq -c --argjson virtual "$([[ -n "$hypervisor" ]] && echo true || echo false)" '
        [.blockdevices[]? | select(.type == "disk") |
         select(.name | test("^(zram|ram)[0-9]+$") | not) |
         {deviceId: ("/dev/" + .name),
          model: ((.model // .name) | gsub("^\\s+|\\s+$"; "")),
          manufacturer: ((.vendor // "") | gsub("^\\s+|\\s+$"; "")),
          sizeGB: (.size / 1073741824 * 10 | round / 10),
          interfaceType: (if .tran then (.tran | ascii_upcase)
                          elif (.name | startswith("nvme")) then "NVME"
                          elif (.name | test("^(sd|hd)")) then "SCSI"
                          elif (.name | startswith("vd")) then "VIRTIO"
                          else "Unknown" end),
          mediaType: (if $virtual then null elif .rota then "HDD" else "SSD" end),
          isSsd: (if $virtual then null else (.rota | not) end),
          serialNumber: .serial}]' 2>/dev/null || echo '[]')
    local volumes=$(_mounted_filesystems | jq -c "[.[] | {volumeName: .source, fileSystem: .fstype, driveLetter: .target,
          sizeGB: (.size / 1073741824 * 10 | round / 10), freeGB: (.avail / 1073741824 * 10 | round / 10),
          usedPercent: $_USED_PERCENT_JQ}]" 2>/dev/null || echo '[]')

    # GPU: PCI display controllers, falling back to DRM devices (e.g. hyperv_drm, virtio_gpu)
    local gpus='[]'
    if command -v lspci &>/dev/null; then
        gpus=$(lspci -mm 2>/dev/null | awk -F'"' '$2 ~ /VGA compatible controller|3D controller|Display controller/ {print $6 "\t" $4}' | \
            jq -R -s -c '[split("\n")[] | select(length > 0) | split("\t") | {name: .[0], manufacturer: .[1]}]' 2>/dev/null || echo '[]')
    fi
    local card driver resolution version
    local drm='[]'
    for card in /sys/class/drm/card[0-9]*; do
        [[ -e "$card/device/driver" && "$card" != *-* ]] || continue
        driver=$(basename "$(readlink -f "$card/device/driver")")
        resolution=$(cat "$card"-*/modes 2>/dev/null | head -1)
        # Drivers built into the kernel have no version of their own: the kernel release is theirs
        version=$(modinfo -F version "$driver" 2>/dev/null)
        drm=$(jq -c --arg n "$(_drm_display_name "$driver")" --arg d "$driver" --arg r "$resolution" \
            --arg v "${version:-$(uname -r)}" \
            '. + [{name: $n, driverName: $d, driverVersion: $v, currentResolution: $r}]' <<< "$drm")
    done
    if [[ "$(jq 'length' <<< "$gpus")" -eq 0 ]]; then
        gpus="$drm"
    else
        # Add driver/resolution of the first DRM device to the first PCI GPU
        gpus=$(jq -c --argjson drm "$drm" 'if ($drm | length) > 0 then .[0] += ($drm[0] | {driverName, driverVersion, currentResolution}) else . end' <<< "$gpus")
    fi

    # Mainboard / BIOS / virtualization
    local bios_date=$(_dmi bios_date)
    [[ "$bios_date" =~ ^([0-9]{2})/([0-9]{2})/([0-9]{4})$ ]] && bios_date="${BASH_REMATCH[3]}-${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
    local is_uefi=false
    [[ -d /sys/firmware/efi ]] && is_uefi=true
    local secure_boot="Unknown"
    if command -v mokutil &>/dev/null; then
        case "$(mokutil --sb-state 2>/dev/null)" in
            *enabled*)  secure_boot="Enabled" ;;
            *disabled*) secure_boot="Disabled" ;;
        esac
    fi
    [[ "$is_uefi" == "false" ]] && secure_boot="Not supported"
    local smbios=""
    command -v dmidecode &>/dev/null && smbios=$(dmidecode 2>/dev/null | awk '/^SMBIOS .* present/ {print $2; exit}')

    jq -n \
        --argjson cpu "$cpu" --argjson ram "$ram" \
        --argjson physical "$physical" --argjson volumes "$volumes" --argjson gpu "$gpus" \
        --arg mb_vendor "$(_dmi board_vendor)" --arg mb_product "$(_dmi board_name)" \
        --arg mb_version "$(_dmi board_version)" --arg mb_serial "$(_dmi board_serial)" \
        --arg bios_vendor "$(_dmi bios_vendor)" --arg bios_version "$(_dmi bios_version)" \
        --arg bios_date "$bios_date" --arg uuid "$(_dmi product_uuid | tr '[:lower:]' '[:upper:]')" \
        --arg serial "$(_dmi product_serial)" --arg smbios "$smbios" --arg secure_boot "$secure_boot" \
        --argjson is_uefi "$is_uefi" \
        --arg hypervisor "$hypervisor" --arg sys_vendor "$(_dmi sys_vendor)" --arg sys_product "$(_dmi product_name)" \
        '{cpu: $cpu, ram: $ram,
          disks: {physical: $physical, volumes: $volumes},
          gpu: $gpu,
          mainboard: {manufacturer: $mb_vendor, product: $mb_product, version: $mb_version, serialNumber: $mb_serial},
          bios: {name: $bios_version, manufacturer: $bios_vendor, version: $bios_version, releaseDate: $bios_date,
                 uuid: $uuid, serialNumber: $serial, smbiosVersion: $bios_version, smbiosSpecVersion: $smbios,
                 isUefi: $is_uefi,
                 secureBootState: $secure_boot},
          virtualization: {isVirtual: ($hypervisor != ""), hypervisor: $hypervisor,
                           manufacturer: $sys_vendor, model: $sys_product}}'
}

# ============================================================================
# Software Collection
# ============================================================================

collect_software() {
    local packages="[]"
    
    # Detect package manager and collect packages
    if command -v dpkg &>/dev/null; then
        # Debian/Ubuntu - use jq to build proper JSON. dpkg-query -W lists every package dpkg knows,
        # also removed ones whose configuration files are left (state rc: `apt remove` keeps them,
        # only purge deletes them) - an old kernel removed years ago would count as installed, with
        # its CVEs. Only packages with their files on disk are reported: the second letter of the
        # status is i (installed), U (unpacked), F (half-configured) or W/t (triggers pending) -
        # not c (configuration files only), n (not installed) or H (partly unpacked).
        packages=$(dpkg-query -W -f='${db:Status-Abbrev}\t${Package}\t${Version}\t${Architecture}\t${source:Package}\t${source:Version}\n' 2>/dev/null | \
            jq -R -s 'split("\n") | map(select(. != "") | split("\t") | select(.[0][1:2] | test("^[iUFWt]$")) | .[1:] |
                {name: .[0], version: .[1], architecture: .[2],
                 sourcePackage: (if .[3] == "" then .[0] else .[3] end),
                 sourceVersion: (if .[4] == "" then .[1] else .[4] end)})' 2>/dev/null || echo '[]')
    elif command -v rpm &>/dev/null; then
        # RHEL/Rocky/Alma/Fedora: the version with its epoch (1:3.5.9-1.el9 - as dnf lists updates;
        # advisories compare with it, and without it 1:3.5.9 reads older than a fix in 1:3.0.7) and
        # the source package from the source rpm's file name (openssl-libs is built from
        # openssl-3.5.9-1.el9.src.rpm; advisories name the source). gpg-pubkey has no source rpm.
        packages=$(rpm -qa --queryformat '%{NAME}\t%{EPOCHNUM}\t%{VERSION}\t%{RELEASE}\t%{ARCH}\t%{SOURCERPM}\n' 2>/dev/null | \
            jq -R -s 'split("\n") | map(select(. != "") | split("\t") |
                (if .[1] != "" and .[1] != "0" then .[1] + ":" else "" end) as $epoch |
                ($epoch + .[2] + "-" + .[3]) as $version |
                ((.[5] // "") | capture("^(?<name>.+)-(?<version>[^-]+)-(?<release>[^-]+)\\.src\\.rpm$")? // null) as $src |
                {name: .[0], version: $version, architecture: .[4],
                 sourcePackage: (if $src then $src.name else .[0] end),
                 sourceVersion: (if $src then $epoch + $src.version + "-" + $src.release else $version end)})' 2>/dev/null || echo '[]')
    elif command -v pacman &>/dev/null; then
        # Arch/CachyOS: name, version, architecture and the base (source) package from pacman's local
        # database (one desc file per package); pacman -Q only as a fallback, without the base
        local pacman_db="${PACMAN_LOCAL_DB:-/var/lib/pacman/local}"
        if compgen -G "$pacman_db/*/desc" >/dev/null; then
            packages=$(awk 'FNR == 1 && NR > 1 { print n "\t" v "\t" b "\t" a; n = v = b = a = "" }
                /^%NAME%$/ { getline n } /^%VERSION%$/ { getline v } /^%BASE%$/ { getline b } /^%ARCH%$/ { getline a }
                END { if (NR) print n "\t" v "\t" b "\t" a }' "$pacman_db"/*/desc 2>/dev/null | \
                jq -R -s 'split("\n") | map(select(. != "") | split("\t") |
                    {name: .[0], version: .[1], architecture: .[3],
                     sourcePackage: (if .[2] == "" then .[0] else .[2] end), sourceVersion: .[1]})' 2>/dev/null || echo '[]')
        else
            packages=$(pacman -Q 2>/dev/null | \
                jq -R -s 'split("\n") | map(select(. != "") | split(" ") | {name: .[0], version: .[1]})' 2>/dev/null || echo '[]')
        fi
    elif command -v apk &>/dev/null; then
        # Alpine
        packages=$(apk --installed query --format json --fields name,version,origin '*' 2>/dev/null | \
            jq '[.[] | {name: .name, version: .version,
                sourcePackage: (.origin // .name), sourceVersion: .version}]' 2>/dev/null || echo '[]')
        if [ "$packages" = "[]" ]; then
            packages=$(apk list --installed 2>/dev/null | \
                jq -R -s 'split("\n") | map(select(. != "") | split(" ")[0] |
                    capture("^(?<name>.+)-(?<version>[0-9][^-]*-r[0-9]+)$") |
                    {name: .name, version: .version})' 2>/dev/null || echo '[]')
        fi
    fi
    
    local count=$(echo "$packages" | jq 'length' 2>/dev/null || echo 0)
    
    cat << EOF
{
    "count": $count,
    "software": $packages
}
EOF
}

# ============================================================================
# System Collection
# ============================================================================

collect_system() {
    local hostname=$(hostname -f 2>/dev/null || hostname)
    local os_name=$(grep -oP '(?<=^NAME=).+' /etc/os-release 2>/dev/null | tr -d '"' || echo "Linux")
    local os_version=$(grep -oP '(?<=^VERSION=).+' /etc/os-release 2>/dev/null | tr -d '"' || echo "Unknown")
    # Rolling releases (Arch, CachyOS) have no VERSION: their BUILD_ID ("rolling")
    [[ -z "$os_version" ]] && os_version=$(grep -oP '(?<=^BUILD_ID=).+' /etc/os-release 2>/dev/null | tr -d '"')
    local os_id=$(grep -oP '(?<=^ID=).+' /etc/os-release 2>/dev/null | tr -d '"' || echo "linux")
    local kernel=$(uname -r)
    # Boot time: the kernel's btime (seconds since the epoch, the same on every push - "now minus
    # uptime" moves by a second); now minus /proc/uptime when it is missing. Neither readable: the
    # three os.* values are null (unknown), not 0 - an uptime of 0 would read as "just rebooted"
    local proc="${PROC_DIR:-/proc}" uptime_seconds boot_epoch boot_time="" last_boot="" uptime_hours=null uptime_formatted=""
    uptime_seconds=$(awk '{print int($1)}' "$proc/uptime" 2>/dev/null)
    [[ "$uptime_seconds" =~ ^[0-9]+$ ]] || uptime_seconds=0
    boot_epoch=$(awk '$1 == "btime" { print $2; exit }' "$proc/stat" 2>/dev/null)
    [[ "$boot_epoch" =~ ^[0-9]+$ ]] || boot_epoch=$(( uptime_seconds > 0 ? $(date +%s) - uptime_seconds : 0 ))
    if (( boot_epoch > 0 )); then
        boot_time=$(date -d "@$boot_epoch" -Iseconds 2>/dev/null)
        # os.lastBootTime, uptimeHours, uptimeFormatted as the Windows agent sends them (system_current);
        # the time in UTC, without offset: older servers store it as given and reject an offset
        last_boot=$(date -u -d "@$boot_epoch" +%Y-%m-%dT%H:%M:%S 2>/dev/null)
        local up=$(( $(date +%s) - boot_epoch )); (( up < 0 )) && up=0
        uptime_hours=$(( up / 36 )); uptime_hours=$(printf '%d.%02d' $(( uptime_hours / 100 )) $(( uptime_hours % 100 )))
        local d=$(( up / 86400 )) h=$(( up % 86400 / 3600 )) m=$(( up % 3600 / 60 ))
        if (( d >= 1 )); then uptime_formatted="${d}d ${h}h ${m}m"
        elif (( h >= 1 )); then uptime_formatted="${h}h ${m}m"
        else uptime_formatted="${m}m"; fi
    fi
    local timezone=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo "UTC")
    
    cat << EOF
{
    "hostname": "$hostname",
    "operatingSystem": {
        "name": "$os_name",
        "version": "$os_version",
        "id": "$os_id",
        "kernel": "$kernel"
    },
    "os": {
        "name": "$os_name",
        "version": "$os_version",
        "build": "$kernel",
        "computerName": "$hostname",
        "agentVersion": "$VERSION",
        "lastBootTime": $( [[ -n "$last_boot" ]] && printf '"%s"' "$last_boot" || echo null ),
        "uptimeHours": $uptime_hours,
        "uptimeFormatted": $( [[ -n "$uptime_formatted" ]] && printf '"%s"' "$uptime_formatted" || echo null )
    },
    "uptime": {
        "seconds": $uptime_seconds,
        "bootTime": "$boot_time"
    },
    "timezone": "$timezone",
    "architecture": "$(uname -m)",
    "platform": "linux"
}
EOF
}

# ============================================================================
# Network Collection
# ============================================================================

collect_network() {
    local interfaces="[]"
    local sys_net="${SYS_NET_DIR:-/sys/class/net}"

    # Link speed per interface in Mb/s, as the Windows agent sends it (speedMbps). The kernel gives
    # -1 or an error for virtual interfaces and links that are down: those get no speed.
    local speeds="{}" f s n
    for f in "$sys_net"/*/speed; do
        s=$(cat "$f" 2>/dev/null) || continue
        [[ "$s" =~ ^[0-9]+$ && "$s" -gt 0 ]] || continue
        n=${f%/speed}; n=${n##*/}
        speeds=$(jq -c --arg n "$n" --argjson s "$s" '. + {($n): $s}' <<< "$speeds")
    done

    if command -v ip &>/dev/null; then
        interfaces=$(ip -j addr show 2>/dev/null | jq --argjson speeds "$speeds" '[.[] | {
            name: .ifname,
            mac: .address,
            mtu: .mtu,
            state: .operstate,
            speedMbps: ($speeds[.ifname] // null),
            addresses: [.addr_info[]? | {family: .family, address: .local, prefixlen: .prefixlen}]
        }]' 2>/dev/null || echo '[]')
    fi

    local default_gateway=$(ip route show default 2>/dev/null | awk '/default/ {print $3; exit}' || echo "")

    # With systemd-resolved, resolv.conf names only its local stub (127.0.0.53, 127.0.0.54);
    # the servers it really asks are in its own copy.
    local servers
    servers=$(grep -oP '(?<=^nameserver )\S+' "${RESOLV_CONF:-/etc/resolv.conf}" 2>/dev/null)
    if [[ -n "$servers" ]] && ! grep -qvE '^127\.0\.0\.5[34]$' <<< "$servers"; then
        local upstream
        upstream=$(grep -oP '(?<=^nameserver )\S+' "${RESOLVED_CONF:-/run/systemd/resolve/resolv.conf}" 2>/dev/null)
        [[ -n "$upstream" ]] && servers="$upstream"
    fi
    local dns_servers=$(printf '%s\n' "$servers" | jq -R -s -c 'split("\n") | map(select(. != ""))' 2>/dev/null || echo '[]')

    cat << EOF
{
    "interfaces": $interfaces,
    "defaultGateway": "$default_gateway",
    "dnsServers": $dns_servers
}
EOF
}

# ============================================================================
# Security Collection
# ============================================================================

collect_security() {
    # Users with a login shell (a shell listed in /etc/shells, not nologin/false)
    local users
    users=$(awk -F: 'NR==FNR { if ($0 ~ /^\//) shells[$0] = 1; next }
                     ($7 in shells) && $7 !~ /(nologin|false)$/ { print $1 }' /etc/shells <(getent passwd 2>/dev/null) 2>/dev/null \
        | jq -R -s 'split("\n") | map(select(. != ""))' 2>/dev/null)
    echo "$users" | jq -e 'type == "array"' &>/dev/null || users="[]"

    # Administrators: members of the sudo/admin/wheel groups and users with their own sudoers entry
    local sudo_users
    sudo_users=$( {
        for group in sudo admin wheel; do
            getent group "$group" 2>/dev/null | awk -F: '{ print $4 }' | tr ',' '\n'
        done
        cat /etc/sudoers /etc/sudoers.d/* 2>/dev/null \
            | awk '$1 !~ /^(#|%|Defaults|[A-Z_]+_Alias)/ && NF > 1 && $2 ~ /=/ { print $1 }'
    } | grep -v '^$' | sort -u | jq -R -s 'split("\n") | map(select(. != ""))' 2>/dev/null)
    echo "$sudo_users" | jq -e 'type == "array"' &>/dev/null || sudo_users="[]"

    # SSH: the effective configuration (includes sshd_config.d and the defaults)
    local ssh_port="" ssh_root="" ssh_password="" sshd_bin
    sshd_bin=$(command -v sshd || echo /usr/sbin/sshd)
    if [[ -x "$sshd_bin" ]]; then
        local effective
        effective=$("$sshd_bin" -T 2>/dev/null)
        ssh_port=$(awk '$1 == "port" { print $2; exit }' <<< "$effective")
        ssh_root=$(awk '$1 == "permitrootlogin" { print $2; exit }' <<< "$effective")
        ssh_password=$(awk '$1 == "passwordauthentication" { print $2; exit }' <<< "$effective")
    fi

    # Firewall: active / inactive per tool
    local firewall_status="inactive"
    local firewall_type="none"
    if command -v ufw &>/dev/null; then
        firewall_type="ufw"
        ufw status 2>/dev/null | grep -q '^Status: active' && firewall_status="active"
    fi
    if [[ "$firewall_status" != "active" ]] && command -v firewall-cmd &>/dev/null; then
        if firewall-cmd --state 2>/dev/null | grep -q '^running'; then
            firewall_type="firewalld"; firewall_status="active"
        elif [[ "$firewall_type" == "none" ]]; then
            firewall_type="firewalld"
        fi
    fi
    # Rules on incoming traffic (INPUT chain or an nftables input hook) - not Docker's NAT/forward chains
    if [[ "$firewall_status" != "active" ]] && command -v iptables &>/dev/null \
        && iptables -S INPUT 2>/dev/null | grep -qE '^-A INPUT|^-P INPUT (DROP|REJECT)'; then
        firewall_type="iptables"; firewall_status="active"
    elif [[ "$firewall_status" != "active" ]] && command -v nft &>/dev/null \
        && nft list ruleset 2>/dev/null | awk '/hook input/ { inside = 1; if (/policy drop/) found = 1; next }
                                               inside && /^[[:space:]]*}/ { inside = 0 }
                                               inside && NF { found = 1 }
                                               END { exit !found }'; then
        firewall_type="nftables"; firewall_status="active"
    fi
    if [[ "$firewall_type" == "none" ]]; then
        firewall_status="unknown"
    fi

    # SELinux/AppArmor
    local mac_status="none"
    if command -v getenforce &>/dev/null; then
        mac_status="selinux:$(getenforce 2>/dev/null || echo 'unknown')"
    elif [[ -d /sys/kernel/security/apparmor ]]; then
        mac_status="apparmor:enabled"
    fi

    jq -n --argjson loginUsers "$users" --argjson sudoUsers "$sudo_users" \
        --arg port "$ssh_port" --arg root "$ssh_root" --arg password "$ssh_password" \
        --arg fwType "$firewall_type" --arg fwStatus "$firewall_status" --arg mac "$mac_status" \
        '{loginUsers: $loginUsers, sudoUsers: $sudoUsers,
          ssh: {port: $port, permitRootLogin: $root, passwordAuthentication: $password},
          firewall: {type: $fwType, status: $fwStatus},
          mandatoryAccessControl: $mac}'
}

# ============================================================================
# Performance Collection (Enhanced Metrics)
# ============================================================================

collect_performance() {
    # Load averages
    local load_1=$(awk '{print $1}' /proc/loadavg 2>/dev/null || echo 0)
    local load_5=$(awk '{print $2}' /proc/loadavg 2>/dev/null || echo 0)
    local load_15=$(awk '{print $3}' /proc/loadavg 2>/dev/null || echo 0)
    
    # CPU per core
    local cpu_cores="[]"
    if [[ -f "$PROC_DIR/stat" ]]; then
        cpu_cores=$(grep '^cpu[0-9]' "$PROC_DIR/stat" 2>/dev/null | awk '
            BEGIN { first = 1 }
            {
                core = substr($1, 4)
                total = $2+$3+$4+$5+$6+$7+$8
                idle = $5
                usage = (total > 0) ? 100 * (1 - idle/total) : 0
                printf "%s{\"core\": %d, \"usagePercent\": %.1f}", (first ? "" : ","), core, usage
                first = 0
            }
        ' | awk 'BEGIN{printf "["} {printf "%s", $0} END{print "]"}' || echo '[]')
    fi
    
    # Memory detailed
    local mem_total=$(_meminfo_bytes MemTotal)
    local mem_free=$(_meminfo_bytes MemFree)
    local mem_available=$(_meminfo_bytes MemAvailable)
    local mem_buffers=$(_meminfo_bytes Buffers)
    local mem_cached=$(_meminfo_bytes Cached)
    local swap_total=$(_meminfo_bytes SwapTotal)
    local swap_free=$(_meminfo_bytes SwapFree)
    local swap_used=$((swap_total - swap_free))
    
    # Disk I/O (from /proc/diskstats)
    local disk_io="[]"
    if [[ -f "$PROC_DIR/diskstats" ]]; then
        disk_io=$(awk '
            BEGIN { first = 1 }
            $3 ~ /^(sd[a-z]|nvme[0-9]+n[0-9]+|vd[a-z])$/ {
                name = $3
                reads = $4
                read_sectors = $6
                writes = $8
                write_sectors = $10
                read_bytes = read_sectors * 512
                write_bytes = write_sectors * 512
                printf "%s{\"device\": \"%s\", \"readsCompleted\": %.0f, \"writesCompleted\": %.0f, \"readBytes\": %.0f, \"writeBytes\": %.0f}",
                    (first ? "" : ","), name, reads, writes, read_bytes, write_bytes
                first = 0
            }
        ' "$PROC_DIR/diskstats" 2>/dev/null | awk 'BEGIN{printf "["} {printf "%s", $0} END{print "]"}' || echo '[]')
    fi
    
    # Disk space per mount
    local disk_space=$(_mounted_filesystems | jq -c "[.[] | {mount: .target, device: .source, totalBytes: .size,
          usedBytes: .used, availableBytes: .avail, usedPercent: $_USED_PERCENT_JQ}]" 2>/dev/null || echo '[]')
    
    # Network I/O rates
    local net_io="[]"
    for iface in /sys/class/net/*/; do
        local name=$(basename "$iface")
        [[ "$name" == "lo" ]] && continue
        local rx=$(cat "$iface/statistics/rx_bytes" 2>/dev/null || echo 0)
        local tx=$(cat "$iface/statistics/tx_bytes" 2>/dev/null || echo 0)
        local rx_packets=$(cat "$iface/statistics/rx_packets" 2>/dev/null || echo 0)
        local tx_packets=$(cat "$iface/statistics/tx_packets" 2>/dev/null || echo 0)
        local rx_errors=$(cat "$iface/statistics/rx_errors" 2>/dev/null || echo 0)
        local tx_errors=$(cat "$iface/statistics/tx_errors" 2>/dev/null || echo 0)
        if [[ "$net_io" == "[]" ]]; then
            net_io="[{\"interface\": \"$name\", \"rxBytes\": $rx, \"txBytes\": $tx, \"rxPackets\": $rx_packets, \"txPackets\": $tx_packets, \"rxErrors\": $rx_errors, \"txErrors\": $tx_errors}"
        else
            net_io="${net_io%]},{\"interface\": \"$name\", \"rxBytes\": $rx, \"txBytes\": $tx, \"rxPackets\": $rx_packets, \"txPackets\": $tx_packets, \"rxErrors\": $rx_errors, \"txErrors\": $tx_errors}]"
        fi
    done
    [[ "$net_io" == "[" ]] && net_io="[]"
    [[ "$net_io" != "[]" && "${net_io: -1}" != "]" ]] && net_io="${net_io}]"
    
    cat << EOF
{
    "loadAverage": {
        "load1": $load_1,
        "load5": $load_5,
        "load15": $load_15
    },
    "cpuCores": $cpu_cores,
    "memory": {
        "totalBytes": $mem_total,
        "freeBytes": $mem_free,
        "availableBytes": $mem_available,
        "buffersBytes": $mem_buffers,
        "cachedBytes": $mem_cached
    },
    "swap": {
        "totalBytes": $swap_total,
        "usedBytes": $swap_used,
        "freeBytes": $swap_free
    },
    "diskIo": $disk_io,
    "diskSpace": $disk_space,
    "networkIo": $net_io
}
EOF
}

# ============================================================================
# Services Collection (systemd)
# ============================================================================

collect_services() {
    local services="[]"
    
    if command -v systemctl &>/dev/null; then
        # --plain: without it systemctl puts a marker (● or *) in front of not-found and failed
        # units, which became the name and shifted every other field
        services=$(systemctl list-units --type=service --all --plain --no-pager --no-legend 2>/dev/null | \
            awk '
                BEGIN { first = 1 }
                {
                    # a marker in front of the unit anyway (a systemd that ignores --plain): drop it
                    if ($1 !~ /\.service$/ && $2 ~ /\.service$/) { $1 = ""; $0 = $0 }
                    name = $1
                    gsub(/\.service$/, "", name)
                    # Escape backslashes in name (e.g. \x2d); "&&" doubles them in every awk - mawk
                    # made "\\\\" one backslash, so the JSON was invalid and the section left out
                    gsub(/\\/, "&&", name)
                    load = $2
                    active = $3
                    sub_state = $4
                    desc = ""
                    for (i=5; i<=NF; i++) desc = desc (i>5?" ":"") $i
                    gsub(/\\/, "&&", desc)
                    gsub(/"/, "\\\"", desc)
                    printf "%s{\"name\": \"%s\", \"loadState\": \"%s\", \"activeState\": \"%s\", \"subState\": \"%s\", \"description\": \"%s\"}",
                        (first ? "" : ","), name, load, active, sub_state, desc
                    first = 0
                }
            ' | awk 'BEGIN{printf "["} {printf "%s", $0} END{print "]"}' 2>/dev/null || echo '[]')
    fi
    
    # Count by state
    local active_count=$(echo "$services" | jq '[.[] | select(.activeState == "active")] | length' 2>/dev/null || echo 0)
    local failed_count=$(echo "$services" | jq '[.[] | select(.activeState == "failed")] | length' 2>/dev/null || echo 0)
    local inactive_count=$(echo "$services" | jq '[.[] | select(.activeState == "inactive")] | length' 2>/dev/null || echo 0)
    
    # Get enabled services
    local enabled_services="[]"
    if command -v systemctl &>/dev/null; then
        enabled_services=$(systemctl list-unit-files --type=service --state=enabled --no-pager --no-legend 2>/dev/null | \
            awk '
                BEGIN { first = 1 }
                {
                    gsub(/\.service$/, "", $1)
                    printf "%s\"%s\"", (first ? "" : ","), $1
                    first = 0
                }
            ' | awk 'BEGIN{printf "["} {printf "%s", $0} END{print "]"}' 2>/dev/null || echo '[]')
    fi
    
    cat << EOF
{
    "services": $services,
    "summary": {
        "total": $(echo "$services" | jq 'length' 2>/dev/null || echo 0),
        "active": $active_count,
        "failed": $failed_count,
        "inactive": $inactive_count
    },
    "enabledServices": $enabled_services
}
EOF
}

# ============================================================================
# Package Updates Collection
# ============================================================================

collect_updates() {
    local updates="[]"
    local total_updates=0
    local security_updates=0
    local package_manager="unknown"
    local security_source=null
    local phased_updates=0
    
    if command -v apt-get &>/dev/null; then
        package_manager="apt"
        
        # Get upgradable packages (force English output, skip header line)
        # Line format: "name/suite[,suite...] new-version arch [upgradable from: old-version]"
        updates=$(LANG=C apt list --upgradable 2>/dev/null | grep -v "^Listing" | \
            awk '
                BEGIN { first = 1 }
                $1 ~ /\// {
                    split($1, pkg, "/")
                    security = (pkg[2] ~ /-security/) ? "true" : "false"
                    installed = ""
                    if ($(NF - 1) == "from:") { installed = $NF; sub(/\]$/, "", installed) }
                    printf "%s{\"name\": \"%s\", \"newVersion\": \"%s\", \"repository\": \"%s\", \"security\": %s, \"arch\": \"%s\", \"installedVersion\": %s}",
                        (first ? "" : ","), pkg[1], $2, pkg[2], security, $3,
                        (installed == "" ? "null" : "\"" installed "\"")
                    first = 0
                }
            ' | awk 'BEGIN{printf "["} {printf "%s", $0} END{print "]"}' || echo '[]')
        
        # Updates Ubuntu phases in and apt holds back on this machine for now: marked, so the console
        # neither counts them as installable nor offers them again and again
        local phased
        phased=$(apt_phased_updates)
        if [[ "$phased" != "{}" ]]; then
            updates=$(jq -c --argjson p "$phased" \
                'map(.name as $n | if ($p | has($n)) then . + {phased: true, phasedPercent: $p[$n]} else . end)' <<< "$updates" 2>/dev/null || echo "$updates")
        fi
        phased_updates=$(echo "$updates" | jq '[.[] | select(.phased == true)] | length' 2>/dev/null || echo 0)
        total_updates=$(echo "$updates" | jq 'length' 2>/dev/null || echo 0)
        security_updates=$(echo "$updates" | jq '[.[] | select(.security)] | length' 2>/dev/null || echo 0)
        
    elif command -v dnf &>/dev/null || command -v yum &>/dev/null; then
        # dnf needs its cache and lock file even to read: through run_package_command, outside
        # the service's sandbox (inside it check-update failed and the node reported 0 updates)
        command -v dnf &>/dev/null && package_manager="dnf" || package_manager="yum"
        updates=$(dnf_updates "$package_manager")
        total_updates=$(echo "$updates" | jq 'length' 2>/dev/null || echo 0)
        security_updates=$(echo "$updates" | jq '[.[] | select(.security)] | length' 2>/dev/null || echo 0)
        
    elif command -v pacman &>/dev/null; then
        package_manager="pacman"
        updates=$(pacman_updates)
        total_updates=$(echo "$updates" | jq 'length' 2>/dev/null || echo 0)
        security_updates=$(echo "$updates" | jq '[.[] | select(.security)] | length' 2>/dev/null || echo 0)
        # pacman has no security data; arch-audit (Arch's advisories) gives an approximation
        command -v arch-audit &>/dev/null && security_source='"arch-audit"'
    fi
    
    # Last update check time
    local last_update_check=""
    if [[ -f /var/lib/apt/periodic/update-stamp ]]; then
        last_update_check=$(date -r /var/lib/apt/periodic/update-stamp -Iseconds 2>/dev/null || echo "")
    elif [[ -f /var/cache/dnf/last_makecache ]]; then
        last_update_check=$(date -r /var/cache/dnf/last_makecache -Iseconds 2>/dev/null || echo "")
    fi
    
    # Reboot required after updates: Debian/Ubuntu mark it with /var/run/reboot-required (and the
    # packages in reboot-required.pkgs; REBOOT_REQUIRED_FILE overrides the path, as in
    # run_patch_install); dnf/yum systems answer through needs-restarting -r (exit 1)
    local reboot_required=null reboot_packages="[]" flag="${REBOOT_REQUIRED_FILE:-/var/run/reboot-required}"
    if [[ -e "$flag" ]]; then
        reboot_required=true
        [[ -r "$flag.pkgs" ]] && \
            reboot_packages=$(sort -u "$flag.pkgs" | jq -Rsc 'split("\n") | map(select(length > 0))' 2>/dev/null || echo '[]')
    elif [[ "$package_manager" == "apt" ]]; then
        reboot_required=false
    elif [[ "$package_manager" == "dnf" || "$package_manager" == "yum" ]]; then
        reboot_required=$(dnf_reboot_required)
    elif [[ "$package_manager" == "pacman" ]]; then
        reboot_required=$(pacman_reboot_required)
    fi

    cat << EOF
{
    "packageManager": "$package_manager",
    "totalUpdates": $total_updates,
    "securityUpdates": $security_updates,
    "phasedUpdates": $phased_updates,
    "lastCheckTime": "$last_update_check",
    "rebootRequired": $reboot_required,
    "rebootPackages": $reboot_packages,
    "securitySource": $security_source,
    "release": $(os_release_json),
    "scan": ${PATCH_SCAN_JSON:-null},
    "updates": $updates
}
EOF
}

# apt_phased_updates: the pending updates apt holds back on this machine because Ubuntu releases them
# to a share of machines at a time ("deferred due to phasing" in a dry run of "apt-get upgrade",
# "Not upgrading yet due to phasing" with apt 3), as
# {"name": percent} - percent is the share already getting it ("phased 10%" in apt-cache policy), or
# null when apt does not say. {} when none. A dry run reads the local package lists: no download,
# no lock, about 0.6 s. apt installs such an update by itself once this machine's turn comes.
apt_phased_updates() {
    local names n pct json='{}'
    names=$(LANG=C apt-get -s -q upgrade 2>/dev/null | \
        awk '/due to phasing:/ { f = 1; next } f && /^ / { print; next } f { exit }' | tr -s ' ' '\n' | sed 's/:.*$//' | grep -v '^$' | sort -u)
    [[ -z "$names" ]] && { echo '{}'; return 0; }
    while IFS= read -r n; do
        pct=$(LANG=C apt-cache policy "$n" 2>/dev/null | sed -n 's/.*(phased \([0-9][0-9]*\)%).*/\1/p' | head -1)
        json=$(jq -c --arg n "$n" --arg p "$pct" '. + {($n): (if $p == "" then null else ($p | tonumber) end)}' <<< "$json" 2>/dev/null || echo "$json")
    done <<< "$names"
    echo "$json"
}

# os_release_json: the distribution release from /etc/os-release as {id, versionId, idLike, name},
# or null. The server keys "first seen" of package versions by it (#271). The file is parsed,
# never sourced.
os_release_json() {
    local file="${OS_RELEASE_FILE:-/etc/os-release}"
    [[ -r "$file" ]] || { echo null; return; }
    jq -cRn '[inputs | capture("^(?<k>[A-Z_]+)=(?<v>.*)$")
             | {key: .k, value: (.v | if test("^([\"\\x27]).*\\1$") then .[1:-1] else . end)}]
            | from_entries
            | {id: (.ID // null), versionId: (.VERSION_ID // null), idLike: (.ID_LIKE // null),
               name: (.NAME // null), buildId: (.BUILD_ID // null)}' < "$file" 2>/dev/null || echo null
}

# pacman_updates: the available updates of pacman as a JSON array of {name, newVersion,
# installedVersion, repository, arch, security}. "pacman -Qu" prints "name old -> new"; one
# "pacman -Si" for all names adds repository and architecture (the entry with the new version,
# when several repositories have the package). Both read the copy of the sync databases that the
# update search refreshes (PACMAN_CHECK_DB, checkupdates) when there is one - the live databases
# change only with "pacman -Syu", so they never show anything new. The security flag comes from
# arch-audit when it is installed: packages with a fixed Arch advisory (approximate on
# derivatives such as CachyOS, which build their own packages); pacman itself has no security data.
pacman_updates() {
    local updates info audit="" db=()
    [[ -n "${PACMAN_CHECK_DB:-}" && -d "$PACMAN_CHECK_DB/sync" ]] && db=(--dbpath "$PACMAN_CHECK_DB")
    updates=$(LC_ALL=C pacman -Qu "${db[@]}" 2>/dev/null | awk 'NF >= 4 && $3 == "->" { printf "%s\t%s\t%s\n", $1, $2, $4 }')
    [[ -z "$updates" ]] && { echo '[]'; return; }
    info=$(LC_ALL=C pacman -Si "${db[@]}" $(awk -F'\t' '{ print $1 }' <<< "$updates") 2>/dev/null | awk '
        /^Repository / { r = $3 } /^Name / { n = $3 } /^Version / { v = $3 }
        /^Architecture / { printf "%s\t%s\t%s\t%s\n", n, v, r, $3 }')
    # arch-audit needs -q twice to omit versions; the lookup below matches package names only.
    command -v arch-audit &>/dev/null && audit=$(timeout 60 arch-audit --upgradable --quiet --quiet 2>/dev/null)
    jq -Rn --arg info "$info" --arg audit "$audit" '
        ($info | split("\n") | map(select(length > 0) | split("\t"))) as $info
        | ($audit | split("\n") | map(select(length > 0) | {key: ., value: true}) | from_entries) as $sec
        | [inputs | select(length > 0) | split("\t") | . as $u
           | ([$info[] | select(.[0] == $u[0] and .[1] == $u[2])] + [$info[] | select(.[0] == $u[0])])[0] as $i
           | {name: $u[0], newVersion: $u[2], installedVersion: $u[1], repository: ($i[2] // null),
              arch: ($i[3] // null), security: ($sec[$u[0]] // false)}]' <<< "$updates" 2>/dev/null || echo '[]'
}

# pacman_reboot_required: "true" when the running kernel's modules are gone (a kernel update
# replaced /usr/lib/modules/<version> - new modules cannot be loaded until a reboot), else "false"
pacman_reboot_required() {
    [[ -d "${MODULES_DIR:-/usr/lib/modules}/$(uname -r)" ]] && echo false || echo true
}

# ============================================================================
# SMART Disk Health Collection
# ============================================================================

collect_disk_health() {
    local disks="[]"
    local smartctl_available=false
    
    if command -v smartctl &>/dev/null; then
        smartctl_available=true
        
        # Find physical disks
        for disk in /dev/sd? /dev/nvme?n? /dev/vd?; do
            [[ ! -b "$disk" ]] && continue
            
            local disk_name=$(basename "$disk")
            local smart_data=""
            local health_status="Unknown"
            local temperature=""
            local power_on_hours=""
            local reallocated_sectors=""
            local pending_sectors=""
            local model=""
            local serial=""
            local firmware=""
            
            # Get SMART data (needs root, might fail)
            smart_data=$(smartctl -a "$disk" 2>/dev/null) || continue
            
            # Parse health status
            health_status=$(echo "$smart_data" | grep -oP '(?<=SMART overall-health self-assessment test result: ).+' || echo "Unknown")
            [[ -z "$health_status" ]] && health_status=$(echo "$smart_data" | grep -oP '(?<=SMART Health Status: ).+' || echo "Unknown")
            
            # Parse model/serial
            model=$(echo "$smart_data" | grep -oP '(?<=Device Model: ).+' || echo "$smart_data" | grep -oP '(?<=Model Number: ).+' || echo "Unknown")
            serial=$(echo "$smart_data" | grep -oP '(?<=Serial Number: ).+' || echo "Unknown")
            firmware=$(echo "$smart_data" | grep -oP '(?<=Firmware Version: ).+' || echo "Unknown")
            
            # Parse SMART attributes
            temperature=$(echo "$smart_data" | grep -E "^194|Temperature_Celsius" | awk '{print $10}' | head -1)
            [[ -z "$temperature" ]] && temperature=$(echo "$smart_data" | grep -oP '(?<=Temperature: )\d+' | head -1)
            power_on_hours=$(echo "$smart_data" | grep -E "^  9|Power_On_Hours" | awk '{print $10}' | head -1)
            reallocated_sectors=$(echo "$smart_data" | grep -E "^  5|Reallocated_Sector" | awk '{print $10}' | head -1)
            pending_sectors=$(echo "$smart_data" | grep -E "^197|Current_Pending_Sector" | awk '{print $10}' | head -1)
            
            # NVMe specific
            if [[ "$disk" == *nvme* ]]; then
                temperature=$(echo "$smart_data" | grep -oP '(?<=Temperature: )\d+' | head -1)
                power_on_hours=$(echo "$smart_data" | grep -oP '(?<=Power On Hours: )[\d,]+' | tr -d ',' | head -1)
            fi
            
            # Build JSON entry
            local entry=$(cat << ENTRY
{
    "device": "$disk",
    "name": "$disk_name",
    "model": "$(echo "$model" | xargs)",
    "serial": "$(echo "$serial" | xargs)",
    "firmware": "$(echo "$firmware" | xargs)",
    "healthStatus": "$(echo "$health_status" | xargs)",
    "temperature": ${temperature:-null},
    "powerOnHours": ${power_on_hours:-null},
    "reallocatedSectors": ${reallocated_sectors:-null},
    "pendingSectors": ${pending_sectors:-null}
}
ENTRY
)
            if [[ "$disks" == "[]" ]]; then
                disks="[$entry"
            else
                disks="${disks},$entry"
            fi
        done
        
        [[ "$disks" != "[]" ]] && disks="${disks}]"
    fi
    
    cat << EOF
{
    "smartctlAvailable": $smartctl_available,
    "disks": $disks
}
EOF
}

# ============================================================================
# Live Data Collection (for Real-time Dashboard)
# ============================================================================

collect_live_metrics() {
    # CPU - average across all cores (1 second sample)
    local cpu_percent=0
    if [[ -f "$PROC_DIR/stat" ]]; then
        local cpu1=$(head -1 "$PROC_DIR/stat")
        sleep 0.5
        local cpu2=$(head -1 "$PROC_DIR/stat")
        
        local idle1=$(echo "$cpu1" | awk '{print $5}')
        local total1=$(echo "$cpu1" | awk '{sum=0; for(i=2;i<=NF;i++) sum+=$i; printf "%.0f", sum}')
        local idle2=$(echo "$cpu2" | awk '{print $5}')
        local total2=$(echo "$cpu2" | awk '{sum=0; for(i=2;i<=NF;i++) sum+=$i; printf "%.0f", sum}')
        
        local idle_diff=$((idle2 - idle1))
        local total_diff=$((total2 - total1))
        
        if [[ $total_diff -gt 0 ]]; then
            cpu_percent=$(awk -v i="$idle_diff" -v t="$total_diff" 'BEGIN {printf "%.1f", 100 * (t - i) / t}')
        fi
    fi
    
    # Memory
    local mem_total=$(awk '$1 == "MemTotal:" {print $2}' "$PROC_DIR/meminfo" 2>/dev/null)
    local mem_available=$(awk '$1 == "MemAvailable:" {print $2}' "$PROC_DIR/meminfo" 2>/dev/null)
    local mem_percent=0
    if [[ -n "$mem_total" ]] && [[ "$mem_total" -gt 0 ]]; then
        mem_percent=$(awk -v a="$mem_available" -v t="$mem_total" 'BEGIN {printf "%.1f", 100 * (t - a) / t}')
    fi
    
    # Disk (root filesystem)
    local disk_percent=$(df / 2>/dev/null | awk 'NR==2 {gsub(/%/,""); print $5}' || echo 0)
    
    cat << EOF
{
    "cpuPercent": $cpu_percent,
    "memoryPercent": $mem_percent,
    "diskPercent": $disk_percent
}
EOF
}

# Live process list: sets LIVE_PROCESSES to the JSON list of the top LIVE_PROCESS_COUNT processes by
# CPU, then memory. cpuPercent is the CPU time a process used since the previous push, as a share of
# all CPUs (0-100, as the Windows agent sends it), not ps's %CPU (the average over the process's whole
# life). name is argv[0] without the arguments, so "postgres: checkpointer" stays whole and command
# line arguments (passwords too) stay on the node; kernel threads get [comm] as in ps. One cat and one awk
# over PROC_DIR/<pid>/stat, no ps. The sample stays in LIVE_PROC_SAMPLE for the next push, so this
# must not run in $(...); the first call takes a baseline half a second before.
collect_live_processes() {
    : "${LIVE_CLK_TCK:=$(getconf CLK_TCK 2>/dev/null || echo 100)}"
    : "${LIVE_PAGE_SIZE:=$(getconf PAGESIZE 2>/dev/null || echo 4096)}"
    local sample top
    if [[ -z "$LIVE_PROC_SAMPLE" ]]; then
        IFS= read -r LIVE_PROC_SAMPLE <<< "$(_live_process_top)"
        sleep 0.5
    fi
    top=$(_live_process_top) || { LIVE_PROCESSES="[]"; return; }
    # The first line is the new sample; read, not ${top%%...}: pattern removal is slow on long strings
    local json="" pid uid cpu mem comm name user
    {
        IFS= read -r LIVE_PROC_SAMPLE
        while read -r pid uid cpu mem comm; do
            name=""
            { IFS= read -r -d '' name < "$PROC_DIR/$pid/cmdline"; } 2>/dev/null
            # Programs that set their title write it all into argv[0]: keep "postgres: checkpointer",
            # cut "chrome --type=renderer ..." at its first option; then trailing blanks (padding)
            name=${name%% -*}; name=${name%"${name##*[![:space:]]}"}
            [[ -n "$name" ]] || name="[$comm]"
            name=${name:0:200}; name=${name//[[:cntrl:]]/ }; name=${name//\\/\\\\}; name=${name//\"/\\\"}
            if [[ "$uid" == "-" ]]; then
                user=null
            else
                if [[ -z "${LIVE_USER_NAMES[$uid]-}" ]]; then
                    user=$(getent passwd "$uid" 2>/dev/null)
                    user=${user%%:*}; user=${user:-$uid}
                    user=${user//[[:cntrl:]]/ }; user=${user//\\/\\\\}; user=${user//\"/\\\"}
                    LIVE_USER_NAMES[$uid]="\"$user\""
                fi
                user=${LIVE_USER_NAMES[$uid]}
            fi
            json+="${json:+,}{\"name\":\"$name\",\"pid\":$pid,\"cpuPercent\":$cpu,\"memoryMb\":$mem,\"userName\":$user}"
        done
    } <<< "$top"
    LIVE_PROCESSES="[$json]"
}

# _live_process_top: line 1 the new sample ("<uptime ticks> <pid>:<start>:<cpu ticks> ..."), then one
# line "<pid> <uid or -> <cpu %> <memory MB> <comm>" per top process. A process is keyed by PID and
# start time, so a reused PID does not inherit the old process's CPU time.
_live_process_top() {
    { printf '%s\n' "$LIVE_PROC_SAMPLE"; cat "$PROC_DIR"/[0-9]*/stat 2>/dev/null; } |
    awk -v hz="$LIVE_CLK_TCK" -v page="$LIVE_PAGE_SIZE" -v count="${LIVE_PROCESS_COUNT:-20}" -v dir="$PROC_DIR" '
        BEGIN {
            getline line < (dir "/uptime"); split(line, u, " "); now = int(u[1] * hz)
            while ((getline line < (dir "/stat")) > 0) if (line ~ /^cpu[0-9]/) ncpu++
            if (!ncpu) ncpu = 1
        }
        NR == 1 {
            if (NF) { prev_up = $1; for (i = 2; i <= NF; i++) { split($i, a, ":"); prev[a[1] ":" a[2]] = a[3] } }
            next
        }
        {
            # "pid (comm) state ...": comm may hold blanks and ")", so the fields start after the last ")"
            open = index($0, " ("); close_at = 0
            while ((k = index(substr($0, close_at + 1), ")")) > 0) close_at += k
            if (!open || close_at <= open) next
            pid = substr($0, 1, open - 1); comm = substr($0, open + 2, close_at - open - 2)
            if (split(substr($0, close_at + 2), f, " ") < 22) next
            ticks = f[12] + f[13]; key = pid ":" f[20]   # utime + stime, starttime (fields 14, 15, 22)
            sample = sample " " key ":" sprintf("%.0f", ticks)   # mawk 1.3.4-2020: 3e+09 otherwise
            d = 0
            if (prev_up != "") {
                if (key in prev) d = ticks - prev[key]
                else if (f[20] + 0 >= prev_up + 0) d = ticks   # started since the previous sample
            }
            n++; P[n] = pid; D[n] = d; M[n] = f[22] * page / 1048576; C[n] = comm
        }
        END {
            print sprintf("%.0f", now) sample
            elapsed = (prev_up != "" && now > prev_up) ? (now - prev_up) * ncpu : 0
            for (i = 1; i <= n; i++) {
                c = elapsed ? 100 * D[i] / elapsed : 0
                CPU[i] = c < 0 ? 0 : (c > 100 ? 100 : c)
            }
            for (k = 1; k <= count; k++) {
                best = 0
                for (i = 1; i <= n; i++)
                    if (!(i in used) && (!best || CPU[i] > CPU[best] || (CPU[i] == CPU[best] && M[i] > M[best]))) best = i
                if (!best) break
                used[best] = 1
                uid = "-"; file = dir "/" P[best] "/status"
                while ((getline line < file) > 0) if (line ~ /^Uid:/) { split(line, x, " "); uid = x[2]; break }
                close(file)
                printf "%d %s %.1f %.1f %s\n", P[best], uid, CPU[best], M[best], C[best]
            }
        }'
}

collect_live_network() {
    local now=$(date +%s)
    local interfaces="["
    local first=1
    
    for iface in /sys/class/net/*/; do
        local name=$(basename "$iface")
        [[ "$name" == "lo" ]] && continue
        
        local rx_bytes=$(cat "$iface/statistics/rx_bytes" 2>/dev/null || echo 0)
        local tx_bytes=$(cat "$iface/statistics/tx_bytes" 2>/dev/null || echo 0)
        local link_up="false"
        [[ "$(cat "$iface/operstate" 2>/dev/null)" == "up" ]] && link_up="true"
        local speed=$(cat "$iface/speed" 2>/dev/null || echo 0)
        [[ "$speed" -lt 0 ]] && speed=0
        
        # Calculate rates
        local rx_rate=0 tx_rate=0
        local last_rx="${LAST_RX_BYTES[$name]:-0}"
        local last_tx="${LAST_TX_BYTES[$name]:-0}"
        
        if [[ $LAST_NET_TIME -gt 0 ]]; then
            local elapsed=$((now - LAST_NET_TIME))
            if [[ $elapsed -gt 0 ]]; then
                rx_rate=$(( (rx_bytes - last_rx) / elapsed ))
                tx_rate=$(( (tx_bytes - last_tx) / elapsed ))
            fi
        fi
        
        LAST_RX_BYTES[$name]=$rx_bytes
        LAST_TX_BYTES[$name]=$tx_bytes
        
        [[ $first -eq 0 ]] && interfaces+=","
        first=0
        
        local rx_mb=$(echo "scale=1; $rx_bytes / 1048576" | bc 2>/dev/null | sed 's/^\(-\{0,1\}\)\./\10./' || echo 0)
        local tx_mb=$(echo "scale=1; $tx_bytes / 1048576" | bc 2>/dev/null | sed 's/^\(-\{0,1\}\)\./\10./' || echo 0)
        
        interfaces+="{\"name\":\"$name\",\"linkUp\":$link_up,\"speedMbps\":$speed,\"rxBytesPerSec\":$rx_rate,\"txBytesPerSec\":$tx_rate,\"rxTotalMb\":$rx_mb,\"txTotalMb\":$tx_mb}"
    done
    
    LAST_NET_TIME=$now
    interfaces+="]"
    echo "$interfaces"
}

collect_agent_logs() {
    # Get recent logs from journal or log file
    local logs="[]"
    
    if command -v journalctl &>/dev/null; then
        logs=$(journalctl -u octofleet-agent --no-pager -n 20 --output=json 2>/dev/null | \
            jq -s '[.[] | {
                timestamp: (.__REALTIME_TIMESTAMP | tonumber / 1000000 | strftime("%Y-%m-%dT%H:%M:%SZ")),
                level: (if .PRIORITY == "3" then "Error" elif .PRIORITY == "4" then "Warning" else "Information" end),
                source: "octofleet-agent",
                message: .MESSAGE[0:500]
            }]' 2>/dev/null || echo '[]')
    elif [[ -f "$LOG_DIR/Agent.log" ]]; then
        logs=$(tail -20 "$LOG_DIR/Agent.log" 2>/dev/null | \
            jq -R -s 'split("\n") | map(select(. != "") | {
                timestamp: ((capture("^(?<ts>[^ ]+) ") | .ts) // ""),
                level: ((capture("^[^ ]+ (?<lvl>DEBUG|INFO|WARN|ERROR) ") | .lvl) // "INFO"),
                source: "octofleet-agent",
                message: .
            })' 2>/dev/null || echo '[]')
    fi
    
    echo "$logs"
}

# push_live_data: one live data push. Everything while someone watches the live view or the server
# does not pace the agent; otherwise only the performance data (metrics, network, logged-on users):
# no process list and no agent logs, which only the live view shows - they are not even collected.
# The server's answer sets the next push (live_apply_pacing). Returns 0 sent, 4 the server does not
# know the node (404), 1 any other error.
push_live_data() {
    local full=$(( LIVE_WATCHED || ! LIVE_SERVER_PACES ))
    local metrics=$(collect_live_metrics)
    local processes="" logs=""
    if (( full )); then
        collect_live_processes   # not in $(...): it keeps its CPU sample for the next push
        processes=$'\n    "processes": '"$LIVE_PROCESSES,"
        logs=$'\n    "agentLogs": '"$(collect_agent_logs),"
    else
        # the next full push takes a new baseline: CPU over minutes would not be "now"
        LIVE_PROC_SAMPLE=""
    fi
    local network=$(collect_live_network)
    refresh_logged_on_users
    
    local payload=$(cat << EOF
{
    "nodeId": "$NODE_ID",
    "timestamp": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
    "metrics": $metrics,${processes}
    "network": $network,${logs}
    "loggedOnUsers": $LOGGED_ON_USERS
}
EOF
)
    
    local response code
    response=$(curl -sS -w '\n%{http_code}' -X POST \
        -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" \
        -d "$payload" \
        "${API_URL}/api/v1/live-data" 2>/dev/null) || {
        debug LiveData "Live data push failed (curl exit $?)"; live_apply_pacing ""; return 1; }
    code=${response##*$'\n'}
    case "$code" in
        2??) live_apply_pacing "${response%$'\n'*}"; return 0 ;;
        # The server does not know the node yet: it learns about it from the first inventory push
        404) return 4 ;;
        *) debug LiveData "Live data push: HTTP $code"; live_apply_pacing ""; return 1 ;;
    esac
}

# A node the installer has just enrolled is unknown to the server until its first inventory push.
# install.sh leaves this file; while it is there the agent pushes the inventory at once and sends
# live data only after it got through (no 404 on a normal first start), then removes it. Nodes
# installed before never have it: their pushes keep the random start time.
NEW_ENROLLMENT_FILE="${NEW_ENROLLMENT_FILE:-${SCRIPT_DIR}/new-enrollment}"

# live_apply_pacing BODY: the live data answer says when to come back, as for the Windows agent:
# {"watched": true|false, "intervalSeconds": n}. Sets LIVE_WATCHED, LIVE_SERVER_PACES and LIVE_PACE
# (n, kept within 5-3600 s). An answer without both, one that is not JSON, or an error keeps the pace
# of agents before it: everything every LIVE_DATA_INTERVAL s. Logs only when the live view opens or
# closes.
live_apply_pacing() {
    local pace
    pace=$(jq -r 'if type == "object" and (.watched | type) == "boolean"
                     and (.intervalSeconds | type) == "number" and (.intervalSeconds | floor) == .intervalSeconds
                  then "\(.watched) \([([.intervalSeconds, 5] | max), 3600] | min | floor)" else empty end' <<< "$1" 2>/dev/null)
    if [[ "$pace" =~ ^(true|false)\ ([0-9]+)$ ]]; then
        local was=$LIVE_WATCHED
        LIVE_SERVER_PACES=1
        if [[ ${BASH_REMATCH[1]} == true ]]; then LIVE_WATCHED=1; else LIVE_WATCHED=0; fi
        LIVE_PACE=${BASH_REMATCH[2]}
        if (( was != LIVE_WATCHED )); then
            if (( LIVE_WATCHED )); then
                info LiveData "Live view opened: sending everything every ${LIVE_PACE} s"
            else
                info LiveData "Live view closed: sending performance data every ${LIVE_PACE} s"
            fi
        fi
        return 0
    fi
    LIVE_SERVER_PACES=0
    LIVE_PACE=$LIVE_DATA_INTERVAL
}

# live_after_push LIVE_RC PUSHED_ONCE: what the main loop does after a live data push. Prints
# "pause push" when the server does not know the node (404) and no inventory push has worked since
# the start - the node is new: push the inventory now, and no live data until it is in; "pause" for a
# 404 after a push worked (the node was deleted on the server: no live data until the next push
# works, instead of a 404 every LIVE_DATA_INTERVAL); nothing otherwise.
live_after_push() {
    (( $1 == 4 )) || return 0
    if (( $2 == 0 )); then echo "pause push"; else echo "pause"; fi
}

# ============================================================================
# Full Inventory
# ============================================================================

# Inventory sections in push order: JSON key and collector
INVENTORY_SECTIONS=(hardware:collect_hardware software:collect_software system:collect_system
    network:collect_network security:collect_security performance:collect_performance
    services:collect_services updates:collect_updates diskHealth:collect_disk_health)

# _save_diag NAME: stdin to a root-only file in DIAG_DIR (folder mode 700, file mode 600); prints its path
_save_diag() {
    local file="$DIAG_DIR/$1"
    (umask 077; mkdir -p "$DIAG_DIR" && chmod 700 "$DIAG_DIR" && cat > "$file" && chmod 600 "$file") 2>/dev/null \
        && echo "$file"
}

# The full inventory as one JSON object. Every section is checked with jq first: a collector that
# produced invalid JSON (e.g. an empty number) is left out with a warning and its output saved, so
# the rest of the inventory still arrives - the server keeps a missing section's last value.
# Warnings go to stderr, stdout is the JSON.
collect_full_inventory() {
    local entry key value file body="" left_out=0
    for entry in "${INVENTORY_SECTIONS[@]}"; do
        key=${entry%%:*}
        value=$("${entry#*:}")
        if jq -e 'type == "object"' >/dev/null 2>&1 <<< "$value"; then
            body+=$',\n    "'"$key"'": '"$value"
        else
            left_out=1
            file=$(_save_diag "invalid-section-$key.txt" <<< "$value")
            warn Inventory "Inventory section \"$key\" left out: its collector produced invalid JSON${file:+ (saved to $file)}" >&2
        fi
    done
    (( left_out )) || rm -f "$DIAG_DIR"/invalid-section-*.txt 2>/dev/null

    printf '{\n    "nodeId": %s,\n    "hostname": %s,\n    "enrollmentPendingId": %s,\n    "agentVersion": %s,\n    "collectedAt": %s%s\n}\n' \
        "$(jq -n --arg v "$NODE_ID" '$v')" "$(jq -n --arg v "$(hostname)" '$v')" \
        "$(jq -n --arg v "${ENROLLMENT_PENDING_ID:-}" '$v')" \
        "$(jq -n --arg v "$VERSION" '$v')" "$(jq -n --arg v "$(date -Iseconds)" '$v')" "$body"
}

# ============================================================================
# API Functions
# ============================================================================

# Failed inventory pushes in a row (see push_inventory): reason, count, first failure, last log line
PUSH_FAIL_REASON="" PUSH_FAIL_COUNT=0 PUSH_FAIL_SINCE=0 PUSH_FAIL_LOGGED=0

# push_failure_reason HTTP_CODE BODY PAYLOAD_FILE: one readable sentence for a failed push
push_failure_reason() {
    local code="$1" body="$2" payload="$3" detail pos context
    case "$code" in
        000) echo "server not reachable ($(head -c 200 <<< "$body" | tr '\n' ' ' | sed 's/^curl: ([0-9]*) //; s/ *$//'))"; return ;;
        401|403) echo "the server refused the agent key (HTTP $code)"; return ;;
        5??) echo "server error (HTTP $code)"; return ;;
    esac
    # FastAPI 422: {"detail": [{"type": "json_invalid", "loc": ["body", 150206], "msg": "..."}]}
    detail=$(jq -r '(.detail | if type == "array" then .[0] else {msg: tostring} end) as $d
                    | [$d.type // "", ($d.loc // [] | map(tostring) | join(".")), $d.msg // ""] | @tsv' \
             <<< "$body" 2>/dev/null)
    if [[ "$detail" == json_invalid$'\t'* ]]; then
        pos=$(cut -f2 <<< "$detail"); pos=${pos##*.}
        if [[ "$pos" =~ ^[0-9]+$ && -f "$payload" ]]; then
            context=$(head -c "$pos" "$payload" | tail -c 40 | tr '\n\t' '  ' | tr -s ' ')
            echo "the server could not read it, invalid JSON at character $pos (after \"$context\")"
        else
            echo "the server could not read it, invalid JSON (HTTP $code)"
        fi
    elif [[ -n "$(cut -f3 <<< "$detail")" ]]; then
        local field=$(cut -f2 <<< "$detail")
        echo "rejected by the server (HTTP $code): $(cut -f3 <<< "$detail" | head -c 200)${field:+ (field $field)}"
    else
        echo "rejected by the server (HTTP $code)"
    fi
}

# log_push_failure REASON [SAVED_FILE]: logs a failed push once, then for the same reason at most every
# PUSH_FAIL_LOG_INTERVAL seconds ("still failing, n times since ..."); a new reason is logged right away
log_push_failure() {
    local reason="$1" saved="${2:-}" now
    now=$(date +%s)
    (( PUSH_FAIL_COUNT == 0 )) && PUSH_FAIL_SINCE=$now
    PUSH_FAIL_COUNT=$(( PUSH_FAIL_COUNT + 1 ))
    if [[ "$reason" != "$PUSH_FAIL_REASON" ]]; then
        PUSH_FAIL_REASON="$reason" PUSH_FAIL_LOGGED=$now
        error Inventory "Inventory push failed: $reason.${saved:+ The inventory is saved in $saved.}"
    elif (( now - PUSH_FAIL_LOGGED >= PUSH_FAIL_LOG_INTERVAL )); then
        PUSH_FAIL_LOGGED=$now
        error Inventory "Inventory push still failing ($PUSH_FAIL_COUNT times since $(date -d "@$PUSH_FAIL_SINCE" '+%Y-%m-%d %H:%M')): $reason."
    fi
}

push_inventory() {
    info Inventory "Collecting inventory..."
    local tmp_file=$(mktemp) saved=""
    collect_full_inventory > "$tmp_file"

    # Never send a document the server cannot parse: that would lose the whole inventory
    if ! jq -e 'type == "object"' "$tmp_file" >/dev/null 2>&1; then
        saved=$(_save_diag last-failed-push.json < "$tmp_file")
        rm -f "$tmp_file"
        log_push_failure "the collected inventory is not valid JSON, so it was not sent" "$saved"
        return 1
    fi

    info Inventory "Pushing inventory to $API_URL..."
    local response=$(curl -sS -w "\n%{http_code}" -X POST \
        -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" \
        -d @"$tmp_file" \
        "${API_URL}/api/v1/inventory/full" 2>&1)

    local http_code=$(echo "$response" | tail -n1)
    local body=$(echo "$response" | sed '$d')

    if [[ "$http_code" == "200" ]]; then
        rm -f "$tmp_file" "$DIAG_DIR/last-failed-push.json" 2>/dev/null
        if (( PUSH_FAIL_COUNT > 0 )); then
            info Inventory "Inventory pushed successfully again, after $PUSH_FAIL_COUNT failed attempt(s) since $(date -d "@$PUSH_FAIL_SINCE" '+%Y-%m-%d %H:%M')"
            PUSH_FAIL_REASON="" PUSH_FAIL_COUNT=0
        else
            info Inventory "Inventory pushed successfully"
        fi
        # the first neighbor report follows the first inventory push (the server knows the node then)
        (( $(date +%s) >= NEIGHBOR_DUE )) && { push_neighbors || true; }
        return 0
    fi
    [[ "$http_code" =~ ^[0-9]{3}$ ]] || http_code=000
    local reason=$(push_failure_reason "$http_code" "$body" "$tmp_file")
    # Rejected by the server: keep what was sent for diagnosis (not when the server was not reachable)
    [[ "$http_code" != 000 ]] && saved=$(_save_diag last-failed-push.json < "$tmp_file")
    rm -f "$tmp_file"
    debug Inventory "Inventory push: HTTP $http_code, server answer: $(head -c 2000 <<< "$body")"
    log_push_failure "$reason" "$saved"
    return 1
}

# Passive discovery is explicitly enabled per group on the server. No neighbor table is read when
# the policy is off, and failures never break the inventory push.
NEIGHBOR_SKIP_DEFAULT='["docker0","br-*","veth*","virbr*","cni*","flannel*","cali*"]'
# The next neighbor report (epoch seconds): 0 until the first inventory push, then every reportMinutes of the
# policy (Settings -> Discovery -> Discovery schedule), checked again at each report
NEIGHBOR_DUE=0

# neighbor_interval POLICY_JSON: seconds until the next report - the policy's reportMinutes kept within 15 minutes
# and 24 hours; one hour from an older server (no reportMinutes) or an answer that is not a number
neighbor_interval() {
    jq -r '(.reportMinutes | if type == "number" then ([[., 15] | max, 1440] | min | floor) else 60 end) * 60' \
        <<<"$1" 2>/dev/null | grep -E '^[0-9]+$' || echo 3600
}

# collect_neighbors POLICY_JSON: the neighbor table as the report's list. Entries on interfaces that match the
# policy's skipInterfaces (shell-style * and ?, case-sensitive; the defaults when an older server sends none:
# container and virtual bridges) are left out; each entry carries its state and the prefix length of this
# machine's own IPv4 address on that interface, so the server can drop unresolved entries and the subnet's
# broadcast and network address.
collect_neighbors() {
    local policy="$1" prefixes
    prefixes=$(ip -j -4 addr show 2>/dev/null | jq -c '[.[] | {key: .ifname, value: ([.addr_info[]? | select(.family == "inet") | .prefixlen][0])}] | from_entries' 2>/dev/null) || prefixes='{}'
    [ -n "$prefixes" ] || prefixes='{}'
    ip -j neigh 2>/dev/null | jq -c --argjson policy "$policy" --argjson prefixes "$prefixes" \
        --argjson defaults "$NEIGHBOR_SKIP_DEFAULT" '
        def glob: "^" + (gsub("(?<c>[.+^$(){}|\\[\\]\\\\])"; "\\\(.c)") | gsub("\\*"; ".*") | gsub("\\?"; ".")) + "$";
        (($policy.skipInterfaces // $defaults) | map(select(type == "string" and . != "") | glob)) as $skip
        | [.[] | select(.lladdr and .dst)
           | select(.dev as $dev | ($skip | any(. as $re | ($dev // "") | test($re))) | not)
           | {ip: .dst, mac: .lladdr, interface: .dev, state: ((.state // [])[0] // null),
              prefixLength: (if (.dst | test(":")) then null else $prefixes[.dev // ""] end)}][:256]'
}

push_neighbors() {
    local policy neighbors payload
    NEIGHBOR_DUE=$(( $(date +%s) + 3600 ))  # no answer: try again in an hour
    policy=$(curl -fsS --max-time 10 -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/agent/neighbors/policy/${NODE_ID}" 2>/dev/null) || return 0
    NEIGHBOR_DUE=$(( $(date +%s) + $(neighbor_interval "$policy") ))
    jq -e '.enabled == true' >/dev/null 2>&1 <<<"$policy" || return 0
    neighbors=$(collect_neighbors "$policy") || return 0
    [ -n "$neighbors" ] || return 0
    payload=$(jq -cn --arg nodeId "$NODE_ID" --argjson neighbors "$neighbors" \
        '{nodeId: $nodeId, neighbors: $neighbors}')
    curl -fsS --max-time 10 -H "X-API-Key: $API_KEY" -H 'Content-Type: application/json' \
        --data "$payload" "${API_URL}/api/v1/agent/neighbors" >/dev/null 2>&1 || true
}

poll_jobs() {
    local response=$(curl -sS -w "\n%{http_code}" \
        -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/jobs/pending/${NODE_ID}" 2>&1)
    
    local http_code=$(echo "$response" | tail -n1)
    local body=$(echo "$response" | sed '$d')
    
    if [[ "$http_code" != "200" ]]; then
        warn Jobs "Job poll failed: HTTP $http_code"
        return 1
    fi
    
    local jobs=$(echo "$body" | jq -r '.jobs // []')
    local job_count=$(echo "$jobs" | jq 'length')
    
    if [[ "$job_count" -gt 0 ]]; then
        info Jobs "Found $job_count pending jobs"
        echo "$jobs" | jq -c '.[]' | while read -r job; do
            execute_job "$job"
        done
    fi
}

# ============================================================================
# E18: Service Reconciliation
# ============================================================================

# The package names a service definition may list: letters, digits and . + - _ : @ (what apt, dnf and
# pacman accept in a name), not starting with "-" (that would be an option), at most 200 characters.
# Anything else - spaces, quotes, ; & $ / - is refused before any command runs.
valid_package_name() {
    [[ "$1" =~ ^[A-Za-z0-9.+_:@][A-Za-z0-9.+_:@-]{0,199}$ ]]
}

# installed_packages PM PACKAGE...: prints the installed ones of PACKAGE..., one per line (rpm: also as
# name.arch), from one query of the package database - not the PATH (a binary is not a package).
# dpkg-query and pacman -Q only read and work inside the service's sandbox. rpm -q goes through
# run_package_command, like dnf_updates: under ProtectSystem=strict /var/lib/rpm is read-only, and
# without its rpmdb.sqlite-wal/-shm files rpm cannot open the database ("cannot open Packages
# database") - and still prints "package X is not installed" with the same exit code.
# A package that could not be checked counts as not installed: installing an installed package
# changes nothing.
installed_packages() {
    local pm="$1"; shift
    (( $# )) || return 0
    case "$pm" in
        apt)
            timeout 60 dpkg-query -W -f='${Package}\t${Status}\n' "$@" 2>/dev/null \
                | awk -F'\t' '$2 == "install ok installed" { print $1 }'
            ;;
        dnf|yum)
            run_package_command 120 rpm -q --qf '%{NAME}\n%{NAME}.%{ARCH}\n' "$@" 2>/dev/null \
                | grep -v ' '
            ;;
        pacman)
            timeout 60 pacman -Q "$@" 2>/dev/null | awk 'NF == 2 { print $1 }'
            ;;
    esac
    return 0
}

# install_package PACKAGE [LIMIT]: installs one package with the package manager the patch jobs use
# (package_manager: apt, dnf, yum or pacman), through run_package_command - outside the service's
# sandbox, which cannot write /usr, /etc or /var/lib. Stopped after LIMIT seconds (default 3600) with
# exit code 124 (see limit_note). A name that is not a plain package name is refused.
install_package() {
    local pkg="$1" limit="${2:-3600}" pm
    valid_package_name "$pkg" || { echo "Refused: not a plain package name"; return 1; }
    pm=$(package_manager) || { echo "No supported package manager (apt, dnf, yum, pacman)"; return 1; }

    info Remediation "Installing package: $pkg ($pm)"

    case "$pm" in
        apt)
            # No debconf questions, keep changed config files, needrestart only lists (like patch jobs;
            # run_package_command sets DEBIAN_FRONTEND and NEEDRESTART_MODE)
            run_package_command "$limit" apt-get install -y -q -o DPkg::Lock::Timeout=120 \
                -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold "$pkg" 2>&1
            ;;
        dnf|yum)
            run_package_command "$limit" "$pm" install -y "$pkg" 2>&1
            ;;
        pacman)
            run_package_command "$limit" pacman -S --noconfirm --needed "$pkg" 2>&1
            ;;
    esac
}

render_template() {
    local template="$1"
    local config_values="$2"
    
    # Simple template rendering: replace {{key}} with values
    local result="$template"
    
    # Extract keys from config_values JSON and replace
    for key in $(echo "$config_values" | jq -r 'keys[]' 2>/dev/null); do
        local value=$(echo "$config_values" | jq -r ".[\"$key\"]")
        # Handle {{key}} and {{key|default:value}}
        result=$(echo "$result" | sed "s/{{${key}[^}]*}}/${value}/g")
    done
    
    # Handle remaining defaults: {{key|default:value}} -> value
    result=$(echo "$result" | sed -E 's/\{\{[^|]+\|default:([^}]+)\}\}/\1/g')
    
    echo "$result"
}

# check_service_health HEALTH_CHECK CONFIG_VALUES: prints "healthy" (exit 0), "unhealthy (...)" (exit 1)
# or "unknown (...)" (exit 2: nothing was probed). tcp needs a port - without one there is nothing to
# probe (no guess at port 80); http without a port asks port 80, HTTP's own. Every probe is bounded:
# tcp 5 s (nc, or bash's /dev/tcp where nc is missing, as on minimal images), http 10 s.
check_service_health() {
    local health_check="$1"
    local config_values="$2"
    local check_type port path expected

    check_type=$(jq -r '.type // "tcp"' <<< "$health_check" 2>/dev/null)
    port=$(jq -r '.port // empty | tostring' <<< "$health_check" 2>/dev/null)
    path=$(jq -r '.path // "/"' <<< "$health_check" 2>/dev/null)
    expected=$(jq -r '.expectedStatus // 200' <<< "$health_check" 2>/dev/null)

    # Render port if it's a template variable
    [[ -n "$port" ]] && port=$(render_template "$port" "$config_values")
    if [[ -n "$port" ]] && { ! [[ "$port" =~ ^[0-9]{1,5}$ ]] || (( 10#$port < 1 || 10#$port > 65535 )); }; then
        echo "unknown (invalid port in the health check: ${port:0:40})"
        return 2
    fi
    [[ "$path" == /* ]] || path="/$path"

    case "$check_type" in
        http)
            local status
            status=$(curl -s --max-time 10 -o /dev/null -w "%{http_code}" "http://localhost${port:+:$port}${path}" 2>/dev/null) || true
            [[ -n "$status" ]] || status="000"
            if [[ "$status" == "$expected" ]]; then
                echo "healthy"
                return 0
            else
                echo "unhealthy (HTTP $status, expected $expected)"
                return 1
            fi
            ;;
        tcp)
            if [[ -z "$port" ]]; then
                echo "unknown (no port in the health check)"
                return 2
            fi
            local rc=0
            if command -v nc &>/dev/null; then
                timeout 5 nc -z localhost "$port" &>/dev/null || rc=$?
            else
                timeout 5 bash -c 'exec 3<>"/dev/tcp/localhost/$1"' _ "$port" &>/dev/null || rc=$?
            fi
            if (( rc == 0 )); then
                echo "healthy"
                return 0
            else
                echo "unhealthy (port $port not responding)"
                return 1
            fi
            ;;
        *)
            echo "unknown check type: $check_type"
            return 1
            ;;
    esac
}

# reconcile_fail MESSAGE: ends a reconcile_service run as failed - adds MESSAGE to its output (the
# caller's "output"), prints that and reports the service (the caller's "service_id") failed with it
reconcile_fail() {
    output+="$1\n"
    report_service_status "$service_id" "failed" "unhealthy" "${1:0:500}"
    echo -e "$output"
    return 1
}

# reconcile_service PAYLOAD [LIMIT]: LIMIT (seconds, the job's time limit) bounds each package install and
# each post-config command, so the packages take at most packages x LIMIT; the server allows a run
# base x (2 x packages + 1) plus a margin before it marks it failed (backend job_upkeep).
# Packages install outside the service's sandbox (install_package). Config files and post-config
# commands run inside it, as the agent's service: they can only write where the service may
# (ReadWritePaths in octofleet-agent.service). Any step that fails ends the job as failed, with the
# path or command and the error, and reports the service as failed.
reconcile_service() {
    local payload="$1"
    local limit="${2:-}"
    local output=""

    # Parse service definition
    local service_def=$(echo "$payload" | jq -r '.serviceDefinition')
    local role=$(echo "$payload" | jq -r '.role')
    local assignment_id=$(echo "$payload" | jq -r '.assignmentId')

    local service_id=$(echo "$service_def" | jq -r '.serviceId')
    local service_name=$(echo "$service_def" | jq -r '.serviceName')
    local class_name=$(echo "$service_def" | jq -r '.className')
    local config_values=$(echo "$service_def" | jq -r '.configValues')
    local config_template=$(echo "$service_def" | jq -r '.configTemplate')
    local health_check=$(echo "$service_def" | jq -r '.healthCheck')
    local desired_version=$(echo "$service_def" | jq -r '.desiredStateVersion')

    output+="=== Reconciling Service: $service_name (role: $role) ===\n"

    # Step 1: Install required packages
    output+="\n--- Step 1: Installing packages ---\n"
    # Each entry as compact JSON on one line: no word splitting or globbing, and a name with a
    # newline cannot turn into two names. The allowed characters need no JSON escaping, so a valid
    # entry is the name in quotes; anything else (escapes, numbers, objects) is refused as it is.
    local list entry pkg pm installed=""
    local -a entries=() packages=() refused=()
    list=$(jq -c '.requiredPackages // [] | if type == "array" then .[] else error("not a list") end' \
        <<< "$service_def" 2>/dev/null) || { reconcile_fail "Refused: requiredPackages is not a list of package names"; return 1; }
    [[ -n "$list" ]] && mapfile -t entries <<< "$list"
    for entry in "${entries[@]}"; do
        pkg=""
        [[ "$entry" == \"*\" ]] && pkg="${entry:1:${#entry}-2}"
        if valid_package_name "$pkg"; then packages+=("$pkg"); else refused+=("${entry:0:100}"); fi
    done
    if (( ${#refused[@]} )); then
        output+="Allowed in a package name: letters, digits and . + - _ : @, not starting with -; nothing was installed\n"
        reconcile_fail "Refused package name: $(IFS=' '; echo "${refused[*]}")"
        return 1
    fi
    if (( ${#packages[@]} )); then
        pm=$(package_manager) || { reconcile_fail "No supported package manager (apt, dnf, yum, pacman)"; return 1; }
        installed=$(installed_packages "$pm" "${packages[@]}")
    fi
    for pkg in "${packages[@]}"; do
        if grep -Fxq -- "$pkg" <<< "$installed"; then
            output+="Already installed: $pkg\n"
            continue
        fi
        output+="Installing: $pkg\n"
        local install_started=$SECONDS install_code=0 install_output
        install_output=$(install_package "$pkg" "$limit" 2>&1) || install_code=$?
        if (( install_code != 0 )); then
            install_output+=$(limit_note "$install_code" $(( SECONDS - install_started )) "$limit")
            output+="FAILED to install $pkg: $install_output\n"
            report_service_status "$service_id" "failed" "unhealthy" "Package installation failed: $pkg"
            echo -e "$output"
            return 1
        fi
        output+="Installed: $pkg\n"
    done

    # Step 2: Apply configuration (if template exists)
    if [[ "$config_template" != "null" && -n "$config_template" ]]; then
        output+="\n--- Step 2: Applying configuration ---\n"

        local -a files=() commands=()
        local file_entry file_path file_content file_mode err
        list=$(jq -c '.files // [] | .[]' <<< "$config_template" 2>/dev/null) || list=""
        [[ -n "$list" ]] && mapfile -t files <<< "$list"
        for file_entry in "${files[@]}"; do
            file_path=$(jq -r '.path | if type == "object" then .linux else . end | strings' <<< "$file_entry" 2>/dev/null)
            file_content=$(jq -r '.content // ""' <<< "$file_entry")
            file_mode=$(jq -r '.mode // "0644"' <<< "$file_entry")

            # Render templates
            file_path=$(render_template "$file_path" "$config_values")
            file_content=$(render_template "$file_content" "$config_values")

            if [[ "$file_path" != /* ]]; then
                reconcile_fail "Config file failed: path '${file_path:0:200}' is not an absolute path"
                return 1
            fi
            output+="Writing config: $file_path\n"
            if ! err=$(mkdir -p -- "$(dirname -- "$file_path")" 2>&1) \
                || ! err=$( { printf '%s\n' "$file_content" > "$file_path"; } 2>&1 ) \
                || ! err=$(chmod -- "$file_mode" "$file_path" 2>&1); then
                reconcile_fail "Config file failed: $file_path: ${err:-error}"
                return 1
            fi
        done

        # Execute post-config commands, each bounded by the job's time limit
        list=$(jq -c '.commands.linux // [] | .[]' <<< "$config_template" 2>/dev/null) || list=""
        [[ -n "$list" ]] && mapfile -t commands <<< "$list"
        local cmd cmd_output cmd_code cmd_started
        for cmd in "${commands[@]}"; do
            cmd=$(jq -r 'tostring' <<< "$cmd")
            cmd=$(render_template "$cmd" "$config_values")
            output+="Running: $cmd\n"
            cmd_started=$SECONDS cmd_code=0
            cmd_output=$(timeout -k 10 "${limit:-300}" bash -c "$cmd" 2>&1) || cmd_code=$?
            if (( cmd_code != 0 )); then
                cmd_output+=$(limit_note "$cmd_code" $(( SECONDS - cmd_started )) "${limit:-300}")
                output+="Command failed (exit $cmd_code): $cmd_output\n"
                reconcile_fail "Config command failed (exit $cmd_code): $cmd"
                return 1
            fi
        done
    fi

    # Step 3: Start/Enable service
    output+="\n--- Step 3: Starting service ---\n"

    # For nginx specifically
    if [[ "$class_name" == "nginx"* ]]; then
        if ! systemctl is-active nginx &>/dev/null; then
            output+="Starting nginx...\n"
            systemctl start nginx 2>&1 || true
        fi
        systemctl enable nginx 2>&1 || true
        output+="nginx service enabled\n"
    fi

    # Step 4: Health check
    output+="\n--- Step 4: Health check ---\n"

    if [[ "$health_check" != "null" && -n "$health_check" ]]; then
        sleep 2  # Give service time to start
        local health_result health_code=0
        health_result=$(check_service_health "$health_check" "$config_values") || health_code=$?
        output+="Health: $health_result\n"

        if (( health_code == 0 )); then
            report_service_status "$service_id" "active" "healthy" "Reconciliation completed" "$desired_version"
        elif (( health_code == 2 )); then
            local reason="${health_result#unknown (}"
            report_service_status "$service_id" "active" "unknown" "Health check not run: ${reason%)}" "$desired_version"
        else
            report_service_status "$service_id" "active" "unhealthy" "Health check failed: $health_result"
        fi
    else
        report_service_status "$service_id" "active" "unknown" "No health check defined" "$desired_version"
    fi

    output+="\n=== Reconciliation complete ===\n"
    echo -e "$output"
    return 0
}

# report_service_status SERVICE_ID STATUS HEALTH MESSAGE [STATE_VERSION]: the JSON is built by jq, so a
# message with quotes, backslashes or newlines stays valid. Bounded (30 s).
# The log result: "failed" for a failed reconcile, "warning" when the service runs but its health check
# fails, otherwise "success" - also without a health check (health "unknown"), which is no failure.
report_service_status() {
    local service_id="$1"
    local status="$2"
    local health_status="$3"
    local message="$4"
    local state_version="${5:-}"
    local payload

    payload=$(jq -nc --arg status "$status" --arg health "$health_status" --arg message "$message" \
        --arg version "$state_version" '{
            status: $status, healthStatus: $health, message: $message, action: "reconcile",
            result: (if $status == "failed" then "failed" elif $health == "unhealthy" then "warning" else "success" end),
            stateVersion: (if ($version | test("^[0-9]{1,15}$")) then ($version | tonumber) else null end)}') || return 0

    curl -sS --max-time 30 -X POST \
        -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" \
        -d "$payload" \
        "${API_URL}/api/v1/services/${service_id}/nodes/${NODE_ID}/status" >/dev/null 2>&1 || warn Remediation "Failed to report service status"
}

# Removes the agent from this machine (#160) - the same steps as linux-agent/uninstall.sh.
# Runs as a transient systemd unit: outside this service's sandbox (which cannot write
# /etc/systemd/system) and not ended when the service stops. The delay lets this job report
# its result first.
schedule_uninstall() {
    local delay="${1:-10}"
    local node_uuid="${2:-}"
    local confirmation_token="${3:-}"
    [[ "$delay" =~ ^[0-9]+$ ]] && (( delay >= 5 && delay <= 300 )) || delay=10
    [[ "$node_uuid" =~ ^[0-9a-fA-F-]{36}$ && -n "$confirmation_token" ]] || {
        echo "Refusing to uninstall: confirmation data is missing"
        return 1
    }
    if [[ -z "$SCRIPT_DIR" || "$SCRIPT_DIR" == "/" || ! -f "$SCRIPT_DIR/agent.sh" ]]; then
        echo "Refusing to uninstall: unexpected agent directory '$SCRIPT_DIR'"
        return 1
    fi
    local unit="octofleet-agent.service"
    local script payload url
    script=$(mktemp /var/log/octofleet-uninstall.XXXXXXXX) || return 1
    chmod 600 "$script"
    payload=$(jq -cn --arg token "$confirmation_token" '{confirmationToken: $token}')
    url="${API_URL}/api/v1/nodes/${node_uuid}/uninstall/complete"
    {
        printf '%s\n' '#!/usr/bin/env bash' 'set -euo pipefail' 'trap '\''rm -f -- "$0"'\'' EXIT'
        printf 'sleep %q\n' "$delay"
        printf 'systemctl disable --now %q || true\n' "$unit"
        printf 'rm -f -- %q\n' "/etc/systemd/system/$unit"
        printf '%s\n' 'systemctl daemon-reload'
        printf 'rm -rf -- %q\n' "$SCRIPT_DIR"
        printf 'rm -f -- %q %q.*\n' "$LOG_FILE" "$LOG_FILE"
        [[ "$LOG_DIR" == /?*/?* ]] && printf 'rm -rf -- %q\n' "$LOG_DIR"
        [[ -n "$LOGROTATE_FILE" ]] && printf 'grep -qF %q %q 2>/dev/null && rm -f -- %q || true\n' \
            "$LOGROTATE_MARKER" "$LOGROTATE_FILE" "$LOGROTATE_FILE"
        [[ "$NOTIFY_ICON" == /?*.png ]] && printf 'rm -f -- %q\n' "$NOTIFY_ICON"
        printf 'test ! -e %q\n' "$SCRIPT_DIR"
        printf 'curl -fsS --max-time 15 -X POST -H %q -H %q --data-binary %q %q >/dev/null\n' \
            'Content-Type: application/json' "X-API-Key: $API_KEY" "$payload" "$url"
    } > "$script"
    if [[ "$(systemd_mode)" != none ]] && sd_run --quiet --collect \
            --unit "octofleet-agent-uninstall-$(date +%s)" /bin/bash "$script"; then
        echo "Agent uninstall started; the agent will be removed in ${delay} seconds."
        return 0
    fi
    # Without systemd (e.g. a container): nothing outlives a service stop, so run directly
    setsid nohup /bin/bash "$script" >/dev/null 2>&1 &
    echo "Agent uninstall started without systemd-run; the agent will be removed in ${delay} seconds."
}

schedule_restart() {
    # A transient timer runs outside this service, after the job result has been sent.
    if [[ "$(systemd_mode)" == none ]] || ! systemctl cat octofleet-agent.service &>/dev/null; then
        echo "Cannot schedule agent restart: the systemd service is unavailable"
        return 1
    fi
    sd_run --quiet --collect --on-active=30s \
        --unit "octofleet-agent-restart-$(date +%s)-$$" \
        /bin/systemctl restart octofleet-agent.service || return 1
    echo "Agent restart scheduled in 30 seconds"
}

# --- Package updates: patch_scan and patch_install jobs ---
# (no "# ===" section line here: the job tests load everything from schedule_restart to the next one)

# The package manager used for updates: apt, dnf, yum or pacman
# --- systemd helpers (tests load this block) ---
# The service runs sandboxed (ProtectSystem=strict), so system changes (package installs, the reboot
# timer, /etc/logrotate.d, restarting itself) run as transient units through systemd-run. Minimal
# systems (stripped-down vendor and cloud images) have no dbus daemon. As root, systemd-run still starts units
# over systemd's private socket, but --wait fails there ("Failed to connect to bus" on systemd 249):
# it needs the bus to follow the unit. sd_run_wait then polls the unit with systemctl instead.
DBUS_SYSTEM_SOCKET="${DBUS_SYSTEM_SOCKET:-/run/dbus/system_bus_socket}"
SYSTEMD_PRIVATE_SOCKET="${SYSTEMD_PRIVATE_SOCKET:-/run/systemd/private}"

# systemd_mode: "bus" (the D-Bus system bus, or no way to tell), "private" (no system bus, but
# systemd's private socket), "none" (no systemd-run)
systemd_mode() {
    if ! command -v systemd-run &>/dev/null; then
        echo none
    elif [[ -z "${DBUS_SYSTEM_BUS_ADDRESS:-}" && ! -S "$DBUS_SYSTEM_SOCKET" && -S "$SYSTEMD_PRIVATE_SOCKET" ]]; then
        echo private
    else
        echo bus
    fi
}

SYSTEMD_UNREACHABLE="systemd is not reachable: this system has no D-Bus system bus (the dbus service is not installed or not running) and systemd's own socket ($SYSTEMD_PRIVATE_SOCKET) cannot be used either. Install and start dbus (e.g. apt-get install dbus; systemctl enable --now dbus) and run the job again."

# sd_run ARGS...: systemd-run ARGS, over systemd's private socket when there is no system bus.
# A failure to reach systemd at all is explained in one sentence on stdout.
sd_run() {
    local err rc=0
    if [[ "$(systemd_mode)" == private ]]; then
        err=$(DBUS_SYSTEM_BUS_ADDRESS="unix:path=$SYSTEMD_PRIVATE_SOCKET" systemd-run "$@" 2>&1 >/dev/null) || rc=$?
    else
        err=$(systemd-run "$@" 2>&1 >/dev/null) || rc=$?
    fi
    if (( rc != 0 )); then
        if [[ "$err" == *"Failed to connect to bus"* || "$err" == *"Transport endpoint is not connected"* ]]; then
            echo "$SYSTEMD_UNREACHABLE"
        elif [[ -n "$err" ]]; then
            echo "$err"
        fi
    fi
    return "$rc"
}

# sd_run_wait UNIT [systemd-run options...] COMMAND...: runs COMMAND as transient unit UNIT and waits
# for it, like systemd-run --wait --collect; returns COMMAND's exit code. Without a system bus the
# unit keeps its state after exit (RemainAfterExit) and is polled every second, then removed.
sd_run_wait() {
    local unit="$1"; shift
    if [[ "$(systemd_mode)" != private ]]; then
        local rc=0
        systemd-run --quiet --wait --collect --unit "$unit" "$@" || rc=$?
        return "$rc"
    fi
    sd_run --quiet --unit "$unit" -p RemainAfterExit=yes "$@" || return 1
    local state sub status result key value
    while :; do
        state="" sub="" status=0 result=""
        while IFS='=' read -r key value; do
            case "$key" in
                ActiveState) state="$value" ;;
                SubState) sub="$value" ;;
                ExecMainStatus) status="$value" ;;
                Result) result="$value" ;;
            esac
        done < <(systemctl show -p ActiveState -p SubState -p ExecMainStatus -p Result "$unit.service" 2>/dev/null)
        [[ "$state" == activating || ( "$state" == active && "$sub" != exited ) ]] || break
        sleep "${SD_POLL_SECONDS:-1}"
    done
    systemctl stop "$unit.service" &>/dev/null
    systemctl reset-failed "$unit.service" &>/dev/null
    [[ "$status" =~ ^[0-9]+$ ]] || status=1
    (( status == 0 )) && [[ -n "$result" && "$result" != success ]] && status=1
    return "$status"
}
# --- end systemd helpers ---

package_manager() {
    if command -v apt-get &>/dev/null; then echo apt
    elif command -v dnf &>/dev/null; then echo dnf
    elif command -v yum &>/dev/null; then echo yum
    elif command -v pacman &>/dev/null; then echo pacman
    else return 1
    fi
}

# run_package_command LIMIT COMMAND...: run the package manager, stopped after LIMIT seconds (exit 124).
# The agent's service runs with ProtectSystem=strict: /usr, /etc and /var/lib are read-only for it,
# so apt and dnf cannot write their lists or install anything - dnf cannot even read without its
# lock file in /var/cache/dnf. Under systemd (INVOCATION_ID) the command therefore runs in a
# transient unit outside that sandbox, like the restart-agent job; otherwise directly.
# The unit writes its output to a file under /var/log (writable for the service) instead of
# --pipe: with --pipe, systemd 252 (RHEL 9 and derivatives) refused to start the unit from the
# service ("Connection reset by peer"). StandardOutput=file: and StandardError=inherit work from
# systemd 236 on. --wait passes the command's exit code on.
# LC_ALL=C: the agent parses the output (English, whatever the system language).
# NEEDRESTART_MODE=l: needrestart lists services with old libraries instead of restarting them
# (the agent too, in the middle of the job).
run_package_command() {
    local limit="$1"; shift
    if [[ -n "${INVOCATION_ID:-}" && "$(systemd_mode)" != none ]]; then
        local out rc=0
        out=$(mktemp "${PACKAGE_OUTPUT_DIR:-/var/log}/octofleet-packages.XXXXXX") || return 1
        sd_run_wait "octofleet-packages-$(date +%s)-$$" \
            -p "StandardOutput=file:$out" -p StandardError=inherit \
            --setenv=LC_ALL=C --setenv=LANG=C --setenv=DEBIAN_FRONTEND=noninteractive --setenv=NEEDRESTART_MODE=l \
            timeout "$limit" "$@" || rc=$?
        cat "$out" 2>/dev/null
        rm -f "$out"
        return "$rc"
    else
        LC_ALL=C LANG=C DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l timeout "$limit" "$@"
    fi
}

# dnf_reboot_required: "true", "false" or "null" (unknown) for dnf/yum systems. needs-restarting
# comes with yum-utils, which a minimal install lacks; dnf's own plugin (dnf-plugins-core) has
# the same check. Without either: unknown - "dnf needs-restarting" fails without the plugin too,
# and that must not look like a pending reboot. Through run_package_command: dnf needs its cache.
dnf_reboot_required() {
    local rc=0
    if command -v needs-restarting &>/dev/null; then
        run_package_command 120 needs-restarting -r >/dev/null 2>&1 || rc=$?
    elif command -v dnf &>/dev/null && compgen -G "${DNF_PLUGIN_DIR:-/usr/lib/python3*/site-packages/dnf-plugins}/needs_restarting.py" >/dev/null; then
        run_package_command 120 dnf -q needs-restarting -r >/dev/null 2>&1 || rc=$?
    else
        echo null; return
    fi
    case "$rc" in 0) echo false ;; 1) echo true ;; *) echo null ;; esac
}

# dnf_updates PM: the available updates of dnf or yum as a JSON array of {name, package, arch,
# newVersion, installedVersion, repository, security, severity}. name is "name.arch" as
# check-update prints it (and what patch_install takes); package is the name without it. The security
# flag and severity come from the security advisories (updateinfo), matched by name and arch -
# the distributions' errata; repositories without them (e.g. CentOS Stream) give no flags.
dnf_updates() {
    local pm="$1" updates advisories installed
    updates=$(run_package_command 600 "$pm" -q check-update 2>/dev/null | awk '
        /^(Obsoleting|Security:)/ { exit }
        NF == 3 && $1 ~ /\./ { printf "%s\t%s\t%s\n", $1, $2, $3 }')
    [[ -z "$updates" ]] && { echo '[]'; return; }
    # "RLSA-2026:1234 Important/Sec. openssl-1:3.5.1-4.el9_8.x86_64" -> openssl.x86_64 Important
    advisories=$(run_package_command 600 "$pm" -q updateinfo list --security 2>/dev/null | awk '
        NF >= 3 && $2 ~ /\/Sec\.$/ {
            nevra = $3; arch = nevra; sub(/.*\./, "", arch); sub(/\.[^.]*$/, "", nevra)
            sub(/-[^-]*$/, "", nevra); sub(/-[^-]*$/, "", nevra)
            severity = $2; sub(/\/Sec\.$/, "", severity)
            printf "%s.%s\t%s\n", nevra, arch, severity }')
    # The installed version per name.arch, from one rpm query for all names ("[epoch:]version-release"
    # like check-update prints it). Install-only packages (kernel) have several: the highest wins.
    local -a names
    mapfile -t names < <(awk -F'\t' '{ print $1 }' <<< "$updates")
    installed=$(run_package_command 120 rpm -q --qf '%{NAME}.%{ARCH}\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}\n' \
        "${names[@]}" 2>/dev/null | awk -F'\t' 'NF == 2 { v = $2; sub(/^0:/, "", v); print $1 "\t" v }' | sort -t$'\t' -k1,1 -k2,2V)
    jq -Rn --arg advisories "$advisories" --arg installed "$installed" '
        ($advisories | split("\n") | map(select(length > 0) | split("\t") | {key: .[0], value: .[1]})
         | sort_by({"Low": 1, "Moderate": 2, "Important": 3, "Critical": 4}[.value] // 0)
         | from_entries) as $sec
        | ($installed | split("\n") | map(select(length > 0) | split("\t") | {key: .[0], value: .[1]})
           | from_entries) as $inst
        | [inputs | select(length > 0) | split("\t")
           | (.[0] | capture("^(?<package>.+)\\.(?<arch>[^.]+)$") // {package: ., arch: null}) as $na
           | {name: .[0], package: $na.package, arch: $na.arch, newVersion: .[1],
              installedVersion: ($inst[.[0]] // null), repository: .[2], security: ($sec[.[0]] != null),
              severity: ($sec[.[0]] // null)}]' <<< "$updates" 2>/dev/null || echo '[]'
}

# refresh_package_lists LIMIT: download the current package lists, within LIMIT seconds. Prints the
# scan block for the inventory: {status, source, error, duration_seconds} with status succeeded,
# partial (some repositories failed) or failed.
refresh_package_lists() {
    local limit="$1" pm out="" rc=0 status=succeeded error="" start=$SECONDS
    pm=$(package_manager) || pm=""
    case "$pm" in
        apt)
            out=$(run_package_command "$limit" apt-get -q update -o DPkg::Lock::Timeout=120 2>&1) || rc=$?
            # apt-get update exits 0 when single repositories fail; they show as "Err:" / "W: Failed to fetch"
            local problems
            problems=$(grep -E '^(Err:|E:|W: (Failed to fetch|Some index files failed))' <<< "$out" | head -n 5)
            if (( rc != 0 )); then status=failed; error=${problems:-$(tail -n 3 <<< "$out")}
            elif [[ -n "$problems" ]]; then status=partial; error=$problems
            fi
            ;;
        dnf|yum)
            out=$(run_package_command "$limit" "$pm" -q makecache 2>&1) || rc=$?
            (( rc != 0 )) && { status=failed; error=$(tail -n 3 <<< "$out"); }
            ;;
        pacman)
            # checkupdates (pacman-contrib) refreshes a copy of the sync databases (PACMAN_CHECK_DB) and
            # leaves the live ones alone - pacman -Sy without the upgrade would leave a partially
            # upgraded system. Exit 0: updates, 2: none, anything else: failed.
            if ! command -v checkupdates &>/dev/null; then
                status=failed
                error="checkupdates is missing - install pacman-contrib on the node: sudo pacman -S pacman-contrib"
            else
                out=$(run_package_command "$limit" env CHECKUPDATES_DB="$PACMAN_CHECK_DB" checkupdates 2>&1) || rc=$?
                if (( rc != 0 && rc != 2 )); then status=failed; error=$(grep -v -- ' -> ' <<< "$out" | tail -n 3); fi
            fi
            ;;
        *)
            status=failed; error="No supported package manager (apt, dnf, yum, pacman)"
            ;;
    esac
    (( rc == 124 )) && error="Timed out after ${limit} s"
    jq -nc --arg status "$status" --arg source "${pm:-unknown}" --arg error "$error" \
        --argjson duration "$((SECONDS - start))" \
        '{status: $status, source: $source, error: (if $error == "" then null else $error[0:2000] end),
          duration_seconds: $duration}'
}

# patch_scan job: refresh the package lists, then push the inventory with the update list and the
# scan result. A failed refresh still pushes it (the list then comes from the old package lists)
# but fails the job.
run_patch_scan() {
    local limit="$1" status
    PATCH_SCAN_JSON=$(refresh_package_lists "$limit")
    status=$(jq -r '.status' <<< "$PATCH_SCAN_JSON")
    jq -r '"Package lists refreshed with \(.source): \(.status) after \(.duration_seconds) s"
           + (if .error then "\n\(.error)" else "" end)' <<< "$PATCH_SCAN_JSON"
    if push_inventory >/dev/null 2>&1; then
        echo "Inventory with the update list sent"
    else
        echo "Sending the inventory failed"; status=failed
    fi
    PATCH_SCAN_JSON=""
    [[ "$status" != "failed" ]]
}

# pending_update_names PM: the pending updates as the update list names them, one per line (apt: the
# package name; dnf/yum: name.arch). Reads the local package lists, downloads nothing.
pending_update_names() {
    case "$1" in
        apt) LANG=C apt list --upgradable 2>/dev/null | awk -F/ 'NF > 1 && $1 !~ /^Listing/ { print $1 }' ;;
        dnf|yum) dnf_updates "$1" | jq -r '.[].name' 2>/dev/null ;;
        pacman) pacman_updates | jq -r '.[].name' 2>/dev/null ;;
    esac
}

# install_summary PM BEFORE AFTER OUTPUT [NAME...]: what an installation really changed, from the
# pending updates before it (BEFORE) and after the update search that follows it (AFTER), for the
# packages asked for (NAME..., none: all). A package manager can exit 0 without upgrading anything -
# Ubuntu rolls out phased updates to a share of machines at a time and apt holds them back - and the
# job then read "Updates installed". Prints "Installed updates: N of M (names)" and, for the ones
# still pending, "Not installed: K (names)" with apt's reason.
install_summary() {
    local pm="$1" before="$2" after="$3" out="$4" n k reason=""; shift 4
    local -A pending=() left=() wanted=()
    while IFS= read -r n; do [[ -n "$n" ]] && pending[$n]=1; done <<< "$before"
    while IFS= read -r n; do [[ -n "$n" ]] && left[$n]=1; done <<< "$after"
    if (( $# )); then
        # a name asks for the update of that name; on dnf/yum a name without .arch for all its arches
        for n in "$@"; do
            for k in "${!pending[@]}"; do
                [[ "$k" == "$n" || ( "$pm" != apt && "${k%.*}" == "$n" ) ]] && wanted[$k]=1
            done
        done
    else
        for k in "${!pending[@]}"; do wanted[$k]=1; done
    fi
    local -a installed=() still=()
    for k in "${!wanted[@]}"; do
        if [[ -n "${left[$k]:-}" ]]; then still+=("$k"); else installed+=("$k"); fi
    done
    local list
    if (( ${#wanted[@]} == 0 )); then
        echo "Installed updates: 0 of 0 (none of them was pending)"
        return 0
    fi
    list=$(printf '%s\n' "${installed[@]}" | sort | paste -sd, - | sed 's/,/, /g')
    echo "Installed updates: ${#installed[@]} of ${#wanted[@]}${list:+ ($list)}"
    (( ${#still[@]} )) || return 0
    if grep -q "due to phasing:" <<< "$out"; then
        reason="held back by apt: phased updates, which Ubuntu rolls out to a share of machines at a time"
    elif grep -q "kept back" <<< "$out"; then
        reason="kept back by apt"
    fi
    list=$(printf '%s\n' "${still[@]}" | sort | paste -sd, - | sed 's/,/, /g')
    echo "Not installed: ${#still[@]} ($list)${reason:+ - $reason}"
}

# patch_install job: upgrade named packages ({"packages": [...]}) or explicitly all
# ({"all": true}). A package is a name (its newest version) or {"name", "version"} (exactly that
# version, as the update list reported it - bulk installs of approved updates, #271). Reject other payloads: a job with Windows KB IDs must never upgrade every Linux
# package by accident. Prints the end of the package manager's output and whether a reboot is required,
# then searches for updates again and pushes the inventory with that search, so the update list and
# the node's last update search are both current.
run_patch_install() {
    local payload="$1" limit="$2" pm out="" rc=0 pkg version before
    local -a packages=() entries=() names=()
    local selection
    # "packages": names (newest version) or {"name", "version"} objects (exactly that version: a
    # bulk installation of approved updates must not install a newer, not yet approved one)
    selection=$(jq -r '
        if type != "object" then "invalid"
        elif .all == true and (has("packages") | not) then "all"
        elif (.all == null or .all == false) and (.packages | type) == "array"
             and (.packages | length) > 0
             and (.packages | all(.[]; type == "string"
                  or (type == "object" and (.name | type) == "string" and (.version | type) == "string"
                      and (.version | length) > 0)))
             then "selected"
        else "invalid" end' <<< "$payload" 2>/dev/null) || selection=invalid
    if [[ "$selection" == "invalid" ]]; then
        echo 'Invalid patch_install payload: specify {"all":true} or a nonempty array of names or {"name","version"} in "packages"'
        return 1
    fi
    if [[ "$selection" == "selected" ]]; then
        mapfile -t entries < <(jq -r '.packages[] | if type == "string" then [., ""] else [.name, .version] end | @tsv' <<< "$payload")
    fi
    for pkg in "${entries[@]}"; do
        version="${pkg#*$'\t'}"; pkg="${pkg%%$'\t'*}"
        [[ "$pkg" =~ ^[A-Za-z0-9][A-Za-z0-9+._:@-]*$ ]] || { echo "Invalid package name: $pkg"; return 1; }
        [[ -z "$version" || "$version" =~ ^[A-Za-z0-9][A-Za-z0-9+.:~_-]*$ ]] || { echo "Invalid version for $pkg: $version"; return 1; }
        packages+=("$pkg"$'\t'"$version")
        names+=("$pkg")
    done
    pm=$(package_manager) || { echo "No supported package manager (apt, dnf, yum)"; return 1; }
    # What was pending before, to report what the installation really changed
    before=$(pending_update_names "$pm")
    # The package manager's notation: apt name=version; dnf/yum name-[epoch:]version-release.arch
    # (the name from the update list is name.arch)
    local i
    for i in "${!packages[@]}"; do
        pkg="${packages[$i]%%$'\t'*}"; version="${packages[$i]#*$'\t'}"
        if [[ -z "$version" ]]; then packages[$i]="$pkg"
        elif [[ "$pm" == "apt" ]]; then packages[$i]="$pkg=$version"
        elif [[ "$pkg" == *.* ]]; then packages[$i]="${pkg%.*}-$version.${pkg##*.}"
        else packages[$i]="$pkg-$version"
        fi
    done
    case "$pm" in
        apt)
            local -a options=(-q -y -o DPkg::Lock::Timeout=120
                -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)
            if (( ${#packages[@]} )); then
                out=$(run_package_command "$limit" \
                    apt-get "${options[@]}" install --only-upgrade "${packages[@]}" 2>&1) || rc=$?
            else
                out=$(run_package_command "$limit" \
                    apt-get "${options[@]}" --with-new-pkgs upgrade 2>&1) || rc=$?
            fi
            ;;
        dnf|yum)
            out=$(run_package_command "$limit" "$pm" -y upgrade "${packages[@]}" 2>&1) || rc=$?
            ;;
        pacman)
            # Arch supports no partial upgrades: always the whole system (pacman -Syu)
            if (( ${#packages[@]} )); then
                echo "pacman installs all updates at once (pacman -Syu): Arch does not support upgrading single packages"
                return 1
            fi
            out=$(run_package_command "$limit" pacman -Syu --noconfirm 2>&1) || rc=$?
            ;;
        *)
            echo "Installing updates is not supported with $pm"; return 1
            ;;
    esac
    tail -n 60 <<< "$out"
    (( rc == 124 )) && echo "Timed out after ${limit} s"
    local flag="${REBOOT_REQUIRED_FILE:-/var/run/reboot-required}" reboot_needed=false
    if [[ -e "$flag" ]]; then
        reboot_needed=true
        echo "Reboot required: yes$( [[ -r "$flag.pkgs" ]] && printf ' (%s)' "$(sort -u "$flag.pkgs" | paste -sd, -)")"
    elif [[ "$pm" == "pacman" && "$(pacman_reboot_required)" == "true" ]]; then
        reboot_needed=true
        echo "Reboot required: yes (the kernel was updated)"
    elif [[ "$pm" == "dnf" || "$pm" == "yum" ]] && [[ "$(dnf_reboot_required)" == "true" ]]; then
        reboot_needed=true
        echo "Reboot required: yes"
    else
        echo "Reboot required: no"
    fi
    PATCH_SCAN_JSON=$(refresh_package_lists 600)
    jq -r '"Update search afterwards: \(.status)" + (if .error then " (\(.error))" else "" end)' <<< "$PATCH_SCAN_JSON"
    install_summary "$pm" "$before" "$(pending_update_names "$pm")" "$out" "${names[@]}"
    push_inventory >/dev/null 2>&1 || echo "Sending the inventory failed"
    PATCH_SCAN_JSON=""
    # The reboot comes last (at the earliest in a minute), after the result and the inventory
    if [[ "$reboot_needed" == true ]]; then
        schedule_system_reboot "$(jq -r '.reboot_policy // "no_reboot"' <<< "$payload" 2>/dev/null)" \
            "$(jq -r '.reboot_schedule_time // empty' <<< "$payload" 2>/dev/null)" "$payload" || echo "Scheduling the reboot failed"
    fi
    return "$rc"
}

# ----------------------------------------------------------------------------------------------------
# Package jobs: install_package, update_package and uninstall_package with repository packages.
# Payload: {"source": "repository", "packageNames": ["tree", "htop"], "allowDependents": false}.
# One job runs one package-manager call for all its names (plus the checks around it), each call
# through run_package_command (outside the service's sandbox) and within what is left of the job's
# time limit. Software library installers (packageId/versionId) are Windows installers: refused.
# ----------------------------------------------------------------------------------------------------

# The most names one package job takes (the server allows no more either)
PACKAGE_JOB_MAX_NAMES=50

# Packages a removal job never removes, not even with "allowDependents": what the agent itself runs on
# (bash, coreutils, curl - curl-minimal on RHEL 9 and derivatives -, jq, bc, grep, sed, awk, findutils,
# procps, util-linux, systemd), the package managers (apt, dpkg, dnf, yum, rpm, pacman) and the C library.
# A removal is refused when it names one of them (installed or not) or when its dry run lists one as a
# package that depends on a named one (removing libcurl4 would take curl with it). Also refused: what the package manager itself marks - apt's Essential packages (the dry
# run's "essential packages will be removed" warning; apt's Protected packages fail the dry run), dnf's
# protected_packages (the dry run fails) and pacman's HoldPkg (pacman.conf).
PACKAGE_JOB_REFUSED="bash coreutils curl curl-minimal jq bc grep sed gawk mawk findutils procps procps-ng util-linux systemd systemd-sysv apt dpkg dnf yum rpm pacman libc6 glibc"

# package_job_names PAYLOAD: the payload's package names, one per line (each once). Fails with the
# reason on stdout for another source than "repository", an empty or missing list, more than
# PACKAGE_JOB_MAX_NAMES names, or any name that is not a plain package name - before anything runs.
package_job_names() {
    local payload="$1" source kind name
    local -a names=() bad=()
    source=$(jq -r 'if type == "object" then (.source // "" | tostring) else "" end' <<< "$payload" 2>/dev/null)
    if [[ "$source" != repository ]]; then
        echo "Refused: software library installers are Windows only. On Linux a package job installs, updates or removes repository packages: {\"source\": \"repository\", \"packageNames\": [...]}"
        return 1
    fi
    kind=$(jq -r '.packageNames | if . == null then "empty"
        elif type != "array" then "invalid"
        elif length == 0 then "empty"
        elif all(.[]; type == "string") then "ok" else "invalid" end' <<< "$payload" 2>/dev/null) || kind=invalid
    case "$kind" in
        empty) echo "Refused: no package names (packageNames needs at least one name)"; return 1 ;;
        ok) ;;
        *) echo "Refused: packageNames must be a list of package names"; return 1 ;;
    esac
    mapfile -t names < <(jq -r '.packageNames[]' <<< "$payload" | awk '!seen[$0]++')
    if (( ${#names[@]} > PACKAGE_JOB_MAX_NAMES )); then
        echo "Refused: ${#names[@]} package names, at most $PACKAGE_JOB_MAX_NAMES per job"
        return 1
    fi
    for name in "${names[@]}"; do
        valid_package_name "$name" || bad+=("$(printf '%q' "${name:0:80}")")
    done
    if (( ${#bad[@]} )); then
        echo "Refused: not a plain package name: ${bad[*]} (nothing was run)"
        return 1
    fi
    printf '%s\n' "${names[@]}"
}

# package_versions PM PACKAGE...: "name<TAB>version" of the installed ones of PACKAGE..., from the
# package database (rpm through run_package_command, as in installed_packages)
package_versions() {
    local pm="$1"; shift
    (( $# )) || return 0
    case "$pm" in
        apt)
            timeout 60 dpkg-query -W -f='${Package}\t${Version}\t${Status}\n' "$@" 2>/dev/null \
                | awk -F'\t' '$3 == "install ok installed" { print $1 "\t" $2 }'
            ;;
        dnf|yum)
            run_package_command 120 rpm -q --qf '%{NAME}\t%{EPOCHNUM}:%{VERSION}-%{RELEASE}.%{ARCH}\n' "$@" 2>/dev/null \
                | grep -v ' '
            ;;
        pacman)
            timeout 60 pacman -Q "$@" 2>/dev/null | awk 'NF == 2 { print $1 "\t" $2 }'
            ;;
    esac
    return 0
}

# package_job_left DEADLINE: the seconds left until DEADLINE ($SECONDS), at least 1
package_job_left() {
    local left=$(( $1 - SECONDS ))
    (( left > 0 )) || left=1
    echo "$left"
}

# package_job_dry_run PM PACKAGE...: what removing PACKAGE... would remove, as the package manager's
# dry run says, one name per line; "ESSENTIAL<TAB>names" when apt would remove an Essential package.
# Fails with the package manager's message when the dry run fails (dnf: protected packages, apt:
# Protected packages or broken dependencies). Within LIMIT seconds.
package_job_dry_run() {
    local pm="$1" limit="$2" out rc=0; shift 2
    case "$pm" in
        apt)
            out=$(run_package_command "$limit" apt-get -s -o DPkg::Lock::Timeout=60 remove "$@" 2>&1) || rc=$?
            (( rc == 0 )) || { tail -n 15 <<< "$out"; return "$rc"; }
            awk '$1 == "Remv" { sub(/:.*/, "", $2); print $2 }' <<< "$out"
            # apt lists the Essential ones under its warning, indented, up to the next unindented line
            awk '/essential packages will be removed/ { e = 1; next }
                 e && /^This should NOT/ { next }
                 e && /^  / { for (i = 1; i <= NF; i++) names = names (names ? " " : "") $i; next }
                 e { e = 0 }
                 END { if (names) print "ESSENTIAL\t" names }' <<< "$out"
            ;;
        dnf|yum)
            # --assumeno: resolve and print the transaction, then abort (exit 1). No unused dependencies:
            # like apt-get remove and pacman -R, a removal takes the named packages and what depends on them.
            out=$(run_package_command "$limit" "$pm" remove --assumeno \
                --setopt=clean_requirements_on_remove=False "$@" 2>&1) || rc=$?
            if (( rc == 124 )) || ! grep -qE 'Operation aborted|Exiting on user command|Nothing to do' <<< "$out"; then
                tail -n 15 <<< "$out"
                return $(( rc ? rc : 1 ))
            fi
            # The table's rows under "Removing..." up to "Transaction Summary": the first column is the
            # name; a long name stands alone and its row continues on the next line (starting with the arch)
            awk '/^Removing/ { t = 1; next } /^Transaction Summary/ { t = 0 }
                 t && /^ / && $1 !~ /^(x86_64|noarch|i686|i386|aarch64|ppc64le|s390x|armv7hl)$/ { print $1 }' <<< "$out"
            ;;
        pacman)
            # -Rc: with the packages that depend on them (plain -R fails then) - to list them
            out=$(run_package_command "$limit" pacman -Rc --print --print-format '%n' "$@" 2>&1) || rc=$?
            (( rc == 0 )) || { tail -n 15 <<< "$out"; return "$rc"; }
            grep -E '^[A-Za-z0-9.+_:@-]+$' <<< "$out"
            ;;
    esac
}

# pacman_hold_packages: pacman.conf's HoldPkg (pacman asks before removing them; refused here)
pacman_hold_packages() {
    awk -F= '/^[[:space:]]*HoldPkg[[:space:]]*=/ { print $2 }' "${PACMAN_CONF:-/etc/pacman.conf}" 2>/dev/null | tr -s ' \t' '\n' | grep -v '^$'
}

# package_base_name NAME: NAME without an architecture suffix (apt name:arch, rpm name.arch with a known
# arch); anything else unchanged (python3.11 stays python3.11)
package_base_name() {
    local name="${1%%:*}"
    if [[ "$name" =~ ^(.+)\.(x86_64|noarch|i686|i386|aarch64|ppc64le|s390x|armv7hl)$ ]]; then
        name="${BASH_REMATCH[1]}"
    fi
    echo "$name"
}

# package_job_list NAME...: "a, b, c"
package_job_list() {
    local IFS=$'\n'
    printf '%s' "$*" | paste -sd, - | sed 's/,/, /g'
}

# run_package_job ACTION PAYLOAD LIMIT: the install_package (ACTION install), update_package (update)
# and uninstall_package (uninstall) jobs. LIMIT: the job's time limit in seconds, for all calls together.
# install: the names not installed yet; update: the installed ones, to the newest version the package
#   lists offer (apt: refreshed first) - a name that is not installed is reported, not installed;
# uninstall: remove (not purge) the installed ones after a dry run: refused when it would remove more
#   than the named packages (unless allowDependents), a package of PACKAGE_JOB_REFUSED, HoldPkg or one
#   the package manager marks essential/protected.
# Prints the package manager's output (the end) and then one line per name; exit 124 when the time limit
# stopped a call.
run_package_job() {
    local action="$1" payload="$2" limit="$3" pm list name rc=0 out="" deadline=$(( SECONDS + $3 ))
    local -a names=() present=() absent=()
    local -A have=()
    list=$(package_job_names "$payload") || { echo "$list"; return 1; }
    mapfile -t names <<< "$list"
    pm=$(package_manager) || { echo "No supported package manager (apt, dnf, yum, pacman)"; return 1; }
    while IFS= read -r name; do [[ -n "$name" ]] && have[$name]=1; done < <(installed_packages "$pm" "${names[@]}")
    for name in "${names[@]}"; do
        if [[ -n "${have[$name]:-}" ]]; then present+=("$name"); else absent+=("$name"); fi
    done
    local -a apt_options=(-q -y -o DPkg::Lock::Timeout=120
        -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

    case "$action" in
        install)
            if (( ${#absent[@]} )); then
                info Jobs "Installing packages ($pm): ${absent[*]}"
                case "$pm" in
                    apt)
                        # current package lists first: a package added or updated since the last refresh
                        # would otherwise not be found (404)
                        out=$(run_package_command "$(package_job_left "$deadline")" apt-get -q update -o DPkg::Lock::Timeout=120 2>&1) \
                            || out+=$'\n'"Refreshing the package lists failed; installing from the current ones"
                        out+=$'\n'$(run_package_command "$(package_job_left "$deadline")" apt-get "${apt_options[@]}" install "${absent[@]}" 2>&1) || rc=$?
                        ;;
                    dnf|yum)
                        out=$(run_package_command "$(package_job_left "$deadline")" "$pm" -y install "${absent[@]}" 2>&1) || rc=$?
                        ;;
                    pacman)
                        # from the sync databases as they are (no -y: a fresh database with an old system is a
                        # partial upgrade); --needed skips what is installed
                        out=$(run_package_command "$(package_job_left "$deadline")" pacman -S --noconfirm --needed "${absent[@]}" 2>&1) || rc=$?
                        ;;
                esac
                tail -n 40 <<< "$out"
                have=()
                while IFS= read -r name; do [[ -n "$name" ]] && have[$name]=1; done < <(installed_packages "$pm" "${absent[@]}")
            fi
            local -a done_now=() failed=()
            for name in "${absent[@]}"; do
                if [[ -n "${have[$name]:-}" ]]; then done_now+=("$name"); else failed+=("$name"); fi
            done
            (( ${#present[@]} )) && echo "Already installed: $(package_job_list "${present[@]}")"
            (( ${#done_now[@]} )) && echo "Installed: $(package_job_list "${done_now[@]}")"
            if (( ${#failed[@]} )); then
                echo "Not installed: $(package_job_list "${failed[@]}")"
                (( rc )) || rc=1
            fi
            ;;
        update)
            local -A before=() after=()
            local line
            if (( ${#present[@]} )); then
                while IFS=$'\t' read -r name line; do [[ -n "$name" ]] && before[$name]+="${before[$name]:+, }$line"; done \
                    < <(package_versions "$pm" "${present[@]}")
                info Jobs "Updating packages ($pm): ${present[*]}"
                case "$pm" in
                    apt)
                        out=$(run_package_command "$(package_job_left "$deadline")" apt-get -q update -o DPkg::Lock::Timeout=120 2>&1) \
                            || out+=$'\n'"Refreshing the package lists failed; updating from the current ones"
                        out+=$'\n'$(run_package_command "$(package_job_left "$deadline")" apt-get "${apt_options[@]}" install --only-upgrade "${present[@]}" 2>&1) || rc=$?
                        ;;
                    dnf|yum)
                        out=$(run_package_command "$(package_job_left "$deadline")" "$pm" -y upgrade "${present[@]}" 2>&1) || rc=$?
                        ;;
                    pacman)
                        # pacman -S NAMES without -y: the named packages to the version in the sync databases
                        # as they are, from the last full upgrade (pacman -Syu, the patch install). Refreshing
                        # them (-Sy) and upgrading single packages against an older rest of the system is a
                        # partial upgrade, which Arch does not support (libraries out of step). So this brings
                        # a package that is behind the local database up to it; newer versions come with the
                        # patch install (pacman -Syu). --needed: a package that is current is not reinstalled.
                        out=$(run_package_command "$(package_job_left "$deadline")" pacman -S --noconfirm --needed "${present[@]}" 2>&1) || rc=$?
                        ;;
                esac
                tail -n 40 <<< "$out"
                while IFS=$'\t' read -r name line; do [[ -n "$name" ]] && after[$name]+="${after[$name]:+, }$line"; done \
                    < <(package_versions "$pm" "${present[@]}")
                for name in "${present[@]}"; do
                    if [[ -z "${after[$name]:-}" ]]; then
                        echo "Not installed after the update: $name"; (( rc )) || rc=1
                    elif [[ "${before[$name]:-}" != "${after[$name]}" ]]; then
                        echo "Updated: $name ${before[$name]:-?} -> ${after[$name]}"
                    else
                        echo "Already up to date: $name ${after[$name]}"
                    fi
                done
            fi
            (( ${#absent[@]} )) && echo "Not installed, not updated: $(package_job_list "${absent[@]}")"
            ;;
        uninstall)
            local allow never=" $PACKAGE_JOB_REFUSED " hold dry bare
            local -a blocked=()
            allow=$(jq -r 'if .allowDependents == true then "yes" else "no" end' <<< "$payload" 2>/dev/null)
            if [[ "$pm" == pacman ]]; then
                hold=$(pacman_hold_packages | tr '\n' ' ')
                never+="$hold "
            fi
            # a refused name is refused whether it is installed or not, before any dry run
            for name in "${names[@]}"; do
                bare=$(package_base_name "$name")
                [[ "$never" == *" $bare "* && " ${blocked[*]} " != *" $bare "* ]] && blocked+=("$bare")
            done
            if (( ${#blocked[@]} )); then
                echo "Refused: $(package_job_list "${blocked[@]}") - the agent never removes these packages (the agent needs them, or the package manager holds or protects them) - nothing was removed"
                return 1
            fi
            (( ${#absent[@]} )) && echo "Not installed: $(package_job_list "${absent[@]}")"
            if (( ${#present[@]} == 0 )); then
                echo "Nothing to remove"
                return 0
            fi
            # the dry run: what this removal would take with it
            local drc=0
            dry=$(package_job_dry_run "$pm" "$(package_job_left "$deadline")" "${present[@]}") || drc=$?
            if (( drc )); then
                echo "$dry"
                if (( drc == 124 )); then echo "Dry run stopped by the job time limit"; return 124; fi
                echo "Refused: the package manager's dry run of the removal failed (protected or essential packages, or broken dependencies) - nothing was removed"
                return 1
            fi
            local essential
            essential=$(awk -F'\t' '$1 == "ESSENTIAL" { print $2 }' <<< "$dry")
            if [[ -n "$essential" ]]; then
                echo "Refused: apt marks these packages as essential: $essential - nothing was removed"
                return 1
            fi
            local -a removes=() extra=()
            local -A named=()
            for name in "${present[@]}"; do named[$name]=1; named[$(package_base_name "$name")]=1; done
            mapfile -t removes < <(grep -v $'^ESSENTIAL\t' <<< "$dry" | grep -v '^$' | awk '!seen[$0]++')
            # a package that depends on a named one: refused the same way
            for name in "${removes[@]}"; do
                bare=$(package_base_name "$name")
                [[ "$never" == *" $bare "* && " ${blocked[*]} " != *" $bare "* ]] && blocked+=("$bare")
            done
            for name in "${removes[@]}"; do
                [[ -n "${named[$name]:-}" ]] || extra+=("$name")
            done
            if (( ${#blocked[@]} )); then
                echo "Refused: this removal would also remove $(package_job_list "${blocked[@]}"), which the agent never removes (the agent needs them, or the package manager holds or protects them) - nothing was removed"
                return 1
            fi
            if (( ${#extra[@]} )) && [[ "$allow" != yes ]]; then
                echo "Refused: removing $(package_job_list "${present[@]}") would also remove ${#extra[@]} package(s) that depend on them: $(package_job_list "${extra[@]}") - nothing was removed. Allow removing dependent packages (allowDependents) to remove them too."
                return 1
            fi
            info Jobs "Removing packages ($pm): ${present[*]}${extra[*]:+ (and dependents: ${extra[*]})}"
            case "$pm" in
                apt)
                    out=$(run_package_command "$(package_job_left "$deadline")" apt-get "${apt_options[@]}" remove "${present[@]}" 2>&1) || rc=$?
                    ;;
                dnf|yum)
                    out=$(run_package_command "$(package_job_left "$deadline")" "$pm" -y remove \
                        --setopt=clean_requirements_on_remove=False "${present[@]}" 2>&1) || rc=$?
                    ;;
                pacman)
                    # -R alone refuses to break a dependency; -Rc removes the dependents too
                    local -a mode=(-R)
                    (( ${#extra[@]} )) && mode=(-Rc)
                    out=$(run_package_command "$(package_job_left "$deadline")" pacman "${mode[@]}" --noconfirm "${present[@]}" 2>&1) || rc=$?
                    ;;
            esac
            tail -n 40 <<< "$out"
            have=()
            while IFS= read -r name; do [[ -n "$name" ]] && have[$name]=1; done < <(installed_packages "$pm" "${present[@]}")
            local -a gone=() still=()
            for name in "${present[@]}"; do
                if [[ -n "${have[$name]:-}" ]]; then still+=("$name"); else gone+=("$name"); fi
            done
            (( ${#gone[@]} )) && echo "Removed: $(package_job_list "${gone[@]}")"
            (( ${#extra[@]} )) && echo "Also removed (they depend on them): $(package_job_list "${extra[@]}")"
            if (( ${#still[@]} )); then
                echo "Still installed: $(package_job_list "${still[@]}")"
                (( rc )) || rc=1
            fi
            ;;
        *)
            echo "Unknown package action: $action"; return 1
            ;;
    esac
    return "$rc"
}

# schedule_system_reboot POLICY TIME: reboot after updates that need it. force: in one minute;
# schedule: at TIME (ISO 8601 with offset; a past time means one minute); anything else: no reboot.
# Under systemd a transient timer runs `systemctl reboot` (outside the service's sandbox, like
# restart-agent); otherwise shutdown -r.
# schedule_system_reboot POLICY AT [PAYLOAD]: the reboot after an installation (force: in a minute,
# schedule: at AT). With the server's notification policy in PAYLOAD the agent plans the restart and
# shows the restart notice (restart_plan_from_job); else a transient timer (or shutdown -r).
schedule_system_reboot() {
    local policy="$1" at="$2" payload="${3:-}" when="" now unit="octofleet-reboot-$(date +%s)-$$"
    case "$policy" in
        force) ;;
        schedule)
            when=$(date -u -d "$at" '+%Y-%m-%d %H:%M:%S' 2>/dev/null) || { echo "Reboot: invalid time '$at'"; return 1; }
            now=$(date +%s)
            (( $(date -u -d "$when UTC" +%s) > now + 60 )) || when=""
            ;;
        *) echo "Reboot: not requested (no_reboot)"; return 0 ;;
    esac
    if [[ -n "$payload" ]] && jq -e '.notifications | type == "object"' <<< "$payload" &>/dev/null; then
        local target; target=$(date +%s)
        [[ -n "$when" ]] && target=$(date -u -d "$when UTC" +%s)
        restart_plan_from_job "${RN_JOB_ID:-}" "$target" "$payload" updates && return 0
        echo "The restart plan could not be saved: a timer restarts the machine instead"
    fi
    if [[ -n "${INVOCATION_ID:-}" && "$(systemd_mode)" != none ]]; then
        if [[ -n "$when" ]]; then
            sd_run --quiet --collect --unit "$unit" --on-calendar="$when UTC" /bin/systemctl reboot || return 1
            echo "Reboot scheduled for $when UTC"
        else
            sd_run --quiet --collect --unit "$unit" --on-active=60s /bin/systemctl reboot || return 1
            echo "Reboot in one minute"
        fi
    else
        local minutes=1
        [[ -n "$when" ]] && minutes=$(( ($(date -u -d "$when UTC" +%s) - $(date +%s) + 59) / 60 ))
        shutdown -r +"$minutes" "Octofleet: reboot after updates" >/dev/null 2>&1 || {
            echo "Reboot could not be scheduled: shutdown failed (it needs systemd-logind over D-Bus)"; return 1; }
        echo "Reboot in $minutes min"
    fi
}

# Logged-on users for the console's reboot dialog: LOGGED_ON_USERS holds JSON ([{user, session,
# since}]) or "null" when the agent cannot tell. logind first (it also knows sessions utmp does not
# list), else who. Read at most every LOGGED_ON_INTERVAL seconds; the live push runs every few.
LOGGED_ON_INTERVAL=${LOGGED_ON_INTERVAL:-30}
LOGGED_ON_USERS="null"
LOGGED_ON_AT=0
refresh_logged_on_users() {
    local now; now=$(date +%s)
    (( now - LOGGED_ON_AT >= LOGGED_ON_INTERVAL )) || return 0
    LOGGED_ON_USERS=$(logged_on_users_now)
    LOGGED_ON_AT=$now
}

logged_on_users_now() {
    local out users
    # systemd's manager sessions (user@.service) and background sessions are not people at a terminal
    if command -v loginctl &>/dev/null && out=$(LC_ALL=C timeout 5 loginctl list-sessions -o json 2>/dev/null) \
            && jq -e 'type == "array"' >/dev/null 2>&1 <<< "$out"; then
        users=$(jq -c '[.[] | select((.class // "user") | test("^user"))
                | {user: ((.user // "") | tostring), uid: ((.uid // "") | tostring)}
                | .user = (if .user == "" then .uid else .user end) | select(.user != "") | .user] | unique' <<< "$out" 2>/dev/null) || users="[]"
        [[ "$users" =~ \"[0-9]+\" ]] || users="[]"
        jq -c --argjson names "$(logged_on_user_names "$users")" \
              '[.[] | select((.class // "user") | test("^user"))
                | {user: ((.user // "") | tostring), uid: ((.uid // "") | tostring), session: (.tty // .seat // (.session | tostring))}
                | .user = (if .user == "" then .uid else .user end) | select(.user != "")
                | {user: ($names[.user] // .user), session, since: null}]
               | unique_by([.user, .session])' <<< "$out" 2>/dev/null && return
    fi
    if command -v who &>/dev/null; then
        LC_ALL=C timeout 5 who 2>/dev/null | jq -Rsc 'split("\n") | map(select(length > 0) | split(" ") | map(select(length > 0))
            | {user: .[0], session: .[1], since: (((.[2] // "") + " " + (.[3] // "")) | ltrimstr(" ") | rtrimstr(" "))})' 2>/dev/null && return
    fi
    echo null
}

# logged_on_user_names USERS_JSON: {"1000": "anna"} for the entries of USERS_JSON (["1000", "bob"]) that are a UID
# (loginctl prints the UID when it cannot tell the name): the passwd entry, else logind's name for that user; a UID
# that resolves to nothing stays a UID
logged_on_user_names() {
    local uid name map="{}"
    while IFS= read -r uid; do
        [[ "$uid" =~ ^[0-9]{1,10}$ ]] || continue
        name=$(getent passwd "$uid" 2>/dev/null | cut -d: -f1)
        [[ -n "$name" ]] || name=$(LC_ALL=C timeout 5 loginctl show-user "$uid" -p Name --value 2>/dev/null)
        [[ -n "$name" && ! "$name" =~ ^[0-9]+$ ]] || continue
        map=$(jq -c --arg u "$uid" --arg n "$name" '.[$u] = $n' <<< "$map")
    done < <(jq -r '.[]' <<< "${1:-[]}" 2>/dev/null)
    printf '%s' "$map"
}

# run_reboot PAYLOAD: the console's `reboot` job. {"action": "reboot", "at": UTC ISO time, "message"}
# restarts the machine at that time (at the earliest in a minute, so the result reaches the server
# first). With the server's notification policy in the payload (`notifications`) the agent plans the
# restart itself and shows the restart notice (restart_plan_from_job: postpone, deadline, final
# countdown); without one (an older server) shutdown -r +N, which warns logged-on users with the message
# and can be withdrawn. {"action": "cancel"} withdraws either (and a reboot an update installation
# scheduled). Under systemd shutdown runs through a transient unit, outside the service's sandbox, like
# restart-agent.
run_reboot() {
    local payload="$1" action at message minutes target now
    action=$(jq -r '.action // "reboot"' <<< "$payload" 2>/dev/null)
    local shutdown_bin; shutdown_bin=$(command -v shutdown) || { echo "shutdown not found"; return 1; }
    # No D-Bus system bus (minimal images): shutdown -r needs systemd-logind over the bus, and
    # systemd-run --wait fails ("Failed to connect to bus"). As root, systemd-run still starts a
    # timer over systemd's private socket, and systemctl works there too.
    local no_bus=0
    [[ -n "${INVOCATION_ID:-}" && ! -S "${DBUS_SYSTEM_SOCKET:-/run/dbus/system_bus_socket}" \
        && -S "${SYSTEMD_PRIVATE_SOCKET:-/run/systemd/private}" ]] && command -v systemd-run &>/dev/null && no_bus=1
    if [[ "$action" == cancel ]]; then
        local rc=0 plan_line=""
        # the planned restart (the restart notice), or the kept plan this agent dropped when it started
        plan_line=$(restart_cancel_plan "$(jq -r '.requested_by // empty | strings' <<< "$payload" 2>/dev/null | tr -d '[:cntrl:]' | cut -c1-100)") || plan_line=""
        if (( no_bus )); then
            systemctl stop 'octofleet-reboot-*.timer' 2>/dev/null || rc=1
        elif [[ -n "${INVOCATION_ID:-}" ]] && command -v systemd-run &>/dev/null; then
            systemd-run --quiet --collect --wait --unit "octofleet-reboot-cancel-$(date +%s)-$$" /bin/sh -c \
                "systemctl stop 'octofleet-reboot-*.timer' 2>/dev/null; $shutdown_bin -c 'Octofleet: the reboot was cancelled' 2>/dev/null; exit 0" || rc=1
        else
            "$shutdown_bin" -c "Octofleet: the reboot was cancelled" 2>/dev/null || rc=1
        fi
        if [[ -n "$plan_line" ]]; then
            echo "$plan_line"
            return 0
        fi
        (( rc == 0 )) && echo "Reboot cancelled" || echo "Cancelling the reboot failed"
        return "$rc"
    fi
    [[ "$action" == reboot ]] || { echo "Unknown reboot action: $action"; return 1; }
    at=$(jq -r '.at // empty' <<< "$payload" 2>/dev/null)
    message=$(jq -j '.message // empty' <<< "$payload" 2>/dev/null | tr '\000-\037' ' ' | tr -s ' ' | cut -c1-200)
    [[ -n "$message" ]] || message="Octofleet: this machine restarts"
    now=$(date +%s)
    target=$now
    if [[ -n "$at" ]]; then
        target=$(date -u -d "$at" +%s 2>/dev/null) || { echo "Reboot: invalid time '$at'"; return 1; }
    fi
    minutes=$(( (target - now + 59) / 60 ))
    (( minutes >= 1 )) || minutes=1
    refresh_logged_on_users
    if [[ "$LOGGED_ON_USERS" != null && "$LOGGED_ON_USERS" != "[]" ]]; then
        echo "Logged-on users: $(jq -r 'map(.user + (if .session then " (" + .session + ")" else "" end)) | join(", ")' <<< "$LOGGED_ON_USERS" 2>/dev/null)"
    fi
    if jq -e '.notifications | type == "object"' <<< "$payload" &>/dev/null; then
        # the agent keeps the time and shows the restart notice; a reboot timer an installation scheduled
        # is replaced by this plan
        systemctl stop 'octofleet-reboot-*.timer' &>/dev/null
        restart_plan_from_job "${RN_JOB_ID:-}" "$(( now + minutes * 60 ))" "$payload" job \
            "$(jq -j '.message // empty' <<< "$payload" 2>/dev/null)" && return 0
        echo "The restart plan could not be saved: shutdown -r is used instead"
    fi
    if (( no_bus )); then
        # a timer runs systemctl reboot (cancel stops it); logged-on users get no shutdown message
        systemd-run --quiet --collect --unit "octofleet-reboot-$(date +%s)-$$" --on-active="${minutes}min" \
            /bin/systemctl reboot || { echo "Scheduling the reboot failed"; return 1; }
        echo "No D-Bus system bus: the reboot runs from a systemd timer, logged-on users are not warned"
    elif [[ -n "${INVOCATION_ID:-}" ]] && command -v systemd-run &>/dev/null; then
        systemd-run --quiet --collect --wait --unit "octofleet-reboot-$(date +%s)-$$" \
            "$shutdown_bin" -r "+$minutes" "$message" || { echo "Scheduling the reboot failed"; return 1; }
    else
        "$shutdown_bin" -r "+$minutes" "$message" >/dev/null 2>&1 || { echo "Scheduling the reboot failed"; return 1; }
    fi
    echo "Reboot scheduled for $(date -u -d "@$(( now + minutes * 60 ))" '+%Y-%m-%d %H:%M UTC') (in $minutes min)"
}

# ----------------------------------------------------------------------------------------------------
# Restart notice: the restart plan and the notification on the desktop (like the Windows restart toast)
# ----------------------------------------------------------------------------------------------------
# A reboot job or an update installation that needs a restart, sent with the server's notification policy
# (`notifications` in the payload: device notifications), becomes a restart plan the agent keeps itself -
# the same rules and reports as the Windows agent (RestartPlan, DeadlinePlanner, RestartCoordinator):
# - the deadline (`deadline_hours` after the first planned time, by `deadline_mode`: at the deadline or in the
#   first of the node's maintenance windows after it; Linux has no active hours, so "outside active hours" restarts
#   at the deadline); nothing the user does moves the restart past it;
# - postpone (the policy's steps, as buttons, only while postpones are left and the step ends before the
#   deadline), "Restart now", "Restart later myself" (the planned time is dropped, the restart happens at the
#   deadline); a reminder 60 min before and the final countdown (default 15 min) that cannot be dismissed;
# - a PC that was not running at the restart time (suspended): the grace period after a long absence at the
#   deadline, else as soon as it is back - never without the full final countdown first;
# - the plan file (RESTART_PLAN_FILE, root only) survives an agent restart: a boot since then reports
#   `restarted`, else the server is asked whether the plan is still current (GET /api/v1/agent/restart/{node});
# - the restart is forced at its time (`systemctl reboot --check-inhibitors=no`: inhibitors of applications do
#   not hold it off), else `shutdown -r now`; a refused restart is reported `failed` and not tried again;
# - reports: planned, postponed, cancelled, restarted, failed (POST /api/v1/agent/restart/{node}).
# The notice: freedesktop notifications (GNOME, KDE Plasma, Xfce, Cinnamon, MATE, Budgie, LXQt, mako,
# dunst) in every local graphical session (loginctl), sent as the session's user over its session bus
# through a transient unit (systemd-run --uid): the service's sandbox stays as it is. A small python3 helper
# (standard library only, NOTIFY_HELPER_PY) keeps one connection per session that sends the notification and
# receives its buttons - current GNOME sends the answer only to the connection that sent the notification.
# Without python3: busctl or gdbus send a plain notice without buttons. Terminal and SSH sessions get `wall`
# messages (plan, reminder, final countdown), like shutdown -r. No polling of its own: the service loop calls
# restart_tick every second; it does work only at the plan's next step or when a session answered.
# --- restart notice (tests load this block) ---

# The plan, its change marker and the helpers' answers: root only, in the install folder (the service may
# write only there and to /var/log)
RESTART_DIR="${RESTART_DIR:-${SCRIPT_DIR:-/opt/octofleet-agent}/restart}"
RESTART_PLAN_FILE="${RESTART_PLAN_FILE:-$RESTART_DIR/restart-plan.json}"
# Where the users' session buses are (systemd: /run/user/<uid>/bus)
RN_BUS_DIR="${RN_BUS_DIR:-/run/user}"
# logind's session files (one per session): a change there means a user signed on or off
RN_SESSIONS_DIR="${RN_SESSIONS_DIR:-/run/systemd/sessions}"
# The notification's icon, installed by the agent when it first shows one (removed on uninstall)
NOTIFY_ICON="${NOTIFY_ICON:-/usr/share/icons/hicolor/128x128/apps/octofleet.png}"
# The card comes back this long before the restart (ConfigMgr: reminders), when the final countdown is shorter
RN_REMINDER_MINUTES=60
# At the earliest this far ahead, so the job result reaches the server first
RN_MIN_DELAY=60
# A restart is late by this much when the agent was not running at its time (suspended)
RN_LATE_AFTER=120
# A silence of the service loop longer than this is an absence (suspend, hibernate)
RN_GAP_AFTER=1200
# GNOME Shell shows at most 3 buttons per notification; other servers show 4 readably
RN_MAX_BUTTONS_GNOME=3
RN_MAX_BUTTONS=4
RN_KNOWN_STEPS="15 30 60 240 480"
# The plan's fields: P_<NAME> in the shell, <name> in the plan file
RN_FIELDS="job_id planned_at restart_at deadline deadline_reason deadline_mode postpones_used max_postpones steps final_countdown_minutes show reason text postponed_by postponed_at user_cancel left_to_user requested_by grace_hours away_hours windows returned created_at failed_at failed_code failed_error"

# The service loop's state of the plan (the plan itself is P_*): loaded, the stage shown (-1: none; 0 notice,
# 1 reminder, 2 final countdown), when to act next, the user chose Restart now (and who), the restart was
# started (one call per restart), the last tick and the last absence, the wall messages sent, the plan's revision
# (each notice carries it: an answer counts once, and only for the notice that shows the plan as it stands)
RN_PLANNED=0 RN_SHOWN=-1 RN_DELIVERED=-1 RN_NOTICE_SENT="" RN_DUE=0 RN_COUNT_NEXT=0 RN_RESTART_NOW=0 RN_RESTART_NOW_BY="" RN_STARTED=0
RN_LAST_TICK=0 RN_GAP_FROM=0 RN_GAP_TO=0 RN_WALLED="" RN_REV=0
# logind's session IDs when the notice last went out (RN_SESSIONS_DIR) and now
RN_IDS_SEEN="" RN_IDS=""
# the notice's delivery for the node page: the highest stage a desktop got (-1: none), the graphical sessions the last
# notice saw, the state last reported (rn_notice_update)
RN_DELIVERED=-1 RN_GRAPHICAL=0 RN_NOTICE_SENT=""
# Per graphical session: its helper (write fd, read fd, pid, unit), what its server can, its language, the
# notification shown, the user; RN_LANG is the language (LC_MESSAGES), RN_TIME how times and dates are written (LC_TIME)
declare -A RN_WFD=() RN_RFD=() RN_PID=() RN_UNIT=() RN_CAPS=() RN_SERVER=() RN_LANG=() RN_TIME=() RN_NID=() RN_USER=() RN_PARTIAL=() RN_MODE=()

rn_iso() { (( ${1:-0} > 0 )) && date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }
# rn_logtime EPOCH: a time in a log line - local with its offset, like the line's own time stamp (reports stay UTC)
rn_logtime() { (( ${1:-0} > 0 )) && date -d "@$1" '+%Y-%m-%d %H:%M:%S %:z'; }

rn_clean() {  # one line without control characters, at most ${2:-300} characters
    local s="${1//[$'\001'-$'\037'$'\177']/ }"
    s="${s#"${s%%[! ]*}"}"; s="${s%"${s##*[! ]}"}"
    printf '%s' "${s:0:${2:-300}}"
}

# --- texts (the Windows card's words: ToastText) ---

# rn_lang VALUE: de, es or en from a LANG value (de_DE.UTF-8)
rn_lang() {
    case "${1:-}" in de*) echo de ;; es*) echo es ;; *) echo en ;; esac
}

# rn_t LANG EN DE ES
rn_t() { case "$1" in de) printf '%s' "$3" ;; es) printf '%s' "$4" ;; *) printf '%s' "$2" ;; esac; }

RN_MONTHS_EN=(January February March April May June July August September October November December)
RN_MONTHS_DE=(Januar Februar März April Mai Juni Juli August September Oktober November Dezember)
RN_MONTHS_ES=(enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre)
RN_DAYS_EN=(Mon Tue Wed Thu Fri Sat Sun)
RN_DAYS_DE=(Mo. Di. Mi. Do. Fr. Sa. So.)
RN_DAYS_ES=(lun. mar. mié. jue. vie. sáb. dom.)

# rn_time_style LOCALE: how the session's LC_TIME locale writes times and dates - "CLOCK<TAB>AM<TAB>PM<TAB>DATE": 12 (with
# its AM/PM words) or 24, and its short date format (d_fmt, "%d.%m.%Y"); "iso" when the locale is not installed here
# (then 24 h and 2026-12-13). Read once per locale
# (locale -k) and kept in RN_TIME_STYLE (filled in the service loop when a session's helper starts, so the notices'
# subshells find it). No locale (or C/POSIX): 24 h.
declare -A RN_TIME_STYLE=()
rn_time_style() {
    local loc="${1:-}" out t="" ampm="" dfmt="" style
    [[ -n "$loc" && "$loc" != C && "$loc" != C.* && "$loc" != POSIX ]] || { printf '24\t\t\t%%Y-%%m-%%d\n'; return; }
    [[ "$loc" =~ ^[A-Za-z0-9_.@-]{1,64}$ ]] || { echo iso; return; }
    if [[ -z "${RN_TIME_STYLE[$loc]:-}" ]]; then
        style=iso
        if ! command -v locale &>/dev/null; then :
        elif { out=$(LC_ALL="$loc" locale -k t_fmt am_pm d_fmt 2>&1) && [[ "$out" != *"annot set"* && "$out" == *t_fmt=* ]]; } \
            || { [[ "$loc" != *.* ]] && out=$(LC_ALL="${loc%%@*}.UTF-8" locale -k t_fmt am_pm d_fmt 2>&1) \
                 && [[ "$out" != *"annot set"* && "$out" == *t_fmt=* ]]; }; then
            # (de_DE without a character set: de_DE.UTF-8 is what is usually installed)
            local line
            while IFS= read -r line; do
                case "$line" in t_fmt=*) t=${line#t_fmt=} ;; am_pm=*) ampm=${line#am_pm=} ;; d_fmt=*) dfmt=${line#d_fmt=} ;; esac
            done <<< "$out"
            t=${t//\"/} ampm=${ampm//[\"$'\t']/} dfmt=${dfmt//[\"$'\t']/}
            # only the plain fields of a short date; anything else (names, eras): ISO
            [[ "$dfmt" =~ ^(%[dmYye]|[^%])+$ ]] || dfmt=%Y-%m-%d
            if [[ "$t" =~ %[rIlp] && "$ampm" == ?*\;?* ]]; then style=$(printf '12\t%s\t%s\t%s' "${ampm%%;*}" "${ampm#*;}" "$dfmt")
            else style=$(printf '24\t\t\t%s' "$dfmt"); fi
        fi
        RN_TIME_STYLE[$loc]=$style
    fi
    printf '%s\n' "${RN_TIME_STYLE[$loc]}"
}

# rn_when FORMAT EPOCH LANG [LOCALE]: the node's local time, the words in LANG (the session's language), the clock and
# the date as the session's LC_TIME locale (LOCALE) writes them - t "11:18" (en_US "11:18 AM"), M "December 13" /
# "13. Dezember" / "13 de diciembre" (LOCALE in another language: its short date, de_DE "13.12.2026"), ddd "Tue" /
# "Di." / "mar.", g the date and time, date "2026-12-13". A locale that is not installed: 24 h and 2026-12-13.
rn_when() {
    local fmt="$1" at="$2" lang="$3" locale="${4:-}" y m d u H M style llang
    read -r y m d u H M <<< "$(date -d "@$at" '+%Y %m %d %u %H %M')"
    m=$((10#$m)) d=$((10#$d))
    style=$(rn_time_style "$locale")
    local t="$H:$M"
    if [[ "$style" == 12* ]]; then
        local h=$((10#$H % 12)) am pm; (( h == 0 )) && h=12
        IFS=$'\t' read -r _ am pm _ <<< "$style"
        t="$h:$M $( (( 10#$H < 12 )) && echo "$am" || echo "$pm")"
    fi
    # the locale's own language for the date; none (C) or the same language: the sentence's words
    llang=${locale%%[_.@]*}; [[ "$llang" == C || "$llang" == POSIX ]] && llang=""
    if [[ "$style" == iso ]] && [[ "$fmt" == M || "$fmt" == g ]]; then
        [[ "$fmt" == M ]] && printf '%s-%02d-%02d' "$y" "$m" "$d" || printf '%s-%02d-%02d %s' "$y" "$m" "$d" "$t"
        return
    fi
    if [[ -n "$llang" && "$llang" != "$lang" ]] && [[ "$fmt" == M || "$fmt" == g ]]; then
        local x="${style##*$'\t'}"
        x=${x//%d/$(printf '%02d' "$d")} x=${x//%e/$d} x=${x//%m/$(printf '%02d' "$m")} x=${x//%Y/$y} x=${x//%y/${y: -2}}
        [[ "$fmt" == M ]] && printf '%s' "$x" || printf '%s %s' "$x" "$t"
        return
    fi
    case "$fmt" in
        t) printf '%s' "$t" ;;
        M) case "$lang" in
               de) printf '%s. %s' "$d" "${RN_MONTHS_DE[m-1]}" ;;
               es) printf '%s de %s' "$d" "${RN_MONTHS_ES[m-1]}" ;;
               *) if [[ -z "$locale" || "$locale" == en_US* || -z "$llang" ]]; then printf '%s %s' "${RN_MONTHS_EN[m-1]}" "$d"
                  else printf '%s %s' "$d" "${RN_MONTHS_EN[m-1]}"; fi ;;
           esac ;;
        ddd) case "$lang" in de) printf '%s' "${RN_DAYS_DE[u-1]}" ;; es) printf '%s' "${RN_DAYS_ES[u-1]}" ;; *) printf '%s' "${RN_DAYS_EN[u-1]}" ;; esac ;;
        g) case "$lang" in
               de) printf '%02d.%02d.%s %s' "$d" "$m" "$y" "$t" ;;
               es) printf '%02d/%02d/%s %s' "$d" "$m" "$y" "$t" ;;
               *) if [[ "$locale" == en_US* ]]; then printf '%s/%s/%s %s' "$m" "$d" "$y" "$t"; else printf '%02d/%02d/%s %s' "$d" "$m" "$y" "$t"; fi ;;
           esac ;;
        date) printf '%s-%02d-%02d' "$y" "$m" "$d" ;;
    esac
}

# rn_duration SECONDS LANG [seconds]: "1 h 14 min", "14 min 54 s", "54 s", "2 days 3 h" (German "1 Std. 14 Min.",
# "2 Tage 3 Std."; Spanish "2 días 3 h"). Without "seconds" rounded up to the minute (never "in 0 min").
rn_duration() {
    local span="$1" lang="$2" with_s="${3:-}"
    (( span < 0 )) && span=0
    [[ -n "$with_s" ]] || span=$(( (span + 59) / 60 * 60 ))
    local d=$(( span / 86400 )) h=$(( span % 86400 / 3600 )) m=$(( span % 3600 / 60 )) s=$(( span % 60 ))
    local D H M S
    if (( d == 1 )); then D=$(rn_t "$lang" "1 day" "1 Tag" "1 día"); else D=$(rn_t "$lang" "$d days" "$d Tage" "$d días"); fi
    H=$(rn_t "$lang" "$h h" "$h Std." "$h h"); M=$(rn_t "$lang" "$m min" "$m Min." "$m min"); S=$(rn_t "$lang" "$s s" "$s Sek." "$s s")
    if (( d > 0 )); then (( h > 0 )) && printf '%s %s' "$D" "$H" || printf '%s' "$D"
    elif (( h > 0 )); then (( m > 0 )) && printf '%s %s' "$H" "$M" || printf '%s' "$H"
    elif [[ -z "$with_s" ]]; then printf '%s' "$M"
    elif (( m == 0 )); then printf '%s' "$S"
    else printf '%s %s' "$M" "$S"
    fi
}

# rn_deadline_why REASON LANG: "(in the maintenance window)", "(grace period after
# your return)"; nothing at the plain deadline
rn_deadline_why() {
    case "$1" in
        maintenance_window) rn_t "$2" "(in the maintenance window)" "(im Wartungsfenster)" "(en la ventana de mantenimiento)" ;;
        grace) rn_t "$2" "(grace period after your return)" "(Frist nach Ihrer Rückkehr)" "(plazo tras su regreso)" ;;
    esac
}

# rn_at_the_latest DEADLINE REASON LANG [LOCALE]: "Your PC restarts on December 13 at 11:18 at the latest."
rn_at_the_latest() {
    local day time why
    day=$(rn_when M "$1" "$3" "${4:-}"); time=$(rn_when t "$1" "$3" "${4:-}"); why=$(rn_deadline_why "$2" "$3")
    [[ -n "$why" ]] && why=" $why"
    rn_t "$3" "Your PC restarts on $day at $time$why at the latest." "Ihr PC startet spätestens am $day um $time$why neu." \
        "Su PC se reiniciará como muy tarde el $day a las $time$why."
}

# rn_planned_for AT NOW LANG [LOCALE]: "Restart planned for 22:00 (in 1 h 14 min)", "... for Tue 22:00 (in 1 day
# 3 h)" within a week, else the date
rn_planned_for() {
    local at="$1" now="$2" lang="$3" locale="${4:-}" when span
    local today; today=$(rn_when date "$now" "$lang")
    if [[ "$(rn_when date "$at" "$lang")" == "$today" ]]; then when=$(rn_when t "$at" "$lang" "$locale")
    elif (( $(date -d "$(rn_when date "$at" "$lang") 12:00" +%s) - $(date -d "$today 12:00" +%s) < 7 * 86400 )); then when="$(rn_when ddd "$at" "$lang") $(rn_when t "$at" "$lang" "$locale")"
    else when=$(rn_when g "$at" "$lang" "$locale")
    fi
    span=$(rn_duration $(( at - now )) "$lang")
    rn_t "$lang" "Restart planned for $when (in $span)" "Neustart geplant für $when (in $span)" "Reinicio previsto para las $when (en $span)"
}

# rn_restarting_in AT NOW LANG [LOCALE]: the final countdown, "Restart in 14 min (at 13:44)"; in the last minute
# the seconds, "Restart in 50 s (at 13:44)" (updated each minute, in the last one every 10 s)
rn_restarting_in() {
    local left=$(( $1 - $2 )) span time
    if (( left < 60 )); then span=$(rn_duration "$left" "$3" s); else span=$(rn_duration "$left" "$3"); fi
    time=$(rn_when t "$1" "$3" "${4:-}")
    rn_t "$3" "Restart in $span (at $time)" "Neustart in $span (um $time)" "Reinicio en $span (a las $time)"
}

# rn_step_label MINUTES LANG: the postpone button, "Later (1 h)" / "Später (1 Std.)" / "Más tarde (1 h)"
rn_step_label() {
    local span; span=$(rn_duration $(( $1 * 60 )) "$2")
    rn_t "$2" "Later ($span)" "Später ($span)" "Más tarde ($span)"
}

# --- the deadline (DeadlinePlanner) ---

# rn_local_time DAY HH:MM [ZONE]: that wall time as epoch seconds; a time the clock change skips counts an hour later
rn_local_time() {
    local out
    out=$(TZ="${3:-${TZ:-}}" date -d "$1 $2" +%s 2>/dev/null) && { echo "$out"; return; }
    local hh=$((10#${2%%:*} + 1)) mm=${2#*:}
    TZ="${3:-${TZ:-}}" date -d "$1 $(printf '%02d' $(( hh % 24 ))):$mm" +%s 2>/dev/null
}

# rn_next_window FROM WINDOWS_JSON: the first moment from FROM on in one of the windows (FROM inside an open
# window, else the next window's start); nothing without a window in the next two weeks. A window past
# midnight belongs to the day it starts. Days ISO (1 Monday ... 7 Sunday), times in the window's time zone.
rn_next_window() {
    local from="$1" best="" line days start end zone base noon d dayline day iso s e cand
    while IFS=$'\t' read -r days start end zone; do
        [[ -n "$days" ]] || continue
        [[ "$zone" =~ ^[A-Za-z0-9/_+.-]{1,64}$ && "$zone" != *..* ]] || zone=UTC
        base=$(TZ="$zone" date -d "@$from" +%F)
        noon=$(TZ="$zone" date -d "$base 12:00" +%s)
        # from the day before (a window past midnight that started yesterday) up to two weeks ahead
        for (( d = -1; d <= 15; d++ )); do
            dayline=$(TZ="$zone" date -d "@$(( noon + d * 86400 ))" '+%F %u')
            day=${dayline% *} iso=${dayline#* }
            [[ ",$days," == *",$iso,"* ]] || continue
            s=$(rn_local_time "$day" "$start" "$zone") || continue
            if [[ "$end" > "$start" ]]; then
                e=$(rn_local_time "$day" "$end" "$zone")
            else
                e=$(rn_local_time "$(TZ="$zone" date -d "@$(( noon + (d + 1) * 86400 ))" +%F)" "$end" "$zone")
            fi
            cand=""
            if (( from >= s && from < e )); then cand=$from; elif (( s >= from )); then cand=$s; fi
            [[ -n "$cand" ]] && { [[ -z "$best" ]] || (( cand < best )); } && best=$cand
            (( s >= from )) && break  # later days of this window start later still
        done
    done < <(jq -r '.[]? | [(.days | map(tostring) | join(",")), .start, .["end"], (.timezone // "UTC")] | @tsv' <<< "${2:-[]}" 2>/dev/null)
    [[ -n "$best" ]] && echo "$best"
}

# rn_effective_deadline NOMINAL MODE WINDOWS_JSON: "EPOCH REASON" - the deadline by the mode (Linux has no active
# hours: that mode is the deadline itself)
rn_effective_deadline() {
    local at
    case "$2" in
        maintenance_window)
            if at=$(rn_next_window "$1" "$3") && [[ -n "$at" ]]; then echo "$at maintenance_window"; else echo "$1 no_window"; fi ;;
        *) echo "$1 deadline" ;;
    esac
}

# rn_after_return DEADLINE LAST_ONLINE BACK: "EPOCH REASON" - the PC is back (BACK) after it was not running from
# LAST_ONLINE on, past the deadline. Away at the deadline for longer than P_AWAY_HOURS: the grace period from
# now, the restart by the mode within it (at its end at the latest); else now (back_online).
rn_after_return() {
    local deadline="$1" last="$2" back="$3" end at=""
    if (( deadline - last <= P_AWAY_HOURS * 3600 || P_GRACE_HOURS <= 0 )); then echo "$back back_online"; return; fi
    end=$(( back + P_GRACE_HOURS * 3600 ))
    case "$P_DEADLINE_MODE" in
        maintenance_window) at=$(rn_next_window "$back" "$P_WINDOWS") ;;
    esac
    if [[ -n "$at" ]] && (( at <= end )); then echo "$at grace"; else echo "$end grace"; fi
}

# --- the plan (RestartPlan) ---

# rn_policy PAYLOAD: shell assignments of the job's policy (`notifications`), RN_POLICY=0 when it has none (an
# older server: the agent restarts as before). Values out of range are clamped like the Windows agent does.
rn_policy() {
    jq -r '
        def clamp($v; $d; $lo; $hi): if ($v | type) == "number" then ([([($v | floor), $lo] | max), $hi] | min) else $d end;
        def flag($v; $d): if ($v | type) == "boolean" then (if $v then 1 else 0 end) else $d end;
        def clean: if type == "string" then gsub("[[:cntrl:]\\s]+"; " ") | sub("^ +"; "") | sub(" +$"; "") | .[0:300] else "" end;
        def hhmm: type == "string" and test("^([01][0-9]|2[0-3]):[0-5][0-9]$");
        if type != "object" or (.notifications | type) != "object" then "RN_POLICY=0" else
        .notifications as $n
        | "RN_POLICY=1",
          "P_STEPS=\(($n.postpone_steps | if type == "array" then [.[] | select(type == "number") | floor
                     | select(. == 15 or . == 30 or . == 60 or . == 240 or . == 480)] | unique else [15, 30, 60, 240, 480] end
                     | map(tostring) | join(" ")) | @sh)",
          "P_MAX_POSTPONES=\(clamp($n.max_postpones; 3; 0; 20))",
          "RN_DEADLINE_HOURS=\(clamp($n.deadline_hours; 72; 1; 336))",
          "P_FINAL_COUNTDOWN_MINUTES=\(clamp($n.final_countdown_minutes; 15; 5; 60))",
          "P_USER_CANCEL=\(flag($n.user_cancel; 1))",
          "P_SHOW=\(if ($n.restart | type) == "object" then flag($n.restart.show; 1) else 1 end)",
          "P_TEXT=\((if ($n.restart | type) == "object" then $n.restart.text else null end) | clean | @sh)",
          "P_DEADLINE_MODE=\(if $n.deadline_mode == "maintenance_window" then $n.deadline_mode else "deadline" end)",
          "P_GRACE_HOURS=\(clamp($n.grace_hours; 24; 0; 168))",
          "P_AWAY_HOURS=\(clamp($n.away_hours; 24; 1; 336))",
          "P_WINDOWS=\(($n.maintenance_windows | if type == "array" then [.[] | select(type == "object")
                     | {days: ([.days[]? | select(type == "number") | floor | select(. >= 1 and . <= 7)] | unique),
                        start, "end": .["end"], timezone: (if (.timezone | type) == "string" then .timezone else "UTC" end)}
                     | select((.days | length) > 0 and (.start | hhmm) and (.["end"] | hhmm))] else [] end | tojson) | @sh)",
          "P_REQUESTED_BY=\((.requested_by | clean | .[0:100]) | @sh)"
        end' <<< "$1" 2>/dev/null || echo "RN_POLICY=0"
}

# rn_plan_create JOB_ID AT PAYLOAD REASON NOW [TEXT]: P_* for a new plan (REASON updates or job; TEXT: the reboot
# job's own message, it replaces the policy's text). Fails when the payload carries no policy.
rn_plan_create() {
    local job="$1" at="$2" payload="$3" reason="$4" now="$5" text="${6:-}"
    RN_POLICY=0
    eval "$(rn_policy "$payload")"
    (( RN_POLICY )) || return 1
    (( at < now + RN_MIN_DELAY )) && at=$(( now + RN_MIN_DELAY ))
    [[ "$job" =~ ^[0-9a-fA-F-]{36}$ ]] || job=""
    P_JOB_ID=$job P_PLANNED_AT=$at P_RESTART_AT=$at P_REASON=$reason
    read -r P_DEADLINE P_DEADLINE_REASON <<< "$(rn_effective_deadline $(( at + RN_DEADLINE_HOURS * 3600 )) "$P_DEADLINE_MODE" "$P_WINDOWS")"
    P_POSTPONES_USED=0 P_POSTPONED_BY="" P_POSTPONED_AT=0 P_LEFT_TO_USER=0 P_RETURNED=0 P_CREATED_AT=$now
    P_FAILED_AT=0 P_FAILED_CODE="" P_FAILED_ERROR=""
    text=$(rn_clean "$text")
    [[ -n "$text" && "$text" != "Octofleet: this machine restarts" ]] && P_TEXT=$text
    return 0
}

rn_plan_json() {
    local f v filter="" args=()
    for f in $RN_FIELDS; do
        v="P_${f^^}"
        args+=(--arg "$f" "${!v:-}")
        filter+="$f: \$$f, "
    done
    jq -cn "${args[@]}" "{${filter%, }}"
}

# rn_plan_save: writes the plan file (root only)
rn_plan_save() {
    mkdir -p -m 700 "$RESTART_DIR" 2>/dev/null
    local json; json=$(rn_plan_json) || return 1
    ( umask 077; printf '%s\n' "$json" > "$RESTART_PLAN_FILE.tmp" && mv -f "$RESTART_PLAN_FILE.tmp" "$RESTART_PLAN_FILE" ) 2>/dev/null \
        || { warn Updates "Restart plan not saved (an agent restart forgets it): $RESTART_PLAN_FILE"; return 1; }
}

# rn_plan_load: P_* from the plan file; fails when there is none or it is not a plan
rn_plan_load() {
    [[ -f "$RESTART_PLAN_FILE" ]] || return 1
    local assign
    assign=$(jq -r --arg fields "$RN_FIELDS" '
        ($fields | split(" ")) as $known
        | if type == "object" and (.restart_at | tostring | test("^[0-9]+$")) and (.deadline | tostring | test("^[0-9]+$"))
          then to_entries[] | select(.key as $k | $known | index($k)) | "P_\(.key | ascii_upcase)=\(.value | tostring | @sh)"
          else error("not a plan") end' "$RESTART_PLAN_FILE" 2>/dev/null) || return 1
    local f
    for f in $RN_FIELDS; do printf -v "P_${f^^}" '%s' ""; done
    eval "$assign"
    local n
    for n in P_PLANNED_AT P_RESTART_AT P_DEADLINE P_POSTPONES_USED P_MAX_POSTPONES P_FINAL_COUNTDOWN_MINUTES P_SHOW P_POSTPONED_AT \
             P_USER_CANCEL P_LEFT_TO_USER P_GRACE_HOURS P_AWAY_HOURS P_RETURNED P_CREATED_AT P_FAILED_AT; do
        [[ "${!n}" =~ ^[0-9]+$ ]] || printf -v "$n" '%s' 0
    done
    (( P_FINAL_COUNTDOWN_MINUTES > 0 )) || P_FINAL_COUNTDOWN_MINUTES=15
    [[ -n "$P_WINDOWS" ]] || P_WINDOWS="[]"
    return 0
}

rn_countdown_s() { echo $(( P_FINAL_COUNTDOWN_MINUTES * 60 )); }
rn_in_countdown() { (( P_RESTART_AT - $1 <= P_FINAL_COUNTDOWN_MINUTES * 60 )); }
rn_postpones_left() { local l=$(( P_MAX_POSTPONES - P_POSTPONES_USED )); echo $(( l > 0 ? l : 0 )); }

# rn_stage NOW: 0 the notice, 1 the reminder (60 min before), 2 the final countdown
rn_stage() {
    local now="$1" fc=$(( P_FINAL_COUNTDOWN_MINUTES * 60 )) rem=$(( (RN_REMINDER_MINUTES > P_FINAL_COUNTDOWN_MINUTES ? RN_REMINDER_MINUTES : P_FINAL_COUNTDOWN_MINUTES) * 60 ))
    if (( P_RESTART_AT - now <= fc )); then echo 2
    elif (( P_RESTART_AT - now <= rem && rem > fc )); then echo 1
    else echo 0
    fi
}

# rn_first_shown NOW: the notice a new session gets, in the log - it never saw one of this restart, so the stage's name
# would mislead: "first shown, restart in 59 min" (whole minutes left, like the Windows agent's line)
rn_first_shown() {
    local left=$(( P_RESTART_AT - $1 ))
    if (( left < 60 )); then echo "first shown, restart in under 1 min"
    else echo "first shown, restart in $(rn_duration $(( left / 60 * 60 )) en)"
    fi
}

# rn_next_wake NOW: when the plan's next stage begins (the reminder, the final countdown), then the restart
rn_next_wake() {
    local now="$1" fc=$(( P_FINAL_COUNTDOWN_MINUTES * 60 )) rem=$(( (RN_REMINDER_MINUTES > P_FINAL_COUNTDOWN_MINUTES ? RN_REMINDER_MINUTES : P_FINAL_COUNTDOWN_MINUTES) * 60 ))
    case "$(rn_stage "$now")" in
        2) echo "$P_RESTART_AT" ;;
        1) echo $(( P_RESTART_AT - fc )) ;;
        *) if (( rem > fc )); then echo $(( P_RESTART_AT - rem )); else echo $(( P_RESTART_AT - fc )); fi ;;
    esac
}

# rn_available_steps NOW: the postpone steps (minutes) the user may choose now - none after a failure, without
# postpones left or in the final countdown; each step only when it ends before the deadline
rn_available_steps() {
    local now="$1" from m out=()
    (( P_FAILED_AT == 0 && $(rn_postpones_left) > 0 )) || return 0
    rn_in_countdown "$now" && return 0
    from=$(( P_RESTART_AT > now ? P_RESTART_AT : now ))
    for m in $P_STEPS; do (( from + m * 60 <= P_DEADLINE )) && out+=("$m"); done
    echo "${out[*]}"
}

# rn_postpone MINUTES USER NOW: moves the restart; fails when that step is not allowed now
rn_postpone() {
    local m="$1" user="$2" now="$3" from
    # the answer comes from a process the session's user runs: a step the plan offers, digits only
    [[ "$m" =~ ^[0-9]{1,4}$ && " $(rn_available_steps "$now") " == *" $m "* ]] || return 1
    from=$(( P_RESTART_AT > now ? P_RESTART_AT : now ))
    P_RESTART_AT=$(( from + m * 60 )) P_POSTPONES_USED=$(( P_POSTPONES_USED + 1 ))
    P_POSTPONED_BY=$(rn_clean "$user" 100) P_POSTPONED_AT=$now
}

rn_can_leave_to_user() {
    (( P_USER_CANCEL && P_FAILED_AT == 0 && ! P_LEFT_TO_USER && P_RESTART_AT < P_DEADLINE )) && ! rn_in_countdown "$1"
}

# rn_leave_to_user USER NOW: "Restart later myself" - the restart at the deadline, at the latest
rn_leave_to_user() {
    rn_can_leave_to_user "$2" || return 1
    P_RESTART_AT=$P_DEADLINE P_LEFT_TO_USER=1 P_POSTPONED_BY=$(rn_clean "$1" 100) P_POSTPONED_AT=$2
}

# rn_after_absence NOW LAST_ONLINE: the plan when the agent wakes after a restart time it was not running at
# (suspended); fails when it is not late or was moved already. Past the deadline: rn_after_return; before it:
# as soon as it is back. Not before the final countdown; the deadline becomes that time when later.
rn_after_absence() {
    local now="$1" last="${2:-}" at reason fc
    (( ! P_RETURNED && now - P_RESTART_AT >= RN_LATE_AFTER )) || return 1
    if (( now >= P_DEADLINE )); then
        read -r at reason <<< "$(rn_after_return "$P_DEADLINE" "${last:-$P_RESTART_AT}" "$now")"
    else
        at=$now reason=back_online
    fi
    fc=$(( P_FINAL_COUNTDOWN_MINUTES * 60 ))
    (( at < now + fc )) && at=$(( now + fc ))
    if (( at > P_DEADLINE )); then P_DEADLINE=$at P_DEADLINE_REASON=$reason; fi
    P_RESTART_AT=$at P_RETURNED=1
}

# rn_resumed_overdue NOW: a kept plan whose time passed while the agent was not running: the full final
# countdown from now, never a restart at once (only on resume)
rn_resumed_overdue() {
    (( $1 >= P_RESTART_AT && P_FAILED_AT == 0 )) || return 1
    P_RESTART_AT=$(( $1 + P_FINAL_COUNTDOWN_MINUTES * 60 ))
    (( P_RESTART_AT > P_DEADLINE )) && P_DEADLINE=$P_RESTART_AT
    return 0
}

# rn_resume_decision STATUS NOW: "keep" or the reason to drop a kept plan (the server's answer; nothing: not
# reachable - kept unless its deadline has passed)
rn_resume_decision() {
    case "$1" in
        current) echo keep ;;
        cancelled) echo "cancelled on the server" ;;
        superseded) echo "superseded by a newer reboot job" ;;
        unknown) echo "the job is unknown to the server" ;;
        "") if (( $2 > P_DEADLINE )); then echo "stale plan file past its deadline (server not reachable)"; else echo keep; fi ;;
        *) echo "server answered $1" ;;
    esac
}

# rn_comment NOW [RESTART_NOW_BY]: who and why, for the log and the journal ("Octofleet: restart planned by admin
# (job 1f0c...), postponed 1 time", "Octofleet: deadline reached - restart after update installation (job ...)")
rn_comment() {
    local now="$1" by="${2:-}" why job=""
    [[ -n "$P_JOB_ID" ]] && job=" (job $P_JOB_ID)"
    if [[ "$P_REASON" == job ]]; then why="restart planned by ${P_REQUESTED_BY:-an administrator}$job"
    else why="restart after update installation$job"; fi
    if (( P_LEFT_TO_USER )); then why+=", left to ${P_POSTPONED_BY:-the user}"
    elif (( P_POSTPONES_USED == 1 )); then why+=", postponed 1 time"
    elif (( P_POSTPONES_USED > 1 )); then why+=", postponed $P_POSTPONES_USED times"
    fi
    if [[ -n "$by" ]]; then why="Restart now chosen by $by - $why"
    elif (( now >= P_DEADLINE - 60 && P_RESTART_AT >= P_DEADLINE )); then why="deadline reached - $why"
    fi
    local text="Octofleet: $why"
    [[ -n "$P_TEXT" && "$P_TEXT" != "Octofleet: this machine restarts" ]] && text+=" - $P_TEXT"
    rn_clean "$text" 512
}

# --- the server ---

# rn_report STATE [REASON]: the plan to the server (POST /api/v1/agent/restart/{node}); 0 when it took it (or
# is older and has no route: 404, nothing to retry)
rn_report() {
    local state="$1" reason="${2:-}" body code
    body=$(jq -cn --arg state "$state" --arg reason "$reason" --arg job "$P_JOB_ID" --arg planned "$(rn_iso "$P_PLANNED_AT")" \
        --arg restart "$(rn_iso "$P_RESTART_AT")" --arg deadline "$(rn_iso "$P_DEADLINE")" --arg dr "$P_DEADLINE_REASON" \
        --arg used "$P_POSTPONES_USED" --arg max "$P_MAX_POSTPONES" --arg by "$P_POSTPONED_BY" --arg pat "$(rn_iso "$P_POSTPONED_AT")" \
        --arg left "$P_LEFT_TO_USER" --arg err "$P_FAILED_ERROR" --arg code "$P_FAILED_CODE" --arg fat "$(rn_iso "$P_FAILED_AT")" '
        def opt: if . == "" then null else . end;
        {state: $state, reason: ($reason | opt), left_to_user: ($left == "1" and $state == "postponed"),
         job_id: ($job | opt), planned_at: ($planned | opt), restart_at: ($restart | opt), deadline: ($deadline | opt),
         deadline_reason: ($dr | opt), postpones_used: ($used | tonumber), postpones_max: ($max | tonumber),
         postponed_by: ($by | opt), postponed_at: ($pat | opt),
         error: (if $state == "failed" then ($err | opt) // "restart failed" else null end),
         error_code: (if $state == "failed" and ($code | test("^-?[0-9]+$")) then ($code | tonumber) else null end),
         failed_at: (if $state == "failed" then ($fat | opt) else null end)}') || return 1
    code=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -X POST -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" -d "$body" "${API_URL}/api/v1/agent/restart/${NODE_ID}" 2>/dev/null) || code=000
    case "$code" in
        2??|404) return 0 ;;
        000) warn Updates "Restart report ($state) not sent: the server is not reachable"; return 1 ;;
        *) warn Updates "Restart report ($state) refused: HTTP $code"; return 1 ;;
    esac
}

# rn_server_status: is the kept plan still the node's restart? current, cancelled, superseded or unknown;
# nothing when the server cannot be reached or does not know the route (older server)
rn_server_status() {
    local url="${API_URL}/api/v1/agent/restart/${NODE_ID}"
    [[ -n "$P_JOB_ID" ]] && url+="?job_id=$P_JOB_ID"
    curl -sf --max-time 15 -H "X-API-Key: $API_KEY" "$url" 2>/dev/null | jq -r '.status // empty | strings' 2>/dev/null
}

# --- sessions, helpers and the notice ---

# rn_sessions: the logged-on sessions, one per line "ID UID USER KIND LEADER" - KIND graphical (a local X11 or
# Wayland session) or terminal (a text console or a remote session: they get wall messages)
rn_sessions() {
    command -v loginctl &>/dev/null || return 0
    local -a ids=()
    mapfile -t ids < <(LC_ALL=C timeout 5 loginctl list-sessions --no-legend 2>/dev/null | awk '$1 ~ /^[A-Za-z0-9]+$/ { print $1 }')
    (( ${#ids[@]} )) || return 0
    LC_ALL=C timeout 5 loginctl show-session "${ids[@]}" -p Id -p User -p Name -p Type -p Remote -p Class -p State -p Leader 2>/dev/null | awk -F= '
        function flush() {
            if (id != "" && class ~ /^user/ && state != "closing") {
                kind = ((type == "x11" || type == "wayland" || type == "mir") && remote != "yes") ? "graphical" : "terminal"
                print id, uid, name, kind, leader
            }
            id = uid = name = type = remote = class = state = leader = ""
        }
        /^$/ { flush(); next }
        $1 == "Id" { id = $2 } $1 == "User" { uid = $2 } $1 == "Name" { name = $2 } $1 == "Type" { type = $2 }
        $1 == "Remote" { remote = $2 } $1 == "Class" { class = $2 } $1 == "State" { state = $2 } $1 == "Leader" { leader = $2 }
        END { flush() }'
}

# rn_session_lang LEADER [LC_TIME]: the language of the session's leader process (LC_ALL, LC_MESSAGES, LANG), else
# the agent's own; with LC_TIME the locale for times and dates (LC_ALL, LC_TIME, LANG)
rn_session_lang() {
    local v="" cat="${2:-LC_MESSAGES}"
    [[ "${1:-}" =~ ^[0-9]+$ && -r "/proc/$1/environ" ]] && \
        v=$(tr '\0' '\n' < "/proc/$1/environ" 2>/dev/null | awk -F= -v cat="$cat" '$1 == "LC_ALL" && $2 != "" { a = $2 } $1 == cat && $2 != "" { m = $2 } $1 == "LANG" { l = $2 } END { print (a != "" ? a : (m != "" ? m : l)) }')
    if [[ -z "$v" && "$cat" == LC_TIME ]]; then v=${LC_ALL:-${LC_TIME:-${LANG:-}}}; fi
    echo "${v:-${LANG:-}}"
}

# rn_ensure_icon: installs the octopus icon (NOTIFY_ICON) when it is missing - through a transient unit, outside
# the service's sandbox (like the logrotate file). Fails quietly: the notice then has no icon.
rn_ensure_icon() {
    [[ -n "$NOTIFY_ICON" ]] || return 1
    [[ -f "$NOTIFY_ICON" ]] && return 0
    local staged
    mkdir -p -m 700 "$RESTART_DIR" 2>/dev/null
    staged=$(mktemp "$RESTART_DIR/icon.XXXXXX" 2>/dev/null) || return 1
    printf '%s' "$NOTIFY_ICON_PNG" | base64 -d > "$staged" 2>/dev/null || { rm -f "$staged"; return 1; }
    # the service sees /usr read-only (ProtectSystem=strict): then through a transient unit, outside the sandbox
    if ! { mkdir -p "$(dirname "$NOTIFY_ICON")" && install -m 644 "$staged" "$NOTIFY_ICON"; } 2>/dev/null \
        && [[ "$(systemd_mode)" != none ]]; then
        sd_run_wait "octofleet-icon-$(date +%s)-$$" /usr/bin/install -D -m 644 "$staged" "$NOTIFY_ICON" >/dev/null 2>&1
    fi
    rm -f "$staged"
    [[ -f "$NOTIFY_ICON" ]] && info Updates "Notification icon installed: $NOTIFY_ICON"
    [[ -f "$NOTIFY_ICON" ]]
}

# rn_helper_start ID UID USER LEADER: starts the session's helper (python3) as the user and waits up to 3 s for it
# to answer (what the notification server can, the session's language). Without python3 the session is sent
# plain notices with busctl or gdbus (RN_MODE oneshot); with neither nothing is shown (RN_MODE none).
rn_helper_start() {
    local id="$1" uid="$2" user="$3" leader="$4" bus="$RN_BUS_DIR/$2/bus" events wfd rfd unit line i icon=""
    RN_USER[$id]=$user RN_NID[$id]=0 RN_PARTIAL[$id]="" RN_CAPS[$id]="" RN_SERVER[$id]=""
    RN_LANG[$id]=$(rn_session_lang "$leader") RN_TIME[$id]=$(rn_session_lang "$leader" LC_TIME)
    if [[ "$(systemd_mode)" != bus ]] || ! command -v systemd-run &>/dev/null || [[ ! -S "$bus" ]]; then
        RN_MODE[$id]=none
        warn Updates "Restart notice: session $id ($user) cannot be reached (no session bus at $bus or no systemd-run)"
        return 1
    fi
    rn_ensure_icon && icon=$NOTIFY_ICON
    if ! command -v python3 &>/dev/null; then
        if command -v busctl &>/dev/null || command -v gdbus &>/dev/null; then
            RN_MODE[$id]=oneshot
            info Updates "Restart notice: no python3 - session $id ($user) gets a notice without buttons ($(command -v busctl &>/dev/null && echo busctl || echo gdbus))"
            return 0
        fi
        RN_MODE[$id]=none
        warn Updates "Restart notice: neither python3 nor busctl nor gdbus - no notice for session $id ($user)"
        return 1
    fi
    mkdir -p -m 700 "$RESTART_DIR" 2>/dev/null
    events="$RESTART_DIR/notify-$id.events"
    : > "$events" || { RN_MODE[$id]=none; return 1; }
    unit="octofleet-notify-$id-$(date +%s)"
    # the helper's stdin is this pipe, its stdout the events file: systemd-run --pipe hands both to the unit.
    # The other helpers' pipes are closed in it, so each helper gets its end of input when the agent closes it.
    # The helper runs as the session's user and its output is written as root: a file size limit (4 MiB) for
    # systemd-run, which writes it, so a helper cannot fill the disk (its stderr goes to Notify.log when it ends).
    local others="${RN_WFD[*]} ${RN_RFD[*]}"
    : > "$RESTART_DIR/notify-$id.err"
    exec {wfd}> >(for fd in $others; do eval "exec $fd>&-"; done; ulimit -f 4096; exec systemd-run --uid="$uid" --pipe --quiet --collect --unit "$unit" \
        -E "DBUS_SESSION_BUS_ADDRESS=unix:path=$bus" -E "LANG=${RN_LANG[$id]}" -E "LC_TIME=${RN_TIME[$id]}" -E "OCTOFLEET_ICON=$icon" \
        python3 -I -c "$NOTIFY_HELPER_PY" >> "$events" 2>> "$RESTART_DIR/notify-$id.err")
    RN_PID[$id]=$! RN_WFD[$id]=$wfd RN_UNIT[$id]=$unit RN_MODE[$id]=helper
    exec {rfd}< "$events"
    RN_RFD[$id]=$rfd
    for (( i = 0; i < 30; i++ )); do
        if IFS= read -r -u "$rfd" line; then
            if [[ "$(jq -r '.event // empty' <<< "$line" 2>/dev/null)" == ready ]]; then
                RN_CAPS[$id]=$(jq -r '.caps | join(" ")' <<< "$line" 2>/dev/null)
                RN_SERVER[$id]=$(jq -r '.server // ""' <<< "$line" 2>/dev/null)
                local lang time; lang=$(jq -r '.lang // ""' <<< "$line" 2>/dev/null); time=$(jq -r '.time // ""' <<< "$line" 2>/dev/null)
                [[ -n "$lang" ]] && RN_LANG[$id]=$lang
                [[ -n "$time" ]] && RN_TIME[$id]=$time
                rn_time_style "${RN_TIME[$id]}" >/dev/null  # read once, here (the notices are built in subshells)
                info Updates "Restart notice: session $id ($user): ${RN_SERVER[$id]:-notification server}, $( [[ " ${RN_CAPS[$id]} " == *" actions "* ]] && echo "with buttons" || echo "without buttons (the server has no actions)"), language ${RN_LANG[$id]:-default}, times ${RN_TIME[$id]:-default}$( [[ "$(rn_time_style "${RN_TIME[$id]}")" == iso ]] && echo " (not installed here: 24 h, ISO dates)")"
                return 0
            fi
            warn Updates "Restart notice: session $id ($user): $(jq -r '.message // .' <<< "$line" 2>/dev/null)"
            rn_helper_stop "$id"
            RN_MODE[$id]=none
            return 1
        fi
        sleep 0.1
    done
    warn Updates "Restart notice: session $id ($user): the helper did not answer"
    rn_helper_stop "$id"
    RN_MODE[$id]=none
    return 1
}

# rn_helper_stop ID: closes the session's notice and ends its helper
rn_helper_stop() {
    local id="$1"
    if [[ -n "${RN_WFD[$id]:-}" ]]; then
        ( printf '%s\n' '{"cmd":"quit"}' >&"${RN_WFD[$id]}" ) 2>/dev/null
        eval "exec ${RN_WFD[$id]}>&-" 2>/dev/null
    fi
    [[ -n "${RN_RFD[$id]:-}" ]] && eval "exec ${RN_RFD[$id]}<&-" 2>/dev/null
    [[ -n "${RN_UNIT[$id]:-}" ]] && ( sleep 2; systemctl stop "${RN_UNIT[$id]}.service" ) &>/dev/null &
    [[ "${RN_MODE[$id]:-}" == oneshot && "${RN_NID[$id]:-0}" != 0 ]] && rn_oneshot "$id" close
    if [[ -s "$RESTART_DIR/notify-$id.err" ]]; then
        { printf '%s session %s (%s):\n' "$(date '+%F %T')" "$id" "${RN_USER[$id]:-?}"; head -c 65536 "$RESTART_DIR/notify-$id.err"; echo; } \
            >> "${LOG_DIR:-/tmp}/Notify.log" 2>/dev/null
    fi
    rm -f "$RESTART_DIR/notify-$id.events" "$RESTART_DIR/notify-$id.err"
    unset "RN_WFD[$id]" "RN_RFD[$id]" "RN_PID[$id]" "RN_UNIT[$id]" "RN_CAPS[$id]" "RN_SERVER[$id]" "RN_LANG[$id]" "RN_TIME[$id]" \
          "RN_NID[$id]" "RN_USER[$id]" "RN_PARTIAL[$id]" "RN_MODE[$id]"
}

rn_helpers_stop() {
    local id
    for id in "${!RN_MODE[@]}"; do rn_helper_stop "$id"; done
}

# rn_oneshot ID notify SUMMARY BODY URGENCY TIMEOUT | rn_oneshot ID close: a notice without buttons through busctl
# (else gdbus) as the session's user, each call its own connection (no answers come back)
rn_oneshot() {
    local id="$1" what="$2" uid
    uid=$(id -u "${RN_USER[$id]}" 2>/dev/null) || return 1
    local -a run=(systemd-run --uid="$uid" --pipe --wait --quiet --collect -E "DBUS_SESSION_BUS_ADDRESS=unix:path=$RN_BUS_DIR/$uid/bus")
    local out icon=""
    [[ -f "$NOTIFY_ICON" ]] && icon=$NOTIFY_ICON
    if [[ "$what" == close ]]; then
        if command -v busctl &>/dev/null; then
            "${run[@]}" busctl --user call org.freedesktop.Notifications /org/freedesktop/Notifications org.freedesktop.Notifications CloseNotification u "${RN_NID[$id]}" &>/dev/null
        else
            "${run[@]}" gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications --method org.freedesktop.Notifications.CloseNotification "${RN_NID[$id]}" &>/dev/null
        fi
        return
    fi
    local summary="$3" body="$4" urgency="$5" timeout="$6"
    if command -v busctl &>/dev/null; then
        out=$("${run[@]}" busctl --user call org.freedesktop.Notifications /org/freedesktop/Notifications org.freedesktop.Notifications \
            Notify 'susssasa{sv}i' Octofleet "${RN_NID[$id]:-0}" "$icon" "$summary" "$body" 0 2 urgency y "$urgency" category s system "$timeout" 2>&1)
    else
        out=$("${run[@]}" gdbus call --session --dest org.freedesktop.Notifications --object-path /org/freedesktop/Notifications \
            --method org.freedesktop.Notifications.Notify Octofleet "${RN_NID[$id]:-0}" "$(rn_gvariant_str "$icon")" \
            "$(rn_gvariant_str "$summary")" "$(rn_gvariant_str "$body")" '[]' "{'urgency': <byte $urgency>, 'category': <'system'>}" "$timeout" 2>&1)
    fi
    if [[ "$out" =~ ([0-9]+) ]]; then RN_NID[$id]=${BASH_REMATCH[1]}; else warn Updates "Restart notice: session $id: $(rn_clean "$out" 200)"; return 1; fi
}

# A GVariant text string for gdbus: "...", with \ and " escaped
rn_gvariant_str() { local s="${1//\\/\\\\}"; printf '"%s"' "${s//\"/\\\"}"; }

# rn_content STAGE NOW LANG LOCALE: the notice for the plan as it stands - "SUMMARY<TAB>URGENCY<TAB>TIMEOUT" on the
# first line, the body after it. Stage 2 (final countdown): critical, never expires, no postpone. A failed plan:
# "Restart failed". Left to the user: "Restart when it suits you".
rn_content() {
    local stage="$1" now="$2" lang="$3" locale="${4:-}" summary body urgency=1 timeout=-1 lines=()
    if (( P_FAILED_AT > 0 )); then
        summary=$(rn_t "$lang" "Restart failed" "Neustart fehlgeschlagen" "Error al reiniciar")
        lines+=("$(rn_t "$lang" "The planned restart could not be started. Contact your administrator." \
            "Der geplante Neustart konnte nicht gestartet werden. Wenden Sie sich an Ihren Administrator." \
            "No se pudo iniciar el reinicio previsto. Póngase en contacto con su administrador.")")
    elif (( P_LEFT_TO_USER )) && (( stage < 2 )); then
        summary=$(rn_t "$lang" "Restart when it suits you" "Neustart, wann es passt" "Reinicie cuando le convenga")
        lines+=("$(rn_t "$lang" "No restart is planned any more. Restart the computer yourself when it suits you." \
            "Es ist kein Neustart mehr geplant. Starten Sie den Computer selbst neu, wann es Ihnen passt." \
            "Ya no hay ningún reinicio previsto. Reinicie el equipo usted mismo cuando le convenga.")")
        lines+=("$(rn_at_the_latest "$P_DEADLINE" "$P_DEADLINE_REASON" "$lang" "$locale")")
    else
        if [[ "$P_REASON" == job ]]; then
            summary=$(rn_t "$lang" "Restart planned" "Neustart geplant" "Reinicio previsto")
            lines+=("${P_TEXT:-$(rn_t "$lang" "Your administrator has planned a restart of this computer." \
                "Ihr Administrator hat einen Neustart dieses Computers geplant." "Su administrador ha programado un reinicio de este equipo.")}")
        else
            summary=$(rn_t "$lang" "Updates installed" "Updates installiert" "Actualizaciones instaladas")
            lines+=("${P_TEXT:-$(rn_t "$lang" "A restart is required to finish applying updates." \
                "Ein Neustart ist erforderlich, um die Updates abzuschließen." "Es necesario reiniciar para terminar de aplicar las actualizaciones.")}")
        fi
        if (( stage == 2 )); then
            urgency=2 timeout=0
            lines+=("$(rn_restarting_in "$P_RESTART_AT" "$now" "$lang" "$locale")")
            lines+=("$(rn_t "$lang" "Save your work. The restart cannot be postponed any further." \
                "Speichern Sie Ihre Arbeit. Der Neustart kann nicht weiter verschoben werden." "Guarde su trabajo. El reinicio no se puede posponer más.")")
        else
            lines+=("$(rn_planned_for "$P_RESTART_AT" "$now" "$lang" "$locale")")
            lines+=("$(rn_at_the_latest "$P_DEADLINE" "$P_DEADLINE_REASON" "$lang" "$locale")")
            if (( P_POSTPONES_USED > 0 )); then
                lines+=("$(rn_t "$lang" "$P_POSTPONES_USED of $P_MAX_POSTPONES postpones used" \
                    "$P_POSTPONES_USED von $P_MAX_POSTPONES Verschiebungen genutzt" "$P_POSTPONES_USED de $P_MAX_POSTPONES aplazamientos usados")")
            fi
            (( P_MAX_POSTPONES > 0 && $(rn_postpones_left) == 0 )) && lines+=("$(rn_t "$lang" "No more postpones are possible." \
                "Weiteres Verschieben ist nicht möglich." "No es posible posponer más.")")
        fi
    fi
    printf '%s\t%s\t%s\n' "$summary" "$urgency" "$timeout"
    # each line a sentence with its full stop: a server that shows the body on one line (GNOME's banner) runs them
    # together otherwise ("... (in 30 min)Your PC restarts ...")
    local i
    for i in "${!lines[@]}"; do [[ -z "${lines[i]}" || "${lines[i]}" == *[.!?] ]] || lines[i]+="."; done
    local IFS=$'\n'
    printf '%s' "${lines[*]}"
}

# rn_buttons NOW LANG MAX: the buttons, one per line "KEY<TAB>LABEL", at most MAX: Restart now, the postpone steps
# (from 1 h up first, then the shorter ones), Restart later myself (when allowed). None after a failure.
rn_buttons() {
    local now="$1" lang="$2" max="$3" steps m picked=() n
    (( P_FAILED_AT == 0 )) || return 0
    printf 'restart-now\t%s\n' "$(rn_t "$lang" "Restart now" "Jetzt neu starten" "Reiniciar ahora")"
    n=$(( max - 1 ))
    rn_can_leave_to_user "$now" && n=$(( n - 1 ))
    steps=$(rn_available_steps "$now")
    for m in $steps; do (( m >= 60 && ${#picked[@]} < n )) && picked+=("$m"); done
    for m in $(tr ' ' '\n' <<< "$steps" | sort -rn); do (( m < 60 && ${#picked[@]} < n )) && picked+=("$m"); done
    for m in $(printf '%s\n' "${picked[@]}" | sort -n); do
        [[ -n "$m" ]] && printf 'postpone-%s\t%s\n' "$m" "$(rn_step_label "$m" "$lang")"
    done
    rn_can_leave_to_user "$now" && printf 'later-myself\t%s\n' "$(rn_t "$lang" "Restart later myself" "Selbst später neu starten" "Reiniciar más tarde yo mismo")"
    return 0
}

# rn_notify ID NOW STAGE: the plan's notice to one graphical session
rn_notify() {
    local id="$1" now="$2" stage="$3" lang locale content head body summary urgency timeout max cmd
    lang=$(rn_lang "${RN_LANG[$id]:-}") locale=${RN_TIME[$id]:-${RN_LANG[$id]:-}}
    content=$(rn_content "$stage" "$now" "$lang" "$locale")
    head=${content%%$'\n'*} body=${content#*$'\n'}
    IFS=$'\t' read -r summary urgency timeout <<< "$head"
    case "${RN_MODE[$id]:-}" in
        helper)
            max=$RN_MAX_BUTTONS; [[ "${RN_SERVER[$id]}" == gnome-shell ]] && max=$RN_MAX_BUTTONS_GNOME
            cmd=$(rn_buttons "$now" "$lang" "$max" | jq -Rcs --arg s "$summary" --arg b "$body" --argjson u "$urgency" --argjson t "$timeout" \
                --argjson r "$( (( stage == 2 )) && echo true || echo false)" --argjson rev "$RN_REV" \
                '{cmd: "notify", rev: $rev, summary: $s, body: $b, urgency: $u, timeout: $t, resident: $r,
                  actions: (split("\n") | map(select(length > 0) | split("\t")))}')
            ( printf '%s\n' "$cmd" >&"${RN_WFD[$id]}" ) 2>/dev/null || {
                warn Updates "Restart notice: session $id: the helper ended"; rn_helper_stop "$id"; return 1; }
            ;;
        oneshot) rn_oneshot "$id" notify "$summary" "$body" "$urgency" "$timeout" ;;
        *) return 1 ;;
    esac
}

# rn_wall_text NOW: the wall message (the agent's language): "Octofleet: Restart planned - Restart planned for
# 22:00 (in 1 h). Your PC restarts on December 13 at 11:18 at the latest."
rn_wall_text() {
    local now="$1" lang; lang=$(rn_lang "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}")
    local content head line text=""
    content=$(rn_content "$(rn_stage "$now")" "$now" "$lang" "${LC_ALL:-${LC_TIME:-${LANG:-}}}")
    head=${content%%$'\n'*}
    while IFS= read -r line; do
        [[ -n "$line" ]] || continue
        [[ "$line" == *[.!?] ]] || line+="."
        text+=" $line"
    done <<< "${content#*$'\n'}"
    printf 'Octofleet: %s -%s' "${head%%$'\t'*}" "$text"
}

# rn_session_ids: RN_IDS, logind's session IDs from its session files - a glob, no process (the .ref files are
# FIFOs). Read each tick while a notice is out: only a change runs loginctl (rn_show NEW).
rn_session_ids() {
    local f
    RN_IDS=""
    for f in "$RN_SESSIONS_DIR"/*; do
        [[ -f "$f" && "${f##*/}" != *.* ]] && RN_IDS+="${f##*/} "
    done
    return 0
}

# rn_show NOW STAGE [WALL] [NEW]: the notice to every local graphical session (a helper per session, started when
# needed); with WALL (1) a wall message to text consoles and remote sessions. With NEW (1) only to the graphical
# sessions that have no notice yet: a user who signed on after it went out gets it now, not at the next stage
# (ConfigMgr: the restart notification is shown at logon). Returns 0 when a graphical session got it.
rn_show() {
    local now="$1" stage="$2" wall="${3:-1}" new="${4:-0}" id uid user kind leader shown=1 terminals=0 seen=" "
    # the sessions as this notice sees them: a session that appears from now on is new (restart_tick)
    rn_session_ids; RN_IDS_SEEN=$RN_IDS; RN_GRAPHICAL=0
    while read -r id uid user kind leader; do
        [[ -n "$id" ]] || continue
        if [[ "$kind" == terminal ]]; then terminals=1; continue; fi
        (( P_SHOW )) || continue
        seen+="$id "; RN_GRAPHICAL=$(( RN_GRAPHICAL + 1 ))
        if [[ -z "${RN_MODE[$id]:-}" ]]; then
            rn_helper_start "$id" "$uid" "$user" "$leader"
        elif (( new )); then
            continue
        fi
        rn_notify "$id" "$now" "$stage" || continue
        shown=0
        # the sign-on that brought the notice: one line, only when it reached the session
        (( new )) && info Updates "User signed on (session $id, $user) - showing the restart notice ($(rn_first_shown "$now"))"
    done < <(rn_sessions)
    # sessions that ended
    for id in "${!RN_MODE[@]}"; do [[ "$seen" == *" $id "* ]] || rn_helper_stop "$id"; done
    (( terminals && wall && P_SHOW )) && rn_wall "$(rn_wall_text "$now")"
    return "$shown"
}

# rn_notice_update STAGE SHOWN: whether this stage's notice reached a desktop (SHOWN 0: rn_show's result), reported
# to the node page only when it changed (a new stage shown counts; a stage that still reaches nobody does not):
# shown, nobody_signed_on (no desktop session) or helper_failed (desktops, none got it)
rn_notice_update() {
    local stage="$1" shown="$2" state key
    (( P_SHOW )) || return 0
    (( shown == 0 && stage > RN_DELIVERED )) && RN_DELIVERED=$stage
    if (( RN_DELIVERED >= stage )); then state=shown key="shown:$stage"
    elif (( RN_GRAPHICAL == 0 )); then state=nobody_signed_on key=$state
    else state=helper_failed key=$state
    fi
    [[ "$key" == "$RN_NOTICE_SENT" ]] && return 0
    RN_NOTICE_SENT=$key
    rn_report_notice "$state"
}

# rn_report_notice STATE: the notice report (state notice); an older server refuses it (400) - not a problem
rn_report_notice() {
    local body code
    body=$(jq -cn --arg job "$P_JOB_ID" --arg notice "$1" --arg at "$(rn_iso "$(date +%s)")" \
        '{state: "notice", job_id: (if $job == "" then null else $job end), notice: $notice, notice_at: $at}') || return 1
    code=$(curl -sS --max-time 15 -o /dev/null -w '%{http_code}' -X POST -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" -d "$body" "${API_URL}/api/v1/agent/restart/${NODE_ID}" 2>/dev/null) || code=000
    case "$code" in
        2??|404) return 0 ;;
        400) debug Updates "Restart notice report refused: HTTP 400 (an older server)"; return 0 ;;
        *) warn Updates "Restart notice report not sent: HTTP $code"; return 1 ;;
    esac
}

rn_wall() {
    command -v wall &>/dev/null || return 0
    wall "$1" 2>/dev/null </dev/null || true
}

# rn_poll_events NOW: the sessions' answers (buttons, closed notices) - read from the helpers' files, no process
rn_poll_events() {
    local id line
    for id in "${!RN_RFD[@]}"; do
        while :; do
            line=""
            if IFS= read -r -u "${RN_RFD[$id]}" line; then
                rn_event "$id" "${RN_PARTIAL[$id]:-}$line" "$1"; RN_PARTIAL[$id]=""
            else
                [[ -n "$line" ]] && RN_PARTIAL[$id]+=$line
                break
            fi
            [[ -n "${RN_RFD[$id]:-}" ]] || break
        done
    done
}

# rn_event ID LINE NOW: one answer of a session's helper (RestartCoordinator.OnAnswer). A button counts once, and
# only on the session's current notice showing the plan as it stands (its revision): a repeated signal for the
# same click, a click on a notice that was replaced or on another session's older notice is dropped.
rn_event() {
    local id="$1" line="$2" now="$3" event key nid rev msg user
    event=$(jq -r '[.event // "", (.key // "" | tostring), (.id // "" | tostring), (.rev // "" | tostring), (.message // "" | gsub("[[:cntrl:]]"; " "))] | join("\u001f")' <<< "$line" 2>/dev/null) || return 0
    # a separator that is not white space: empty fields stay fields
    IFS=$'\x1f' read -r event key nid rev msg <<< "$event"
    user=${RN_USER[$id]:-}
    case "$event" in
        shown) [[ "$nid" =~ ^[0-9]{1,10}$ ]] && RN_NID[$id]=$nid; return 0 ;;
        closed) info Updates "Restart notice closed by $user; the restart stays at $(rn_logtime "$P_RESTART_AT")"; return 0 ;;
        error) warn Updates "Restart notice: session $id: $msg"; return 0 ;;
        action) ;;
        *) return 0 ;;
    esac
    if [[ "$nid" != "${RN_NID[$id]:-}" ]]; then
        debug Updates "Restart notice answer $key dropped: notice $nid of session $id was replaced (now ${RN_NID[$id]:-none})"; return 0
    fi
    if [[ "$rev" != "$RN_REV" ]]; then
        debug Updates "Restart notice answer $key dropped: notice $nid of session $id showed an older state of the plan (answered already)"; return 0
    fi
    (( RN_STARTED )) && return 0
    if (( P_FAILED_AT > 0 )); then info Updates "Restart notice answer $key ignored: the restart failed"; return 0; fi
    case "$key" in
        postpone-*)
            if ! rn_postpone "${key#postpone-}" "$user" "$now"; then
                warn Updates "Postpone by ${key#postpone-} min refused (not allowed now)"; return 0
            fi
            RN_SHOWN=$(rn_stage "$now"); RN_DUE=0 RN_REV=$(( RN_REV + 1 ))
            rn_plan_save
            info Updates "Restart postponed by ${P_POSTPONED_BY:-?} to $(rn_logtime "$P_RESTART_AT") ($P_POSTPONES_USED of $P_MAX_POSTPONES postpones used, deadline $(rn_logtime "$P_DEADLINE"))"
            rn_report postponed
            # the new time, as the card's tray text does on Windows (the notice list keeps it)
            rn_notify_all "$now" "$RN_SHOWN"
            ;;
        later-myself)
            if ! rn_leave_to_user "$user" "$now"; then warn Updates "Restart later myself refused (not allowed now)"; return 0; fi
            RN_SHOWN=$(rn_stage "$now"); RN_DUE=0 RN_REV=$(( RN_REV + 1 ))
            rn_plan_save
            info Updates "Restart left to ${P_POSTPONED_BY:-?}: at the latest at the deadline $(rn_logtime "$P_DEADLINE")"
            rn_report postponed
            rn_notify_all "$now" "$RN_SHOWN"
            ;;
        restart-now)
            info Updates "Restart now chosen by ${user:-?}"
            RN_RESTART_NOW=1 RN_RESTART_NOW_BY=${user:-the user} RN_REV=$(( RN_REV + 1 ))
            ;;
    esac
}

# rn_notify_all NOW STAGE: the plan as it stands to the sessions that have a helper (no new sessions, no wall)
rn_notify_all() {
    (( P_SHOW )) || return 0
    local id
    for id in "${!RN_MODE[@]}"; do rn_notify "$id" "$1" "$2"; done
}

# rn_restart_exec NOW: restarts the machine, forced: systemctl reboot ignoring inhibitors (applications that hold
# the shutdown, other signed-on users), with the comment in the journal; else shutdown -r now. Fails with
# RN_ERROR / RN_ERROR_CODE when both refuse.
rn_restart_exec() {
    local comment out rc=0 out2 rc2=0
    comment=$(rn_comment "$1" "$( (( RN_RESTART_NOW )) && echo "$RN_RESTART_NOW_BY")")
    info Updates "Restarting now (planned for $(rn_logtime "$P_RESTART_AT")): $comment"
    out=$(systemctl reboot --check-inhibitors=no "--message=$comment" 2>&1) || rc=$?
    if (( rc != 0 )) && [[ "$out" == *nrecognized* || "$out" == *"nknown option"* || "$out" == *"invalid option"* ]]; then
        # systemd before 248 has no --check-inhibitors (and before 240 no --message): -i
        rc=0; out=$(systemctl reboot -i 2>&1) || rc=$?
    fi
    (( rc == 0 )) && return 0
    out2=$(shutdown -r now "$comment" 2>&1) || rc2=$?
    (( rc2 == 0 )) && { info Updates "systemctl reboot refused ($(rn_clean "$out" 200)); shutdown -r now took it"; return 0; }
    RN_ERROR=$(rn_clean "systemctl reboot: ${out:-exit code $rc}; shutdown -r now: ${out2:-exit code $rc2}" 300)
    RN_ERROR_CODE=$rc
    return 1
}

# --- entry points: the jobs (they run in a subshell: they change the plan file and mark it) and the service loop ---

rn_mark_changed() { mkdir -p -m 700 "$RESTART_DIR" 2>/dev/null; : > "$RESTART_DIR/changed" 2>/dev/null; }

# restart_plan_from_job JOB_ID AT PAYLOAD REASON [TEXT]: plans the restart (it replaces one planned before) when
# the payload carries the server's notification policy; fails without one (the caller restarts as before).
# Prints the job output's line; its log lines go to the log files only (the job's output is stdout).
restart_plan_from_job() {
    local now; now=$(date +%s)
    rn_plan_create "$1" "$2" "$3" "$4" "$now" "${5:-}" || return 1
    rn_plan_save >/dev/null || return 1
    rm -f "$RESTART_DIR/dropped"
    rn_mark_changed
    info Updates "Restart planned for $(rn_logtime "$P_RESTART_AT") ($4): deadline $(rn_logtime "$P_DEADLINE") ($P_DEADLINE_REASON), $P_MAX_POSTPONES postpone(s), notice $( (( P_SHOW )) && echo on || echo off)" >/dev/null
    rn_report planned >/dev/null
    local mins=$(( (P_RESTART_AT - now + 59) / 60 ))
    if (( P_SHOW )); then
        echo "Reboot planned for $(date -u -d "@$P_RESTART_AT" '+%Y-%m-%d %H:%M') UTC (in $mins min); signed-on users see the restart notice and may postpone it $P_MAX_POSTPONES time(s), at the latest $(date -u -d "@$P_DEADLINE" '+%Y-%m-%d %H:%M') UTC"
    else
        echo "Reboot planned for $(date -u -d "@$P_RESTART_AT" '+%Y-%m-%d %H:%M') UTC (in $mins min); restart notifications are hidden: it restarts on time without a notice"
    fi
}

# restart_cancel_plan [BY]: withdraws the planned restart (a cancel job; BY: who created it in the console, from the
# job's requested_by - an older server sends none); prints what happened, fails when there was none
restart_cancel_plan() {
    local by="${1:-}"
    if rn_plan_load; then
        rm -f "$RESTART_PLAN_FILE" "$RESTART_DIR/dropped"
        rn_mark_changed
        info Updates "Planned restart withdrawn${by:+ by $by} (job ${P_JOB_ID:--}, it was due $(rn_logtime "$P_RESTART_AT"))" >/dev/null
        rn_report cancelled >/dev/null
        echo "Planned restart${P_JOB_ID:+ (job $P_JOB_ID)} cancelled"
        return 0
    fi
    rm -f "$RESTART_PLAN_FILE"
    local job reason
    if [[ -f "$RESTART_DIR/dropped" ]] && IFS=$'\t' read -r job reason < "$RESTART_DIR/dropped"; then
        rm -f "$RESTART_DIR/dropped"
        echo "Planned restart${job:+ (job $job)} dropped: $reason"
        return 0
    fi
    return 1
}

# rn_reload: the job changed the plan file: the new plan (its notice from the start) or none (notices closed)
rn_reload() {
    rm -f "$RESTART_DIR/changed"
    RN_SHOWN=-1 RN_DELIVERED=-1 RN_NOTICE_SENT="" RN_DUE=0 RN_COUNT_NEXT=0 RN_RESTART_NOW=0 RN_RESTART_NOW_BY="" RN_STARTED=0 RN_WALLED="" RN_REV=$(( RN_REV + 1 ))
    if rn_plan_load; then
        RN_PLANNED=1
    else
        RN_PLANNED=0
        rn_helpers_stop
    fi
}

# restart_resume: at the service's start - the plan kept over an agent restart (RestartCoordinator.ResumeAsync)
restart_resume() {
    local now boot status decision
    now=$(date +%s)
    # helpers of an agent that ended
    systemctl stop 'octofleet-notify-*.service' &>/dev/null
    rm -f "$RESTART_DIR"/notify-*.events "$RESTART_DIR"/notify-*.err "$RESTART_DIR/changed" 2>/dev/null
    rn_plan_load || { rm -f "$RESTART_PLAN_FILE"; return 0; }
    boot=$(awk '/^btime / { print $2 }' "${PROC_DIR:-/proc}/stat" 2>/dev/null)
    if [[ "$boot" =~ ^[0-9]+$ ]] && (( boot > P_CREATED_AT )); then
        info Updates "Restart done (planned for $(rn_logtime "$P_RESTART_AT"), booted at $(rn_logtime "$boot"))"
        rm -f "$RESTART_PLAN_FILE"
        # after a boot the network may need a moment
        ( for _ in 1 2 3 4 5; do rn_report restarted && break; sleep 30; done ) &
        return 0
    fi
    status=$(rn_server_status)
    decision=$(rn_resume_decision "$status" "$now")
    if [[ "$decision" != keep ]]; then
        warn Updates "Kept restart plan dropped (planned for $(rn_logtime "$P_RESTART_AT"), job ${P_JOB_ID:--}): $decision"
        printf '%s\t%s\n' "$P_JOB_ID" "$decision" > "$RESTART_DIR/dropped" 2>/dev/null
        rm -f "$RESTART_PLAN_FILE"
        rn_report cancelled "$decision"
        return 0
    fi
    info Updates "Planned restart resumed: $(rn_logtime "$P_RESTART_AT") (server: ${status:-not reachable})$( (( P_FAILED_AT > 0 )) && echo "; it failed at $(rn_logtime "$P_FAILED_AT") ($P_FAILED_ERROR) - not tried again")"
    if (( P_FAILED_AT == 0 && now >= P_RESTART_AT )) && { rn_after_absence "$now" "" || rn_resumed_overdue "$now"; }; then
        info Updates "The kept plan was overdue: restart at $(rn_logtime "$P_RESTART_AT"), after the full $P_FINAL_COUNTDOWN_MINUTES min countdown"
        rn_plan_save
        rn_report planned
    fi
    RN_PLANNED=1 RN_SHOWN=-1 RN_DELIVERED=-1 RN_NOTICE_SENT="" RN_DUE=0
}

# rn_count_next NOW: the next update of the countdown notice - each minute, in the last one every 10 s
rn_count_next() {
    local left=$(( P_RESTART_AT - $1 ))
    if (( left > 60 )); then echo $(( P_RESTART_AT - 60 * ((left - 1) / 60) ))
    elif (( left > 10 )); then echo $(( P_RESTART_AT - 10 * ((left - 1) / 10) ))
    else echo "$P_RESTART_AT"
    fi
}

# restart_tick NOW: the service loop's step (every second). Cheap until the plan's next step, an answer or a user
# signing on (a glob of logind's session files, no process).
restart_tick() {
    local now="$1" stage
    [[ -e "$RESTART_DIR/changed" ]] && rn_reload
    (( RN_PLANNED )) || return 0
    (( ${#RN_RFD[@]} )) && rn_poll_events "$now"
    (( RN_PLANNED )) || return 0
    # the loop's silences: suspend, hibernate (AgentHeartbeat)
    (( RN_LAST_TICK > 0 && now - RN_LAST_TICK > RN_GAP_AFTER )) && RN_GAP_FROM=$RN_LAST_TICK RN_GAP_TO=$now
    RN_LAST_TICK=$now
    (( RN_STARTED || P_FAILED_AT > 0 )) && return 0
    # a session signed on (or off) since the notice went out: the new one gets the current notice now - only a change
    # of logind's session files runs loginctl
    if (( P_SHOW && RN_SHOWN >= 0 )); then
        rn_session_ids
        if [[ "$RN_IDS" != "$RN_IDS_SEEN" ]]; then
            rn_show "$now" "$RN_SHOWN" 0 1; rn_notice_update "$RN_SHOWN" $?
        fi
    fi
    (( RN_RESTART_NOW || now >= RN_DUE )) || return 0
    # missed while the PC was not running: the grace period or as soon as it is back - the countdown first
    if (( ! RN_RESTART_NOW && now >= P_RESTART_AT )); then
        local last=""
        (( RN_GAP_FROM > 0 && RN_GAP_FROM <= P_RESTART_AT && RN_GAP_TO >= P_RESTART_AT )) && last=$RN_GAP_FROM
        local was=$P_RESTART_AT
        if rn_after_absence "$now" "$last"; then
            rn_plan_save
            info Updates "The restart planned for $(rn_logtime "$was") was missed (the PC was not running); now $(rn_logtime "$P_RESTART_AT") ($P_DEADLINE_REASON)"
            rn_report planned
            RN_SHOWN=-1 RN_DELIVERED=-1 RN_NOTICE_SENT="" RN_DUE=0 RN_WALLED=""
            return 0
        fi
    fi
    if (( RN_RESTART_NOW || now >= P_RESTART_AT )); then
        if rn_restart_exec "$now"; then
            RN_STARTED=1
            return 0
        fi
        P_FAILED_AT=$now P_FAILED_CODE=$RN_ERROR_CODE P_FAILED_ERROR=$RN_ERROR RN_RESTART_NOW=0
        rn_plan_save
        error Updates "Restart failed (planned for $(rn_logtime "$P_RESTART_AT"), job ${P_JOB_ID:--}): $RN_ERROR; reported to the server, not tried again by itself"
        rn_report failed
        rn_notify_all "$now" 0
        return 0
    fi
    stage=$(rn_stage "$now")
    if (( RN_SHOWN < stage )); then
        if (( P_SHOW )); then
            local rc=0
            rn_show "$now" "$stage" || { rc=1; (( RN_GRAPHICAL )) || info Updates "No restart notice: nobody signed on at a desktop; it is shown when a user signs on, the restart stays at $(rn_logtime "$P_RESTART_AT")"; }
            rn_notice_update "$stage" "$rc"
        elif (( stage == 2 )); then
            # notices hidden: one wall message before the restart, so terminals are not cut off without a word
            local wl; wl=$(rn_lang "${LC_ALL:-${LC_MESSAGES:-${LANG:-}}}")
            rn_wall "Octofleet: $(rn_t "$wl" "This computer restarts at" "Dieser Computer startet neu um" "Este equipo se reinicia a las") $(rn_when t "$P_RESTART_AT" "$wl" "${LC_ALL:-${LC_TIME:-${LANG:-}}}")"
        fi
        RN_SHOWN=$stage RN_COUNT_NEXT=$(rn_count_next "$now")
    elif (( stage == 2 && now >= RN_COUNT_NEXT )); then
        # the countdown's time left - also to a session that signed on since; the wall to terminals at 10, 5 and
        # 1 min (like shutdown -r)
        local left=$(( P_RESTART_AT - now )) mark wall=0
        for mark in 10 5 1; do
            if (( left <= mark * 60 && left > mark * 60 - 60 )) && [[ " $RN_WALLED " != *" $mark "* ]]; then
                RN_WALLED+=" $mark" wall=1
            fi
        done
        if (( left > 60 )) || (( wall )); then rn_show "$now" 2 "$wall"; rn_notice_update 2 $?; else rn_notify_all "$now" 2; fi
        RN_COUNT_NEXT=$(rn_count_next "$now")
    fi
    RN_DUE=$(rn_next_wake "$now")
    (( stage == 2 && RN_COUNT_NEXT < RN_DUE )) && RN_DUE=$RN_COUNT_NEXT
    return 0
}

# The session helper (python3, standard library only; see the block's description above): commands on stdin,
# events on stdout, one JSON object per line
IFS= read -r -d '' NOTIFY_HELPER_PY <<'PYEOF'
import json, os, select, socket, struct, sys

# Octofleet restart notice helper: one D-Bus connection to the user's session bus that sends the
# notifications (org.freedesktop.Notifications) and receives their answers. Current GNOME sends
# ActionInvoked and NotificationClosed only to the connection that sent the notification, so sending
# and listening must share it. Standard library only. Commands on stdin, events on stdout, one JSON
# object per line. Ends on EOF (its notification closed with it) or "quit".

BUS, NOTIF, NPATH = "org.freedesktop.DBus", "org.freedesktop.Notifications", "/org/freedesktop/Notifications"


def out(**event):
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


def split_sig(sig):
    """The single complete types of a signature"""
    types, i = [], 0
    while i < len(sig):
        j = i
        while sig[j] == "a":
            j += 1
        if sig[j] in "({":
            depth, close = 0, {"(": ")", "{": "}"}[sig[j]]
            k = j
            while True:
                if sig[k] in "({":
                    depth += 1
                elif sig[k] in ")}":
                    depth -= 1
                    if depth == 0:
                        break
                k += 1
            j = k
        types.append(sig[i:j + 1])
        i = j + 1
    return types


ALIGN = {"y": 1, "b": 4, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8, "d": 8, "s": 4, "o": 4, "g": 1,
         "a": 4, "(": 8, "{": 8, "v": 1, "h": 4}
FMT = {"y": "B", "b": "I", "n": "h", "q": "H", "i": "i", "u": "I", "x": "q", "t": "Q", "d": "d", "h": "I"}


class Writer:
    def __init__(self):
        self.buf = bytearray()

    def pad(self, n):
        self.buf += b"\0" * (-len(self.buf) % n)

    def put(self, t, v):
        self.pad(ALIGN[t[0]])
        c = t[0]
        if c in FMT:
            self.buf += struct.pack("<" + FMT[c], int(v))
        elif c in "so":
            data = v.encode()
            self.buf += struct.pack("<I", len(data)) + data + b"\0"
        elif c == "g":
            data = v.encode()
            self.buf += struct.pack("<B", len(data)) + data + b"\0"
        elif c == "v":
            sig, value = v
            self.put("g", sig)
            self.put(sig, value)
        elif c == "a":
            self.buf += b"\0\0\0\0"
            at = len(self.buf)
            self.pad(ALIGN[t[1]])
            start = len(self.buf)
            items = v.items() if t[1] == "{" else v
            for item in items:
                self.put(t[1:], item)
            struct.pack_into("<I", self.buf, at - 4, len(self.buf) - start)
        elif c in "({":
            for sub, value in zip(split_sig(t[1:-1]), v):
                self.put(sub, value)


class Reader:
    def __init__(self, data, endian):
        self.data, self.pos, self.e = data, 0, endian

    def align(self, n):
        self.pos += -self.pos % n

    def get(self, t):
        self.align(ALIGN[t[0]])
        c = t[0]
        if c in FMT:
            f = struct.Struct(self.e + FMT[c])
            v = f.unpack_from(self.data, self.pos)[0]
            self.pos += f.size
            return bool(v) if c == "b" else v
        if c in "so":
            n = struct.unpack_from(self.e + "I", self.data, self.pos)[0]
            v = self.data[self.pos + 4:self.pos + 4 + n].decode("utf-8", "replace")
            self.pos += 5 + n
            return v
        if c == "g":
            n = self.data[self.pos]
            v = self.data[self.pos + 1:self.pos + 1 + n].decode()
            self.pos += 2 + n
            return v
        if c == "v":
            sig = self.get("g")
            return self.get(sig)
        if c == "a":
            n = struct.unpack_from(self.e + "I", self.data, self.pos)[0]
            self.pos += 4
            self.align(ALIGN[t[1]])
            end, items = self.pos + n, []
            while self.pos < end:
                items.append(self.get(t[1:]))
            return dict(items) if t[1] == "{" else items
        if c in "({":
            return tuple(self.get(sub) for sub in split_sig(t[1:-1]))
        raise ValueError("type " + t)


class Bus:
    def __init__(self, address):
        path = None
        for part in address.split(";"):
            if part.startswith("unix:"):
                kv = dict(x.split("=", 1) for x in part[5:].split(",") if "=" in x)
                if "path" in kv:
                    path = kv["path"]
                elif "abstract" in kv:
                    path = "\0" + kv["abstract"]
                if path:
                    break
        if not path:
            raise OSError("no unix socket in the bus address " + address)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(path)
        self.sock.sendall(b"\0AUTH EXTERNAL " + str(os.getuid()).encode().hex().encode() + b"\r\n")
        line = b""
        while not line.endswith(b"\r\n"):
            chunk = self.sock.recv(1)
            if not chunk:
                raise OSError("the bus closed the connection")
            line += chunk
        if not line.startswith(b"OK"):
            raise OSError("bus authentication refused: " + line.decode(errors="replace").strip())
        self.sock.sendall(b"BEGIN\r\n")
        self.serial, self.inbuf, self.pending = 0, b"", []

    def send(self, mtype, path, iface, member, dest=None, sig="", args=(), flags=0):
        self.serial += 1
        body = Writer()
        for t, v in zip(split_sig(sig), args):
            body.put(t, v)
        fields = [(1, ("o", path)), (3, ("s", member))]
        if iface:
            fields.append((2, ("s", iface)))
        if dest:
            fields.append((6, ("s", dest)))
        if sig:
            fields.append((8, ("g", sig)))
        head = Writer()
        head.buf += struct.pack("<cBBBII", b"l", mtype, flags, 1, len(body.buf), self.serial)
        head.put("a(yv)", fields)
        head.pad(8)
        self.sock.sendall(bytes(head.buf) + bytes(body.buf))
        return self.serial

    def call(self, path, iface, member, dest, sig="", args=(), flags=0):
        return self.send(1, path, iface, member, dest, sig, args, flags)

    def messages(self):
        """The messages received so far (reads what the socket has); None when the bus closed"""
        data = self.sock.recv(65536)
        if not data:
            return None
        self.inbuf += data
        found = []
        while len(self.inbuf) >= 16:
            e = "<" if self.inbuf[0:1] == b"l" else ">"
            mtype, _flags, _ver, blen, _serial, flen = struct.unpack_from(e + "BBBIII", self.inbuf, 1)
            hlen = 16 + flen + (-(16 + flen) % 8)
            if len(self.inbuf) < hlen + blen:
                break
            r = Reader(self.inbuf[:hlen], e)
            r.pos = 12
            fields = dict(r.get("a(yv)"))
            sig = fields.get(8, "")
            body = Reader(self.inbuf[hlen:hlen + blen], e)
            try:
                args = tuple(body.get(t) for t in split_sig(sig))
            except (ValueError, struct.error, IndexError):
                args = ()
            found.append({"type": mtype, "reply": fields.get(5), "member": fields.get(3), "iface": fields.get(2),
                          "error": fields.get(4), "args": args})
            self.inbuf = self.inbuf[hlen + blen:]
        return found

    def wait_reply(self, serial, timeout=10.0):
        """Blocks until the reply to `serial` (startup only); other messages are kept for later"""
        while True:
            for m in self.pending:
                if m["reply"] == serial and m["type"] in (2, 3):
                    self.pending.remove(m)
                    return m
            if not select.select([self.sock], [], [], timeout)[0]:
                raise OSError("no answer from the bus")
            got = self.messages()
            if got is None:
                raise OSError("the bus closed the connection")
            self.pending.extend(got)


def session_lang(bus):
    """The language (LC_MESSAGES) and the locale for times and dates (LC_TIME) of the user's session: the
    user's systemd manager environment (desktops import their locale there), else this process's"""
    env = {}
    try:
        m = bus.wait_reply(bus.call("/org/freedesktop/systemd1", "org.freedesktop.DBus.Properties", "Get",
                                    "org.freedesktop.systemd1", "ss", ("org.freedesktop.systemd1.Manager", "Environment"),
                                    flags=2), 5)  # NO_AUTO_START
        if m["type"] == 2 and m["args"]:
            env = dict(x.split("=", 1) for x in m["args"][0] if "=" in x)
    except (OSError, ValueError):
        pass
    def pick(keys):
        for key in keys:
            value = env.get(key) or os.environ.get(key)
            if value:
                return value
        return ""
    return pick(("LC_ALL", "LC_MESSAGES", "LANG")), pick(("LC_ALL", "LC_TIME", "LANG"))


def escape(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main():
    try:
        bus = Bus(os.environ.get("DBUS_SESSION_BUS_ADDRESS") or "unix:path=/run/user/%d/bus" % os.getuid())
        bus.wait_reply(bus.call("/org/freedesktop/DBus", BUS, "Hello", BUS))
        bus.wait_reply(bus.call("/org/freedesktop/DBus", BUS, "AddMatch", BUS, "s",
                                ("type='signal',interface='%s',path='%s'" % (NOTIF, NPATH),)))
        m = bus.wait_reply(bus.call(NPATH, NOTIF, "GetCapabilities", NOTIF))
        if m["type"] != 2:
            raise OSError("no notification server: " + str(m["error"]))
        caps = list(m["args"][0]) if m["args"] else []
        m = bus.wait_reply(bus.call(NPATH, NOTIF, "GetServerInformation", NOTIF))
        info = list(m["args"]) if m["type"] == 2 else ["", "", "", ""]
    except (OSError, ValueError, struct.error) as exc:
        out(event="error", message=str(exc))
        return 1
    lang, time = session_lang(bus)
    out(event="ready", caps=caps, server=info[0], vendor=info[1], version=info[2], lang=lang, time=time)
    icon = os.environ.get("OCTOFLEET_ICON", "")
    # each notice carries the agent's revision of the plan; one answer per notice and revision (a server may
    # deliver a click twice, the agent drops answers for replaced notices and older revisions)
    current, ours, calls, revs, answered = 0, set(), {}, {}, set()
    stdin = sys.stdin.buffer
    inbuf = b""

    def handle(m):
        nonlocal current
        if m["type"] in (2, 3) and m["reply"] in calls:
            what, rev = calls.pop(m["reply"])
            if m["type"] == 3:
                out(event="error", message="%s: %s" % (what, m["error"]))
            elif what == "notify" and m["args"]:
                current = m["args"][0]
                ours.add(current)
                revs[current] = rev
                out(event="shown", id=current, rev=rev)
        elif m["type"] == 4 and m["iface"] == NOTIF and m["args"] and m["args"][0] in ours:
            if m["member"] == "ActionInvoked":
                nid, key = m["args"][0], m["args"][1] if len(m["args"]) > 1 else ""
                if (nid, revs.get(nid)) in answered:
                    sys.stderr.write("action %s for notice %d repeated: dropped\n" % (key, nid))
                    return
                answered.add((nid, revs.get(nid)))
                out(event="action", id=nid, key=key, rev=revs.get(nid))
            elif m["member"] == "NotificationClosed":
                if m["args"][0] == current:
                    current = 0
                out(event="closed", id=m["args"][0], reason=m["args"][1] if len(m["args"]) > 1 else 0)

    def close():
        if current:
            calls[bus.call(NPATH, NOTIF, "CloseNotification", NOTIF, "u", (current,))] = ("close", None)

    for m in bus.pending:
        handle(m)
    bus.pending = []
    while True:
        ready = select.select([stdin, bus.sock], [], [])[0]
        if bus.sock in ready:
            got = bus.messages()
            if got is None:
                out(event="error", message="the session bus closed the connection")
                return 1
            for m in got:
                handle(m)
        if stdin in ready:
            chunk = os.read(stdin.fileno(), 65536)
            if not chunk:
                close()
                return 0
            inbuf += chunk
            while b"\n" in inbuf:
                line, inbuf = inbuf.split(b"\n", 1)
                try:
                    cmd = json.loads(line.decode("utf-8", "replace"))
                except ValueError:
                    continue
                what = cmd.get("cmd")
                if what == "notify":
                    actions = []
                    if "actions" in caps:
                        for key, label in cmd.get("actions") or []:
                            actions += [str(key), str(label)]
                    body = str(cmd.get("body", ""))
                    if "body-markup" in caps:
                        body = escape(body)
                    hints = {"urgency": ("y", int(cmd.get("urgency", 1))), "category": ("s", "system")}
                    if cmd.get("resident"):
                        hints["resident"] = ("b", True)
                    if icon:
                        hints["image-path"] = ("s", icon)
                    calls[bus.call(NPATH, NOTIF, "Notify", NOTIF, "susssasa{sv}i",
                                   ("Octofleet", current, icon, str(cmd.get("summary", "")), body, actions, hints,
                                    int(cmd.get("timeout", -1))))] = ("notify", cmd.get("rev"))
                elif what == "close":
                    close()
                elif what == "quit":
                    close()
                    return 0


sys.exit(main())
PYEOF

# The octopus (128 x 128 PNG) for the notification's icon (rn_ensure_icon)
NOTIFY_ICON_PNG="iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAYAAADDPmHLAAAACXBIWXMAADsOAAA7DgHMtqGDAAARoElEQVR4nO1dCZQVxRVts5jF
JCZqXLJooiBqIi7AAPOr/k8cMC4RRUWNIB4xEYxKXOLRqGGiBvi/agARBMUlHkWjGBckahKNAm6gccGNE1Fxi6ggHAERBpib8/r3
wMyf7v6vuvv/7r/cc945c2ama3nvVdWr915VWVYdddRRRx0JBZQYACXvypMYEHd76igjoOShUHIzlIRDm+tKYIgJGXTTaZygJf6k
JO7SAs8piTe1wAotscEmgRXO757TErPs/xUYohqxlxUTAGsb5OSiDsJvp7vialNFoHk/bNuSxiAtMc0WqgRC0htUlk7hKCq7XP2A
kse5CL+uAF7IpdFdSWSVxEcRCB0etFJJXJdN4ScxjX5ApQaXsu6Kg87gp0riXiXRVkLBoyM5dd1TKkVAVhzvMfpfQbP1hVLUWXEY
n8GPtMBtWmJzuQSvuxLVfavujz0iHf1KvuihAMdZtQ5Y2KZF4AwtsTpGwaOAPtMCFzVbCD0666O/yKhXAvMSIHB4LA2PZVPYPbDw
66PfG7k0ZIkNPHjRxEOAG4cCM0fmiX6eNMDj//Pby0MCKUB97XeHEjhHC2yMS/gzzwBuO7Mz0e/obx4zQasW+K2R8Ouj30P4EpfH
Oa3fOLSr8NuJ/lZkSciyFUClBrsafrQdhLWNVYvQAlfEKXwt81O+lwLQ3xhl5Dh9dfz9kVr+yKUHVWwcIe6Rr6NTAKI/BVKAgKMf
Kt0fOflEQXmVE0dQKQyPW/CasQTccLKB40jgFEbUryDwIw814RtaxN5Q4m7kZFvFupGVQEoJrI9b8NohsvZNjUAP2pATyJQi9Iux
fXdBTk5DTrZ6CL4yFED3x85xbfW0wTaQRr6h8PMksGyswHej4hf0wO2QE2OgxJoigq+MJUAL/C1uYetSk8B9YfmE5syXoORI5MQy
huCBnFiMrPyFlWRoidNjF44sG50alE8kSFugPMGTgowkhbEqYOr/NAGCQTlICawKshS4GIoeJNbYS4MeuJ1VCdAC18YtFF1uEphq
yicfX0H7trHVNgbH9t3FqhRk09g3LjevjlcBNprmE3gqgL3tE3fTNtCqNCiB2bELQ8ZG94ReAmyHT7q/VYloEdg75oQOxEnkIGrJ
YB8TnnXyFeTSg6xKRk2u/TK8LVAVGNeEHe1MmrgFIGOeBQTWjhf4jlVrUAJnxs18nRCiFDer1qAl5sbNeJ0QUhKPWLUElcGuSmBT
3IzXCSHixVV9sUsgYzAnH2ZTUvICtMSouJmeNGqR+HX0HsGEBoWUxO1hmDXlSOAfWWDJ48An7wCtn+eJfl4yH3hoPDDliOiEM6UM
9SmJWyLzCBaneMPCSuDdoLH5x68HNqxFUaxfC8yf4ZO9m7T6BJbWhALYJ3oCMGj6YGDZYhjjo9eB645Pfn06vwz8sOqXAJ3GsaaM
ufZYYM3HCIzVHwPTj01ufbpdAQSOqXojkI5QmU7DH/4XoUGjeVJT8urTHUhJ/N6qdmiJGSZMeeIGRIb51yavPt1RAQSmW9UOLfCo
ifVdzABrbd2IRx97GlOvucUm+nnjxk2ehpqftT6lzPW50MNWtUMLvMZlCG29/PDUU8/hoF5HYfsdDuxEB/cehKefft71m4fGJac+
3ZVesaodJltA2nf7CWPn3Ro6CWLY8Atw56wHMPSU8+2/Pb3ghS7fvT4vOfXprjbA21a1g65Z4TJk1fve03DhSNx7nyb79+1/796j
Cb36HN1leibnTVLq04UksMKqdtgnZ5kMaV3nLhBadwunYRJAoUDo93PnLewszHXJqU93pQ1WtSMKBZh89c1dBEJ08rDz7Cn5V0PP
3fK7KVNv6fQtGXlJqU/XogKYLAEr33UXCDHZTSBuRJY6d0peWeb6anMJMDEC5/OnZC8qnJJ9jcD55a2vNo1Ag20gRdncQIYWbb2K
CaN3wzFdjLIHxyanPl2L20BTRxA5U9xA++7CbVlHor8tWPhip2/WrwGuPjw59emadAQZuoIpxOoF2nfT1sttJBYKgzBvevLq0zXo
CjYLBjX5h2Vpyn1s7gJcM+1Wm2gNdnPNfvAaMxjUVN76ai8YFCAcTKFVCrEGxeqP8vH9pNanA4SDKxZ0raopY2yhDM6PqnImhHxQ
xvpMEkIqHoFTwpryIVYvQ63QAKM1ONBNHjKG+gxSwioeoZNCj8hH2WjfbidprssT/Uz7btp6GVrfiLs+k6TQioeSGBmVcKqITrdq
BXQIon4wBB2n/410S4pVSzBxCFU9CfzTqjXUlwEEOhVUNZjQDzvUj4ejuo6HTz4MX6HbMLXEhUriGi3wgJJ4lV7v2kICi+lhBfup
FYkXopxK6dzDRb1es0mJtujKFW1by41++n/O4cVchzdbeSXxqsPDa4inWiJNPLaShMkN+JZz2PPhuEc0Cej4PSfadNq+szC2cXXo
Msc2rsaIfe/cUi7VEWcficdK4F/E81wjvhn3/T4zlMCamBniqgBEJ3abhot75e9UDDabLLbL6FhmAhRgaxvzvJ9BT+aVTfDZAdhe
CbQ4r27GzoRCoZ174EIM2fOqTkI7tcdMXNLnTXYZl/R+A8N73NqpDCqTyo58CYiGNpBMSDYlFT69haMEPkxAh32pue8yDOt+YycB
Eg3tfgPO2v9RXNawFFf0+wRZ0WoT/Xxpw1Kc1fNR+3+6fneTXWbc/SqqvHnZBHqvqOhTbbZhV0G3emTFBow+4AmcuNeULgLl0ol7
TcXoA560y4q7P2zKX7p5IcksMgVwrFBUIo1PrcM5B8zDSQVruR+d1G06zuk53/427vbHfv2ckhgbe2ci2sqNaXjPVoYR+8zCKT1u
tmcHomE9bsaIfe+y/zam4f1It5Ax059DCd95oTPuTtRJxuBlnCiwZ6gtnsBGcmxoiYeUwA306jYRPZigJBYk8WUQHaPxRjxxeGPz
iXjm8G5xmMu0HRn+2Ej49AZuwCdaV9vXv6Zw+NQMvlGsnmwGP7BTxAQmKYG3akjgbymJidR34kExPhEviaf2AArwZjJ5Xo2MwpY0
BhlWsI6eeQvrmVICV5bzGXhdbsFLtFEfw/CIeEy8Jp4b1n+kiSDYo18JvExewVCdkjg4yY9C66gVQWAe9TkMz4jnxHuDeufyhNGI
3uxCBRaGGfUUR3CmtVq8Mn4z9Z14EJR/xHuSAbfOFoFeRQulrQNLiyXepxu/gzZeCQzQEu8kQBCImd4hXgTlY0sGO2mJ/7Fkxll+
lMAzTAU4OkiDbYNGYlqgtV7ELiyUghxeTOMYzq5KIHAMk38LfQualMG3OdOxEngpiKuR4tkU546b4UklledN2pSvJAuSCUNum3wD
RmSYMBv7B+NtZf4x6Fpc6xHANriceGbC45zAJSwla8SBfoX8klWIQMow9euhBDC2rKRCbmeVxIPEO7YCpCFDbwe5rt9sCruzhJ9B
NyWwJBQzBeZriUVxC1Sb0yKn7WH6/jrxMMo7mJXAbzwLoT+yCslg16LCT6Gflvg4xAig/MEhWuC2BAgTgfogMJP6ENLu+Zh4WYzf
EyV2Cx0b0GmcwCkk14gefo2hxFDKdg3ItPW0nlHyYyWHoXU7CUx1kmUvob4F5MlancLP/HhOz88xyxriWYgSOCzsMWZqaFDha4ln
21/TVBJ/LJVQlMQnSmA5CcSh5fS7EirCZdQn6hv1sRRKoFIYzJKdhPcr4jSymY0Z59qIRhwYMIJI+YWXNWdgv3JNr2sHECrr+jl7
K+Riw2RT2J2b8WRy1Z3z/20qheFUD/WR+howp3K1lxWvBcazFMDPbe/sJ1cxCppT+O2Efvi+FngvgGa/NCGFAzptRQU+NyznWS1w
B1MY93v1X0ncz6ovX5fZSBb4vKP/n/rM2bu7lPMe8bqLAkjMYfB6VVH/jZPfb6QAtlYLPGUsfIlbmnvh650ekxRYaqhA8+gpdu79
g7k0jvDqey6NI5j1rrSfvDcNYAks7eg+p747h0JMleCp9tnSRAFYl1ApgUsZTL+04JsrDYW2qSWN3wUegVsV6BGbicxrZygO7+dg
ac7nQfDyEqjOgdhOCfzbsM1dZiAtcJ6xk0zgirBy8w4uCKzwqXgF/U9BKJedLUxxbDcjMpfCCEMlmjehH75mcuGEkri4WP+VxMXM
sm6n/6c2BJgJTutSbwqDTWL8ziA6KKjc/JUgBeFaGBWSggjxAuhnuTR+7ubEUBKfGpSziOIW9G1zBl/lZMnYWzDGGXydn9o527XV
VDd9Q20xWc/tvvbHHl3qljjE5HgdZfoElVtxJchgJ8e/TGvLHPq5UIO4ruMtAvA4tKAEZhuMnvdyjfiecSRM4h5u37XEPZwyO85k
ZJhRiNygH/e58l2gyWSHQDIwlVtkoIsNDFKhhrmVoSQONVGiQq8YedtY36ZxMrdfKo2Tme2Z6eL9ZAvPKw+AeMWOJcR1uQQdSOQ2
UglMcStj1hB80T4CzR01EqM6fu94C4svHQKfm2TeTKYTz4ytKNVdeFzb8FncV4gHbm0gnnEHFzdeECmUwPlM4S9pXysL0SIx1GC0
zC78nuyJoN8y+jebU7abTWOypHnNTI5xyQukCZxnlRvMfSdp6HFeWy4aAUwBLnd7XVsLjGF+77r8+IG+YTJ/jMfr6MuZbXvZyzlD
vAvr3CoZmAc73vDad1NKWZhtE9dpRW7bIMems3QMnufydXWu0LVv7P6lcFQYvwQdLLHKCcefzUkdu8qrDCXwd+YIecZNiagNnLgD
nbgJ2k9Fp3WKt29NoVeuQxbUf5hKMMeHT1cxvt/sZUuUBDTFBTHaOm2ZmM4jtzWWoNPow5w9dNB+agHNqiONPq7f5/f1nDZudPPv
27wWOJNThtsSWTLYPntex0a7fa/TuICpQE94tcFxnxYtg045Be1nC/eElI8Rxo6RpHGBx/ejOd+3O8bKAvvCCMaBxXZ3adBLIv1S
z5XA9Yzv28KcXRjXhB05W11qS9g4PfHE9XuJvzK+3xDphRAcsIImtJcucL/ablOOcSWwzG1tNVEiOlkbQT8XBxUe4bpe+DL1haGs
rYW+CuId0x/xplVuKImbWKO4IAJFGSnM0T+xSP1vl2L/H2RPX+y1Lzr9zOlzSxoDTSN8Tv03WeUG111aaOHSmQLmd56XHTXvh205
RmQxJeLAPsZdXNE2UZuKHIMzjlayfS0Gbu7I4BzxWmmqAErgTgZD1/sx1LmjkKNEZ4ftp5Y4O2yqFbmLWTECgTuMs3wol3EgtrPi
AOf+oMIlgGMV0/7Zr146PsVSgBQOD9tHncLhTGXzPdKlBJ5n8OpJ4yQPibFWXLBj537ZtC5JCKyUr4KREHRK5eTTF4MT4Ss+DRc5
4cua+QqMuWJJHjbv435nwDQJgZN0qiQmRzEqw17CYHResshsw4nukUALv4s0yaNUMElC8E1b2tq5SX71ceMIE9LYP2zfJqSxfxTH
5TkuXQoguX1b1iSPUoNz1WyxbY19ZCyCE0wcGJyVGBJ62yywzKp2cN4IUBKP+5XBTQPLSjSEbW9WoiGKRx/Jrc0o5wWr2qEk7mWM
pvV+GTxswyzgLSaBlhsfg5NCy5xtIPHGqnZw7yDyDbDwXx8dFUF7R7HqcsnyDZA9FeoKuYqAk/XKYcYqL0PHyQVsC3qG0QRKYBxj
5LZ5PeVCfWAet0NJrnpPGpxcN9YBUr+TLKzdBOcoVBGwjsoJrPD6nuvP73jOoOphXycbMlOGc/sGZe2GyZSZlc9a5mQdz/dsJ9ef
LzDdqhUogZ7MlHK/VCnFZGzPMO3UvDqUVxlMf35bFD6LioIW+EuYJYCdaGF4o1mQyCW1xfIA059f/nBu3HCSHQIfZuTmJSqJF4O2
UUm8GPbOJM6hzdj9+XEhrJ+bbtHiCIjuzzFuW4Z35w61odT9rGqE8XNzr0Vpv6PHBDp/jQtHAcaXup91eICuWWEqgKcxGdZ673i9
TR0xgJW0WSIFUBEkndYREkqgOZKrUQrAvHKlufC7OsqMSK9GKUO5dZQApbKyW+rWe+WgVFZ2S916r6OOOuqoo446qhD/B7v/aUYm
OyJjAAAAAElFTkSuQmCC"
# --- end restart notice ---

# next_push_time EXIT_CODE NOW FAILURES [FIRST]: when the next inventory push is due.
# After a successful push: PUSH_INTERVAL +/- 10 %; after the first one since the start (FIRST=1)
# a random 50-150 % of PUSH_INTERVAL, so nodes started together (agent update, power cut) spread
# over a whole interval instead of pushing in the same second every time (#283).
# After a failed one: PUSH_RETRY_INTERVAL, doubled for every earlier failure in a row (FAILURES) up
# to PUSH_INTERVAL, plus a random 0-50 %. When the server comes back after an outage, a large fleet
# then does not retry in lockstep every minute.
next_push_time() {
    if (( $1 == 0 )); then
        if (( ${4:-0} == 1 )); then
            echo $(( $2 + PUSH_INTERVAL * (500 + RANDOM % 1001) / 1000 ))
        else
            echo $(( $2 + PUSH_INTERVAL * (900 + RANDOM % 201) / 1000 ))
        fi
        return
    fi
    local delay=$(( PUSH_RETRY_INTERVAL << ($3 > 6 ? 6 : $3) ))
    (( delay > PUSH_INTERVAL )) && delay=$PUSH_INTERVAL
    echo $(( $2 + delay + RANDOM % (delay / 2 + 1) ))
}

# job_time_limit JOB PAYLOAD [DEFAULT]: a job's time limit in seconds - the payload's "timeout", else the
# job's timeoutSeconds (the server sends the job's timeout_seconds, 300 when it has none), else DEFAULT
# (300). Only whole numbers from 1 to 86400 count; anything else is skipped. run, script/shell, the package
# jobs and the package installs of service_reconcile use it (patch jobs have their own defaults).
job_time_limit() {
    local value
    for value in "$(jq -r 'if type == "object" then (.timeout // empty | tostring) else empty end' <<< "$2" 2>/dev/null)" \
                 "$(jq -r '(.timeoutSeconds // .timeout_seconds // empty) | tostring' <<< "$1" 2>/dev/null)"; do
        if [[ "$value" =~ ^[0-9]{1,6}$ ]] && (( 10#$value > 0 && 10#$value <= 86400 )); then
            echo $(( 10#$value ))
            return
        fi
    done
    echo "${3:-300}"
}

# limit_note EXIT_CODE ELAPSED LIMIT: the line added to a job's output when the time limit stopped it
# (timeout's exit code 124 after at least LIMIT seconds - a command that exits 124 by itself is not one)
limit_note() {
    [[ -n "${3:-}" ]] && (( $1 == 124 && $2 >= $3 )) && printf '\nStopped after %s s (job time limit)' "$3"
    return 0
}

# run_powershell_job PAYLOAD TIMEOUT: a `powershell` job, as the Windows agent runs it - `command` (a string) or
# `script` with `pwsh -NoProfile -NonInteractive -Command`; an argument list that starts with pwsh/powershell as it
# is (pwsh for powershell), any other list joined into one command. NO_COLOR=1: pwsh colors its errors with
# terminal codes even when its output is captured, and they would end up in the job's output. Without PowerShell
# (pwsh) on the node the job fails with 127 and says so - nothing else is run.
run_powershell_job() {
    local payload="$1" limit="$2" pwsh_bin kind script
    pwsh_bin=$(command -v pwsh 2>/dev/null) || pwsh_bin=""
    if [[ -z "$pwsh_bin" ]]; then
        echo "PowerShell (pwsh) is not installed on this node"
        return 127
    fi
    kind=$(jq -r 'if type == "object" then (.command | type) else "" end' <<< "$payload" 2>/dev/null)
    if [[ "$kind" == "array" ]]; then
        local -a argv=()
        mapfile -d '' -t argv < <(jq -j '.command[] | tostring, "\u0000"' <<< "$payload")
        (( ${#argv[@]} )) || { echo "Missing command"; return 1; }
        case "${argv[0],,}" in
            pwsh|*/pwsh|powershell|powershell.exe|*/powershell)
                NO_COLOR=1 timeout -k 10 "$limit" "$pwsh_bin" "${argv[@]:1}" 2>&1; return ;;
        esac
        script="${argv[*]}"
    elif [[ "$kind" == "string" ]]; then
        script=$(jq -r '.command' <<< "$payload")
    else
        script=$(jq -r 'if type == "object" and (.script | type) == "string" then .script else "" end' <<< "$payload" 2>/dev/null)
    fi
    [[ -n "$script" ]] || { echo "Missing command"; return 1; }
    NO_COLOR=1 timeout -k 10 "$limit" "$pwsh_bin" -NoProfile -NonInteractive -Command "$script" 2>&1
}

execute_job() {
    local job="$1"
    local instance_id=$(echo "$job" | jq -r '.instanceId // .instance_id')
    local job_name=$(echo "$job" | jq -r '.jobName // .job_name')
    local command_type=$(echo "$job" | jq -r '.commandType // .command_type')
    local command_payload=$(echo "$job" | jq -r '.commandPayload // .command_payload')
    # the job (not the run): a restart plan names it, the server checks a kept plan by it
    local RN_JOB_ID
    RN_JOB_ID=$(jq -r '.jobId // .job_id // empty' <<< "$job" 2>/dev/null)
    
    # Mark job as started. The server answers with the run's stored state: servers that keep a cancel
    # (a run cancelled after the agent fetched it) answer "cancelled" - then the job is not run and no
    # result is sent, the run stays cancelled. Older servers always answer "running".
    local start_answer
    start_answer=$(curl -sS -X POST \
        -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/jobs/instances/${instance_id}/start" 2>/dev/null) || true
    if [[ "$(jq -r 'if type == "object" then (.status // empty) else empty end' <<< "$start_answer" 2>/dev/null)" == cancelled ]]; then
        info Jobs "Job $instance_id ($command_type) was cancelled before it started: skipped"
        return 0
    fi
    # logged after the answer, so a skipped run does not log "started"
    info Jobs "Job $instance_id started: $job_name (type $command_type)"
    
    local start_time=$(date +%s)
    local output=""
    local exit_code=0
    local timeout_seconds
    timeout_seconds=$(job_time_limit "$job" "$command_payload")
    
    case "$command_type" in
        run)
            local command_kind
            command_kind=$(jq -r '.command | type' <<< "$command_payload" 2>/dev/null)
            if [[ "$command_kind" == "array" ]]; then
                local -a argv=()
                mapfile -d '' -t argv < <(jq -j '.command[] | tostring, "\u0000"' <<< "$command_payload")
                if (( ${#argv[@]} )); then
                    output=$(timeout -k 10 "$timeout_seconds" "${argv[@]}" 2>&1) || exit_code=$?
                else
                    output="Missing command"; exit_code=1
                fi
            elif [[ "$command_kind" == "string" ]]; then
                local script
                script=$(jq -r '.command' <<< "$command_payload")
                if [[ -n "$script" ]]; then
                    output=$(timeout -k 10 "$timeout_seconds" bash -c "$script" 2>&1) || exit_code=$?
                else
                    output="Missing command"; exit_code=1
                fi
            else
                output="Missing command"; exit_code=1
            fi
            ;;
        shell|script)
            local script=$(echo "$command_payload" | jq -r '.script // .command // ""')
            if [[ -n "$script" ]]; then
                output=$(timeout -k 10 "$timeout_seconds" bash -c "$script" 2>&1) || exit_code=$?
            else
                output="Missing script"; exit_code=1
            fi
            ;;
        powershell)
            output=$(run_powershell_job "$command_payload" "$timeout_seconds") || exit_code=$?
            ;;
        inventory|inventory_push)
            output=$(push_inventory 2>&1) || exit_code=$?
            ;;
        restart-agent)
            output=$(schedule_restart 2>&1) || exit_code=$?
            ;;
        patch_scan|patch_install)
            local patch_limit
            patch_limit=$(jq -r '.timeout // empty' <<< "$command_payload" 2>/dev/null)
            [[ -n "$patch_limit" ]] || patch_limit=$(jq -r '.timeoutSeconds // .timeout_seconds // empty' <<< "$job" 2>/dev/null)
            [[ "$patch_limit" =~ ^[0-9]+$ ]] && (( patch_limit > 0 && patch_limit <= 86400 )) || \
                patch_limit=$([[ "$command_type" == patch_scan ]] && echo 600 || echo 3600)
            if [[ "$command_type" == patch_scan ]]; then
                output=$(run_patch_scan "$patch_limit" 2>&1) || exit_code=$?
            else
                output=$(run_patch_install "$command_payload" "$patch_limit" 2>&1) || exit_code=$?
            fi
            ;;
        service_reconcile)
            output=$(reconcile_service "$command_payload" "$timeout_seconds") || exit_code=$?
            ;;
        install_package|update_package|uninstall_package)
            # repository packages; the job's time limit bounds all package-manager calls together
            output=$(run_package_job "${command_type%_package}" "$command_payload" "$timeout_seconds" 2>&1) || exit_code=$?
            ;;
        reboot)
            output=$(run_reboot "$command_payload" 2>&1) || exit_code=$?
            ;;
        uninstall-agent)
            local delay=$(echo "$command_payload" | jq -r '.delaySeconds // 10' 2>/dev/null)
            local confirmation_node_id=$(echo "$command_payload" | jq -r '.confirmationNodeId // empty' 2>/dev/null)
            local confirmation_token=$(echo "$command_payload" | jq -r '.confirmationToken // empty' 2>/dev/null)
            output=$(schedule_uninstall "$delay" "$confirmation_node_id" "$confirmation_token" 2>&1) || exit_code=$?
            ;;
        *)
            warn Jobs "Unknown command type: $command_type"
            exit_code=1
            output="Unknown command type"
            ;;
    esac
    
    local end_time=$(date +%s)
    local duration=$((end_time - start_time))
    # run, script, shell, powershell and the package jobs: say that the job's time limit stopped the command
    case "$command_type" in
        run|shell|script|powershell|install_package|update_package|uninstall_package)
            output+=$(limit_note "$exit_code" "$duration" "$timeout_seconds") ;;
    esac
    
    # Report result
    local result=$(cat << EOF
{
    "success": $([ $exit_code -eq 0 ] && echo 'true' || echo 'false'),
    "status": "$([ $exit_code -eq 0 ] && echo 'success' || echo 'failed')",
    "exitCode": $exit_code,
    "stdout": $(echo "$output" | jq -Rs '.'),
    "stderr": ""
}
EOF
)
    
    curl -sS -X POST \
        -H "Content-Type: application/json" \
        -H "X-API-Key: $API_KEY" \
        -d "$result" \
        "${API_URL}/api/v1/jobs/instances/${instance_id}/result" >/dev/null 2>&1 || warn Jobs "Job $instance_id: reporting the result failed"
    
    if (( exit_code == 0 )); then
        info Jobs "Job $instance_id ($command_type) succeeded after ${duration} s"
    else
        warn Jobs "Job $instance_id ($command_type) failed: exit code $exit_code after ${duration} s: $(tail -n 1 <<< "$output" | head -c 300)"
    fi
    # Update searches, installations and reboots: what happened, in Updates.log
    if [[ "$command_type" == patch_scan || "$command_type" == patch_install || "$command_type" == reboot ]]; then
        local line
        while IFS= read -r line; do
            [[ -n "$line" ]] && info Updates "job=$instance_id $command_type: $line"
        done < <(grep -E '^(Package lists refreshed|Update search afterwards|Installed updates|Not installed|Reboot|Scheduling the reboot|Cancelling the reboot|Planned restart|The restart plan|Sending the inventory failed|Logged-on users|No D-Bus|Invalid|Timed out|No supported)' <<< "$output")
        (( exit_code == 0 )) || warn Updates "job=$instance_id $command_type failed: exit code $exit_code after ${duration} s"
    fi
}

# ============================================================================
# Screen viewing: not offered on Linux
# ============================================================================
# The agent runs as a root systemd service without a desktop session (no DISPLAY or Wayland socket)
# and has no WebSocket client for the screen protocol, so it does not take screen sessions: it does
# not poll for them and does not ask the long-poll to wake it for them. The server refuses screen
# sessions for Linux agents and the node page says why.

# ============================================================================
# Terminal Support (E20)
# ============================================================================

# Runs pending terminal commands. Returns 0 while a terminal page for this node is open or commands
# came (poll fast), else 1. Servers before #283 send no "active" field: then only commands count.
poll_terminal_commands() {
    local response=$(curl -sS -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/terminal/pending/${NODE_ID}" 2>/dev/null)
    
    if [[ -z "$response" ]] || [[ "$response" == "null" ]]; then
        return 1
    fi
    local active
    active=$(echo "$response" | jq -r 'if .active == true or ((.commands // []) | length) > 0 then 1 else 0 end' 2>/dev/null)
    
    # Parse commands
    local sessions=$(echo "$response" | jq -r '.commands // [] | .[]' 2>/dev/null)
    
    echo "$response" | jq -c '.commands[]?' 2>/dev/null | while read -r session; do
        local session_id=$(echo "$session" | jq -r '.sessionId')
        local shell=$(echo "$session" | jq -r '.shell // "bash"')
        
        echo "$session" | jq -r '.commands[]?' 2>/dev/null | while read -r cmd; do
            if [[ -n "$cmd" && "$cmd" != "null" ]]; then
                info RemoteTools "Executing terminal command: $cmd"
                
                # Execute command
                local output
                case "$shell" in
                    bash)
                        output=$(bash -c "$cmd" 2>&1)
                        ;;
                    *)
                        output=$(eval "$cmd" 2>&1)
                        ;;
                esac
                
                # Send output back
                curl -sS -X POST \
                    -H "Content-Type: application/json" \
                    -H "X-API-Key: $API_KEY" \
                    -d "$(jq -n --arg o "$output" '{output: $o}')" \
                    "${API_URL}/api/v1/terminal/output/${session_id}" >/dev/null 2>&1
            fi
        done
    done
    [[ "$active" == 1 ]]
}

# poll_pace NOW ACTIVE_UNTIL [IDLE]: seconds until the next terminal poll (#283). While a
# session is open, or was until ACTIVE_UNTIL, every second (each loop); otherwise about IDLE (default
# POLL_IDLE_INTERVAL), +-1 s so agents started together do not poll in the same second.
poll_pace() {
    if (( $1 < $2 )); then echo 1; return; fi
    local idle=${3:-$POLL_IDLE_INTERVAL}
    idle=$(( idle < 1 ? 1 : idle ))
    (( idle >= 3 )) && idle=$(( idle - 1 + RANDOM % 3 ))
    echo "$idle"
}

# ============================================================================
# Long-poll (#283)
# ============================================================================

# The kinds of work this agent handles: no remediation, no shell and no screen sessions on Linux. The
# server does not wake the agent for the others. live: someone opened the node's live view - the
# agent pushes live data at once, not at its next (slow) interval.
long_poll_kinds() {
    echo "jobs,terminal,live"
}

# One long-poll. Prints the kinds of work there is now (space-separated, empty after the hold time).
# Returns 0 on an answer, 2 when the server has no long-poll (404, or no JSON answer from an older
# server or a proxy), 1 on any other error (it then prints the reason).
long_poll_once() {
    local response code body
    response=$(curl -sS --max-time $(( LONG_POLL_SECONDS + 20 )) -w "\n%{http_code}" \
        -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/agent/wait/${NODE_ID}?kinds=$(long_poll_kinds)&timeout=${LONG_POLL_SECONDS}" 2>/dev/null)
    code=$(tail -n1 <<< "$response")
    body=$(sed '$d' <<< "$response")
    case "$code" in
        200) jq -er '.wake | if type == "array" then map(select(. == "jobs" or . == "terminal" or . == "live")) | join(" ") else error("no wake list") end' <<< "$body" 2>/dev/null || return 2 ;;
        404) return 2 ;;
        *) echo "HTTP ${code:-000}"; return 1 ;;
    esac
}

# long_poll_retry_delay FAILURES: seconds until the next long-poll after FAILURES errors in a row.
# LONG_POLL_RETRY_INTERVAL doubled per further failure up to 5 minutes, spread over 50-150 %: after a
# server restart the agents of a large fleet do not all come back in the same second.
long_poll_retry_delay() {
    local n=$(( $1 < 1 ? 1 : $1 ))
    local delay=$(( LONG_POLL_RETRY_INTERVAL << (n > 6 ? 5 : n - 1) ))
    (( delay > 300 )) && delay=300
    (( delay < 2 )) && delay=2
    echo $(( delay / 2 + RANDOM % (delay + 1) ))
}

# long_poll_loop DIR [ROUNDS]: runs in the background next to the main loop. For every kind of work
# the server names it creates DIR/<kind>; the main loop then runs that poll at once and deletes the
# file after it. DIR/active exists while the long-poll works: the main loop then polls only every
# LONG_POLL_FALLBACK_INTERVAL s. ROUNDS (tests): stop after that many requests.
long_poll_loop() {
    local dir="$1" rounds="${2:-0}" round=0 failures=0 rc out kind started i
    while (( rounds == 0 || round < rounds )); do
        round=$(( round + 1 ))
        started=$SECONDS
        out=$(long_poll_once); rc=$?
        case "$rc" in
            0)
                if [[ ! -e "$dir/active" ]]; then
                    touch "$dir/active"
                    info Agent "Long-poll active: the server wakes the agent for $(long_poll_kinds); idle polls every ${LONG_POLL_FALLBACK_INTERVAL}s"
                fi
                failures=0
                for kind in $out; do touch "$dir/$kind"; done
                # Give the main loop time to run the polls before asking again (else the same work
                # wakes the agent twice), at most 30 s
                for (( i = 0; i < 30; i++ )); do
                    [[ -e "$dir/jobs" || -e "$dir/terminal" || -e "$dir/live" ]] || break
                    sleep 1
                done
                (( SECONDS - started < 1 )) && sleep 1
                ;;
            2)
                [[ -e "$dir/active" || $round == 1 ]] && info Agent "The server has no long-poll (older version): polling every few seconds, asking again in ${LONG_POLL_RECHECK_INTERVAL}s"
                rm -f "$dir/active"
                failures=0
                sleep "$LONG_POLL_RECHECK_INTERVAL"
                ;;
            *)
                failures=$(( failures + 1 ))
                if [[ -e "$dir/active" ]]; then
                    rm -f "$dir/active"
                    warn Agent "Long-poll failed ($out): polling every few seconds until it answers again"
                fi
                sleep "$(long_poll_retry_delay "$failures")"
                ;;
        esac
    done
}

# ============================================================================
# Service Loop
# ============================================================================

# The agent's logrotate configuration. The marker line lets the agent update a file it installed; an
# administrator who deletes the line keeps their own version.
LOGROTATE_MARKER="# octofleet-agent: managed"
logrotate_config() {
    cat <<EOF
$LOGROTATE_MARKER - delete this line to keep your own changes
$LOG_DIR/*.log {
    weekly
    maxsize $LOG_ROTATE_MAXSIZE
    rotate $LOG_ROTATE_COUNT
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    su root root
}
EOF
}

# Install the logrotate configuration for LOG_DIR/*.log if there is none, or update one the agent installed
# (marker line). A file without the marker belongs to the administrator and is left alone. At the
# service's start (so also after a self-update) and from install.sh. The service runs with
# ProtectSystem=strict and cannot write /etc: it writes through a transient unit, like the package
# manager. copytruncate: background parts of the agent keep appending to the same name.
ensure_logrotate() {
    [[ -n "$LOGROTATE_FILE" && "$LOG_DIR" == /* ]] || return 0
    if [[ -e "$LOGROTATE_FILE" ]] && ! grep -qF "$LOGROTATE_MARKER" "$LOGROTATE_FILE" 2>/dev/null; then
        return 0
    fi
    local wanted
    wanted=$(logrotate_config)
    [[ -f "$LOGROTATE_FILE" && "$(cat "$LOGROTATE_FILE")" == "$wanted" ]] && return 0
    if ! command -v logrotate &>/dev/null; then
        warn Agent "logrotate is not installed - $LOG_DIR/*.log are not rotated (install logrotate; the agent then adds $LOGROTATE_FILE)"
        return 0
    fi
    if [[ -n "${INVOCATION_ID:-}" && "$(systemd_mode)" != none ]] && [[ ! -w "$(dirname "$LOGROTATE_FILE")" ]]; then
        # --pipe cannot start transient units from the service on systemd 252 (RHEL 9).
        # Stage the content in the agent's writable log directory, then install it in a unit.
        local staged
        staged=$(mktemp "${LOGROTATE_TMP_DIR:-/var/log}/octofleet-logrotate.XXXXXX") || return 1
        printf '%s\n' "$wanted" > "$staged"
        if ! sd_run_wait "octofleet-logrotate-$(date +%s)-$$" \
            /usr/bin/install -m 644 "$staged" "$LOGROTATE_FILE"; then
            rm -f "$staged"
            warn Agent "Could not write $LOGROTATE_FILE"; return 1
        fi
        rm -f "$staged"
    else
        { printf '%s\n' "$wanted" > "$LOGROTATE_FILE" && chmod 644 "$LOGROTATE_FILE"; } 2>/dev/null || {
            warn Agent "Could not write $LOGROTATE_FILE"; return 1; }
    fi
    info Agent "logrotate: $LOGROTATE_FILE for $LOG_DIR/*.log (weekly or at $LOG_ROTATE_MAXSIZE, $LOG_ROTATE_COUNT files kept)"
}

# Agents before #330 wrote one file, LOG_FILE (/var/log/octofleet-agent.log). At the service's start
# it moves into LOG_DIR as octofleet-agent.log.0, its rotated copies keep their names there (.1,
# .2.gz, ...; not rotated any more, removed on uninstall), and LOG_FILE becomes a link to Agent.log for
# commands and scripts that still read it.
migrate_legacy_log() {
    [[ -f "$LOG_FILE" && ! -L "$LOG_FILE" && "$LOG_FILE" == /* && -d "$LOG_DIR" ]] || return 0
    local old name="${LOG_FILE##*/}"
    for old in "$LOG_FILE".*; do
        [[ -f "$old" ]] && mv -f "$old" "$LOG_DIR/${old##*/}" 2>/dev/null
    done
    mv -f "$LOG_FILE" "$LOG_DIR/$name.0" 2>/dev/null || return 0
    ln -s "$LOG_DIR/Agent.log" "$LOG_FILE" 2>/dev/null
    info Agent "Logs are now one file per component in $LOG_DIR; the previous log $LOG_FILE moved there as $name.0"
}

# The node's own secret for its goodbye (agent_presence.py): claimed once from the server, kept next to the
# configuration (root only). An uninstall sends it once: "agent removed on the device".
GOODBYE_SECRET_FILE="${GOODBYE_SECRET_FILE:-${SCRIPT_DIR:-/opt/octofleet-agent}/goodbye.secret}"

claim_goodbye_secret() {
    [[ -s "$GOODBYE_SECRET_FILE" ]] && return 0
    local body secret
    body=$(curl -fsS --max-time 10 -X POST -H "X-API-Key: $API_KEY" \
        "${API_URL}/api/v1/agent/goodbye-secret/${NODE_ID}" 2>/dev/null) || return 0  # older server, or claimed already
    secret=$(jq -r '.secret // empty' <<<"$body" 2>/dev/null)
    [[ -n "$secret" ]] || return 0
    (umask 077; printf '%s\n' "$secret" > "$GOODBYE_SECRET_FILE")
    info Agent "Goodbye secret stored: an uninstall tells the server"
}

# "Agent removed on the device": one call with the node's secret, best effort - 5 s at most, never fails. The
# uninstall script calls it, and a package's prerm on remove (never on upgrade).
send_goodbye() {
    [[ -s "$GOODBYE_SECRET_FILE" ]] || return 0
    curl -fsS --max-time 5 -o /dev/null -X POST -H "X-API-Key: $API_KEY" \
        -H "X-Octofleet-Goodbye: $(head -n1 "$GOODBYE_SECRET_FILE")" \
        "${API_URL}/api/v1/agent/removed/${NODE_ID}" 2>/dev/null || true
    return 0
}

run_service() {
    show_banner
    migrate_legacy_log
    info Agent "Octofleet Linux Agent v$VERSION starting..."
    info Agent "Node ID: $NODE_ID"
    info Agent "API URL: $API_URL"
    info Agent "Push interval: ${PUSH_INTERVAL}s, Job poll: ${JOB_POLL_INTERVAL}s, Live data: as the server paces it (every ${LIVE_DATA_INTERVAL}s from servers that do not)"
    info Agent "Auto-update: ${AUTO_UPDATE} (every ${UPDATE_CHECK_INTERVAL}s from the Octofleet server)"
    local level_var levels=""
    for level_var in $(compgen -v LOG_LEVEL_); do levels+=", ${level_var#LOG_LEVEL_} ${!level_var}"; done
    info Agent "Logs: $LOG_DIR, level $LOG_LEVEL$levels"
    [[ "$(systemd_mode)" == private ]] && info Agent "No D-Bus system bus on this system: updates, reboots and logrotate run through systemd's private socket"
    ensure_logrotate || true
    # a restart plan kept over the agent's restart: the restart happened, it is still current, or it is dropped
    restart_resume || true
    
    local push_due=0
    local push_failures=0
    local push_first=1
    local push_rc
    local last_poll=0
    local last_live=0 live_paused=0 live_rc live_next
    local terminal_due=0 terminal_active_until=0
    local wake_dir="" job_every idle_every
    # First update check two minutes after start, then every UPDATE_CHECK_INTERVAL
    local last_self_update=$(( $(date +%s) - UPDATE_CHECK_INTERVAL + 120 ))
    
    # Start file audit collector
    start_file_audit &
    
    # Long-poll in the background (#283); the main loop picks up its wake-ups from wake_dir
    if [[ "$LONG_POLL" == true ]] && wake_dir=$(mktemp -d "${TMPDIR:-/tmp}/octofleet-wake.XXXXXX"); then
        long_poll_loop "$wake_dir" &
        trap "kill $! 2>/dev/null; rm -rf '$wake_dir'" EXIT
    else
        wake_dir=""
    fi
    
    # Push after the start, so the node does not keep showing its state from before a restart; a
    # random 0-60 s later, so nodes started together do not push together. Right after a boot the
    # server may not answer yet (on the Octofleet server itself its containers are still starting):
    # then the next try comes after PUSH_RETRY_INTERVAL, not after PUSH_INTERVAL.
    push_due=$(( $(date +%s) + RANDOM % 61 ))
    if [[ -e "$NEW_ENROLLMENT_FILE" ]]; then
        push_due=$(date +%s); live_paused=1
        info LiveData "New node: pushing the inventory first, live data after it"
    fi
    
    while true; do
        local now=$(date +%s)
        
        # Push live data at the pace the server gives (live_apply_pacing): everything every 5 s while
        # the live view is open, else the performance data at the node's interval. Opening the live view
        # wakes the agent (long-poll): push everything now. A new node is not known to the server before
        # its first inventory push: then the inventory goes first (live_after_push).
        if [[ -n "$wake_dir" && -e "$wake_dir/live" ]]; then
            (( LIVE_WATCHED )) || info LiveData "Live view opened: sending everything now"
            LIVE_WATCHED=1; last_live=0
            rm -f "$wake_dir/live"
        fi
        if (( ! live_paused && now - last_live >= LIVE_PACE )); then
            push_live_data; live_rc=$?
            last_live=$now
            live_next=$(live_after_push "$live_rc" "$(( push_first == 0 ))")
            if [[ "$live_next" == pause* ]]; then
                live_paused=1
                if [[ "$live_next" == *push ]]; then
                    push_due=$now
                    info LiveData "The server does not know this node yet: pushing the inventory first, live data after it"
                else
                    info LiveData "The server does not know this node (deleted?): live data paused until the next inventory push works"
                fi
            fi
        fi
        
        # Push inventory
        if (( now >= push_due )); then
            push_inventory; push_rc=$?
            push_due=$(next_push_time "$push_rc" "$now" "$push_failures" "$push_first")
            if (( push_rc == 0 )); then
                push_failures=0; push_first=0
                rm -f "$NEW_ENROLLMENT_FILE"
                claim_goodbye_secret
                # the server knows the node now: live data again, at once
                (( live_paused )) && { live_paused=0; last_live=0; }
            else
                push_failures=$(( push_failures + 1 ))
            fi
        fi
        
        # While the long-poll works the server says when there is something: the polls run at once
        # then, and otherwise only every LONG_POLL_FALLBACK_INTERVAL s (#283)
        job_every=$JOB_POLL_INTERVAL idle_every=$POLL_IDLE_INTERVAL
        if [[ -n "$wake_dir" && -e "$wake_dir/active" ]]; then
            job_every=$LONG_POLL_FALLBACK_INTERVAL idle_every=$LONG_POLL_FALLBACK_INTERVAL
        else
            # No long-poll (off, older server, failing): back to the usual pace at once
            (( terminal_due > now + idle_every + 1 )) && terminal_due=$(( now + idle_every ))
        fi
        if [[ -n "$wake_dir" ]]; then
            [[ -e "$wake_dir/jobs" ]] && last_poll=0
            [[ -e "$wake_dir/terminal" ]] && terminal_due=0
        fi
        
        # Neighbor table (passive discovery) at the policy's interval, once the first inventory push went
        if (( NEIGHBOR_DUE > 0 && now >= NEIGHBOR_DUE )); then
            push_neighbors || true
        fi

        # Poll jobs
        if (( now - last_poll >= job_every )); then
            poll_jobs || true
            last_poll=$now
            [[ -n "$wake_dir" ]] && rm -f "$wake_dir/jobs"
        fi
        
        # Terminal commands: every second while a terminal page is open, otherwise about every
        # POLL_IDLE_INTERVAL seconds (#283)
        if (( now >= terminal_due )); then
            poll_terminal_commands 2>/dev/null && terminal_active_until=$(( now + SESSION_ACTIVE_GRACE ))
            terminal_due=$(( now + $(poll_pace "$now" "$terminal_active_until" "$idle_every") ))
            [[ -n "$wake_dir" ]] && rm -f "$wake_dir/terminal"
        fi
        
        # The planned restart: its notice, the user's answers, the restart at its time (restart_tick does
        # nothing between the plan's steps)
        restart_tick "$now"

        # Self-update
        if (( now - last_self_update >= UPDATE_CHECK_INTERVAL )); then
            check_for_update || true
            last_self_update=$now
        fi
        
        sleep 1
    done
}

# ============================================================================
# Self-update from the Octofleet server
# ============================================================================

# Checks the server for a newer agent.sh, verifies it and replaces this script.
# Exits after a successful update; systemd (Restart=always) starts the new version.
# With MANUAL_UPDATE=true ("agent.sh update") the running service is restarted
# instead, since it would otherwise keep running the old version.
# Returns 0 when already up to date, 1 when the check failed or an update was
# rejected or could not be installed; the old agent.sh is then left in place.
check_for_update() {
    [[ "$AUTO_UPDATE" == "true" ]] || return 0

    local release latest sha url
    release=$(curl -sf --max-time 15 "${API_URL}/api/v1/agent/releases/linux/latest" 2>/dev/null) || return 1
    latest=$(jq -r '.version // empty' <<< "$release" 2>/dev/null)
    sha=$(jq -r '.sha256 // empty' <<< "$release" 2>/dev/null)
    url=$(jq -r '.download_url // empty' <<< "$release" 2>/dev/null)
    [[ -n "$latest" && -n "$sha" && -n "$url" ]] || return 1

    # Only move forward: the server's version must sort after ours
    [[ "$latest" != "$VERSION" ]] || return 0
    [[ "$(printf '%s\n%s\n' "$VERSION" "$latest" | sort -V | tail -1)" == "$latest" ]] || return 0

    info SelfUpdate "Update available: v$VERSION -> v$latest"
    local self="${SCRIPT_DIR}/agent.sh"
    local tmp="${SCRIPT_DIR}/agent.sh.new"
    if ! curl -sf --max-time 120 -o "$tmp" "$url"; then
        warn SelfUpdate "Update download failed, keeping v$VERSION"
        rm -f "$tmp"; return 1
    fi
    local actual
    actual=$(sha256sum "$tmp" | cut -d' ' -f1)
    if [[ "${actual,,}" != "${sha,,}" ]]; then
        warn SelfUpdate "Update rejected: SHA256 mismatch (expected $sha, got $actual)"
        rm -f "$tmp"; return 1
    fi
    if ! bash -n "$tmp" 2>/dev/null || ! grep -q "^VERSION=\"$latest\"" "$tmp"; then
        warn SelfUpdate "Update rejected: downloaded agent.sh is invalid or has the wrong version"
        rm -f "$tmp"; return 1
    fi

    # set -e is not active and this function runs in an if/|| context: check
    # each step, so a failed replacement never reports success or exits.
    if ! chmod 755 "$tmp"; then
        warn SelfUpdate "Update to v$latest failed: cannot make the new agent.sh executable, keeping v$VERSION"
        rm -f "$tmp"; return 1
    fi
    if ! mv -f "$tmp" "$self"; then
        warn SelfUpdate "Update to v$latest failed: cannot replace $self, keeping v$VERSION"
        rm -f "$tmp"; return 1
    fi

    if [[ "${MANUAL_UPDATE:-false}" == "true" ]]; then
        info SelfUpdate "Updated to v$latest"
        if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet octofleet-agent; then
            if systemctl restart octofleet-agent; then
                info SelfUpdate "Service octofleet-agent restarted with v$latest"
            else
                warn SelfUpdate "Updated to v$latest, but restarting octofleet-agent failed; restart it to use the new version"
            fi
        fi
        exit 0
    fi
    info SelfUpdate "Updated to v$latest, restarting"
    exit 0
}

# ============================================================
# E21 Story #88: Linux File Audit Collector (inotifywait)
# ============================================================

FILE_AUDIT_ENABLED="${FILE_AUDIT_ENABLED:-true}"
FILE_AUDIT_PATHS="${FILE_AUDIT_PATHS:-/home /etc /var/log}"
FILE_AUDIT_EXCLUDE="${FILE_AUDIT_EXCLUDE:-\.swp$|\.swx$|~$|\.tmp$|/\.git/|__pycache__|/node_modules/}"
FILE_AUDIT_BATCH_SIZE="${FILE_AUDIT_BATCH_SIZE:-50}"
FILE_AUDIT_FLUSH_INTERVAL="${FILE_AUDIT_FLUSH_INTERVAL:-5}"
FILE_AUDIT_PID=""
declare -a FILE_AUDIT_BUFFER=()

start_file_audit() {
    if [[ "$FILE_AUDIT_ENABLED" != "true" ]]; then
        log INFO Security "File audit disabled"
        return
    fi
    
    if ! command -v inotifywait &>/dev/null; then
        log WARN Security "inotifywait not found. Install inotify-tools for file audit."
        return
    fi
    
    log INFO Security "Starting file audit on: $FILE_AUDIT_PATHS"
    
    # Start inotifywait in background
    inotifywait -m -r \
        --format '%T|%w%f|%e|%Xe' \
        --timefmt '%Y-%m-%dT%H:%M:%S' \
        --exclude "$FILE_AUDIT_EXCLUDE" \
        -e create,delete,modify,moved_from,moved_to,attrib \
        $FILE_AUDIT_PATHS 2>/dev/null | while IFS='|' read -r timestamp filepath events extra; do
        
        # Map inotify events to normalized event types
        local event_type="file.unknown"
        case "$events" in
            *CREATE*)  event_type="file.created" ;;
            *DELETE*)  event_type="file.deleted" ;;
            *MODIFY*)  event_type="file.modified" ;;
            *MOVED_FROM*) event_type="file.renamed" ;;
            *MOVED_TO*)   event_type="file.renamed" ;;
            *ATTRIB*)  event_type="file.permissions_changed" ;;
        esac
        
        # Get file owner info
        local uid="" username="" size="" hash=""
        if [[ -e "$filepath" ]]; then
            uid=$(stat -c '%u' "$filepath" 2>/dev/null || echo "")
            username=$(stat -c '%U' "$filepath" 2>/dev/null || echo "")
            size=$(stat -c '%s' "$filepath" 2>/dev/null || echo "0")
            
            # SHA256 for small files (< 10MB) on create/modify
            if [[ "$event_type" == "file.created" || "$event_type" == "file.modified" ]] && [[ -f "$filepath" ]]; then
                local file_size=$(stat -c '%s' "$filepath" 2>/dev/null || echo "0")
                if (( file_size < 10485760 )); then
                    hash=$(sha256sum "$filepath" 2>/dev/null | awk '{print $1}' || echo "")
                fi
            fi
        fi
        
        # Build JSON event
        local json_event=$(cat <<EOF
{
  "nodeId": "$NODE_ID",
  "eventType": "$event_type",
  "timestamp": "${timestamp}Z",
  "file": {
    "path": "$filepath",
    "size": ${size:-0},
    "hash": "$hash"
  },
  "user": {
    "uid": "$uid",
    "name": "$username"
  },
  "source": "inotify",
  "severity": "info"
}
EOF
)
        # Add to buffer
        FILE_AUDIT_BUFFER+=("$json_event")
        
        # Flush if buffer is full
        if (( ${#FILE_AUDIT_BUFFER[@]} >= FILE_AUDIT_BATCH_SIZE )); then
            flush_file_audit_buffer
        fi
    done &
    FILE_AUDIT_PID=$!
    log INFO Security "File audit started (PID: $FILE_AUDIT_PID)"
    
    # Start periodic flush
    while true; do
        sleep "$FILE_AUDIT_FLUSH_INTERVAL"
        if (( ${#FILE_AUDIT_BUFFER[@]} > 0 )); then
            flush_file_audit_buffer
        fi
    done &
}

flush_file_audit_buffer() {
    local count=${#FILE_AUDIT_BUFFER[@]}
    if (( count == 0 )); then return; fi
    
    # Build events array
    local events_json="["
    local first=true
    for evt in "${FILE_AUDIT_BUFFER[@]}"; do
        if $first; then first=false; else events_json+=","; fi
        events_json+="$evt"
    done
    events_json+="]"
    
    # Clear buffer
    FILE_AUDIT_BUFFER=()
    
    # Submit to backend
    local response
    response=$(curl -s -w "\n%{http_code}" -X POST \
        "${API_URL}/api/v1/ingest/events/normalized" \
        -H "Content-Type: application/json" \
        -H "X-API-Key: ${API_KEY}" \
        -d "{\"nodeId\": \"$NODE_ID\", \"events\": $events_json}" 2>/dev/null) || true
    
    local http_code=$(echo "$response" | tail -1)
    if [[ "$http_code" == "200" || "$http_code" == "201" ]]; then
        log INFO Security "Flushed $count file audit events"
    else
        log WARN Security "Failed to flush file audit events (HTTP $http_code)"
    fi
}

stop_file_audit() {
    if [[ -n "$FILE_AUDIT_PID" ]]; then
        kill "$FILE_AUDIT_PID" 2>/dev/null || true
        log INFO Security "File audit stopped"
    fi
}

# ============================================================================
# Main
# ============================================================================

[[ -d "$LOG_DIR" ]] || mkdir -p -m 750 "$LOG_DIR" 2>/dev/null

case "${1:-service}" in
    push)
        push_inventory && claim_goodbye_secret
        ;;
    poll)
        poll_jobs
        ;;
    collect)
        collect_full_inventory | jq .
        ;;
    service|run)
        run_service
        ;;
    version)
        echo "Octofleet Linux Agent v$VERSION"
        ;;
    logrotate)
        ensure_logrotate
        ;;
    goodbye)
        send_goodbye
        ;;
    update)
        if AUTO_UPDATE=true MANUAL_UPDATE=true check_for_update; then
            echo "Octofleet Linux Agent v$VERSION is up to date"
        else
            echo "Update check failed or update rejected, staying on v$VERSION" >&2
            exit 1
        fi
        ;;
    *)
        echo "Usage: $0 {push|poll|collect|service|version|update|logrotate|goodbye}"
        exit 1
        ;;
esac

