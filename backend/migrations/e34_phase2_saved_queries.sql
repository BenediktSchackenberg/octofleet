-- E34 Phase 2: Saved Queries, History, Schedules, Dashboards
-- Run against: octofleet-inventory-db / inventory

CREATE TABLE IF NOT EXISTS saved_queries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    description TEXT,
    query_dsl JSONB NOT NULL,
    category TEXT DEFAULT 'Custom',
    tags TEXT[] DEFAULT '{}',
    is_public BOOLEAN DEFAULT false,
    created_by TEXT NOT NULL DEFAULT 'admin',
    last_run_at TIMESTAMPTZ,
    run_count INTEGER DEFAULT 0,
    avg_runtime_ms FLOAT,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS query_history (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    query_dsl JSONB NOT NULL,
    sql_generated TEXT,
    row_count INTEGER,
    runtime_ms FLOAT,
    status TEXT DEFAULT 'success' CHECK (status IN ('success', 'error', 'timeout', 'cancelled')),
    error_message TEXT,
    run_by TEXT DEFAULT 'admin',
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scheduled_queries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    saved_query_id UUID NOT NULL REFERENCES saved_queries(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    cron_expression TEXT NOT NULL,
    enabled BOOLEAN DEFAULT true,
    output_format TEXT DEFAULT 'json' CHECK (output_format IN ('json', 'csv', 'email')),
    output_config JSONB DEFAULT '{}',
    last_run_at TIMESTAMPTZ,
    last_status TEXT,
    next_run_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS scheduled_query_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    scheduled_query_id UUID NOT NULL REFERENCES scheduled_queries(id) ON DELETE CASCADE,
    row_count INTEGER,
    runtime_ms FLOAT,
    status TEXT DEFAULT 'success',
    result_summary JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS query_dashboards (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    description TEXT,
    layout JSONB DEFAULT '[]',
    is_default BOOLEAN DEFAULT false,
    created_by TEXT DEFAULT 'admin',
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS query_dashboard_widgets (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    dashboard_id UUID NOT NULL REFERENCES query_dashboards(id) ON DELETE CASCADE,
    saved_query_id UUID NOT NULL REFERENCES saved_queries(id) ON DELETE CASCADE,
    title TEXT,
    visualization TEXT DEFAULT 'table' CHECK (visualization IN ('table', 'bar', 'line', 'pie', 'number', 'list')),
    position JSONB DEFAULT '{"x": 0, "y": 0, "w": 6, "h": 4}',
    config JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Who saved or ran it: created_by and run_by are names to show, these are the accounts. NULL: not known, for admins.
-- The history of a deleted account goes with it.
ALTER TABLE saved_queries ADD COLUMN IF NOT EXISTS owner_id UUID REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE query_history ADD COLUMN IF NOT EXISTS run_by_id UUID REFERENCES users(id) ON DELETE CASCADE;

-- One user's history, newest first; the retention's daily cleanup
CREATE INDEX IF NOT EXISTS query_history_run_by_idx ON query_history (run_by_id, created_at DESC);
CREATE INDEX IF NOT EXISTS query_history_created_idx ON query_history (created_at);

-- Seed saved queries
INSERT INTO saved_queries (name, description, query_dsl, category, tags, is_public) VALUES
('Online Windows Nodes', 'All Windows nodes currently online', '{"from": "nodes", "select": ["hostname", "os_name", "agent_version", "last_seen"], "where": [{"field": "is_online", "op": "=", "value": true}, {"field": "os_name", "op": "LIKE", "value": "%Windows%"}]}', 'Fleet', '{fleet,windows}', true),
('Critical Vulnerabilities', 'All critical severity CVEs across fleet', '{"from": "node_vulnerabilities", "select": ["cve_id", "software", "cvss_score", "node_count"], "where": [{"field": "severity", "op": "=", "value": "CRITICAL"}], "orderBy": [{"field": "node_count", "direction": "desc"}], "limit": 100}', 'Security', '{security,vulnerabilities}', true),
('Software Inventory Summary', 'The most widely installed software and the number of nodes that have it', '{"from": "software_current", "select": ["name", "publisher", "node_count"], "orderBy": [{"field": "node_count", "direction": "desc"}], "limit": 500}', 'Software', '{software,inventory}', true),
('Disk Space Warning', 'Volumes with more than 90% used space, from the last hardware inventory', '{"from": "disk_volumes", "select": ["nodes.hostname", "drive", "label", "size_gb", "free_gb", "used_percent"], "joins": [{"table": "nodes", "type": "inner"}], "where": [{"field": "used_percent", "op": ">", "value": 90}], "orderBy": [{"field": "used_percent", "direction": "desc"}], "limit": 500}', 'Hardware', '{hardware,disks}', true),
('Recent Security Events', 'Security events from last 24h', '{"from": "eventlog_entries", "select": ["nodes.hostname", "event_id", "level_name", "source", "message", "event_time"], "joins": [{"table": "nodes", "type": "inner"}], "where": [{"field": "log_name", "op": "=", "value": "Security"}, {"field": "event_time", "op": ">=", "value": "-24h"}], "orderBy": [{"field": "event_time", "direction": "desc"}], "limit": 250}', 'Security', '{security,events}', true)
ON CONFLICT DO NOTHING;
