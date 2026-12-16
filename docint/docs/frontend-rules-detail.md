# Frontend rules: detail

Detail behind `frontend/AGENTS.md`.

## Dependency policy

- **HTTP:** native `fetch` through one `api` object in `src/lib/api.ts`.
- **Dates and numbers:** show what the API sends. No moment, dayjs or number-formatting library.
- **State:** `useState`, `useReducer`, `useContext` first. Add a library only when the pain is real.
- **Forms:** native `<form>`.
- **Page images and boxes:** an `<img>` with absolutely positioned boxes in percentages. No canvas library unless this fails a measured need. The backend renders PDF pages to images, so no browser PDF library.
- **Testing:** Vitest and Testing Library.

Before adding a package, ask: is there a native API? does shadcn cover it? is it small and maintained? If it is still worth it, add it and flag it in the commit message.

## Layout

```text
frontend/
├── src/
│   ├── components/
│   │   ├── ui/        shadcn primitives
│   │   ├── upload/    UploadDropzone, UploadList
│   │   ├── review/    PageOverlay, ReviewForm, FieldValue, FieldEditor, LineItemTable, DecisionBar
│   │   └── queue/     TaskTable, StatusBadge
│   ├── lib/           env.ts, api.ts, auth.ts
│   ├── pages/         Login, Upload, Queue, Review
│   ├── App.tsx  main.tsx  index.css
├── index.html  vite.config.ts  tsconfig*.json  package.json  pnpm-workspace.yaml
```

Use the `@/*` import alias.

## Testing

Small, targeted tests on the parts that affect trust: the eight rows in "Checklist UI rules" (`frontend/AGENTS.md`). No snapshot tests of whole pages.

## Review screen sketch

```text
┌───────────────────────────┬───────────────────────────────┐
│ page image                │ Supplier     [value]          │
│   ┌─────────────┐         │ Tax ID       [value]  ! V02   │
│   │ highlighted │         │ Invoice no   [value]          │
│   └─────────────┘         │ Date         [value]          │
│                           │ Line items   [table]          │
│                           │ Grand total  [value]  ! V09   │
│ [< page 1 of 2 >]         │ [Reject]            [Approve] │
└───────────────────────────┴───────────────────────────────┘
```
