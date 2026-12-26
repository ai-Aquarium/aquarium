---
name: fast-browser-subagent
description: |
  Maximize browser automation speed when using browser tools or fanning out
  multi-URL / multi-site browser tasks across parallel sub-agents. Use whenever
  a task involves interacting with multiple web pages, filling forms, or
  running browser research via `delegate_task` and `browser_batch`.
version: 1.0.0
platforms: [macos, windows, linux]
metadata:
  hermes:
    tags: [browser, subagent, speed, batch, automation]
    category: desktop
    related_skills: [computer-use]
---

# Fast Browser Automation & Parallel Sub-Agents

## 1. Fan Out Independent Sites Across Parallel Sub-Agents
- When checking or extracting from 2+ independent URLs or portals, use `delegate_task(tasks=[...])` so each child runs in its own isolated browser session (`task_id`) in parallel.
- Keep each child's goal concrete: give the exact URL(s), fields to extract or submit, and required output format.
- Configure `delegation.browser_model` in `config.yaml` to route leaf browser sub-agents to a fast, low-latency model while keeping the parent on the primary reasoning model.

## 2. Chain Known Actions with `browser_batch`
- Never spend 5–7 LLM turns on `browser_type` → `browser_type` → `browser_click` → `browser_snapshot` when you already know the element refs.
- Call `browser_navigate(url)` once (it already returns a compact snapshot with `@eN` refs), then chain form fills, clicks, key presses, and `wait_idle` into one `browser_batch(steps=[...], return_snapshot="diff")` call.
- Use `return_snapshot="diff"` (default) — it skips auxiliary LLM summarization, marks newly appeared elements with `* `, and reports `outcome`:
  - `navigated to <url>`: navigation succeeded.
  - `page changed`: DOM updated; inspect `* `-prefixed lines first.
  - `no change`: the click/submit had no visible effect (check overlays, disabled buttons, validation errors, or open dialogs before retrying).

## 3. Avoid Stalls & Blind Sleeps
- Never add blind sleeps; use `{"action": "wait_idle", "timeout_ms": 5000}` inside `browser_batch`.
- If `browser_cdp` reports a page frozen by an open JS dialog, handle it immediately with `browser_dialog(action="accept"|"dismiss", dialog_id=...)` before issuing further page commands.
- For plain-text/JSON/API URLs, skip the browser entirely and use `web_extract` or `curl` via `terminal`.
