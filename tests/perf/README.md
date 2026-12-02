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
