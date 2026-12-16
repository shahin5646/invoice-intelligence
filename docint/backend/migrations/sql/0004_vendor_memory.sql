-- Vendor profiles and aliases with forced tenant RLS (M9.1).

CREATE TABLE vendor_profiles (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  tax_id text NOT NULL,
  canonical_name text NOT NULL,
  defaults jsonb NOT NULL DEFAULT '{}',
  corrections jsonb NOT NULL DEFAULT '[]',
  schema_version text NOT NULL DEFAULT 'inv-1.0',
  memory_enabled boolean NOT NULL DEFAULT true,
  doc_count int NOT NULL DEFAULT 0,
  correction_count int NOT NULL DEFAULT 0,
  updated_at timestamptz NOT NULL DEFAULT now(),
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, tax_id),
  UNIQUE (tenant_id, id)
);

CREATE TABLE vendor_aliases (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL,
  vendor_id uuid NOT NULL,
  alias_name text NOT NULL,
  normalized_alias text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, normalized_alias),
  FOREIGN KEY (tenant_id, vendor_id) REFERENCES vendor_profiles (tenant_id, id) ON DELETE CASCADE
);

ALTER TABLE vendor_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_profiles FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON vendor_profiles
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

ALTER TABLE vendor_aliases ENABLE ROW LEVEL SECURITY;
ALTER TABLE vendor_aliases FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON vendor_aliases
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON vendor_profiles, vendor_aliases TO docint_api, docint_worker;
