-- Roles are cluster-wide, so create them only if missing.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['docint_api','docint_worker','docint_publisher'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I NOLOGIN', r);
    END IF;
  END LOOP;
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['documents','jobs','extractions','review_tasks',
                           'corrections','invoice_keys','outbox','audit_log'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format($p$CREATE POLICY tenant_isolation ON %I
      USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)$p$, t);
  END LOOP;
END $$;

-- A tenant sees only its own row (name and settings).
ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
CREATE POLICY own_tenant ON tenants
  USING (id = nullif(current_setting('app.tenant_id', true), '')::uuid);

-- The two cross-tenant readers: workers pick jobs, the publisher drains the outbox.
CREATE POLICY worker_queue    ON jobs   TO docint_worker    USING (true);
CREATE POLICY publisher_queue ON outbox TO docint_publisher USING (true);

GRANT SELECT, INSERT, UPDATE ON documents, jobs, extractions, review_tasks TO docint_api, docint_worker;
GRANT SELECT, INSERT ON corrections TO docint_api;
GRANT SELECT ON corrections TO docint_worker;
GRANT SELECT, INSERT ON invoice_keys, outbox TO docint_worker;
GRANT SELECT ON invoice_keys, outbox TO docint_api;
GRANT SELECT, UPDATE ON outbox TO docint_publisher;
GRANT SELECT, INSERT ON audit_log TO docint_api, docint_worker, docint_publisher;  -- no UPDATE, no DELETE
GRANT SELECT ON tenants, fx_rates TO docint_api, docint_worker, docint_publisher;
GRANT SELECT ON documents TO docint_publisher;
GRANT UPDATE (sync_status) ON documents TO docint_publisher;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO docint_api, docint_worker, docint_publisher;
