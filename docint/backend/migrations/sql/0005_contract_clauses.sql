-- Contract clauses with tsvector + pgvector hybrid search and forced tenant RLS (M10.2).

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE contract_clauses (
  id uuid PRIMARY KEY,
  tenant_id uuid NOT NULL REFERENCES tenants(id),
  document_id uuid NOT NULL,
  clause_id text NOT NULL,
  category text NOT NULL,
  page int NOT NULL,
  char_start int NOT NULL,
  char_end int NOT NULL,
  quote text NOT NULL,
  content_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', quote)) STORED,
  embedding_model text NOT NULL,
  embedding_version text NOT NULL,
  embedding vector(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, document_id, clause_id, embedding_model, embedding_version),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id) ON DELETE CASCADE
);

CREATE INDEX contract_clauses_tsv_idx ON contract_clauses USING GIN (content_tsv);
CREATE INDEX contract_clauses_model_idx ON contract_clauses (tenant_id, embedding_model, embedding_version);

ALTER TABLE contract_clauses ENABLE ROW LEVEL SECURITY;
ALTER TABLE contract_clauses FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON contract_clauses
  USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

GRANT SELECT, INSERT, UPDATE, DELETE ON contract_clauses TO docint_api, docint_worker;
