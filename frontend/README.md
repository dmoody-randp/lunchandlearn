# LLM Arena — frontend

React 18 + Vite single-page app (no router library; hash routes). Look and feel come from
[`mock-reference/`](mock-reference/) (BattleBots / mech style, same CSS and Mech SVG).
Contract: [`specs/SPEC-llm-arena.md`](../specs/SPEC-llm-arena.md) §8 (API), §9 (magic link), §10 (UI).

## Commands

```bash
npm install
npm run build        # vite build --base=./  -> dist/ (all asset URLs relative)
npm run build:prod   # same build, then scripts/assert-not-mock.mjs dist (fails if dist is a VITE_MOCK build)
npm test             # vitest (api client, session, router, magic-link redeem, workspace parser, form validation, mock API, polling, app flows)
npm run dev          # dev server; set VITE_API_BASE=https://<cloudfront>/api to use a deployed API
npm run dev:mock     # VITE_MOCK=1: in-memory fake API, no backend needed
npm run build:mock   # static build that runs on mock data
```

Deploy = sync `dist/` to `s3://llm-arena-web-<account>/` and invalidate CloudFront (see `infra/web`).
**Before syncing, the deploy script must run `node frontend/scripts/assert-not-mock.mjs frontend/dist`** (or build with
`npm run build:prod`) and abort on a non-zero exit — see [Security notes](#security-notes--accepted-demo-risks).

## Routes (`#/…`)

| Route | Screen |
|---|---|
| `#/arena` (default) | pick task, red/blue models, judge model + mode → **FIGHT** (`POST /api/matches`) → match view |
| `#/match/<id>[?transcript=red\|blue]` | live match view: polls `GET /api/matches/{id}` every 2 s, mech animations, turn progress bars (`progress.turns` vs the task's `limits.max_turns`), KPI tiles, transcript feed (`/transcript/{side}`), verdict banner (winner, KPI/rubric/total bars, blinding mapping, rationale, Elo deltas) |
| `#/tasks` | task library + add-task form (optional workspace files textarea) |
| `#/leaderboard` | `GET /api/leaderboard` |
| `#/history` | `GET /api/matches`; row → match view, red/blue transcript buttons |
| `#/magic?token=…` | redeems a magic link |

### Workspace files textarea

Each file starts with a `### relative/path` line; text up to the next header is its content. Parsed into
`workspace_files: {path: content}` (≤ 200 KB total, no absolute / `..` paths, no duplicates). See `src/lib/workspace.js`.

## Auth

The magic token lives in the URL fragment. On `#/magic?token=…` the app `POST`s `{token}` to
`/api/auth/redeem`, stores `{session, expires_at}` in `localStorage` (`llm-arena.session`), and replaces the
URL with `#/arena` (or `#/magic` if redemption failed) so the token never stays in the address bar/history.
Every other request sends `Authorization: Bearer <session>`; any `401` clears the session and shows the
"Access requires a magic link" screen.

## API assumptions

Base is the relative `/api` (same origin via CloudFront), overridable with `VITE_API_BASE`. List endpoints are
bare JSON arrays; `POST /api/matches` is sent as `{task_id, red, blue, judge_model_key, judge_mode}` where `red`/`blue`
are model-key strings (SPEC §8). Transcript events and `progress.json` follow the harness shapes; missing fields are tolerated.

## Mock mode

`VITE_MOCK=1` replaces `fetch` with an in-memory implementation of the §8 API (`src/lib/mock.js`), signs in
automatically (open `#/magic?token=x` to exercise the redeem flow; token `expired` is rejected) and simulates a
match in ~25 s: queued → running (progress + transcript) → judging → complete with verdict and Elo change.
The mock code is dead-code-eliminated from normal builds.

Failure / judging scenarios: a task whose name contains `[mock-fail]` makes every match on it end `failed` (blue corner
crashes, "Match failed" banner); the oldest seeded history match is judged in `both_orders` mode.

## Security notes / accepted demo risks

This is a demo behind invite-only magic links. The following are known and accepted:

1. **`check_command` is user-authored shell.** A task's `check_command` runs server-side inside the contestant harness
   container (sandboxed as described in the backend/harness README). Task creators are trusted magic-link holders; the
   UI does not (and cannot) make the command safe.
2. **Workspace path validation here is advisory.** `src/lib/workspace.js` rejects absolute, `..`, `.`/empty-segment,
   backslash, NUL and prototype-colliding (`__proto__`, `constructor`, `prototype`) names for early feedback only. The
   server/harness canonicalizes and confines paths itself; do not rely on the browser check.
3. **The session token lives in `localStorage`** (`llm-arena.session`), so any XSS could read it. The CSP on the
   CloudFront path (`infra/web`: `default-src 'self'`) mitigates this; there is **no CSP in `npm run dev`** /
   `dev:mock`.
4. **A `VITE_MOCK=1` build auto-signs-in and uses a fake in-memory API; it must NEVER be synced to the site bucket.**
   The B8 deploy script must refuse it (see below).
5. **No WAF at the edge.** Throttling is on API Gateway only.

### Detecting a mock build (for the deploy script)

- Any build with `VITE_MOCK=1` (`npm run build:mock`, or `VITE_MOCK=1 npm run build`) writes a marker file
  **`dist/.mock-build`** (vite plugin in `vite.config.js`). Normal builds never contain it.
- `node scripts/assert-not-mock.mjs [dist]` exits **non-zero** if the marker exists *or* the bundle contains mock-mode
  code (so a stale/hand-copied bundle without the marker is still caught). Exit 0 = safe to deploy.
- `npm run build:prod` = `vite build --base=./` followed by that check; `npm run check:not-mock` runs the check alone.
- Deploy script contract: build with `npm run build:prod` (or run the assert script against `dist/`), then
  `aws s3 sync dist/ s3://llm-arena-web-<account>/ --delete` only if it passed.
