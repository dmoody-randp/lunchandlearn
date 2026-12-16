# LLM Arena — frontend

React 18 + Vite single-page app (no router library; hash routes). Look and feel come from
[`mock-reference/`](mock-reference/) (BattleBots / mech style, same CSS and Mech SVG).
Contract: [`specs/SPEC-llm-arena.md`](../specs/SPEC-llm-arena.md) §8 (API), §9 (magic link), §10 (UI).

## Commands

```bash
npm install
npm run build        # vite build --base=./  -> dist/ (all asset URLs relative)
npm test             # vitest (api client, magic-link redeem, workspace parser, mock API, UI smoke)
npm run dev          # dev server; set VITE_API_BASE=https://<cloudfront>/api to use a deployed API
npm run dev:mock     # VITE_MOCK=1: in-memory fake API, no backend needed
npm run build:mock   # static build that runs on mock data
```

Deploy = sync `dist/` to `s3://llm-arena-web-<account>/` and invalidate CloudFront (see `infra/web`).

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
