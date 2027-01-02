# Implementation status

Tracking file for in-flight feature work. Update as phases land.

## Audio archive pipeline — recordings library + live-transcription widget

Plan: `plans/2027-01-02-audio-archive-pipeline.md` (**3 PRs** for P1–P3; P4 deferred)
Status: **live on both boxes** — updated 2027-01-03

| PR | Scope | Status |
|----|-------|--------|
| 0 (#1516) | Plan doc + this status entry | merged |
| 1 (#1517) | `hermes-stt` sidecar (sherpa-onnx + SenseVoice-Small int8 + silero-vad, :8792) | merged |
| 2 (#1518, fix #1520) | recordings backend: `recordings`/`recording_segments` tables, lifecycle API, batch folder worker → documents/RAG | merged |
| 3 (#1519) | agent-home `RecordWidget` (FAB → pill → half-sheet) + `/recordings` library + BFF routes | merged |
| 5 (#1521) | installer + upgrade wiring (`install-aquarium.sh` STT/model/timer steps, `deploy/aquarium.py` unit refresh + health check, `AQUARIUM_SKIP_STT_MODEL`) | merged |
| fix (#1522) | `VoiceActivityDetector` API (sherpa-onnx 2.x has no `sherpa_onnx.Vad`; `front` is a property) | merged |
| fix (#1523) | smoke `PAGES` specs for `/recordings` routes | merged |
| fix (#1524) | scan unit drops `--as leo_owner` (worker resolves box owner); `ingested` counts real ingests | in PR |
| 4 | deferred: real WS streaming, speaker diarization, retention GC | not planned |

Live integration done 2027-01-03: `hermes` + `hsd` both at `dca043d0e`,
`hermes-stt` + scan timer enabled, `/opt/data/recordings` tree created,
SenseVoice int8 + silero-vad on disk. Smoke-tested end-to-end on both:
Cantonese (`yue.wav`) and Mandarin (`zh.wav`) folder drops → correct
transcripts + emotion/lang tags → RAG ingest. Remaining: first real
widget → segment → transcript run through the agent-home UI.

UX approved by mockup: Canva `DAHfeLNmOxA` — persistent widget floating over
every page (root-layout `RecordingProvider`); foreground-only capture
(PWA limit), background capture stays on the native-app → folder-sync path.

## Goal Atlas: auto-correlation UI for Goals ↔ Playbooks ↔ Skills ↔ Data

Plan: `plans/2026-12-01-goal-atlas-correlation-ui.md`
Impl plan: `plans/2026-12-02-goal-atlas-impl.md` (**7 PRs**, approved-mockup v7 spec)
Status: **COMPLETE — all 7 PRs merged to develop** — updated 2026-12-03

| Phase | Scope | Status |
|-------|-------|--------|
| 0 | Concept + autonomy-boundary proposal (3-tier correlation graph) | done — analysis |
| 0 | UI mockup v1 (list-first) + v2 (graph-first) + v3 (scoped goal-tree graph, S# suggestion parity, graph versions) + v4 (React Flow+ELK library decision, one-level scoping, jump-to-suggestions rail) + v5 (goal-hierarchy navigator traversal, agent dimension — chips on nodes, Agent filter, AGENTS ON THIS GOAL card, S6 assign-agent suggestion) + v6 (tree⇄graph hierarchy toggle, column filters on level graph, suggestion attach hints) + v7 (graph = ONE goal at a time: goal→projects→skills→data, no parent/sub-goal columns): Canva `DAHcmKEwKes` updated in place, render verified | done — awaiting user review |
| 1 | `goal_correlations` rollup table + observed-edge writer (sqlite→PG cross-store) | **done** — `goal_correlations.py`, marks drain in `close_project_run`, `hermes goal atlas [--all|--goal-id|--dry-run]`, review-pass step; E2E-verified vs real PG + sqlite |
| 2 | Atlas read API `/api/registry/goals/{id}/atlas` + BFF route + types | **merged** (#1243 → develop) — `goals_atlas_api.py`, C2-404, `?agent=` scoping, `playbooks` edge group |
| 3 | agent-home page shell: hero + tree navigator + decision list (`/goals/[id]/atlas`) | **merged** (#1245, landed via catch-up #1247) — AtlasClient + hero/nav/panel/DecisionList (Activate/Decline stubs → PR6) + i18n |
| 4 | React Flow + ELK 4-col graph (goal→projects→skills→data, filters, badges) | **merged** (#1246, landed via catch-up #1247) — `@xyflow/react` + `elkjs`, hierarchy-nav `⬡ graph` mode |
| 5 | `goal_suggestions` + generators (coverage gaps, attribution, agent routing) + needs-you | **merged** (#1244, landed via catch-up #1247) — `goal_suggestions.py`, 6 types, embedding arms via `data_dictionary_search.get_embedder()`, `edge_source='suggested'` mirror, seam wired into atlas payload |
| 6 | Activate/Decline endpoints + per-type executors behind human-act gates | **merged** (#1248) — `goal_activations.py`, `_require_human` seam + `_record_change` audit, suggested→observed edge flip, DecisionList ActionButtons + confirms |
| 7 | `goal_graph_versions` + compare overlay + view/restore-copy-forward | **merged** (#1250) — append-only versions on activate, rail live, view read-only + ⇄ delta overlay, restore copies forward |

Follow-ups shipped after the series: Graph page goal cards link to the
atlas (#1254); deploys + `hermes goal atlas --all --record-version` seeding
done on both boxes (hermes + hsd).

## Goal measurements UI + unlinked-project suggestions

Plan: `plans/2026-12-03-goal-measurements-and-project-linking.md` (**3 PRs**)
Status: **PRs 1+3 merged · PR2 in PR (#1257)** — updated 2026-12-03

| PR | Scope | Status |
|----|-------|--------|
| 1 | `goal_measurements_api` — metric CRUD + `child_weights` rollup weights (evaluation-method JSON, user-only+audited) + `remove_metric` + suggest | **merged** (#1255) |
| 2 | `GoalMeasurementsSection` on settings/entity-goal — goal picker, metric rows, sub-goal weights editor (live sum=100 + Suggest) | **in PR** (#1257) |
| 3 | Unlinked-project arm in `run_suggestion_pass` — active projects w/o goal link → `link_project` or `new_sub_goal` landing spot | **merged** (#1256) |

## Data dictionary: adopt NVIDIA auto-ontology techniques

Plan: `plans/2026-12-01-auto-ontology-adoption.md`
Status: **proposed** — updated 2026-12-01

Impl plan: `plans/2026-12-01-auto-ontology-impl.md`

| PR | Scope | Status |
|----|-------|--------|
| 1 | catalog embedding index (`catalog_table`/`catalog_column` kinds) + catalog arm in `search()`/`answerable` + `check_answerable` action + `described`/`joins` flags on describe/dictionary/source=all results | merged (#1210) |
| 2 | `study` distinct_ratio + date_format; `suggest_joins` (catalog shortlist → local reranker/LLM fallback → ≥0.9 containment → confidence-tiered `propose_dictionary`) — depends on PR 1 | merged (#1213) |
| 3 | `data_source_queries` log in `run_query` + `query` unknown-names warning — parallel with PR 2 | merged (#1212) |
| 4 | query-history mining → `metrics`/`examples` (`origin: query_history`, `hermes data-dictionary mine` CLI) — depends on PR 3 | in PR (#1214) |
| 5 | eval harness: `eval_questions` + `hermes data-dictionary eval`/`eval-seed` — per-question with/without-dictionary accuracy delta (`auxiliary.dictionary_eval`) | in PR (#1217) |

Decisions (2026-12-01): high-confidence proposals go straight to `approved` (`approved_by: auto:suggest_joins`, revertible via version restore); reranker is a `/rerank` route on the existing local embedding service; index CHECK widened via constraint replace (same pattern as `data_sources.kind`).

## Fleet page: per-box layout switch, only where a fleet is configured

Plan: `plans/2026-11-28-fleet-page.md`
Status: **implemented** — updated 2026-11-28

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `aquarium fleet probe/status/job/switch` in `deploy/aquarium.py` + `deploy/sudoers.d/aquarium-fleet` + ROOT_COPIES | done |
| 2 | `hermes_cli/fleet_api.py` (OWNER-gated, password re-check, scrubbing) + router registration | done |
| 3 | agent-home: types, client, route-roles, BFF routes, sections/`hasFleet`, Fleet page + FleetView, i18n en+zh-Hant | done |
| 4 | tests (deploy helper, API, vitest) + RELEASES.md + this file | done |
| 5 | ops setup on the managing box (fleet key, fleet.json, sudoers, dashboard restart) | pending — aquarium-ops |

## New Hetzner instance: ProxyAdvisor (CX43, release install)

Plan: `plans/2026-11-27-hetzner-proxyadvisor-instance.md`
Status: **installed, pending handover** — updated 2026-11-27

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | Hetzner project `ProxyAdvisor` + API token + hcloud context | done (user console step) |
| 2 | Fresh SSH keypair, firewall (22/80/443), CX43 in nbg1 — `46.224.198.234` | done |
| 3 | Aquarium v0.2.18 signed-release install (`--channel stable`, domain-less); SSH password auth disabled | done |
| 4 | Owner setup link consumed; model provider key added | pending (handover) |
| 5 | Domain added later → re-run installer with `--home-domain`/`--dashboard-domain` | pending (org supplies domain) |

Note: `curl | bash` piping truncated the installer mid-script (stdin eaten);
always download `install-aquarium.sh` to a file and run it from disk.

## Project detail: Runs step workspace (redesign PR2)

Plan: `plans/2026-11-27-project-runs-workspace.md`
Status: **implemented** — updated 2026-11-27

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | Shared helpers extracted (`runData.ts`, `runUi.tsx`, `ComparePanel.tsx`); `ExecutionRuns.tsx` deleted | done |
| 2 | `RunsWorkspace` master-detail: rail + selected run + progress/ETA + card rows with assignee join | done |
| 3 | Inline approval (waiting_on_you + board `pending_approvals`, real approvals POST), per-run output tiles + Download all, grade stars/note/self-score/compare-with-prev | done |
| 4 | `STEP_PARTS.runs` → [runs, outputs] (dashboard/iterations folded); i18n en+zh-Hant; tests; tsc/eslint/vitest/ratchet green | done |

## Project detail: 4-step spine (redesign PR1)

Plan: `plans/2026-11-27-project-detail-spine.md`
Status: **implemented** — updated 2026-11-27

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `PROJECT_STEPS`/`STEP_PARTS` model; `ProjectSpine` (number+pill+sub+warn dot, phone chat view); `ProjectTabsNav`/`ProjectPartsNav` deleted | done |
| 2 | Header status sentence + Start run / Latest outputs buttons; Log into ⋯ sheet; old `?tab=` → step+part mapping | done |
| 3 | Requirements warn = open clarify count (replaces Planning badge); i18n en+zh-Hant; tests rewritten; tsc/eslint/vitest/ratchet green | done |

## Project detail: sub-tabs inside Planning / Execution

Plan: `plans/2026-11-25-project-part-tabs.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `ProjectPartsNav` second tab row; parts mounted-but-hidden except active; `part` state + `selectPart`; `?tab=dashboard` → part deep-link | done |
| 2 | Tests (sub-tab row, deep-link, Log without row); `tsc`/`eslint`/projects suite | done |

## Run status wording: Finished vs project Done

Plan: `plans/2026-11-25-run-status-wording.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `status.done` label → Finished (en + zh-Hant); Iteration sub "awaiting review" when outputs await acceptance; test | done |

## Deliveries: refuse paths the Outputs page can never open

Plan: `plans/2026-11-25-deliver-refuse-unopenable-paths.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `retain_delivery` — any local abs path: scratch → kept copy; missing → 422; servable under managed roots + delivering card's `workspace_path` → `workspace`; else 422; `link_kind="path"` → 422 | done |
| 2 | `deliver_output` passes `task_id`; tests (4 new cases) | done |

## Upgrade pre-flight checks: live progress

Plan: `plans/2026-11-25-upgrade-check-progress.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `aquarium.py` — `UPGRADE_CHECK` progress file; running/ok/fail rows; release sub-notes; `status` serves `"check"` | done |
| 2 | `software_upgrade_api.py` — `check_view` in status/job answers; helper timeout now lands in `preflight.error` | done |
| 3 | `SoftwareUpgradeView` — poll `/job` 2 s while check POST in flight; merge live rows; show `result.error` | done |

### Not yet verified

- A real stalled check naming its culprit row (needs this build on the box; HSD is a git checkout → update the checkout on the box, the UI upgrade can't self-deliver past its own hung check).

## Deploy syncs the aquarium admin command

Plan: `plans/2026-11-25-deploy-syncs-aquarium-admin-command.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `hermes-deploy.sh` installs `deploy/aquarium.py` → `/usr/local/sbin/aquarium` when it exists and differs; reports (not installs) when missing | done |
| 2 | `RELEASES.md` contract updated (admin command is the one auto-synced root copy on checkouts) | done |

### Not yet verified

- Sync branch on a real deploy (both boxes were hand-synced this session, so the next deploy is the no-op path).

## agent-home graceful shutdown

Plan: `plans/2026-11-25-agent-home-graceful-shutdown.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `deploy/graceful-shutdown.mjs` — socket tracking, stop-accepting + closeIdleConnections + 10 s drain + 15 s hard exit | done |
| 2 | `deploy/server.mjs` custom server (replaces `next start`); `start.sh` execs it; `TimeoutStopSec=20s` in unit | done |
| 3 | vitest 4 cases; live smoke on box :3199 — held request exits at 10.1 s clean | done |

### Not yet verified

- Real deploy/`aquarium update` end-to-end (`journalctl -u agent-home` should show `[graceful-shutdown]` + ~10 s stop).
- Unit file reinstalled on the box for `TimeoutStopSec` (`deploy/hermes-deploy.sh` does not re-copy units).

## Needs-you: card source labels + source/owner filters

Plan: `plans/2026-11-25-needs-you-source-filters.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `with_project_names()` in `needs_you.py` fills `context.project_name`; wired into `/api/needs-you` | done |
| 2 | `context.project_name` + missing `data_schema`/`data_health` added to `NeedsYouSource`/`NeedsYouEntry` | done |
| 3 | `needsYouFilter.ts` model: `sourceGroupOf` (6 buckets), `whoOf` (me/team/person), `facetsOf`, `applyFilter` | done |
| 4 | Collapsible filter row on `NeedsYouPanelView` (source + who chips, facet counts, "Showing X of N · Reset", filter-empty state) | done |
| 5 | Card source line (`Project · <name>` or kind label) on `NeedsYouItem`; `suggestedOrigin` tag on `SuggestedTaskCard` for non-inbound todos | done |
| 6 | i18n keys (`filter.*`, `sources.*`, `suggestedOrigin.*`) en + zh-Hant | done |
| 7 | Tests: `needsYouFilter.test.ts`, panel/item test updates, `test_needs_you.py` cases | done |

### Verified

- `pytest tests/hermes_cli/test_needs_you.py` — 35 passed.
- `agent-home` vitest on landing/suggested-tasks/inbox/lib suites — 313 passed; `tsc --noEmit` and eslint clean on touched files.

### Not yet verified

- Deployed browser check of the filter row and card source lines against a live backend.

## Needs-you: Snooze + Dismiss on notification cards

Plan: `plans/2026-11-25-needs-you-snooze-dismiss.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `notifications.snoozed_until` + `NotificationStore.snooze` (C2-gated, conditional update); `list_pending` hides rows until the stamp (`include_snoozed` opt-out) | done |
| 2 | `dismiss` action on notification entries without a settle verb; `notification_id` on entries; `POST …/snooze` route; `context.snoozed` keeps dedupe coverage, `finalize` drops them | done |
| 3 | BFF: `client.snoozeNotification`, `…/[notificationId]/snooze/route.ts`, `route-roles.json`; `post` moved to `src/lib/post.ts` (import cycle) | done |
| 4 | `SnoozeButton` + `NotificationActions` on the card and in `EntryActions`; `snooze` in the Does-section; i18n en + zh-Hant | done |
| 5 | Tests: `test_needs_you.py` action lists, `test_human_comms_e2e.py` snooze cases, `NeedsYouItem.test.tsx` gate/post cases | done |

### Verified

- `pytest tests/hermes_cli/test_needs_you.py test_human_comms.py` — 46 passed; e2e skips without docker (CI runs it).
- `vitest` full suite green (incl. route-roles + hint-ratchet after rebasing on #1107); `tsc --noEmit` + eslint clean.

### Not yet verified

- Live roundtrip (snooze leaves the panel and returns; dismiss settles permanently) and deploy.

## Context-length learning & app-mcp semantics (incident 2026-11-25)

Plans: `plans/2026-11-25-context-length-learning-and-compression-loop.md`,
`plans/2026-11-25-app-mcp-semantic-layer.md`
Status: **A–C done** (context-length learning + compression dampeners); D in progress — updated 2026-11-25

| Item | Scope | Status |
|------|-------|--------|
| A | Upward context-length learning in `update_from_response` (+ `model@base_url` cache write, explicit-config wins) | **done** — `get_probe_tier_above`, `learn_context_length_upward`, gateway hygiene mirror, `compression.learned_context` |
| B | Per-turn LLM-compression cap (~3) + one deterministic no-summary pass + <5% non-convergence suppression | **done** — `compression.max_turn_llm_passes` / `turn_llm_budget_ms`, `ContextCompressor.begin_turn` |
| C | Preflight prefers `last_real_prompt_tokens`; prune before summary; `compress_passes`/`compress_ms` in turn-timing lines + drift-check flagging | **done** — `hermes compression advise` → Needs-You (`deploy/hermes-compression-advise.timer`, not installed); optional `hermes selftest latency` canary done (`deploy/hermes-selftest-latency.timer`, not installed; `selftest.latency.enabled` default false) |
| D | app-mcp `section`/`hint` snapshot fields; `data-appmcp-hint` convention + ratchet vitest; coverage-ledger drift sweeper; `/` help.py suggested-tasks entry | in progress (see below) |

### app-mcp semantic layer — `plans/2026-11-25-app-mcp-semantic-layer.md`

| Phase | Scope | Status |
|-------|-------|--------|
| A | `section` + `hint` on `AppMcpElement` (`sectionOf`/`hintOf` in `snapshot.ts`), carried through `app_describe_page`; section in the last-active awareness line (`state.ts`) | done |
| B | `data-appmcp-hint` on SuggestedTaskCard + NeedsYouDetails (Work / Snooze / each duration / Dismiss); ratchet vitest `hint-ratchet.test.ts` + baseline; `/` guide in `help.py` covers Needs you + suggested tasks | done |
| C | Coverage ledger: append-only `coverage-ledger.jsonl` in `$STATE_DIRECTORY` (`/var/lib/app-mcp`), else `$HERMES_HOME/app-mcp/`, `(page, role, name) → hinted?`, updated per snapshot (`app_mcp/ledger.py`) | done |
| C | Nightly sweep of ledger gaps (unhinted controls + unguided pages) into an owner Needs-You card (`app_mcp/sweep.py`, `deploy/hermes-appmcp-hint-sweep.timer`); ledger write grant via `StateDirectory=app-mcp` drop-in (`deploy/app-mcp-ledger.conf`); installed by `install-aquarium.sh` and `aquarium update` on boxes that run app-mcp | done |
| D | pytest route-guide guard: every `PAGES` route and every agent-home `page.tsx` route has a guide (`UNGUIDED_ROUTES` allowlist only shrinks) | done |


## Suggested-task Snooze duration options

Plan: `plans/2026-11-25-suggested-task-snooze-options.md`
Status: **implemented** — updated 2026-11-25

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `SNOOZE_OPTIONS` (1 min / 1 day / 1 week) + `snoozeUntil(ms)` in `channels.ts` | done |
| 2 | Snooze popover menu on `SuggestedTaskCard` + `NeedsYouDetails` | done |
| 3 | Notice text, i18n (en + zh-Hant), tests updated | done |

### Verified

- `agent-home` `tsc -p . --noEmit` clean; vitest 13/13 on touched suites; eslint clean.

### Not yet verified

- Deployed browser check (menu opens above the button on phone widths).

## Data dictionary — Phase 6: schema change check

Plan: `docs/plans/2026-11-14-001-data-dictionary-semantic-layer-plan.md`
Merged into `develop` via #921 (2026-11-15). Not deployed: see "Deploy" in the plan.
Status: **implemented** — updated 2026-11-15

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `schema_checked_at`/`schema_drift` columns + `schema_diff`/`check_source`/`schema_check_tick`/`schema_check_loop` in `data_dictionary.py` | done |
| 2 | Instant re-check hooks: `apply_design` → `recheck_site`; `approve`/`restore` → best-effort re-check | done |
| 3 | `data_schema` Needs You cards + hourly sweep in the web server lifespan | done |
| 4 | `site_db` dictionary/study drift output + `data-questions` skill note | done |
| 5 | agent-home: drift pill (list), warn banner + `stale` entry pill (detail), en/zh-Hant | done |
| 6 | Unit + real-Postgres tests; `tsc` + vitest | done |

### Verified

- `pytest tests/hermes_cli/test_data_schema_check.py test_needs_you.py` — pass.
- `pytest test_data_dictionary_api.py test_site_db_tool.py test_site_sources*.py` — pass.
- PG test `test_schema_check_flags_drift_and_approve_rechecks` written
  (`HERMES_TEST_SITE_PG_DSN` not set locally — runs in CI).
- `agent-home` `tsc -p . --noEmit` clean; vitest `src/components/data` + `src/i18n` — 92/92 pass.

### Not yet verified

- Live sweep on the box (needs deploy + `hermes db migrate` for the new columns).
- Browser check of the drift banner at 390/768/1440 px.

## Landing Continue chip

Plan: `plans/2026-11-13-landing-continue-chip.md`
Status: **implemented** — updated 2026-11-13

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | `useResumeChat` hook (latest user-started chat, coalesced fetch) | done |
| 2 | `ContinueChip` under the greeting subline + `onOpenChat` prop | done |
| 3 | `LandingClient` wiring (`openSession` → inline open) | done |
| 4 | Composer tests + typecheck + lint | done |

### Verified

- `agent-home` vitest on composer/client/chats-panel suites — 41/41 pass.
- `tsc -p . --noEmit` clean; eslint clean on touched files.

### Not yet verified

- Visual check in a running dev server against real session data.

## Triage → Work → Draft → Review → Reply loop (develop port)

Plan: `plans/2026-11-12-triage-review-reply-loop.md`
Branch: `devin/port-triage-review-loop` (off `origin/develop`)
Status: **implemented — PR #898 open against develop** — updated 2026-11-12

Originally built on `main` (see `devin/triage-loop-main-snapshot`); ported to
`develop` because both deployments (Hetzner `hermes` via `deploy-hermes.sh
develop`, HSD via the agent-home software-upgrade release flow) track
`develop`.

| Phase | Scope | Status |
|-------|-------|--------|
| 1 | plans/ docs + status scaffolding | done |
| 2 | `work_request` response-schema field (3 channels) | done |
| 3 | `work_request` handler + `triage.auto_work` gate (`custom/shared/triage_handlers.py`) | done |
| 4 | `hermes_cli/todo_work.py` launcher; `start_todo` delegates (keeps develop's `internal_user_*` spawn args) | done |
| 5 | `review` stage (`todo_store.py`) + draft-ready notification in launcher | done |
| 6 | Messaging push via `notify.im_target` in launcher | done |
| 7 | `drafts/todo_<id>/` + `work_result JSONB` + `set_work_result()` | done |
| 8 | Draft GET/PATCH (`todos_api.py`) + BFF `api/todos/[id]/draft` + route-roles | done |
| 9 | `TodoDraftPanel` + `TodoRow` badge + `review` in stage maps/filters | done |
| 10 | Account-aware send (`_account_pconfig`; kept develop's `wa_bridge_owners` check) | done |
| 11 | `execute_proposal` + `_send` delegation + `--subject` | done |
| 12 | `_settle_todo_proposal`: execute-on-approve + feedback relaunch | done |
| 13 | Approvals UX: Revise field (`ProposalFeedback`) + action outcome notice | done |
| 14 | Triage surface — **reconciled**: `auto_work` added to develop's existing `GET /api/triage/status` + `TriageCard` pill (no parallel API) | done |
| 15 | Skills viewer — develop's existing TriageCard skill-file view/edit/history covers it | done |
| 16 | E2E test (`custom/tests/test_review_reply_loop.py`, 12 cases) + docs | done |

### Port deltas vs the main build

- `spawn_seeded_session` keeps develop's `internal_user_id`/`internal_user_role`.
- Develop's `_whatsapp_bridge_send_denied` + `bridge_ports()` kept intact;
  account routing composes with both (fail-closed when unresolvable).
- `_parse_command_routing` in `todos_cmd` is now an alias of the shared one.
- Guard-test compliance: draft routes declared in `route-roles.json`;
  `ActionButton` used in `TodoDraftPanel`/`ProposalFeedback`.
- `TodoDraftPanel`/`filters.ts`/`STAGE_ORDER`/`DEFAULT_STAGES` include `review`.

### Verified (on this branch)

- `custom/tests/test_review_reply_loop.py` — 12/12 pass.
- `tests/hermes_cli/test_todo_store.py` + `test_todo_outbound.py` +
  `test_triage_todos.py` + `test_triage_inbox_importance.py` — pass
  (`LIVE_STAGES` assertion updated for `review`).
- `agent-home` `tsc -p . --noEmit` — clean; `route-roles` + `busy-button`
  guard tests pass; full vitest run pending CI.
- `python -m py_compile` on all touched Python files — clean.

### Not yet verified

- Live loop on the box (needs deploy + `triage.auto_work` config flip).

## Known follow-ups (not in scope)

- WhatsApp bridge QR onboarding stays box-side.
- `send_message_tool` account support beyond email/WhatsApp.

## 2026-11-27 — Project detail redesign PR3: Start run dialog

- `StartRunSheet` per the approved mockup (frame `1:277`): plan-version
  select wired to the real `playbook_rev` API, iteration-batch row over
  current inputs (`N inputs · K new since R{m}`), input chips, and an
  estimate from prior runs' duration/cost + `checkpoint` step count.
- Header "Start run" opens the dialog; on success it selects the Runs
  step. Approximations: no batch entity exists (single info row), cost
  read defensively from the runs record endpoint.
- Verified: tsc, eslint, projects suite 1100 green, hint-ratchet green.
- Plan: `plans/2026-11-27-project-start-run-dialog.md`.

## 2026-11-27 — Project detail redesign PR4: Requirements doc editor

- `RequirementsDoc` per the mockup: labelled doc (Goal/Sources/Audience/
  Done when) + source chips + add row (dropzone + link), agent-proposed
  directives as accept/reject rows, Save→PATCH diff only, and a shared
  `VersionRail` (v1=first draft + one row per landed change).
- `reqdoc` is now the Requirements step's top part; clarify stays below;
  `?tab=inputs` lands on the doc.
- Approximations in the plan file: vN derived from change count, no
  plan-lineage field, no folder/VPN link kinds.
- Verified: tsc, eslint, projects suite 1103 green, ratchet green.
- Plan: `plans/2026-11-27-project-requirements-doc.md`.

## 2026-11-27 — Project detail redesign PR5: Plan step

- `PlanStep` per the mockup: stale-requirements banner (real timestamp
  compare vs `activated_at`), toolbar w/ Steps⇄Diff toggle (`planDiff` +
  `PlanDiffView`), step rows w/ assignee pill + `Why:` reason +
  checkpoint `Needs approval`, Edit → full `PlanPanel`, `Make cards` →
  Cards step, and the shared `VersionRail` w/ runs grouped by
  `playbook_rev` in USED BY.
- Approximations: no per-step source chips (not stored), Make cards
  navigates, no `from Req vN` lineage. `PlanTab` deleted.
- Verified: tsc, eslint, projects suite 1106 green, ratchet green.
- Plan: `plans/2026-11-27-project-plan-step.md`.
| 2026-11-27 | PR6 — Cards step: Kanban⇄Graph + 300px detail panel (CardsStep; BoardView stays for BoardPanel/page) | plans/2026-11-27-project-cards-step.md |
| 2026-11-27 | PR7 — Agent co-author panel: context strip, suggestions, proposal diff card, rail needs-you badge; Start-run primary only on Runs (#1144 dec. 3) | plans/2026-11-27-project-agent-panel.md |
| 2026-11-27 | PR8 — Compare runs: Swap/Open R, self-score + approvals rows, accent diff tint, what-changed bullets | plans/2026-11-27-project-compare-runs.md |
| 2026-11-27 | Backend gaps decided (Yan): explicit req versions + agent proposals, named iteration batches, hybrid compare summary, agent_progress timeline events | plans/2026-11-27-projects-backend-gaps.md |
| 2026-11-27 | B1 — iteration batches: table + batch_id on runs, picker in Start-run dialog, batch in run meta + compare (#1148) | plans/2026-11-27-projects-backend-gaps.md |
| 2026-11-27 | B2–B4 — requirement versions + plan lineage, agent_progress Working checklist, compare "agent's read" link | plans/2026-11-27-projects-req-versions-progress.md |
| 2026-11-27 | Deployed develop @ d823bf951 to the box; follow-up fixes: B1–B4 follow-through gaps (i18n/zh-Hant, BFF route-roles, rawFetch) #1152, Start-run footer scroll #1153; route-auth declarations #1150 | plans/2026-11-27-projects-req-versions-progress.md |
| 2026-11-27 | Releases: v0.2.19 published (tag moved to fixed commit), superseded by v0.2.20 (Latest) — HSD upgrades via software-upgrade page; no data migration needed on either box | — |
| 2026-11-27 | Repo transferred leolau/aquarium → ai-Aquarium/aquarium; refs updated in #1157, old signing identity still accepted | — |
| 2026-11-27 | C1 — Project header dedupe: one meta line (category inline), one attention pill w/ needs-you count, ONE ⋯ menu (lifecycle + More merged), JourneyBar+LiveStatusBar flattened into one status card | plans/2026-11-27-project-detail-cleanup.md |
| 2026-11-28 | C2 — Requirements long lists: collapsible counted DocSections (persisted), sources >8 become grouped compact rows with search + kind filters + "Show all N" (#1162) | plans/2026-11-27-project-detail-cleanup.md |
| 2026-11-28 | C3 — Title band: header + toolbar merged into a full-width band above both columns (title left w/ Add/Edit/Summarise + About beneath; meta+pills and actions stacked right). PageHeader gains `titleSrOnly`; band lives in ProjectDetailView, spans over the chat column | plans/2026-11-27-project-detail-cleanup.md |
| 2026-11-28 | Fix: legacy `path`/`workspace` output deliveries outside the managed roots (e.g. `auction-work/`) open + download again — read-side serves refs under the kanban home; missing files now flag instead of dead Open | — |
| 2026-11-30 | Fix: an output delivery its card also lists as an artifact (P7 runs 4–10) opens + downloads — the card-claim path falls back to the kanban-home check like unclaimed deliveries | — |
| 2026-11-28 | Iterations restore + Run note: `iterations` rejoins STEP_PARTS.runs (Standing instructions / iteration history reachable again — they were orphaned by the step-nav redesign); Start-run dialog gains "Note for this run" → `project_runs.note` → `### This run only` in the compiled guidance (one-off, never a directive) | plans/2026-11-28-run-note-iterations-restore.md |
| 2026-11-28 | Blocked-card banner: board payload gains `blocked_at`/`block_reason`/`run_no`; needs-you items label each block with its run scope ("not part of run 4"), its ask ("asked 6d ago" + reason), and rank the open run's own blocked cards first | plans/2026-11-28-blocked-banner-run-scope.md |
| 2026-11-29 | VPN folder remount: `auto_mount` flag set on successful ensure → `vpn._connect` re-mounts flagged folders on every (re)connect (user, trust, ensure_host_route, sweeper); `hermes vpn ensure-folder <net-id|name>` CLI lets run cards self-heal a dead bridge mount | plans/2026-11-29-vpn-folder-remount.md |
| 2026-11-29 | HSD playbook ops: P7 activated playbook rev 9 — step 1 mounts the Jensen (NEW) Folder Bridge share via `hermes vpn ensure-folder net-jensen-new` before listing (self-heals VPN-drop unmounts) | — |
| 2026-11-29 | Deploy docs: PRODUCTION.md (aquarium-ops) gains a per-box deploy cheat sheet — verbatim commands for hermes (ssh root) and hsd (RunCommand, Timeout 900), the `/opt/data/deploy-hermes.sh` path, root-only + STALE-copy gotchas | — |
| 2026-11-29 | Card detail Archive button (added in #1184) reverted at user request — duplicate of the existing Edit card → Move → Archive path; archive capability was never missing, only buried | plans/2026-11-29-card-archive-action.md |
| 2026-11-29 | Run detail cards now sorted by playbook step position (was arbitrary PK order — the running card mislabeled "step 3 of 5" while step 1 ran); Start-run sheet gates on an open run with a notice + link instead of a submit-time 409 | plans/2026-11-29-run-card-order-start-gate.md |
| 2026-11-29 | Provider-wall card blocks: a worker that exits (clean or nonzero) with a billing/auth wall in its session-log tail no longer counts as a crash/`protocol_violation` — `detect_crashed_workers` routes it to `blocked` via `block_task(kind="capability")` with the real reason ("out of credit — top up or switch provider"), so the card surfaces the actual ask instead of the stale question and the unblock/re-block loop stops | plans/2026-11-29-provider-wall-card-block.md |
| 2026-11-29 | Run page answers a waiting card in place: `waiting_on_you` gains `pending_approvals`; when zero the Next-action box renders the answer textarea + "Re-run with my answer" (same `unblock` route as the card page); the link is a real button now, not a footnote | plans/2026-11-29-run-wait-inline-answer.md |
| 2026-11-29 | Model picker: generic endpoint override — every api_key provider declaring a `*_BASE_URL` env var now surfaces it in the connect sheet (required only when no default exists, `endpoint_required`), with `effective_base_url` showing the live endpoint; provider names normalized to one canonical label per auth state (`alibaba` → "Alibaba Cloud (DashScope)") so plan variants/regional endpoints/proxies are UI-configurable without `.env` edits | plans/2026-11-29-picker-endpoint-override.md |
| 2026-12-04 | Goal Atlas — "Evaluate now" + nightly pass: `hermes goal suggest` CLI (mark-drain → refresh → run_suggestion_pass), POST atlas/suggest-run spawns it as a logged action (§8.1 gate), hermes-goal-suggest.timer nightly 02:40 HKT jittered+Persistent, Decision-list Evaluate-now button (spawn→poll→refresh) | plans/2026-12-04-goal-suggest-now.md |
| 2026-12-03 | Goal Atlas hardening: _MAX_PENDING_PER_TYPE=20 pending cap in _write (best-first) after adopt_input flooded 353 rows in one pass; canvas cap 24 nodes/column + "+N more" overflow + minZoom 0.05 (black-canvas fix); maximize/restore toggle on all three atlas columns | plans/2026-12-03-atlas-maximize-suggestion-cap.md |
| 2026-12-03 | Goal Atlas — filtered rows draw nothing: removed the `ph:`/`phg:` dotted-placeholder machinery from `buildFlowElements` (a filter now actually filters — "3 of 356" renders 3 nodes instead of 356 ghosts); `PlaceholderNode` only renders the `+N more` column-overflow node; `panel.filteredOut` i18n key dropped | plans/2026-12-03-atlas-filter-hide.md |
