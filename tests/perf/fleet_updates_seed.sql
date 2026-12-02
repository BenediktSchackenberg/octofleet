-- Load fixture for GET /api/v1/patches/fleet (Fleet updates): N nodes with realistic update state.
-- Only for a throwaway database (tests/perf/README.md) - it adds nodes, it never deletes any.
--
--   psql -v nodes=10000 -f tests/perf/fleet_updates_seed.sql
--
-- Per node (deterministic from its number, so runs are comparable):
-- - 40 % Windows (Server 2022/2025, Windows 11), 60 % Linux (Ubuntu, Debian, Rocky), 5 % offline;
-- - an update search (node_patch_scans): 4 % failed, 8 % older than 7 days, 3 % never;
-- - Windows: 0-24 available updates out of 320 distinct KBs (cumulative, .NET, drivers, Defender
--   signature updates), some needing a reboot; half of the KBs approved in the catalog;
-- - Linux: 0-180 pending packages (linux_data_current.updates and the list's summary updates_for_list,
--   as the inventory push stores them), a few with phased updates, kernels on 30 %;
-- - a job history of 12 jobs per node (update searches, installations, reboots, other jobs).
\set ON_ERROR_STOP on
SET synchronous_commit = off;
\if :{?nodes}
\else
  \set nodes 10000
\endif

CREATE TEMP TABLE perf_nodes AS
SELECT gen_random_uuid() AS id, i,
       'perf-' || lpad(i::text, 6, '0') AS hostname,
       CASE WHEN i % 10 < 4 THEN 'windows' ELSE 'linux' END AS family
  FROM generate_series(1, :nodes) i;

INSERT INTO nodes (id, node_id, hostname, os_name, os_version, is_online, last_seen, first_seen)
SELECT id, 'perf-agent-' || i, hostname,
       CASE WHEN family = 'windows' THEN
              (ARRAY['Microsoft Windows Server 2022 Standard', 'Microsoft Windows Server 2025 Datacenter',
                     'Microsoft Windows 11 Enterprise'])[1 + i % 3]
            ELSE (ARRAY['Ubuntu 24.04.3 LTS', 'Debian GNU/Linux 12 (bookworm)', 'Rocky Linux 9.6 (Blue Onyx)'])[1 + i % 3]
       END,
       CASE WHEN family = 'windows' THEN '10.0.' || (20348 + i % 3) ELSE '1' END,
       i % 20 <> 0,
       CASE WHEN i % 20 = 0 THEN now() - interval '3 days' ELSE now() - (i % 240) * interval '1 second' END,
       now() - interval '90 days'
  FROM perf_nodes;

INSERT INTO node_patch_scans (node_id, scanned_at, status, source, reboot_pending, update_count)
SELECT id,
       CASE WHEN i % 25 = 1 THEN now() - interval '12 days' ELSE now() - (i % 72) * interval '1 hour' END,
       CASE WHEN i % 25 = 0 THEN 'failed' ELSE 'succeeded' END,
       CASE WHEN family = 'windows' THEN 'wsus' ELSE 'apt' END,
       family = 'windows' AND i % 13 = 0,
       NULL
  FROM perf_nodes WHERE i % 33 <> 0;

-- 320 distinct Windows updates; KB2267602 is the Defender signature update (not counted as pending)
INSERT INTO patch_catalog (kb_id, title, is_approved)
SELECT 'KB' || (5040000 + k), 'Perf update ' || k, k % 2 = 0 FROM generate_series(1, 320) k
ON CONFLICT DO NOTHING;

INSERT INTO node_available_updates (node_id, kb_id, title, severity, category, reboot_behavior)
SELECT n.id,
       CASE WHEN k = 1 THEN 'KB2267602' ELSE 'KB' || (5040000 + (n.i * 7 + k * 13) % 320 + 1) END,
       CASE WHEN k = 1 THEN 'Security Intelligence Update for Microsoft Defender Antivirus - KB2267602'
            WHEN k % 5 = 0 THEN 'Cumulative Update for Windows (KB' || (5040000 + (n.i * 7 + k * 13) % 320 + 1) || ')'
            ELSE 'Update ' || k END,
       (ARRAY['critical', 'important', 'moderate', 'unspecified'])[1 + k % 4],
       CASE WHEN k % 3 = 0 THEN 'security' ELSE 'update' END,
       CASE WHEN k % 5 = 0 THEN 'always' WHEN k % 7 = 0 THEN 'can' ELSE 'never' END
  FROM perf_nodes n, generate_series(1, 24) k
 WHERE n.family = 'windows' AND k <= n.i % 25
ON CONFLICT DO NOTHING;

