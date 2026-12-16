# Frontend setup

The app is not scaffolded yet (it is built in M5). `frontend/` already holds `AGENTS.md`, `.env.example`, `pnpm-workspace.yaml` and an empty `src/`.

## You need

- Node 22 or later
- pnpm 10.16 or later

## Scaffold without overwriting the existing files

The scaffolder wants an empty folder, so create it beside `frontend/` and copy the new files in. `-n` keeps files that already exist.

```bash
cd frontend
pnpm create vite ../scaffold --template react-ts --no-interactive
cp -rn ../scaffold/. .
rm -r ../scaffold
```

Then set `"name": "docint-web"` in `package.json` and install:

```bash
pnpm install
pnpm add react-router
pnpm add -D tailwindcss @tailwindcss/vite vitest
pnpm build
pnpm lint
```

These steps up to `pnpm lint` were run on 2026-12-05 with pnpm 10.28.0 (create-vite 9.4.0). The template then used Vite 8, React 19, TypeScript 7 and oxlint. Versions move; expect differences.

## Not tried yet

- Tailwind wiring: add the `@tailwindcss/vite` plugin to `vite.config.ts` and `@import "tailwindcss";` to `src/index.css`, following the Tailwind docs.
- shadcn/ui: follow its Vite guide, including the `@/*` path alias.
- Testing Library, and a `"test": "vitest"` script.

Add `.env` from `.env.example` and read it only through `src/lib/env.ts`.
