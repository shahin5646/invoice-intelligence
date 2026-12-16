ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_status_check;

ALTER TABLE documents
  ADD CONSTRAINT documents_status_check CHECK (
    status IN (
      'AWAITING_UPLOAD',
      'QUEUED',
      'PROCESSING',
      'NEEDS_REVIEW',
      'APPROVED',
      'REJECTED',
      'QUARANTINED',
      'EGRESS_BLOCKED'
    )
  );