-- updates without a KB ID (driver and store updates) and without a reboot estimate, on a few nodes
INSERT INTO node_available_updates (node_id, kb_id, software_name, title, severity, category, reboot_behavior)
SELECT n.id, NULL, 'Driver ' || n.i, 'Intel - System - ' || n.i, NULL, 'driver', NULL
  FROM perf_nodes n WHERE n.family = 'windows' AND n.i % 7 = 0;

-- Linux update lists: the push stores the whole list and the list's summary (updates_for_list)
INSERT INTO linux_data_current (node_id, updates, updates_for_list, release, updated_at)
SELECT n.id::text, u.full_list, u.summary,
       (ARRAY['ubuntu:24.04', 'debian:12', 'rocky:9'])[1 + n.i % 3], now() - (n.i % 3600) * interval '1 second'
  FROM perf_nodes n
  CROSS JOIN LATERAL (
      SELECT jsonb_build_object('packageManager', pm, 'totalUpdates', cnt, 'securityUpdates', cnt / 6,
                                'rebootRequired', n.i % 17 = 0, 'updates', COALESCE(jsonb_agg(p.entry) FILTER (WHERE p.entry IS NOT NULL), '[]'::jsonb)) AS full_list,
             jsonb_build_object('packageManager', pm, 'totalUpdates', cnt, 'securityUpdates', cnt / 6,
                                'rebootRequired', n.i % 17 = 0,
                                'updates', COALESCE(jsonb_agg(p.short) FILTER (WHERE p.listed), '[]'::jsonb)) AS summary
        FROM (SELECT (ARRAY['apt', 'apt', 'dnf'])[1 + n.i % 3] AS pm, (n.i * 37) % 181 AS cnt) c
        LEFT JOIN LATERAL (
            SELECT jsonb_build_object('name', name, 'newVersion', '2.' || p, 'installedVersion', '1.' || p,
                                      'security', p % 6 = 0, 'phased', phased) AS entry,
                   jsonb_build_object('name', name, 'security', p % 6 = 0, 'phased', phased) AS short,
                   phased OR name LIKE 'linux-image%' OR name IN ('libc6', 'systemd', 'openssl', 'dbus') AS listed
              FROM generate_series(1, c.cnt) p,
                   LATERAL (SELECT CASE WHEN p = 1 AND n.i % 10 < 3 THEN 'linux-image-6.8.0-' || (50 + n.i % 9) || '-generic'
                                        WHEN p = 2 AND n.i % 4 = 0 THEN 'libc6'
                                        WHEN p = 3 AND n.i % 5 = 0 THEN 'systemd'
                                        ELSE 'pkg-' || ((n.i + p * 11) % 400) END AS name,
                                   p % 40 = 0 AND n.i % 6 = 0 AS phased) x
        ) p ON true
       GROUP BY c.pm, c.cnt) u
 WHERE n.family = 'linux';

-- job history: 12 jobs per node, one run each, the newest last
CREATE TEMP TABLE perf_jobs AS
SELECT gen_random_uuid() AS job_id, n.id AS node, n.i, k,
       (ARRAY['patch_scan', 'patch_scan', 'patch_install', 'reboot', 'run', 'patch_scan',
              'inventory', 'patch_install', 'script', 'patch_scan', 'reboot', 'patch_scan'])[k] AS command_type,
       now() - (12 - k) * interval '18 hours' - (n.i % 600) * interval '1 second' AS at
  FROM perf_nodes n, generate_series(1, 12) k;

INSERT INTO jobs (id, name, target_type, target_id, command_type, command_data, created_at)
SELECT job_id, 'perf ' || command_type, 'device', node, command_type,
       CASE command_type WHEN 'patch_install' THEN '{"kb_ids": ["KB5040002"], "reboot_policy": "no_reboot"}'::jsonb
                         WHEN 'reboot' THEN '{"at": null, "message": "perf"}'::jsonb ELSE '{}'::jsonb END,
       at
  FROM perf_jobs;

INSERT INTO job_instances (job_id, node_id, status, queued_at, started_at, completed_at, stdout)
SELECT job_id, node::text, CASE WHEN (i + k) % 29 = 0 THEN 'failed' ELSE 'success' END,
       at, at, at + interval '3 minutes', 'perf'
  FROM perf_jobs;

ANALYZE;
SELECT (SELECT count(*) FROM nodes WHERE hostname LIKE 'perf-%') AS nodes,
       (SELECT count(*) FROM node_available_updates) AS windows_updates,
       (SELECT count(DISTINCT kb_id) FROM node_available_updates) AS distinct_kbs,
       (SELECT count(*) FROM linux_data_current) AS linux_nodes,
       (SELECT count(*) FROM job_instances) AS job_instances;
