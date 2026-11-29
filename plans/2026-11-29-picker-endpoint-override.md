# Model picker: generic endpoint override + one canonical provider name

Date: 2026-11-29
Branch: `devin/picker-endpoint-override`

## Problem

Two usability walls found while comparing Leo's box (Alibaba Cloud Token
Plan configured) with the HSD box (no Alibaba row visible):

1. **A provider's endpoint could only be overridden by hand-editing
   `.env`.** Leo's box runs the `alibaba` provider at the Token Plan
   endpoint via `DASHSCOPE_BASE_URL` — a setting the picker never surfaced,
   because `base_url_env` was emitted only for providers with NO default
   endpoint (`inventory.py` gated on `not cfg.inference_base_url`). Nearly
   every built-in declares a `*_BASE_URL` env var precisely for regional
   endpoints, plan variants and proxies — all unreachable from the UI.
2. **One provider, two names.** Authenticated rows display the models.dev
   name ("Alibaba") while unconfigured skeletons display the registry
   label ("Qwen Cloud"), so the same provider was unfindable on the
   unconfigured box.

## Fix (extends existing machinery — zero new surface)

- `inventory.py::_provider_auth_hints` → returns a hints dict:
  `base_url_env` is now emitted for **every** api_key provider declaring
  `base_url_env_var` (not just endpoint-less ones); new `endpoint_required`
  carries the old semantic (True only when there's no default — e.g.
  Azure Foundry); new `effective_base_url` reports the live endpoint
  (env override → built-in default) so the row can show where calls land.
- `_apply_picker_hints` emits all five keys and **normalizes `name` to
  `_PROVIDER_LABELS`** for non-user-defined rows — a provider shows one
  canonical name regardless of auth state. User-defined rows keep the
  owner's name.
- Canonical label rename: `alibaba` "Qwen Cloud" → "Alibaba Cloud
  (DashScope)" (`models.py` ProviderEntry + `auth.py` ProviderConfig) so
  the vendor is searchable in the picker; `alibaba-coding-plan`
  ("Alibaba Cloud (Coding Plan)") stays distinct.
- `ModelPickerSheet`: `endpointRequired` (from `endpoint_required`) gates
  the required check only; any `base_url_env` row renders the endpoint
  field — optional ones labelled "Endpoint URL — optional" with the
  effective default shown beneath. Save path unchanged: `extra_env`
  writes key + override in one step.
- Deliberately NOT built: UI CRUD for `custom_providers:` — the generic
  endpoint field covers the need without new surface.

## Files

- `hermes_cli/inventory.py`, `hermes_cli/models.py`, `hermes_cli/auth.py`
- `agent-home/src/types/index.ts`,
  `agent-home/src/components/models/ModelPickerSheet.tsx`
- Tests: `tests/hermes_cli/test_inventory.py` (endpoint required /
  overridable / env-override / one-name-per-provider),
  `ModelPickerSheet.interaction.test.tsx` (optional-endpoint save with
  and without an override; Azure fixture gains `endpoint_required: true`)

## Verification

- `test_inventory.py` 40 pass; full models vitest suite 69 pass; tsc + ruff clean.
- `tests/hermes_cli` sweep under `-k "model_switch or provider"`: identical
  `test_provider_parity` failure reproduces on clean develop — pre-existing
  test-ordering flake (`/api/env` poisoned by an earlier test), unrelated.
