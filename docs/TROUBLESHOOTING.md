# Troubleshooting

Find the symptom, run the check, apply the fix. Problems with adding a node, its key or its inventory push are in [Agent problems](agents/troubleshooting.md).

| Symptom | Go to |
|---|---|
| You cannot sign in, pages stay empty or load forever | [Web UI and server](#web-ui-and-server) |
| The Windows agent does not start or stops | [Windows agent service](#windows-agent-service) |
| Inventory or disk data is missing | [Inventory](#inventory) |
| Updates fail, jobs wait, the disk fills up | [Updates and jobs](#updates-and-jobs) |
| You need the log | [Checking logs](#checking-logs) |

## Web UI and server

### Sign-in fails

The login page names the cause:

| Message | Cause | What to do |
|---|---|---|
| *Invalid username or password* | The server rejected the password (401). | Check the audit log for `auth.login_failed`. |
| *This account is disabled.* | The user is not active (403). | Activate the user. |
| *The Octofleet server at ... cannot be reached* | The request got no answer. Your password was not checked. | See the steps below. |
| *The server could not sign you in (error N)* | Another error, for example 500, or 429 from a proxy. | Read `docker compose logs backend`. |

If the server cannot be reached:

1. Check from the browser's computer that the address in the message answers: `curl <address>/health`.
2. Check that `CORS_ORIGINS` contains the address you open the UI with, for example `http://<server>:3000`.
3. Check [`BROWSER_API_URL`](configuration/environment.md#web-ui).
4. Check proxies and browser extensions.

Some embedded browsers do not let a page on port 3000 call port 8080. A [reverse proxy](configuration/reverse-proxy.md) with one address for UI and API avoids this.

### The server stops answering (database pool full)

**Symptom:** pages stay empty, agents stop reporting, and the backend container becomes `unhealthy`.

**Check:** the health check answers `503` with `"database": "no free connection within 5 s"` and the numbers `in_use`, `idle`, `size` and `max`:

```bash
curl -s http://<server>:8080/health
```

**Fix:**

1. **Before you restart anything,** save what holds the connections. A restart erases it.

   ```bash
   docker compose logs backend | grep -A60 "Database pool full"
   docker compose exec db psql -U octofleet -d inventory -c "SELECT pid, state, query_start, state_change, left(query, 200) FROM pg_stat_activity WHERE datname = 'inventory' ORDER BY query_start"
   ```

2. Restart the backend: `docker compose restart backend`.
3. Report the issue with the saved lines. Remove host and user names first.

After 30 seconds without a free connection, the backend logs `Database pool full for ... s` once, with every running task. `Database pool has a free connection again after ... s full` ends it.

### Pages stay *Loading* while several tabs are open

**Cause:** over HTTP/1.1, a browser opens at most 6 connections to the API. Each tab with a live view holds one: live data of a node, performance, patch or Auto-Fix progress. With 6 of them, the next request waits.

**Check:** the browser's developer tools show *Stalled* under **Network**.

**Fix:** close live views you do not watch, or [turn on HTTP/2](configuration/reverse-proxy.md#turn-on-http2) in a reverse proxy.

## Windows agent service

Run all commands in an elevated PowerShell on the node.

### Error 1053: the service does not start

**Symptom:** *The service did not respond to the start or control request in a timely fashion*. Starting the EXE by hand works. The event log shows `DOTNET_BUNDLE_EXTRACT_BASE_DIR is not set`. This affects Windows Server, including Server Core. Windows 10 and 11 are usually not affected.

**Cause:** the LocalSystem account has no usable TEMP folder to unpack the agent.

**Fix:** set the folder for the service:

```powershell
New-Item -ItemType Directory -Path "C:\ProgramData\Octofleet\extract" -Force
reg add "HKLM\SYSTEM\CurrentControlSet\Services\OctofleetNodeAgent" /v Environment /t REG_MULTI_SZ /d "DOTNET_BUNDLE_EXTRACT_BASE_DIR=C:\ProgramData\Octofleet\extract" /f
sc.exe start OctofleetNodeAgent
```

### Event 7009 or MSI error 1920: the service stays in *Starting*

**Symptom:** the MSI hangs at *Starting services*, then fails with error 1920 and rolls back, or the service stays in *Starting*. The System log has event 7009, *A timeout was reached (30000 milliseconds)*. With Defender's real-time protection off, the service starts.

**Cause:** an old agent. Defender scans its program file so often that the start takes longer than 30 seconds.

**Fix:** install a current agent. If you must keep the old one, exclude `C:\Program Files\Octofleet\OctofleetAgent.Service.exe` in Defender for the time being. See also the [installer guide](../installer/README.md).

To see the scan time, use `New-MpPerformanceRecording` and `Get-MpPerformanceReport`.

### The service does not start after an update

**Symptom:** the update is complete, but the service stays stopped, with error 1053 or *Service cannot be started*.

**Cause:** Windows still holds the old service, or its path is wrong.

**Fix:** restart the computer with `Restart-Computer -Force`, or register the service again:

```powershell
Stop-Service OctofleetNodeAgent -Force -EA SilentlyContinue
sc.exe delete OctofleetNodeAgent
Start-Sleep -Seconds 5
sc.exe create OctofleetNodeAgent binPath="C:\Program Files\Octofleet\OctofleetAgent.Service.exe" start=auto DisplayName="Octofleet Agent"
Start-Service OctofleetNodeAgent
```

### *The system cannot find the file specified*

**Cause:** the service points to an old path.

**Check:**

```powershell
reg query "HKLM\SYSTEM\CurrentControlSet\Services\OctofleetNodeAgent" /v ImagePath
```

**Fix:** correct the path, or run the repair script:

```powershell
sc.exe config OctofleetNodeAgent binPath="C:\Program Files\Octofleet\OctofleetAgent.Service.exe"

# or
irm https://raw.githubusercontent.com/BenediktSchackenberg/octofleet/main/scripts/Repair-Service.ps1 | iex
```

### The service is stopped after the server was unreachable

**Symptom:** nodes stop reporting. The service is *Stopped* although its start type is *Automatic*. The System log has event 7036, but no crash event (7031, 7034). The agent log shows *BackgroundService failed* with a `TaskCanceledException` (*HttpClient.Timeout*), then *the IHost instance is stopping*.

**Cause:** an old agent. Current agents keep running through a timeout, and Windows restarts them if they fail.

**Fix:** run `Start-Service OctofleetNodeAgent`, then update the agent. If many nodes stopped, start them in small groups so that they do not all report at once.

### Install the agent again

If nothing else helps:

```powershell
# 1. Remove the old installation
Stop-Service OctofleetNodeAgent -Force -EA SilentlyContinue
sc.exe delete OctofleetNodeAgent
Remove-Item "C:\Program Files\Octofleet" -Recurse -Force -EA SilentlyContinue

# 2. Download the latest release
$version = (Invoke-RestMethod https://api.github.com/repos/BenediktSchackenberg/octofleet/releases/latest).tag_name.TrimStart('v')
$url = "https://github.com/BenediktSchackenberg/octofleet/releases/download/v$version/OctofleetAgent-v$version.zip"
Invoke-WebRequest -Uri $url -OutFile "$env:TEMP\agent.zip"

# 3. Extract it
New-Item -ItemType Directory -Path "C:\Program Files\Octofleet" -Force
Expand-Archive "$env:TEMP\agent.zip" -DestinationPath "C:\Program Files\Octofleet" -Force

# 4. Register the service
New-Item -ItemType Directory -Path "C:\ProgramData\Octofleet\extract" -Force
sc.exe create OctofleetNodeAgent binPath="C:\Program Files\Octofleet\OctofleetAgent.Service.exe" start=auto DisplayName="Octofleet Agent"
reg add "HKLM\SYSTEM\CurrentControlSet\Services\OctofleetNodeAgent" /v Environment /t REG_MULTI_SZ /d "DOTNET_BUNDLE_EXTRACT_BASE_DIR=C:\ProgramData\Octofleet\extract" /f

# 5. Start it
Start-Service OctofleetNodeAgent
Get-Service OctofleetNodeAgent
```

## Inventory

### Inventory incomplete or *Collect inventory* times out (Windows)

**Symptom:** the job fails with *Inventory collection did not finish within 300 s (a WMI query or PowerShell call may hang on this machine)*. Or some sections of the node are old, and `Inventory.log` names them: *security: timed out after 180 s*.

**Cause:** WMI or a helper process (PowerShell, `net`, `netsh`) does not answer. The agent leaves the section out, sends the others and keeps running its other jobs. The server keeps the last data.

| What | Limit |
|---|---|
| WMI connection and query | 30 s |
| Helper process | 60 s |
| One section: hardware, software, hotfixes, system, security, browser, network | 3 min |
| Job `inventory` | Time limit of the job, 300 s by default |

**Check:** find the section in `Inventory.log` or in the output of the job. With the level `Debug`, the [log](agents/logs.md#change-the-level-on-windows) shows the duration of each section and every failed query. Then test WMI:

```powershell
Get-CimInstance Win32_ComputerSystem
winmgmt /verifyrepository
```

**Fix:**

1. If the repository is inconsistent, run `winmgmt /salvagerepository`. Restarting the service `Winmgmt` ends a hanging provider.
2. Restart the agent with **Deploy → Jobs → New job → Restart the agent** or `Restart-Service OctofleetNodeAgent`.
3. Run **Collect inventory** again.

### Disks without SSD/HDD type or health status

Virtual disks (Hyper-V, VMware) report no type, so the **Hardware** tab shows none. This is normal.

Health, bus type, temperature and wear come from `MSFT_PhysicalDisk` and `MSFT_StorageReliabilityCounter`. If a physical disk has no health status, check that Windows knows it:

```powershell
Get-PhysicalDisk | Select-Object DeviceId, FriendlyName, MediaType, HealthStatus
```

## Updates and jobs

### Windows Update installation failed, or the update is offered again after the restart

**Symptom:** **Install updates** fails with `0x800F0823`: *Windows installed a newer servicing stack first; restart the node and install this update again*. After the restart, the search lists the same cumulative update. **Update history** shows it as *Failed*.

**Cause:** the update needs a newer servicing stack (`CBS_E_NEW_SERVICING_STACK_REQUIRED`), for example on Windows Server 2025 or Windows 11 24H2. The first run installs only the servicing stack.

**Fix:**

1. Restart the node. With *Reboot when the installation is done* or *Reboot at*, the job does this if it is needed.
2. Run **Search for updates**, then **Install updates** again.
3. Check the result on the **Updates** tab or [on the node](#check-an-installation-on-the-node).

### Check an installation on the node

Octofleet's installations appear in **Update history** in Octofleet, in `Get-HotFix` and in `dism /online /get-packages`. They do **not** appear in Windows under *Settings → Windows Update → Update history*.

```powershell
# Update history: result 2 = succeeded, 3 = with errors, 4 = failed, 5 = aborted
$searcher = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
$searcher.QueryHistory(0, 10) |
    Select-Object Date, Operation, ResultCode, @{n='HResult'; e={'0x{0:X8}' -f $_.HResult}}, Title

# Servicing events: ID 2 = package installed, 4 = a restart is needed first
Get-WinEvent -LogName Setup -MaxEvents 20 | Format-Table TimeCreated, Id, Message -Wrap

# Cumulative updates and servicing stacks
dism /english /online /get-packages /format:table | Select-String 'RollupFix|ServicingStack'

# True: a restart is pending
Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'

# Errors of the servicing stack and of Windows Update
Select-String -Path C:\Windows\Logs\CBS\CBS.log -Pattern 'error|failed' | Select-Object -Last 30
Get-WindowsUpdateLog -LogPath "$env:TEMP\WindowsUpdate.log"

# Is an installation still running?
Get-Process TrustedInstaller, TiWorker, dism, dismhost -ErrorAction SilentlyContinue |
    Select-Object Name, Id, StartTime
```

> [!CAUTION]
> Never stop these processes. This can damage Windows. After the job's limit (30 minutes), the installation is reported as still running and finishes in the background.

### A job stays pending or queued

An agent runs one job at a time. Open the job and read the line of the run:

| Line | Meaning |
|---|---|
| *Waits behind ... running since ...* | It starts when the other job ends. An installation can take hours. The link opens that job. |
| It waits for a maintenance window or a cluster run | See [Failover clusters](patch-management/failover-clusters.md#installations) |
| Nothing | The agent does not ask for jobs. Check *Last seen* of the node. |

Do not send the job again. The waiting one runs.

### The component store grows (Windows)

**Symptom:** `C:\Windows\WinSxS` grows every month, and the command below lists several `Package_for_RollupFix` or `Package_for_DotNetRollup` entries as *Superseded*:

```powershell
dism /english /online /get-packages /format:table
```

**Cause:** Windows removes replaced components only when it is idle. On servers, this often never happens.

**Check:** *Component Store Cleanup Recommended : Yes* means that a cleanup helps.

```powershell
dism /online /cleanup-image /analyzecomponentstore
```

**Fix:** clean up in a maintenance window. It can take long and must not be interrupted. Replaced updates can no longer be uninstalled afterwards.

```powershell
dism /online /cleanup-image /startcomponentcleanup

# or start the task of Windows, which has a time limit
Start-ScheduledTask -TaskPath '\Microsoft\Windows\Servicing\' -TaskName 'StartComponentCleanup'
```

`/ResetBase` makes every installed update permanent. Do not use it as a routine.

## Checking logs

Start with `Agent.log`. It has the warnings and errors of all parts. All logs, their levels and settings are in [Agent logs](agents/logs.md).

### Windows

Open the logs in `C:\Windows\Logs\Octofleet\` with **CMTrace** or **OneTrace**, or use PowerShell:

```powershell
# Warnings and errors of all parts
Get-Content "C:\Windows\Logs\Octofleet\Agent.log" -Tail 100

# Follow one log
Get-Content "C:\Windows\Logs\Octofleet\Updates.log" -Tail 20 -Wait

# Readable lines without CMTrace
Get-Content "C:\Windows\Logs\Octofleet\Inventory.log" -Tail 100 | ForEach-Object {
    if ($_ -match '^<!\[LOG\[(.*)\]LOG\]!><time="([^"]+)" date="([^"]+)" component="([^"]+)".*type="(\d)"') {
        '{0} {1} [{2}] {3} {4}' -f $Matches[3], $Matches[2].Substring(0, 12), $Matches[4], @('', 'INF', 'WRN', 'ERR')[[int]$Matches[5]], $Matches[1]
    } else { $_ }
}

# Update of the agent
Get-Content "C:\Windows\Logs\Octofleet\update.log" -Tail 50

# Application errors of the last hour
Get-WinEvent -FilterHashtable @{LogName='Application'; Level=2; StartTime=(Get-Date).AddHours(-1)} -MaxEvents 20 |
    Where-Object { $_.Message -like "*Octofleet*" -or $_.Message -like "*.NET*" } |
    Format-List TimeCreated, Message

# Starts and stops of services in the last hour
Get-WinEvent -FilterHashtable @{LogName='System'; ProviderName='Service Control Manager'; StartTime=(Get-Date).AddHours(-1)} -MaxEvents 10 |
    Format-List TimeCreated, Message
```

### Linux

```bash
sudo tail -n 100 /var/log/octofleet-agent/Agent.log
sudo tail -n 100 /var/log/octofleet-agent/Updates.log    # searches, installations, restarts
sudo tail -f /var/log/octofleet-agent/*.log              # all parts, live
sudo grep -h -E ' (WARN|ERROR) ' /var/log/octofleet-agent/*.log | sort | tail -n 50

# The same lines in the journal, also from before a restart
sudo journalctl -u octofleet-agent -n 100 --no-pager

# Logs of the package manager
sudo tail -n 50 /var/log/apt/history.log /var/log/apt/term.log   # Debian, Ubuntu
sudo tail -n 50 /var/log/dnf.log                                 # Fedora, RHEL and related systems
```

For more detail, set for example `LOG_LEVEL_UPDATES=debug` in `/opt/octofleet-agent/config.env` and run `sudo systemctl restart octofleet-agent`. Set it back to `info` afterwards.
