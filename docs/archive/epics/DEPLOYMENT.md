# Octofleet Deployment Guide

## Systemd Services (Linux)

### Backend API Service

**File:** `~/.config/systemd/user/openclaw-inventory.service`

```ini
[Unit]
Description=OpenClaw Inventory API
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/backend
ExecStart=/path/to/backend/venv/bin/uvicorn main:app --host 0.0.0.0 --port 8080
Restart=always
RestartSec=5

# NOTE: Do NOT use WatchdogSec - uvicorn doesn't support systemd watchdog notifications
# This caused random service kills after 30s
StartLimitIntervalSec=300
StartLimitBurst=10

Environment=INVENTORY_API_KEY=your-api-key
Environment=NVD_API_KEY=your-nvd-key
# Log level until the setting under Settings -> Logging is loaded (error/warning/info/debug)
Environment=LOG_LEVEL=info

[Install]
WantedBy=default.target
```

The backend logs to stdout, so systemd keeps its log in the journal (`journalctl --user -u openclaw-inventory -f`), rotated by journald's own limits. Log level and the per-request access line are set under **Settings → Logging** – see [Configuration: Logging](../../configuration/logging.md).

### Frontend UI Service

**File:** `~/.config/systemd/user/openclaw-inventory-ui.service`

```ini
[Unit]
Description=OpenClaw Inventory Frontend
After=network.target openclaw-inventory.service

[Service]
Type=simple
WorkingDirectory=/path/to/frontend
# Use standalone server.js, NOT "next start" - it doesn't work with output: standalone
ExecStart=/usr/bin/node /path/to/frontend/.next/standalone/server.js
Restart=always
RestartSec=5

StartLimitIntervalSec=300
StartLimitBurst=10

Environment=NODE_ENV=production
Environment=PORT=3000
Environment=HOSTNAME=0.0.0.0
# Optional, see docs/configuration/environment.md#web-ui (default: same host, port 8080)
# Environment=BROWSER_API_URL=https://api.example.com

[Install]
WantedBy=default.target
```

### Important Notes

1. **No Watchdog for Simple Services**: `WatchdogSec` requires the service to send sd_notify() heartbeats. Neither uvicorn nor Node.js do this by default, so the watchdog will kill your service after the timeout.

2. **Next.js Standalone Mode**: When using `output: "standalone"` in next.config.js:
   - Use `node .next/standalone/server.js` instead of `next start`
   - Copy static files: `cp -r .next/static .next/standalone/.next/`
   - Copy public files: `cp -r public .next/standalone/`

3. **Service Management**:
   ```bash
   # Reload after config changes
   systemctl --user daemon-reload
   
   # Start/stop/restart
   systemctl --user start openclaw-inventory.service
   systemctl --user stop openclaw-inventory.service
   systemctl --user restart openclaw-inventory.service
   
   # Check status
   systemctl --user status openclaw-inventory.service
   
   # View logs
   journalctl --user -u openclaw-inventory.service -f
   ```

## Linux Agent

**Location:** `/opt/octofleet-agent/`

**Service:** `/etc/systemd/system/octofleet-agent.service`

**Config:** `/opt/octofleet-agent/config.env`

```bash
API_URL=http://your-server:8080
API_KEY=your-api-key
NODE_ID=hostname
PUSH_INTERVAL=3600
JOB_POLL_INTERVAL=60
LIVE_DATA_INTERVAL=5
LOG_LEVEL=info   # logs: /var/log/octofleet-agent/<component>.log
```

## Troubleshooting

### Service keeps restarting every 30 seconds
- Remove `WatchdogSec` from the service file
- Run `systemctl --user daemon-reload`

### Frontend shows "output: standalone" warning
- Change ExecStart to use `node .next/standalone/server.js`
- Ensure static and public files are copied to standalone directory

### Linux Agent shows HTTP 000 on job poll
- Check if backend is running and accessible from agent host
- Verify firewall allows port 8080
- Test with: `curl -v -H "X-API-Key: <agent key>" http://server:8080/api/v1/jobs/pending/node-id` – 200 means reachable and the key works; 401 means the key is missing or wrong
