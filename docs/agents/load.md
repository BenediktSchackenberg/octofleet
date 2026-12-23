# Load and live data

An idle agent does very little. The server wakes it when there is work, and full live data is only sent while someone looks at it.

## How the agent learns about work

The agent keeps one request open to the server, the *long poll*. The server answers when there is something to do, otherwise after 55 seconds.

| Linux agent, idle | With long poll | Without |
|---|---|---|
| Start of a new job | About 1 second | Up to 60 seconds |
| Opening a terminal | About 1 second | Up to 5 seconds |
| Requests per minute | About 1.4 | About 13 |
| Requests per second for 10,000 nodes | About 230 | About 2,200 |

Scheduled jobs, baselines and provisioning may start up to 55 seconds later.

If the long poll does not work, the agents ask regularly instead. Old servers and old agents keep working this way.

**Proxy:** it must allow idle requests for more than 55 seconds. Otherwise lower [`LONG_POLL_SECONDS`](linux.md#configure).

## Live data

| | Nobody is watching | Live view is open |
|---|---|---|
| Interval | 60 seconds (10 to 3,600) | 5 seconds |
| Data | CPU, memory, disk; on Linux also network and signed-in users | Also processes and the agent log; on Windows also events and details per processor |

Set the interval in **Secure → Monitoring Profiles**, for all nodes or per profile. A change applies within a minute.

When you open the live view, the first full data arrives within seconds.

## Inventory

The agent sends the full inventory every 60 minutes. To keep many nodes from sending at the same time, the times vary:

| Push | Time |
|---|---|
| After the start | Windows: after 30 to 120 seconds. Linux: within 60 seconds. |
| First scheduled one | After 50 to 150 % of the interval |
| All later ones | Every interval, plus or minus 10 % |
| After an error | Windows: after about 5 minutes. Linux: after 60 seconds, then doubling. |

**Collect inventory** on the node page sends it at once. Old installers set 30 minutes; this value stays in the configuration.

## Windows events and sensors

The Windows agent does not poll for events. Windows tells it about new ones:

| Data | Source |
|---|---|
| Event logs, sign-ins | A subscription per log. After a start, the last 24 hours are read once. |
| Processes | Security event 4688, otherwise the kernel's process trace. See [Process auditing](process-auditing.md). |
| Services | Service events, plus a comparison every 30 seconds |

Events are sent in groups of up to 500. If the server is away, up to 5,000 are kept.
