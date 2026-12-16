CREATE TABLE tenants (id uuid PRIMARY KEY, name text NOT NULL, config jsonb NOT NULL DEFAULT '{}');

CREATE TABLE documents (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  sha256 bytea NOT NULL,                              -- recomputed by the server
  file_key text NOT NULL,
  source text NOT NULL CHECK (source IN ('upload','email','api','batch')),
  uploaded_by uuid,
  doc_type text, jurisdiction text, currency char(3),
  status text NOT NULL CHECK (status IN ('AWAITING_UPLOAD','QUEUED','PROCESSING',
         'NEEDS_REVIEW','APPROVED','REJECTED','QUARANTINED')),
  sync_status text NOT NULL DEFAULT 'NONE' CHECK (sync_status IN ('NONE','PENDING','SYNCED','FAILED')),
  current_run int NOT NULL DEFAULT 1,                 -- +1 on replay or re-extraction
  failure_reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, sha256),
  UNIQUE (tenant_id, id)                              -- target for composite foreign keys
);

CREATE TABLE jobs (                                   -- the work queue
  id bigserial PRIMARY KEY,
  tenant_id uuid NOT NULL, document_id uuid NOT NULL, run_no int NOT NULL,
  kind text NOT NULL CHECK (kind IN ('process','resume')),
  payload jsonb NOT NULL DEFAULT '{}',
  dedup_key text NOT NULL UNIQUE,                     -- process:{doc}:{run} | resume:{task}
  priority smallint NOT NULL DEFAULT 100,             -- lower runs first
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','dead')),
  attempts int NOT NULL DEFAULT 0, max_attempts int NOT NULL DEFAULT 3,
  available_at timestamptz NOT NULL DEFAULT now(),
  last_error text, created_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id)
);
CREATE INDEX jobs_ready ON jobs (priority, id) WHERE status IN ('queued','running');

CREATE TABLE extractions (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL, document_id uuid NOT NULL, run_no int NOT NULL,
  stage text NOT NULL CHECK (stage IN ('model','escalated','reviewed')),
  revision int NOT NULL DEFAULT 0,                    -- review round for 'reviewed'
  schema_version text NOT NULL, prompt_version text NOT NULL, model text NOT NULL,
  data jsonb NOT NULL,                                -- Decimal as strings
  signals jsonb NOT NULL,                             -- evidence, boxes, provenance per field
  issues jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (document_id, run_no, stage, revision),      -- deterministic, so retries upsert
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id)
);

CREATE TABLE review_tasks (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL, document_id uuid NOT NULL, run_no int NOT NULL,
  round int NOT NULL, level smallint NOT NULL CHECK (level IN (1,2)),   -- 2 = approver
  extraction_id uuid,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','claimed','resolved')),
  assigned_to uuid, flagged jsonb NOT NULL DEFAULT '[]',
  decision text CHECK (decision IN ('approve','reject')),
  override_reason text, resolved_by uuid,
  version int NOT NULL DEFAULT 1,                     -- optimistic lock
  active_seconds int, created_at timestamptz NOT NULL DEFAULT now(), resolved_at timestamptz,
  UNIQUE (document_id, run_no, round),
  UNIQUE (tenant_id, id),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id),
  FOREIGN KEY (tenant_id, extraction_id) REFERENCES extractions (tenant_id, id)
);

CREATE TABLE corrections (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL, review_task_id uuid NOT NULL,
  field_path text NOT NULL, old_value jsonb, new_value jsonb,
  reason_code text NOT NULL, user_id uuid NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (review_task_id, field_path),
  FOREIGN KEY (tenant_id, review_task_id) REFERENCES review_tasks (tenant_id, id)
);

CREATE TABLE invoice_keys (                           -- written only by finalize
  tenant_id uuid NOT NULL, jurisdiction text NOT NULL,
  supplier_key text NOT NULL,                         -- tax ID, else normalised name
  series_scope text NOT NULL DEFAULT '',              -- branch or place of supply, if series differ
  invoice_no text NOT NULL, fiscal_year text NOT NULL,
  dup_seq int NOT NULL DEFAULT 0,                     -- >0 only after an approver override
  document_id uuid NOT NULL UNIQUE,
  UNIQUE (tenant_id, jurisdiction, supplier_key, series_scope, invoice_no, fiscal_year, dup_seq),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id)
);

CREATE TABLE fx_rates (
  rate_date date NOT NULL, base char(3) NOT NULL, quote char(3) NOT NULL,
  rate numeric(20,10) NOT NULL, source text NOT NULL,
  PRIMARY KEY (rate_date, base, quote, source)
);

CREATE TABLE outbox (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL, document_id uuid NOT NULL, extraction_id uuid NOT NULL,
  sink text NOT NULL,
  idempotency_key text NOT NULL UNIQUE,               -- tenant:doc:extraction:sink
  payload jsonb NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','sending','sent','failed','dead')),
  attempts int NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  locked_until timestamptz,                           -- lease: stale 'sending' rows are reclaimed
  last_error text, external_ref text,
  created_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz,
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id),
  FOREIGN KEY (tenant_id, extraction_id) REFERENCES extractions (tenant_id, id)
);
CREATE INDEX outbox_ready ON outbox (status, next_attempt_at);

CREATE TABLE audit_log (
  id bigserial PRIMARY KEY, tenant_id uuid NOT NULL, ts timestamptz NOT NULL DEFAULT now(),
  actor_type text NOT NULL CHECK (actor_type IN ('user','system','model')),
  actor_id text, action text NOT NULL, document_id uuid, payload jsonb NOT NULL,
  dedup_key text UNIQUE                               -- set for system events that may be retried
);
