ALTER TABLE documents
  DROP CONSTRAINT IF EXISTS documents_sync_status_check;

ALTER TABLE documents
  ADD CONSTRAINT documents_sync_status_check
  CHECK (sync_status IN ('NONE', 'PENDING', 'SYNCED', 'FAILED', 'DEMO_SKIPPED'));

ALTER TABLE outbox
  DROP CONSTRAINT IF EXISTS outbox_status_check;

ALTER TABLE outbox
  ADD CONSTRAINT outbox_status_check
  CHECK (status IN ('pending', 'sending', 'sent', 'failed', 'dead', 'skipped_demo'));
