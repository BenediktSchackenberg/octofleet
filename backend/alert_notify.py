"""E19 alert rules: notify the channels of the enabled rules for an event (node offline, job failed, ...).

Used by main.py (node status monitor) and routers/jobs.py (failed job results).
"""
import json
from datetime import datetime, timedelta
from uuid import UUID

import aiohttp


async def send_discord_webhook(webhook_url: str, embed: dict) -> bool:
    """Send a Discord webhook message."""
    try:
        async with aiohttp.ClientSession() as session:
            payload = {"embeds": [embed]}
            async with session.post(webhook_url, json=payload) as resp:
                return resp.status in (200, 204)
    except Exception as e:
        print(f"Discord webhook error: {e}")
        return False

def channel_config(config) -> dict:
    """A channel's settings (alert_channels.config, jsonb): the pool has no JSON codec, so it comes as text. Taken as
    it came, every Discord alert stopped with "'str' object has no attribute 'get'" before it was sent."""
    if isinstance(config, str):
        try:
            config = json.loads(config)
        except ValueError:
            return {}
    return config if isinstance(config, dict) else {}


def condition_matches(condition, event_data: dict) -> bool:
    """A rule's optional filter: "min_<field>": the event's field is at least this number (e.g. min_nodes,
    min_points); "kev_only": true only events with "kev": true; any other key must equal the event's value. An
    empty or missing condition matches every event of the type."""
    if isinstance(condition, str):
        try:
            condition = json.loads(condition)
        except ValueError:
            return True
    for key, wanted in (condition or {}).items():
        if wanted is None or wanted == "":
            continue
        if key == "kev_only":
            if wanted and not event_data.get("kev"):
                return False
        elif key.startswith("min_"):
            value = event_data.get(key[4:])
            try:
                if value is None or float(value) < float(wanted):
                    return False
            except (TypeError, ValueError):
                return False
        elif event_data.get(key) != wanted:
            return False
    return True


async def with_nodes(conn, alerts: list[dict]) -> list[dict]:
    """Each alert with the node it is about: node_uuid and node_name (its hostname now), or None. The events name their
    node by its UUID or by its agent node ID, as node or node_id; an alert of a deleted node keeps only its text."""
    def names(alert) -> list[str]:
        data = alert["event_data"] if isinstance(alert.get("event_data"), dict) else {}
        return [str(data[key]) for key in ("node", "node_id") if data.get(key)]

    wanted = {name for alert in alerts for name in names(alert)}
    found = {}
    if wanted:
        uuids = []
        for name in wanted:
            try:
                uuids.append(UUID(name))
            except ValueError:
                pass
        for row in await conn.fetch("SELECT id, node_id, hostname FROM nodes WHERE id = ANY($1::uuid[]) OR node_id = ANY($2::text[])",
                                    uuids, list(wanted)):
            found[row["node_id"]] = found[str(row["id"])] = row
    for alert in alerts:
        node = next((found[name] for name in names(alert) if name in found), None)
        alert["node_uuid"] = str(node["id"]) if node else None
        alert["node_name"] = node["hostname"] if node else None
    return alerts


async def trigger_alert(pool, event_type: str, event_data: dict):
    """Check alert rules and send notifications."""
    async with pool.acquire() as conn:
        # Find matching enabled rules
        rules = await conn.fetch("""
            SELECT r.*, c.channel_type, c.config, c.name as channel_name
            FROM alert_rules r
            JOIN alert_channels c ON r.channel_id = c.id
            WHERE r.event_type = $1 
            AND r.enabled = true 
            AND c.enabled = true
        """, event_type)
        
        for rule in rules:
            if not condition_matches(rule['condition'], event_data):
                continue
            # Check cooldown
            last_alert = await conn.fetchval("""
                SELECT created_at FROM alert_history
                WHERE rule_id = $1 AND status = 'sent'
                ORDER BY created_at DESC LIMIT 1
            """, rule['id'])
            
            if last_alert:
                cooldown = timedelta(minutes=rule['cooldown_minutes'])
                if datetime.utcnow().replace(tzinfo=None) - last_alert.replace(tzinfo=None) < cooldown:
                    # Throttled
                    await conn.execute("""
                        INSERT INTO alert_history (rule_id, channel_id, event_type, event_data, status)
                        VALUES ($1, $2, $3, $4, 'throttled')
                    """, rule['id'], rule['channel_id'], event_type, json.dumps(event_data))
                    continue
            
            # Send alert based on channel type
            success = False
            error_msg = None
            
            if rule['channel_type'] == 'discord':
                webhook_url = channel_config(rule['config']).get('webhook_url')
                if webhook_url:
                    # Build Discord embed
                    color = {
                        'node_offline': 0xFF0000,  # Red
                        'node_online': 0x00FF00,   # Green
                        'job_failed': 0xFF6600,    # Orange
                        'job_success': 0x00FF00,   # Green
                        'disk_warning': 0xFFFF00,  # Yellow
                        'vulnerability_critical': 0xFF0000,  # Red
                        'vulnerability_kev': 0xFF0000,
                        'vulnerability_scan_failed': 0xFF6600,
                        'vulnerability_feed_stale': 0xFFBF00,
                        'vulnerability_coverage_drop': 0xFFBF00,
                        'vulnerability_unknown_program': 0x0099FF,
                        'discovery_certificate_expiring': 0xFFBF00,
                        'discovery_method_failing': 0xFF6600,
                        'discovery_new_device': 0x0099FF,
                    }.get(event_type, 0x0099FF)
                    
                    embed = {
                        "title": f"🔔 {event_type.replace('_', ' ').title()}",
                        "description": event_data.get('message', str(event_data)),
                        "color": color,
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                        "footer": {"text": "Octofleet Inventory"},
                        "fields": []
                    }
                    
                    # Add fields from event_data
                    for key, value in event_data.items():
                        if key != 'message' and value:
                            embed["fields"].append({
                                "name": key.replace('_', ' ').title(),
                                "value": str(value)[:1024],
                                "inline": True
                            })
                    
                    success = await send_discord_webhook(webhook_url, embed)
                    if not success:
                        error_msg = "Webhook request failed"
            
            # Log alert
            await conn.execute("""
                INSERT INTO alert_history (rule_id, channel_id, event_type, event_data, status, error_message)
                VALUES ($1, $2, $3, $4, $5, $6)
            """, rule['id'], rule['channel_id'], event_type, json.dumps(event_data),
                'sent' if success else 'failed', error_msg)
