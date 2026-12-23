# Rules and findings

A behavior rule looks for a pattern in the security events and creates a finding.

## Create a rule

You need `settings:write`.

1. Open **Secure → Behavior Rules** and press **New rule**.
2. Enter a name, the type and the severity.
3. Enter the conditions as JSON, see below.
4. Save, then press **Evaluate now**. The page shows how many findings were created.

> [!IMPORTANT]
> Rules run only when someone presses **Evaluate now** or calls [`POST /security/rules/evaluate`](../api/security.md#findings-and-rules). To check regularly, call it on a schedule.

| Type | Creates a finding when | Conditions and defaults |
|---|---|---|
| **Threshold** | At least this many events happened in the time | `eventType` (`%`), `threshold` (100), `timeWindowSeconds` (600), `pathPattern` |
| **Pattern** | An event contains the text | `pattern`, `lookbackSeconds` (300) |
| **Time-based** | An event of the last 5 minutes is outside working hours | `eventType` (`file.%`), `businessHoursStart` (8), `businessHoursEnd` (18) |

- In `eventType`, `%` stands for any text: `logon.%`.
- `pattern` and `pathPattern` are regular expressions, not case-sensitive.
- The hours are in the time zone of the database, by default UTC.

Example for a threshold: more than 50 file changes in 5 minutes.

```json
{"eventType": "file.%", "threshold": 50, "timeWindowSeconds": 300}
```

Example for a pattern: `/etc/shadow`.

```json
{"pattern": "/etc/shadow", "lookbackSeconds": 3600}
```

**Cooldown** (default 300 seconds) is the shortest time between two findings of a rule. To give the finding its own title, enter this under *Actions*:

```json
[{"type": "create_finding", "title": "Many file changes"}]
```

## Work on findings

Open **Secure → Findings & Alerts** and filter by severity and state.

| Button | Use it when |
|---|---|
| **Acknowledge** | Someone is looking at it |
| **Resolve** | The cause is fixed |
| **False positive** | It was no problem |

The score from 0 to 10 comes from the severity (critical 9, high 7, medium 5, low 3, info 1) and rises with the number of matching events. The highest score comes first.

The [API](../api/security.md#findings-and-rules) can also create findings, for example from another tool.
