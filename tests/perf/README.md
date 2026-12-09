# Load fixtures

Fixtures for measuring endpoints at fleet size. They insert many rows: load them **only into a throwaway
database**, never into a live one.

## Fleet updates (`GET /api/v1/patches/fleet`)

`fleet_updates_seed.sql` adds N nodes (default 10,000; 40 % Windows, 60 % Linux) with their update state:
available Windows updates out of 320 distinct KBs, Linux update lists as the inventory push stores them,
update searches and a job history of 12 jobs per node.

```bash
# a throwaway stack (API on its own Docker network) - see docker-compose.ci.yml
docker exec -i <db-container> psql -q -U octofleet -d inventory -v nodes=10000 < tests/perf/fleet_updates_seed.sql
# median of 5 requests per query, from a container on the API's network
API_URL=http://localhost:8080 ADMIN_PASSWORD=... bash tests/perf/bench_fleet_updates.sh 5
```

`backend/tests/test_fleet_state_db.py` loads the same fixture (400 nodes) into a temporary database and checks
that the list's light rows equal the whole rows for every node (`TEST_DATABASE_URL`).

## Simulated agents (`agent_sim.py`, `run_load.sh`)

`agent_sim.py` runs N agents that send what the real ones send (`linux-agent/agent.sh`,
`src/OctofleetAgent.Service/`): 60 % Linux, 40 % Windows, each with a stable node (`sim-000001`, `SIM-000002`, ...).
Each agent pushes an inventory first (300 programs, a Linux update list - the shape of the real payloads), then
runs its loops: the long-poll (`/api/v1/agent/wait`, 55 s), the job poll at once on a `jobs` wake-up (fetch, start,
1-5 s "run", result), live data (Linux every 5 s; Windows at the interval the server answers), the Windows 60 s
pollers (deployments, remediation, service assignments), the 5 min polls, event log and sensor health, the
hourly inventory push (50-150 % of the interval first, then 90-110 %). The docstring lists every request and
its source. Python 3.11, asyncio + aiohttp, several worker processes (`--procs`).

```bash
# a throwaway stack: compose project <stack>, network <stack>-net, no published ports (docker-compose.ci.yml)
docker exec -i <stack>-db-1 psql -q -U octofleet -d inventory -v nodes=2000 < tests/perf/fleet_updates_seed.sql
export STACK=<stack> CONFIRM_DISPOSABLE_STACK=<stack> AGENT_KEY=<the stack's agent key> ADMIN_PASSWORD=<the stack's admin password>
OUT=/tmp/sim-dry tests/perf/run_load.sh --dry-run          # 5 agents, every call once: must all be 2xx
OUT=/tmp/sim-2000 tests/perf/run_load.sh --agents 2000 --ramp 60 --register-concurrency 8 --duration 900 \
    --compress 6 --procs 2 --reads-at 600 --fanout-at 720 --burst-at 840 --stop-on-limit
```

The runner checks that the backend and database belong to the named Compose project. It requires an
explicit confirmation of that disposable project and refuses to remove an existing simulator container.

- `--compress F` divides the long intervals (inventory 60 min, sensor policy 1 h, update check 6 h); all
  intervals up to 5 min stay real. Divide the inventory rate by F to get the real-time load.
- `--register-concurrency C`: setup only - at most C first pushes of new nodes at a time. The first push of a
  new node is the expensive one; without it a ramp of a few thousand new agents is itself the limit (below).
- `--fanout-at S`: an admin adds all agents to a group and creates one `run` job for it; the summary has the
  time to all fetched / all reported and how many fetches the long-poll woke. `--burst-at S --burst-window W`:
  every agent pushes its inventory within W s. `--reads-at S`: times a few UI reads.
- `--stop-on-limit`: ends the run when, over 30 s after the setup, the job fetch's or live data's p95 is above
  5 s, long-polls answer more than 5 s late (p95), or more than 1 % of the requests fail.
- Output in OUT: `sim.json` (per endpoint count, errors by status/exception, p50/p95/p99/max; per phase -
  setup, steady, fan-out, burst; a 10 s timeline), `sim.txt`, `samples.csv` (every 5 s: CPU and memory of
  backend, DB and simulator, DB connections by state, lock waits, backend TCP connections and fds, `/health`
  time), `top_statements.csv` (pg_stat_statements, if loaded) and `backend_errors.txt` (counts by kind).
- The simulator reuses keep-alive connections; uvicorn closes idle ones after 5 s, so a Linux agent's live
  push (every 5-6 s) sometimes hits a closed connection (`ClientOSError`, < 0.1 %). The real agent opens a new
  connection per request.

### Numbers of one machine (December 2026, main 55c34aea)

8-core VM; backend container limited to 1.5 cores (one uvicorn process), TimescaleDB to 2 cores, the simulator
to 1.5-2. Fixture loaded with nodes = N, so the tables have the size of such a fleet. Compression 6. p95 in s.

| agents | req/s | backend CPU (1 core = 100 %) | DB CPU | live data p95 | job fetch p95 | `/health` mean | job fan-out: all fetched / reported | result |
|---|---|---|---|---|---|---|---|---|
| 500 | 85 | 24 % | 28 % | 0.01 | 2.8 (fan-out) | 0.005 | 3.7 / 8.5 s | idle |
| 2,000 | 280 | **90 % (p95 104 %)** | 100 % | 3.6 | 3.4 | 1.0 | 1,704 of 2,000 in 32 s, then limit | **limit: backend process** |
| 5,000 | 218 | 93 % | 103 % (200 % in bursts) | 14 | 17 | 4.8 | 153 / 189 s (1,578 nodes) | could not register 5,000 in 25 min |
| 10,000 | - | 100 % | 200 % | 61 | - | 17 | - | collapse during start-up (86 % errors) |
| 5,000, three fixes* | 336 | 101 % | 88 % | 9.1 | 10.6 | 3.8 | 2,570 fetched / 2,329 reported of 2,631 | 2,639 registered in 25 min |

Where the backend's core goes at 5,000 (py-spy): 31 % `Request.is_disconnected()` of the held long-polls (every
5 s each), 19 % route matching, 13 % logging (an access line per request), 8 % HTTP parsing; the agent handlers'
own code a few %.

*Fixes measured in the same setup: the long-poll's disconnect check every 30 s instead of 5 s, the software
list inserted with one `executemany`, and expression indexes for the agents' node lookups.
