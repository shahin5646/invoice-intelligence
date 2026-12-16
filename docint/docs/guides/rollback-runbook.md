# Release Rollback Runbook

Use this procedure when a release fails verification or introduces a regression after deployment.

## 1. Stop Traffic / Drain Workers
1. Stop or scale down worker processes (`docint-worker`) so no new jobs claim rows under mixed schema versions.
2. Put API instances behind maintenance or drain connections.

## 2. Roll Back Schema (if the release included a migration)
From `docint/backend`:
```powershell
uv run alembic current
uv run alembic downgrade <previous_revision>
uv run alembic current
```
Verify existing `documents`, `jobs`, `extractions`, and `audit_log` rows remain intact.

## 3. Redeploy Previous Application Artifact
1. Start the previous known-good API and worker image/commit.
2. Probe `/healthz` and `/readyz` before re-enabling traffic.

## 4. Verify & Re-Queue
1. Check `GET /admin/dashboard/queues` and `GET /admin/dead-letter` for any jobs impacted during deploy.
2. Use `POST /admin/documents/{id}/retry` on affected `QUARANTINED` documents if needed.
