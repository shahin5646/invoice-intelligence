# Security Policy

## Handling Real Invoices & Sensitive Data

1. **Q4 is still open — do not send real invoices to remote LLMs without explicit approval.**
   - By default, `ALLOW_REMOTE_LLM_ON_REAL_DATA=false` and `LLM_ALLOWED_HOSTS=""`.
   - Any non-synthetic document routed to a remote LLM endpoint transitions to `EGRESS_BLOCKED` (`"remote model not approved for real data (Q4)"`) and is never transmitted.
2. **Third-party endpoint caveat (`api.inmetech.com`):**
   - Earlier `M2.6` dev runs (`2026-12-12`) sent `15` files of unknown source from `data/inbox/` to `api.inmetech.com`.
   - **Operator, data-retention policy, and hosting region of `api.inmetech.com` are currently unknown (`OWNER TODO`: `Q4`).** Until the owner confirms terms/region or switches to a vetted provider/local model, treat `api.inmetech.com` as untrusted for real customer or personal data.
3. **Never commit secrets or real documents:**
   - `.env`, `data/inbox/*`, `data/objects/*`, `backend/evals/private/*`, and raw outputs in `backend/evals/results/*` must stay excluded from version control and backups (`scripts/backup.ps1` excludes them).
   - `backend/evals/private/` holds labels from real invoices and must be backed up separately and encrypted.
4. **Known pre-production security gaps:**
   - Default `ANTIVIRUS_MODE=basic` checks only the EICAR test signature; deploy live `clamd` (`ANTIVIRUS_MODE=clamd`) before untrusted public uploads.
   - Auth uses HMAC-SHA256 bearer tokens (`checklist-audit.md` `8.1`: demo-grade); review or replace with OIDC/production IdP before public multi-user launch.
   - Duplicate-hash (`sha256`) checks must remain strictly scoped to the same owner/organization/tenant.

## Reporting a Vulnerability

*(OWNER TODO: add security contact email / disclosure address before public release.)*
