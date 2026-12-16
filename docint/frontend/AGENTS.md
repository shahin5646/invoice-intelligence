# Frontend: agent notes

This is the React app for DocInt: upload, the review screen and export. Read `../docs/architecture.md` first (sections 8 and 12); this file adds the frontend rules. It is self-contained.

The review screen is where trust is earned. A reviewer must see **where each value came from** and must not be able to approve without noticing what is wrong. The app is not scaffolded yet: see `../docs/guides/frontend-setup.md`.

## Non-negotiable rules

1. **Show values exactly as the API returns them.** Amounts arrive as strings. Never convert them with `Number()` or `parseFloat`, and never reformat, round or convert currency in the browser.
2. **Every field shows its evidence.** Selecting a field highlights its lines on the page image. A field with no evidence says so.
3. **Flagged fields are never hidden** or collapsed, and each rule message sits beside its field.
4. **Approve is blocked** while a hard rule fails without an override reason. The server enforces this too; the UI never relies on its own check.
5. **Document text is untrusted.** Render it as text only. No `dangerouslySetInnerHTML`, no links built from document content.
6. **Every edit carries a reason code:** `ocr_misread`, `wrong_field`, `missing`, `hallucinated` or `other`.
7. **A version conflict is shown, not retried.** Reload the task and let the person look again.
8. **Keyboard first.** Tab to the next flagged field, Enter to accept, type to edit.
9. **No document data stored in the browser** beyond the session: no `localStorage` copies, no field values in URLs or analytics.

## Detail (read on demand)

`../docs/frontend-rules-detail.md` holds the dependency policy, the folder layout and the testing list. Read it before adding a package, creating a folder or writing a test.

## Stack

- **Plain React SPA:** Vite + TypeScript (strict). **Not Next.js.** No SSR, server components or file-based routing.
- **Tailwind CSS** for styling. No CSS modules or CSS-in-JS.
- **shadcn/ui** for UI primitives. Don't hand-roll what shadcn ships.
- **React Router** for routing.
- **Auth provider:** TBD: owner?. A single login for the student edition is `ASSUMED (confirm)`.

## Package manager

**`pnpm` only.** No `npm install` or `yarn add`. The lockfile is `pnpm-lock.yaml`.

**Minimum release age: 7 days**, set as `minimumReleaseAge: 10080` (minutes) in `pnpm-workspace.yaml`. It needs pnpm 10.16 or later. pnpm 11 and later ignore this kind of setting in `.npmrc`, so do not move it there. Don't lower the global threshold; use `minimumReleaseAgeExclude` for a single package and justify it in the commit message.

## Backend contract

The endpoints are in `../docs/architecture.md` §12. **None of them is built yet.**

| Call | The screen does |
|---|---|
| `POST /documents`, upload, `POST /documents/{id}/complete` | Upload; a duplicate returns the existing document, so open it |
| `GET /documents/{id}` | Poll `QUEUED`/`PROCESSING` uploads (2s → 10s backoff, 3m cap; 3 retries on 5xx/network, stop on `401`) and read `review_task_id` |
| `GET /review-tasks`, `GET /review-tasks/{id}` | Queue and task detail with boxes (`403` shows role message if user lacks `reviewer`) |
| `GET /documents/{id}/pages/{n}` | Page image from a short-lived signed URL |
| `POST /review-tasks/{id}/decision` | Corrections, approve or reject, override reasons, `version` |
| `GET /batches/{id}` | Single-poll batch review table (needs-attention first, counts, inline fixes) |
| `POST /review/bulk-decision` | Per-task bulk approve (clean rows only when `BULK_APPROVE_ENABLED=true`) or reject with reason |
| `GET /exports/csv` | Download (supports `?batch_id=...`) |

Field shape for the review screen, `ASSUMED (confirm)` until the Pydantic response models exist:

```json
{"path": "grand_total", "value": "11800.00", "printed": "11,800.00", "currency": "INR",
 "evidence": [{"page": 1, "line_id": "p1.17", "bbox": [0.52, 0.81, 0.93, 0.84]}],
 "flags": ["V09"], "source": "model"}
```

`bbox` is `[x0, y0, x1, y1]` normalised to 0 to 1. Types in `lib/api.ts` must match the backend models. If they drift, fix the types, not the data.

## Code style

- TypeScript strict. No `any` unless there is no alternative; prefer `unknown` and narrow.
- Small, composable components. One component per file.
- Tailwind classes inline.
- Accessible: visible focus, labelled inputs, an `aria-live` region for status, no state shown by color alone.
- Works on a laptop screen first; stays usable at phone width.

## Configuration

- All environment reads go through `src/lib/env.ts`, which checks required variables at start. Never read `import.meta.env.X` in components.
- `VITE_*` values are public and inlined at build time. Nothing secret goes in one.

## Anti-patterns (rejected)

- Parsing a money string into a JavaScript number.
- Showing a confidence percentage the backend did not compute from checks.
- A "select all and approve" action.
- Auto-advancing past a flagged field without a key press.
- Importing an HTTP library when `fetch` would do.
- Treating a hidden button as access control.

## Checklist UI rules

Each rule needs the test named in its last column.

| # | Rule | Test that proves it |
|---|---|---|
| 1 | Amounts render as received, including `431250.00` and `1500000.00` | `FieldValue.test`: rendered text equals the API string |
| 2 | Selecting a field draws its boxes at the right place at any zoom | `PageOverlay.test`: boxes scale with the image size |
| 3 | A failing hard rule disables Approve until a reason is entered | `DecisionBar.test` |
| 4 | Document text with `<script>` or HTML renders as text | `FieldValue.test`: no element is created |
| 5 | A 409 reloads the task and shows what changed; no automatic resubmit | `DecisionBar.test` |
| 6 | An edit without a reason code cannot be submitted | `FieldEditor.test` |
| 7 | Tab visits flagged fields in order; Enter accepts | `ReviewForm.test` |
| 8 | Loading, empty queue, quarantined and error states each look different | `QueuePage.test` |
| 9 | Upload polls `QUEUED`/`PROCESSING` (2s–10s, 3m cap, 3x retry on 5xx/network, `401` session message), cleans timers on unmount, uses `review_task_id` for `Review now` / `Review all (n)`, and handles `PASSWORD_REQUIRED`/`QUARANTINED`/`EGRESS_BLOCKED` | `Upload.test` |
| 10 | Batch review from Upload shows `Next document from this upload`, skips non-`NEEDS_REVIEW`/404 items, returns to `/upload` on refresh/empty, and shows `403` role message for non-reviewers | `ReviewPage.test` |
| 11 | `/review?batch=ID` filters, sorts needs-attention first, selects clean rows without pre-selection, confirms currency totals on `BULK_APPROVE_ENABLED`, requires reject reason, supports `J/K/A/R/Enter`, and stops batch polling | `BatchReview.test` |

*Done when:* each row's test exists and passes in `pnpm test`, and a manual pass in the browser reviews the synthetic samples S09, S10, S11 and S15 using only the keyboard.

## Definition of done

- [ ] `pnpm lint`, `pnpm build` (which type-checks) and `pnpm test` pass
- [ ] Works with the keyboard alone, in light and dark themes
- [ ] Values are displayed exactly as returned
- [ ] Loading, empty, error, conflict and quarantined states are handled
- [ ] Types match the backend contract
- [ ] No secrets or document data in storage, logs, analytics or URLs
