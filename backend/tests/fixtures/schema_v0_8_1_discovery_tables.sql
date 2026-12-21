-- The tables AD discovery reads or writes, exactly as backend/schema-full.sql defined them at v0.8.1
-- (git show v0.8.1:backend/schema-full.sql), for the upgrade test in test_ad_agent_discovery_db.py.
-- v0.8.1 had no discovery tables: agentless_discovery.ensure_schema creates them on the first start.
CREATE TABLE public.nodes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    node_id character varying(255) NOT NULL,
    hostname character varying(255) NOT NULL,
    domain character varying(255),
    os_name character varying(255),
    os_version character varying(100),
    os_build character varying(50),
    first_seen timestamp with time zone DEFAULT now(),
    last_seen timestamp with time zone DEFAULT now(),
    is_online boolean DEFAULT false,
    tags jsonb DEFAULT '[]'::jsonb,
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now(),
    agent_version text
);
CREATE TABLE public.system_current (
    node_id uuid NOT NULL,
    local_users jsonb,
    domain_users jsonb,
    services jsonb,
    startup_items jsonb,
    scheduled_tasks jsonb,
    shares jsonb,
    printers jsonb,
    env_vars jsonb,
    updated_at timestamp with time zone DEFAULT now(),
    users jsonb,
    os_name text,
    os_version text,
    os_build text,
    computer_name text,
    domain text,
    workgroup text,
    domain_role text,
    is_domain_joined boolean,
    uptime_hours double precision,
    uptime_formatted character varying(50),
    last_boot_time timestamp without time zone,
    agent_version text
);
CREATE TABLE public.groups (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name character varying(255) NOT NULL,
    description text,
    parent_id uuid,
    is_dynamic boolean DEFAULT false,
    dynamic_rule jsonb,
    color character varying(7),
    icon character varying(50),
    created_at timestamp with time zone DEFAULT now(),
    updated_at timestamp with time zone DEFAULT now()
);
CREATE TABLE public.device_groups (
    node_id uuid NOT NULL,
    group_id uuid NOT NULL,
    assigned_at timestamp with time zone DEFAULT now(),
    assigned_by character varying(255)
);
CREATE TABLE public.network_current (
    node_id uuid NOT NULL,
    open_ports jsonb,
    connections jsonb,
    firewall_rules jsonb,
    updated_at timestamp with time zone DEFAULT now(),
    adapters jsonb,
    listening_ports jsonb
);
CREATE SEQUENCE public.audit_log_id_seq
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;
CREATE TABLE public.audit_log (
    id bigint NOT NULL,
    "timestamp" timestamp with time zone DEFAULT now(),
    user_id uuid,
    action character varying(100) NOT NULL,
    resource_type character varying(50),
    resource_id character varying(255),
    details jsonb,
    ip_address inet
);
ALTER TABLE ONLY public.audit_log ALTER COLUMN id SET DEFAULT nextval('public.audit_log_id_seq'::regclass);
ALTER TABLE ONLY public.audit_log
    ADD CONSTRAINT audit_log_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.device_groups
    ADD CONSTRAINT device_groups_pkey PRIMARY KEY (node_id, group_id);
ALTER TABLE ONLY public.groups
    ADD CONSTRAINT groups_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.network_current
    ADD CONSTRAINT network_current_pkey PRIMARY KEY (node_id);
ALTER TABLE ONLY public.nodes
    ADD CONSTRAINT nodes_node_id_key UNIQUE (node_id);
ALTER TABLE ONLY public.nodes
    ADD CONSTRAINT nodes_pkey PRIMARY KEY (id);
ALTER TABLE ONLY public.system_current
    ADD CONSTRAINT system_current_pkey PRIMARY KEY (node_id);
CREATE INDEX idx_nodes_hostname ON public.nodes USING btree (hostname);
CREATE INDEX idx_nodes_is_online ON public.nodes USING btree (is_online);
CREATE INDEX idx_nodes_node_id ON public.nodes USING btree (node_id);
ALTER TABLE ONLY public.device_groups
    ADD CONSTRAINT device_groups_group_id_fkey FOREIGN KEY (group_id) REFERENCES public.groups(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.device_groups
    ADD CONSTRAINT device_groups_node_id_fkey FOREIGN KEY (node_id) REFERENCES public.nodes(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.network_current
    ADD CONSTRAINT network_current_node_id_fkey FOREIGN KEY (node_id) REFERENCES public.nodes(id) ON DELETE CASCADE;
ALTER TABLE ONLY public.system_current
    ADD CONSTRAINT system_current_node_id_fkey FOREIGN KEY (node_id) REFERENCES public.nodes(id) ON DELETE CASCADE;
