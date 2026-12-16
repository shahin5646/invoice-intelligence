ALTER TABLE documents
  ADD COLUMN IF NOT EXISTS upload_batch_id uuid,
  ADD COLUMN IF NOT EXISTS filename text;

CREATE INDEX IF NOT EXISTS idx_documents_tenant_batch
  ON documents (tenant_id, upload_batch_id)
  WHERE upload_batch_id IS NOT NULL;
