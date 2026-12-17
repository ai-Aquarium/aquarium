"""``hermes projects`` — the agent's route into Projects (design §14, step 9).

Footprint-ladder rung 2, exactly as ``incomings``, ``goal`` and ``todos``:
a CLI command plus a skill (``skills/productivity/projects/SKILL.md``), no
new model tool.

Every verb talks to the ``projects_api`` router **in process** through its
real ASGI surface — permissions are enforced there and only there (§11
rule 1), so this module carries no access logic of its own. The acting
principal comes from ``--actor`` (the ``goal_tree_cmd`` convention) or the
enrolled owner.

``hermes project`` (singular, ``projects_cmd.py``) stays the folder
workspace surface; this tree is the Projects-feature surface of §3–§12.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Optional

_PREFIX = "/api/registry/projects"
_TEMPLATES_PREFIX = "/api/registry/project-templates"

#: Cadence glyphs — the same ones the /projects list renders (§13).
_GLYPHS = {"one_off": "▣", "repeatable": "↻", "standing": "∞"}


# ---------------------------------------------------------------------------
# Principal resolution — the goal_tree_cmd / todos_cmd convention
# ---------------------------------------------------------------------------


async def _resolve_principal(actor: Optional[str]):
    from hermes_cli.access import PrincipalStore
    from hermes_cli.config import load_config
    from hermes_cli.datastore import get_store

    store = get_store("supabase-app", "prod", config=load_config() or {})
    principals = PrincipalStore(store)
    principal = (
        await principals.get(actor) if actor else await principals.get_owner()
    )
    if principal is None:
        raise RuntimeError(
            "unknown --actor" if actor else "no owner is enrolled yet"
        )
    return principal


class _Api:
    """The projects router, in process, under one resolved principal.

    Patching the two principal seams is safe: a CLI invocation is a
    short-lived single-actor process, and the patch is restored on close.
    The human-only seam (§8.1/§8.2) is different: it is claimed only when
    the operator passes ``--as-human`` — an agent turn driving this CLI
    gets the router's 403 exactly like any session-less caller.
    """

    def __init__(self, principal, *, as_human: bool = False, chat_turn: Optional[dict] = None):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from hermes_cli import project_templates_api, projects_api

        async def _as(request):
            return principal

        async def _subject(request):
            # ``--as-human``: the operator says this terminal is them,
            # making this judgement themselves — the claim is explicit,
            # never automatic.
            return principal.user_id

        async def _turn(request):
            # The chat turn whose requester ticket verified (``run`` only):
            # the router still checks it is that person's own project chat.
            return chat_turn

        self._saved = (
            projects_api._principal_read,  # noqa: SLF001 - same package
            projects_api._principal_write,  # noqa: SLF001 - same package
            projects_api._interactive_subject,  # noqa: SLF001 - same package
            projects_api._chat_turn,  # noqa: SLF001 - same package
        )
        projects_api._principal_read = _as  # noqa: SLF001
        projects_api._principal_write = _as  # noqa: SLF001
        if as_human:
            projects_api._interactive_subject = _subject  # noqa: SLF001
        if chat_turn:
            projects_api._chat_turn = _turn  # noqa: SLF001
        app = FastAPI()
        app.include_router(projects_api.router)
        app.include_router(project_templates_api.router)
        self.client = TestClient(app, raise_server_exceptions=False)

    def close(self) -> None:
        from hermes_cli import projects_api

        (
            projects_api._principal_read,  # noqa: SLF001
            projects_api._principal_write,  # noqa: SLF001
            projects_api._interactive_subject,  # noqa: SLF001
            projects_api._chat_turn,  # noqa: SLF001
        ) = self._saved

    def request(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: Optional[dict] = None,
    ):
        return self.client.request(
            method, _PREFIX + path, json=json_body, params=params
        )

    def templates_request(
        self,
        method: str,
        path: str = "",
        *,
        json_body: Any = None,
        params: Optional[dict] = None,
    ):
        return self.client.request(
            method, _TEMPLATES_PREFIX + path, json=json_body, params=params
        )


def _detail_of(resp) -> Optional[str]:
    """The human sentence inside an error response (never raises)."""
    try:
        data = resp.json()
    except Exception:
        return f"HTTP {resp.status_code}"
    detail = data.get("detail", data)
    if isinstance(detail, dict):
        return str(detail.get("message") or detail)
    return str(detail)


def _fail(resp) -> int:
    detail = _detail_of(resp)
    print(f"projects: {detail}", file=sys.stderr)
    if resp.status_code == 403 and "human act" in detail:
        print(
            "projects: re-run with --as-human if you are the operator "
            "making this judgement yourself.",
            file=sys.stderr,
        )
    return 1


def _absolute_ref(ref: str) -> str:
    """A delivery ref naming a local file relative to the caller's working
    directory (``delivered/x.xlsx``) as its full path: the server has no
    working directory, so a relative path could never be opened later.
    URLs, absolute paths and refs that name no local file pass unchanged."""
    if "://" in ref or os.path.isabs(ref):
        return ref
    path = os.path.expanduser(ref)
    return os.path.abspath(path) if os.path.exists(path) else ref


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _csv(value: str) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _read_description(value: str) -> str:
    """``--description file.md|-`` (§14): a mandatory long brief typed as a
    shell argument is a brief nobody writes."""
    if value == "-":
        return sys.stdin.read().strip()
    path = os.path.expanduser(value)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    raise ValueError(
        "--description must be a readable file path or '-' for stdin"
    )


# ---------------------------------------------------------------------------
# Read verbs
# ---------------------------------------------------------------------------


def _cmd_list(api: _Api, args) -> int:
    params: dict[str, Any] = {"limit": args.limit}
    if args.status:
        params["status"] = args.status
    if args.cadence:
        params["cadence"] = args.cadence
    if args.health:
        params["health"] = args.health
    if args.archived:
        params["archived"] = "1"
    resp = api.request("GET", "/", params=params)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    items = data.get("items") or []
    if not items:
        print("No projects yet. Create one with `hermes projects create`.")
        return 0
    for p in items:
        glyph = _GLYPHS.get(p.get("cadence") or "one_off", "▣")
        health = p.get("health") or ""
        status = p.get("status") or ""
        ref = p.get("ref") or ""
        line = f"{glyph} {ref:<6} {p.get('slug', ''):<28} {p.get('name', '')}  [{status}"
        if health:
            line += f", {health}"
        line += "]"
        progress = (p.get("progress") or {}).get("headline")
        if progress:
            line += f"  {progress}"
        print(line)
        if p.get("goal"):
            print(f"    {p['goal']}")
    return 0


def _cmd_show(api: _Api, args) -> int:
    resp = api.request("GET", f"/{args.slug}")
    if resp.status_code != 200:
        return _fail(resp)
    d = resp.json()
    if args.json:
        _print_json(d)
        return 0
    glyph = _GLYPHS.get(d.get("cadence") or "one_off", "▣")
    ref = f"{d['ref']} " if d.get("ref") else ""
    print(f"{glyph} {ref}{d.get('name')}  ({d.get('slug')})")
    print(
        f"  {d.get('cadence')} · {d.get('status')} · autonomy {d.get('autonomy')}"
        f" · health {d.get('health')}"
    )
    if d.get("goal"):
        print(f"  goal: {d['goal']}")
    if d.get("description"):
        print(f"  brief: {d['description']}")
    if d.get("target_audience"):
        print(f"  audience: {d['target_audience']}")
    if d.get("next_run_at"):
        print(f"  next run: {d['next_run_at']}")
    score = d.get("score")
    if score:
        print(f"  score: {score.get('mean')} (last {score.get('runs')} runs)")
    if d.get("score_rubric"):
        print(f"  rubric: {d['score_rubric']}")
    progress = d.get("progress") or {}
    if progress.get("headline"):
        print(f"  progress: {progress['headline']}")
    if d.get("summary"):
        print(f"  where this stands: {d['summary']}")
    outputs = d.get("outputs") or []
    if outputs:
        print("  outputs:")
        for o in outputs:
            req = "" if o.get("required") else " (optional)"
            print(f"    [{o.get('status')}] {o.get('title')}{req}  ({o.get('id')})")
    members = d.get("members") or []
    profiles = d.get("profiles") or []
    if members:
        who = ", ".join(
            f"{m.get('user_id')} ({m.get('role')})" for m in members
        )
        print(f"  people: {who}")
    if profiles:
        prof = ", ".join(
            f"{p.get('profile')} ({p.get('role')})" for p in profiles
        )
        print(f"  profiles: {prof}")
    links = d.get("links") or {}
    kinds = [k for k, rows in links.items() if rows]
    if kinds:
        print("  links: " + ", ".join(f"{k}×{len(links[k])}" for k in kinds))
    runs = d.get("runs") or []
    if runs:
        latest = runs[0]
        print(
            f"  latest run: {latest.get('run_no')} "
            f"[{latest.get('status')}] ({latest.get('trigger')})"
        )
    return 0


def _cmd_cards(api: _Api, args) -> int:
    resp = api.request("GET", f"/{args.slug}/board")
    if resp.status_code != 200:
        return _fail(resp)
    board = resp.json()
    if args.json:
        _print_json(board)
        return 0
    shown = 0
    for col in board.get("columns") or []:
        for t in col.get("tasks") or []:
            if args.status and t.get("status") != args.status:
                continue
            assignee = t.get("assignee") or "-"
            ref = f"{t['ref']} " if t.get("ref") else ""
            print(f"[{t.get('status'):>8}] {ref}{t.get('title')}  ({assignee})  {t.get('id')}")
            shown += 1
    if not shown:
        print("No cards" + (f" in status '{args.status}'" if args.status else "") + ".")
    return 0


def _cmd_runs(api: _Api, args) -> int:
    resp = api.request("GET", f"/{args.slug}/runs")
    if resp.status_code != 200:
        return _fail(resp)
    runs = resp.json().get("runs") or []
    runs = runs[: args.limit]
    if args.json:
        _print_json({"runs": runs})
        return 0
    if not runs:
        print("No runs yet.")
        return 0
    for r in runs:
        cost = r.get("cost")
        cost_s = f"${cost:.2f}" if isinstance(cost, (int, float)) else "cost n/a"
        dur = r.get("duration_seconds")
        dur_s = f"{dur // 60}m" if isinstance(dur, int) else ""
        retro = " retro" if r.get("retro") else ""
        score = (
            f" score={r['score_user']}/5" if r.get("score_user") is not None
            else ""
        )
        diverges = ""
        self_s, user_s = r.get("score_self"), r.get("score_user")
        if (
            self_s is not None and user_s is not None
            and abs(int(self_s) - int(user_s)) >= 2
        ):
            diverges = f" self={self_s}/5 ⚠ diverges"
        print(
            f"run {r.get('run_no'):>3} {r.get('ref') or ''} [{r.get('status'):>8}] "
            f"{r.get('trigger')}  {dur_s} {cost_s} "
            f"outcome={r.get('outcome') or '-'}{score}{diverges}{retro}"
        )
    return 0


_PROPOSAL_KINDS = ("playbook", "directive", "skill")


def _parse_propose_flags(values: list[str]) -> Optional[list[dict]]:
    """``--propose kind=body`` (repeatable, max 3 — §8.1). Returns None on
    a malformed flag after printing why."""
    proposals: list[dict] = []
    for raw in values or []:
        kind, sep, body = raw.partition("=")
        kind = kind.strip().lower()
        if not sep or kind not in _PROPOSAL_KINDS or not body.strip():
            print(
                "projects: --propose takes kind=body with kind one of "
                f"{', '.join(_PROPOSAL_KINDS)}",
                file=sys.stderr,
            )
            return None
        proposals.append({"kind": kind, "body": body.strip()})
    if len(proposals) > 3:
        print(
            "projects: at most three concrete proposals per retro (§8.1)",
            file=sys.stderr,
        )
        return None
    return proposals


def _print_proposals(landed: list[dict]) -> None:
    for p in landed or []:
        if p.get("kind") == "playbook":
            print(
                f"  proposed playbook revision {p.get('rev')} (inactive) — "
                "a lead/admin activates it"
            )
        elif p.get("kind") == "directive":
            print(
                f"  proposed directive {p.get('id')} (inactive) — any "
                "member activates it"
            )
        elif p.get("kind") == "skill":
            print(
                f"  recorded skill candidate {p.get('id')} — provenance: "
                "this project and run"
            )


def _cmd_retro(api: _Api, args) -> int:
    if args.write:
        retro = sys.stdin.read().strip()
        if not retro:
            print("projects: nothing to write on stdin", file=sys.stderr)
            return 2
        proposals = _parse_propose_flags(args.propose)
        if proposals is None:
            return 2
        payload: dict[str, Any] = {"retro": retro}
        if proposals:
            payload["proposals"] = proposals
        resp = api.request(
            "POST", f"/{args.slug}/runs/{args.run_no}/retro",
            json_body=payload,
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(f"Retro saved for run {args.run_no} of {args.slug}.")
        _print_proposals(data.get("proposals") or [])
        return 0
    resp = api.request("GET", f"/{args.slug}/runs/{args.run_no}")
    if resp.status_code != 200:
        return _fail(resp)
    run = resp.json()
    if args.json:
        _print_json(run)
        return 0
    retro = run.get("retro") or ""
    print(f"Run {run.get('run_no')} of {args.slug} [{run.get('status')}]")
    print(retro if retro else "(no retro yet — write one with --write)")
    return 0


def _cmd_summarise(api: _Api, args) -> int:
    """Write the rolling \"where this stands\" (§2.2) — read from stdin,
    the same contract as ``retro --write``."""
    summary = sys.stdin.read().strip()
    if not summary:
        print("projects: nothing to write on stdin", file=sys.stderr)
        return 2
    resp = api.request(
        "POST", f"/{args.slug}/summarise", json_body={"summary": summary}
    )
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    print(f"Summary updated for {args.slug} (at {data.get('summary_at')}).")
    print(f"  {data.get('summary')}")
    return 0


def _cmd_doctor(api: _Api, args) -> int:
    params = {"slug": args.slug} if args.slug else None
    resp = api.request("GET", "/doctor", params=params)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    items = data.get("items") or []
    if not items:
        print("All readable projects look healthy.")
        return 0
    for item in items:
        print(f"{item.get('slug')}  [{item.get('cadence')}]")
        for finding in item.get("findings") or []:
            print(f"  - {finding}")
    return 1


def _cmd_archive(api: _Api, args) -> int:
    """Shelve a project (§13, decision 17): reversible, keeps the record,
    stops it running."""
    body = {"reason": args.reason} if getattr(args, "reason", None) else None
    resp = api.request("POST", f"/{args.slug}/archive", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    print(f"Archived {data.get('slug')} — restore it with "
          f"`hermes projects restore {data.get('slug')}`.")
    return 0


def _template_line(t: dict) -> str:
    shared = t.get("shared_with") or []
    agents = t.get("owner_profile", "") + (f" (+{', '.join(shared)})" if shared else "")
    flag = " [archived]" if t.get("archived") else ""
    return (f"{t.get('slug')}  v{t.get('rev')}  {t.get('name')}{flag} — {agents}; "
            f"{t.get('step_count', 0)} steps, {t.get('output_count', 0)} outputs, "
            f"used {t.get('used_count', 0)}×")


def _parse_values(pairs: list) -> dict:
    values = {}
    for pair in pairs or []:
        key, sep, val = str(pair).partition("=")
        if not sep or not key.strip():
            raise ValueError(f"--set wants FIELD=VALUE, got {pair!r}")
        values[key.strip()] = val
    return values


def _cmd_template(api: _Api, args) -> int:
    """Project templates: reusable methods an agent starts projects from."""
    action = args.template_action
    ref = args.ref or ""
    if action != "list" and not ref:
        print(f"projects: template {action} needs a template (or project) slug",
              file=sys.stderr)
        return 2
    if action == "list":
        params = {}
        if args.profile:
            params["agent"] = args.profile
        if args.archived:
            params["archived"] = "true"
        resp = api.templates_request("GET", params=params)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        items = data.get("items") or []
        if not items:
            print("No project templates.")
        for t in items:
            print(_template_line(t))
        return 0
    if action == "show":
        resp = api.templates_request("GET", f"/{ref}")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(_template_line(data))
        print(f"  Goal: {data.get('goal')}")
        if data.get("fields"):
            print(f"  Fields: {', '.join(data['fields'])}")
        for item in data.get("inputs") or []:
            print(f"  Needs: {item.get('title')}"
                  + (f" ({item['accept']})" if item.get("accept") else ""))
        for p in data.get("projects") or []:
            print(f"  Started: {p.get('slug')} (v{p.get('template_rev')}, {p.get('status')})")
        return 0
    if action == "save":
        body: dict = {"from_project": ref}
        if args.name:
            body["name"] = args.name
        if args.profile:
            body["owner_profile"] = args.profile
        if args.input:
            body["inputs"] = [{"title": t} for t in args.input]
        resp = api.templates_request("POST", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(f"Saved {ref} as template {data.get('slug')} for {data.get('owner_profile')} "
              "— its method, none of its runs, chat or files.")
        return 0
    if action == "use":
        try:
            values = _parse_values(args.set)
        except ValueError as exc:
            print(f"projects: {exc}", file=sys.stderr)
            return 2
        body = {"values": values}
        if args.name:
            body["name"] = args.name
        if args.profile:
            body["host_profile"] = args.profile
        resp = api.templates_request("POST", f"/{ref}/use", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(f"Created {data.get('slug')} from template {ref}. "
              "Add its inputs, then start its first run.")
        return 0
    if action in ("archive", "restore"):
        resp = api.templates_request("POST", f"/{ref}/{action}")
        if resp.status_code != 200:
            return _fail(resp)
        if args.json:
            _print_json(resp.json())
            return 0
        print(f"{'Archived' if action == 'archive' else 'Restored'} template {ref}.")
        return 0
    if action == "share":
        resp = api.templates_request(
            "PUT", f"/{ref}/profiles", json_body={"profiles": args.with_profile or []}
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        shared = data.get("shared_with") or []
        print(f"Template {ref} is shared with: {', '.join(shared) or 'no other agent'}.")
        return 0
    print(f"projects: unknown template action: {action}", file=sys.stderr)
    return 2


def _cmd_duplicate(api: _Api, args) -> int:
    """Start a new project from this one: same playbook, guidance, outputs,
    members and tools; none of its runs, cards, chat or input files."""
    body = {"name": args.name} if getattr(args, "name", None) else {}
    resp = api.request("POST", f"/{args.slug}/duplicate", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    print(f"Created {data.get('slug')} from {args.slug} — same playbook, "
          "no runs. Add its inputs, then start its first run.")
    return 0


def _cmd_restore(api: _Api, args) -> int:
    """Bring an archived project back — lands in ``paused``, never straight
    to ``active``; the schedule is not re-created (§12)."""
    resp = api.request("POST", f"/{args.slug}/restore")
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    print(f"Restored {data.get('slug')} — status '{data.get('status')}'. "
          "Re-schedule it with PUT /schedule when it should run again.")
    return 0


def _cmd_delete(api: _Api, args) -> int:
    """Hard delete — the narrow exception (decision 17). Human-only: needs
    ``--as-human`` on the command line and ``--confirm <slug>`` here."""
    resp = api.request(
        "DELETE", f"/{args.slug}", params={"confirm": args.confirm}
    )
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    print(f"Deleted {data.get('deleted')} — the record is gone, "
          "not archived.")
    return 0


# ---------------------------------------------------------------------------
# Write verbs
# ---------------------------------------------------------------------------


def _session_env(name: str) -> str:
    try:
        from gateway.session_context import get_session_env

        value = get_session_env(name, "")
    except Exception:  # noqa: BLE001 - outside the gateway: the plain env
        value = ""
    return (value or os.environ.get(name, "")).strip()


def _ticket_user(ticket: str):
    """The ticket's person. The gateway signs with its own home's key; a chat
    on another profile runs this terminal under that profile's home, so the
    installation root's key is tried too (both are keys only hermes reads)."""
    from hermes_cli import principal_ticket
    from hermes_constants import get_default_hermes_root

    return principal_ticket.verify(ticket) or principal_ticket.verify(
        ticket, home=get_default_hermes_root()
    )


async def _from_chat(args) -> dict:
    """The chat this command runs in, its owner and the owner's last
    ``--from-chat`` messages. The project is created as that owner (the
    person who asked), never as someone else."""
    from hermes_cli import chat_refs, principal_ticket, projects_chat_api

    session_id = _session_env("HERMES_SESSION_ID")
    if not session_id:
        raise ValueError("no chat: run it from the chat that asked for the project")
    bound = _session_env("HERMES_SESSION_PROFILE")
    profile, owner = _chat_owner(session_id, bound or chat_refs.acting_profile_name(),
                                 search=not bound)
    if not owner:
        raise ValueError("this chat has no owner to quote")
    ticket = os.environ.get(principal_ticket.ENV_VAR, "").strip()
    if ticket and _ticket_user(ticket) != owner:
        raise PermissionError("this turn does not run for the chat's owner")
    if args.actor and args.actor != owner:
        raise PermissionError("--actor must be the chat's owner")
    request = await asyncio.to_thread(
        projects_chat_api.chat_request,
        profile=profile, session_id=session_id, user_id=owner, count=args.from_chat,
    )
    name = await projects_chat_api._display_name(owner) or owner  # noqa: SLF001
    return {"user_id": owner, "name": name, "request": request, "profile": profile}


def _chat_owner(session_id: str, profile: str, *, search: bool):
    """``(profile, owner)`` of the chat: on *profile*, or — when the session
    did not say which profile it runs on (Agent Home) — the profile whose
    chats hold it."""
    from hermes_cli import chat_refs, projects_chat_api

    names = [profile]
    if search:
        names += [n for n, _home in chat_refs.profile_homes() if n != profile]
    for name in names:
        db = projects_chat_api._session_db(name)  # noqa: SLF001 - same package
        if db is None:
            continue
        try:
            owner = db.session_owner_user_id(session_id)
        finally:
            db.close()
        if owner:
            return name, owner
    return profile, None


def _seed_project(slug: str, args) -> dict:
    from hermes_cli import projects_chat_api, projects_db

    chat = args.chat
    with projects_db.connect_closing() as conn:
        project = projects_db.get_project(conn, slug)
    return projects_chat_api.write_seed(
        project,
        user_id=chat["user_id"],
        name=chat["name"],
        summary=args.chat_summary or project.goal or "",
        request=chat["request"],
    )


def project_card_line(project: dict, *, quoted: bool) -> str:
    """The line an agent ends its reply with; agent-home draws the card."""
    parts = [str(project.get("slug"))]
    if project.get("ref"):
        parts.append(str(project["ref"]))
    if quoted:
        parts.append("quoted")
    return f"[project card: {' '.join(parts)}]"


def _cmd_create(api: _Api, args) -> int:
    try:
        description = _read_description(args.description)
    except ValueError as exc:
        print(f"projects: {exc}", file=sys.stderr)
        return 2
    body: dict[str, Any] = {
        "goal": args.goal,
        "description": description,
        "host_profile": args.host_profile
        or (getattr(args, "chat", None) or {}).get("profile")
        or "default",
        "outputs": [{"title": t} for t in args.output],
    }
    if args.name:
        body["name"] = args.name
    if args.cadence:
        body["cadence"] = args.cadence
    if getattr(args, "schedule", None):
        body["schedule"] = args.schedule
    if args.audience:
        body["target_audience"] = args.audience
    if args.goal_id:
        body["goal_link"] = {"ref": args.goal_id}
    resp = api.request("POST", "/", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    project = resp.json()
    from hermes_cli import projects_schedule

    warning = projects_schedule.standing_frequency_warning(
        project.get("cadence") or args.cadence,
        args.goal,
        description,
    )
    chat = getattr(args, "chat", None)
    quoted = 0
    if chat:
        try:
            _seed_project(project["slug"], args)
            quoted = len(chat["request"]["quotes"])
        except Exception as exc:  # noqa: BLE001 - the project stands either way
            print(f"projects: could not quote the chat: {exc}", file=sys.stderr)
    card = project_card_line(project, quoted=bool(quoted))
    if args.json:
        payload = {**project, "quoted_messages": quoted, "card": card}
        if warning:
            payload["warning"] = warning
        _print_json(payload)
        return 0
    ref = project.get("ref")
    print(
        f"Created project {project.get('slug')}"
        + (f" ({ref})" if ref else "")
        + f" [{project.get('status')}]"
    )
    if project.get("pending_schedule"):
        print(
            f"Pending schedule: {project['pending_schedule']} "
            "(activates when a playbook is activated)."
        )
    if warning:
        print(warning, file=sys.stderr)
    if chat:
        if quoted:
            print(
                f"Quoted {quoted} of {chat['name']}'s messages in its project chat: "
                "every project member can read them."
            )
        print(
            "Next: save playbook v1 (`hermes projects playbook "
            f"{project.get('slug')} save v1.json`), then end your reply with:"
        )
        print(card)
    else:
        print(
            "It starts in planning — activate it on /projects or with "
            "`hermes projects` once the record is complete."
        )
    return 0


def _cmd_schedule(api: _Api, args) -> int:
    slug = args.slug
    action = args.schedule_action or "show"
    if action == "show":
        resp = api.request("GET", f"/{slug}")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        info = {
            "slug": data.get("slug") or slug,
            "cadence": data.get("cadence"),
            "schedule": data.get("schedule"),
            "pending_schedule": data.get("pending_schedule"),
            "cron_job_id": data.get("cron_job_id"),
            "next_run_at": data.get("next_run_at"),
            "schedule_paused": bool(data.get("schedule_paused")),
            "schedule_paused_at": data.get("schedule_paused_at"),
            "schedule_paused_reason": data.get("schedule_paused_reason"),
        }
        if args.json:
            _print_json(info)
            return 0
        if info["schedule"] or info["cron_job_id"]:
            state = "paused" if info["schedule_paused"] else "active"
            line = f"{info['slug']}: {info['schedule'] or '(wired)'} [{state}]"
            if info["schedule_paused"] and info["schedule_paused_reason"]:
                line += f" — {info['schedule_paused_reason']}"
            print(line)
        elif info["pending_schedule"]:
            print(
                f"{info['slug']}: {info['pending_schedule']} [pending active playbook]"
            )
        else:
            print(f"{info['slug']}: no schedule ({info['cadence']})")
        return 0
    if action == "set":
        expr = (args.value or "").strip()
        if not expr:
            print(
                'projects: schedule set needs a cron expression or interval (e.g. "0 8-19 * * *" or "every 1h")',
                file=sys.stderr,
            )
            return 2
        resp = api.request(
            "PUT",
            f"/{slug}/schedule",
            json_body={"schedule": expr, "allow_pending": True},
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        if data.get("pending"):
            print(
                f"Pending schedule for {slug}: {data.get('pending_schedule') or expr} "
                "(will activate once a playbook is active)."
            )
        else:
            print(
                f"Scheduled {slug}: {data.get('schedule_display') or expr} "
                f"(job {data.get('cron_job_id')})."
            )
        return 0
    if action == "clear":
        resp = api.request("DELETE", f"/{slug}/schedule")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(
            f"Cleared schedule for {slug}."
            if data.get("removed")
            else f"{slug} had no schedule."
        )
        return 0
    if action == "pause":
        reason = (args.reason or "").strip()
        if not reason:
            print(
                'projects: schedule pause requires --reason "<why>" (3–200 chars)',
                file=sys.stderr,
            )
            return 2
        resp = api.request(
            "POST", f"/{slug}/schedule/pause", json_body={"reason": reason}
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(f"Paused schedule for {slug}: {data.get('paused_reason') or reason}")
        return 0
    if action == "resume":
        resp = api.request("POST", f"/{slug}/schedule/resume", json_body={})
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(
            f"Resumed schedule for {slug}: "
            f"{data.get('schedule_display') or data.get('schedule') or ''}".rstrip()
        )
        return 0
    print(f"projects: unknown schedule action: {action}", file=sys.stderr)
    return 2


def _cmd_link(api: _Api, args) -> int:
    body: dict[str, Any] = {"kind": args.kind, "ref": args.ref}
    if args.profile:
        body["profile"] = args.profile
    if args.label:
        body["label"] = args.label
    resp = api.request("POST", f"/{args.slug}/links", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    if args.json:
        _print_json(resp.json())
    else:
        print(f"Linked {args.kind}:{args.ref} to {args.slug}.")
    return 0


def _cmd_outputs(api: _Api, args) -> int:
    slug = args.slug
    action = args.outputs_action or "list"
    if action == "list":
        resp = api.request("GET", f"/{slug}")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json({"outputs": data.get("outputs") or []})
            return 0
        for o in data.get("outputs") or []:
            req = "" if o.get("required") else " (optional)"
            deliveries = o.get("deliveries") or []
            print(
                f"[{o.get('status')}] {o.get('title')}{req}  "
                f"({o.get('id')})  {len(deliveries)} delivery(ies)"
            )
        return 0
    if action == "add":
        title = args.title_or_id
        if not title:
            print(
                "projects: outputs add needs the output's title",
                file=sys.stderr,
            )
            return 2
        body: dict[str, Any] = {
            "title": title,
            "required": not args.optional,
        }
        if args.spec:
            body["spec"] = args.spec
        if args.recurring:
            body["recurring"] = True
        resp = api.request("POST", f"/{slug}/outputs", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        row = resp.json()
        if args.json:
            _print_json(row)
        else:
            print(f"Added output '{row.get('title')}' ({row.get('id')}).")
        return 0
    if action in ("deliver", "accept"):
        output_id = args.title_or_id
        if not output_id:
            print(
                f"projects: outputs {action} needs the output id",
                file=sys.stderr,
            )
            return 2
    if action == "deliver":
        if not args.ref:
            print(
                "projects: outputs deliver needs --ref (the delivery pointer)",
                file=sys.stderr,
            )
            return 2
        body = {"link_ref": _absolute_ref(args.ref)}
        from cron.review import delivery_note

        note = delivery_note(args.note)
        if note:
            body["note"] = note
        # Run inside a kanban worker, the delivery belongs to that card (and
        # through it, to the card's run).
        task_id = args.task or os.environ.get("HERMES_KANBAN_TASK")
        if task_id:
            body["task_id"] = task_id
        if args.run:
            body["run_id"] = args.run
        if os.environ.get("HERMES_KANBAN_TASK") and os.environ.get("HERMES_PROFILE"):
            body["profile"] = os.environ["HERMES_PROFILE"]
        if args.force:
            body["force"] = True
        resp = api.request(
            "POST", f"/{slug}/outputs/{output_id}/deliver", json_body=body
        )
        if resp.status_code != 200:
            return _fail(resp)
        result = resp.json()
        if args.json:
            _print_json(result)
        elif result.get("duplicate"):
            print(
                f"Already delivered: output {output_id} has this file with the "
                "same note. Nothing recorded. Pass --force to record it again."
            )
        else:
            print(f"Delivered output {output_id}.")
        return 0
    if action == "accept":
        resp = api.request(
            "POST", f"/{slug}/outputs/{output_id}/accept", json_body={}
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
        else:
            print(f"Accepted output {output_id}.")
            if data.get("offers_closure"):
                print(
                    "Every required output is now accepted — this one-off "
                    "project offers closure (decide it on /projects)."
                )
        return 0
    print(f"projects: unknown outputs action: {action}", file=sys.stderr)
    return 2


def _cmd_contacts(api: _Api, args) -> int:
    slug = args.slug
    action = args.contacts_action or "list"
    if action == "list":
        resp = api.request("GET", f"/{slug}")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json({"contacts": data.get("contacts") or []})
            return 0
        contacts = data.get("contacts") or []
        if not contacts:
            print("No contacts.")
        for c in contacts:
            bits = [c.get("name") or "(unnamed)"]
            if c.get("role"):
                bits.append(f"({c['role']})")
            if c.get("platform"):
                bits.append(f"on {c['platform']}")
            if c.get("address"):
                bits.append(f"<{c['address']}>")
            print("  " + " ".join(bits) + f"  ({c.get('id')})")
        return 0
    if action == "add":
        body: dict[str, Any] = {"name": args.name}
        if args.role:
            body["role"] = args.role
        if args.platform:
            body["platform"] = args.platform
        if args.address:
            body["address"] = args.address
        resp = api.request("POST", f"/{slug}/contacts", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        row = resp.json()
        if args.json:
            _print_json(row)
        else:
            print(f"Added contact '{row.get('name')}' ({row.get('id')}).")
        return 0
    print(f"projects: unknown contacts action: {action}", file=sys.stderr)
    return 2


def _cmd_tools(api: _Api, args) -> int:
    slug = args.slug
    action = args.tools_action or "show"
    if action == "show":
        resp = api.request("GET", f"/{slug}")
        if resp.status_code != 200:
            return _fail(resp)
        d = resp.json()
        if args.json:
            _print_json(
                {"toolsets": d.get("toolsets"), "skills": d.get("skills")}
            )
            return 0
        toolsets = d.get("toolsets") or "(unset — runs inherit the host profile)"
        skills = d.get("skills") or "(unset)"
        print(f"toolsets: {toolsets}")
        print(f"skills:   {skills}")
        print("A narrowing filter, never a grant (§4.1).")
        return 0
    if action == "set":
        body: dict[str, Any] = {}
        if args.toolsets is not None:
            body["toolsets"] = _csv(args.toolsets)
        if args.skills is not None:
            body["skills"] = _csv(args.skills)
        if not body:
            print(
                "projects: set needs --toolsets and/or --skills",
                file=sys.stderr,
            )
            return 2
        resp = api.request("PATCH", f"/{slug}/tools", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        print(f"effective toolsets: {', '.join(data.get('effective_toolsets') or []) or '(none)'}")
        if data.get("dropped_toolsets"):
            print(
                "dropped (host profile does not enable them): "
                + ", ".join(data["dropped_toolsets"])
            )
        print(f"effective skills: {', '.join(data.get('effective_skills') or []) or '(none)'}")
        if data.get("dropped_skills"):
            print("dropped skills: " + ", ".join(data["dropped_skills"]))
        return 0
    print(f"projects: unknown tools action: {action}", file=sys.stderr)
    return 2


def _cmd_members(api: _Api, args) -> int:
    slug = args.slug
    if args.add:
        resp = api.request(
            "POST", f"/{slug}/members",
            json_body={"user_id": args.add, "role": args.role},
        )
        if resp.status_code != 200:
            return _fail(resp)
        if args.json:
            _print_json(resp.json())
        else:
            print(f"Added {args.add} as {args.role} on {slug}.")
        return 0
    resp = api.request("GET", f"/{slug}")
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(
            {"members": data.get("members"), "profiles": data.get("profiles")}
        )
        return 0
    for m in data.get("members") or []:
        print(f"  {m.get('user_id')}  [{m.get('role')}]")
    for p in data.get("profiles") or []:
        print(f"  profile {p.get('profile')}  [{p.get('role')}]")
    return 0


def _cmd_card_add(api: _Api, args) -> int:
    body: dict[str, Any] = {"title": args.title}
    if args.assignee:
        body["assignee"] = args.assignee
    if args.from_todo:
        body["from_todo"] = {"id": args.from_todo}
    resp = api.request("POST", f"/{args.slug}/cards", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
    else:
        extra = " (promoted from to-do)" if data.get("from_todo") else ""
        print(
            f"Card {data.get('task_id')} created in '{data.get('status')}'"
            f"{extra}."
        )
    return 0


def _read_json_arg(value: str) -> Any:
    """Inline JSON (``{...}``), ``-`` for stdin, or a file path."""
    text = value.strip()
    if text == "-":
        return json.load(sys.stdin)
    if text.startswith("{") or text.startswith("["):
        return json.loads(text)
    with open(os.path.expanduser(text), encoding="utf-8") as fh:
        return json.load(fh)


def _print_draft(draft: Optional[dict]) -> None:
    if not draft:
        print("No working draft. `draft set` or `draft patch-step` starts one "
              "from the active revision.")
        return
    base = draft.get("base_rev") or 0
    print(f"Draft · {draft.get('display_name') or draft.get('user_id')} (from "
          f"{'v' + str(base) if base else 'scratch'}) · version {draft.get('version')}")
    if draft.get("body"):
        print(draft["body"])
    for step in draft.get("steps") or []:
        deps = step.get("depends_on") or []
        after = f"  after {','.join(deps)}" if deps else ""
        assignee = f"  [{step['assignee']}]" if step.get("assignee") else ""
        print(f"  - {step.get('key')}: {step.get('title')}{assignee}{after}")


def _path_part(value: str) -> str:
    """One URL path segment: a step key like ``review#2`` stays whole."""
    from urllib.parse import quote

    return quote(value, safe="")


def _draft_actor(actor: Optional[str]) -> Optional[str]:
    """Whose draft a ``playbook draft`` command touches. Inside a chat turn
    the gateway's principal ticket names the person who asked; an agent
    cannot pick someone else with ``--actor``."""
    from hermes_cli import principal_ticket

    ticket = _session_env(principal_ticket.ENV_VAR)
    if not ticket:
        return actor
    user = _ticket_user(ticket)
    if not user:
        raise PermissionError("this turn's principal ticket is not valid")
    if actor and actor != user:
        raise PermissionError("--actor must be the person this chat turn runs for")
    return user


def _run_turn(actor: Optional[str]) -> tuple[Optional[str], Optional[dict]]:
    """``(actor, chat turn)`` for ``run``. Inside a chat turn the principal
    ticket names the person who asked, and the turn is theirs: the router
    lets it make a plan active only in that person's own project chat."""
    from hermes_cli import principal_ticket

    ticket = _session_env(principal_ticket.ENV_VAR)
    if not ticket:
        return actor, None
    user = _ticket_user(ticket)
    if not user:
        raise PermissionError("this turn's principal ticket is not valid")
    if actor and actor != user:
        raise PermissionError("--actor must be the person this chat turn runs for")
    session_id = _session_env("HERMES_SESSION_ID")
    return user, ({"user_id": user, "session_id": session_id} if session_id else None)


def _cmd_playbook_draft(api: _Api, args) -> int:
    """``playbook <slug> draft [show|set|patch-step|remove-step|discard|save]``
    — the acting person's working draft (co-create in the project chat)."""
    slug = args.slug
    extra = list(args.extra or [])
    verb = args.file_or_rev or "show"
    base = f"/{slug}/playbook/drafts/me"
    payload: dict[str, Any] = {}
    if args.expected_version is not None:
        payload["expected_version"] = args.expected_version
    try:
        if verb == "show":
            resp = api.request("GET", base)
        elif verb == "set":
            if not extra:
                print("projects: draft set needs a JSON spec ({body, steps, note})",
                      file=sys.stderr)
                return 2
            spec = _read_json_arg(extra[0])
            if not isinstance(spec, dict):
                print("projects: draft set expects a JSON object", file=sys.stderr)
                return 2
            for k in ("body", "steps", "note"):
                if k in spec:
                    payload[k] = spec[k]
            if args.from_rev:
                payload["base_rev"] = args.from_rev
            resp = api.request("PUT", base, json_body=payload)
        elif verb == "patch-step":
            if len(extra) < 2:
                print("projects: draft patch-step needs <key> <json>",
                      file=sys.stderr)
                return 2
            payload["step"] = _read_json_arg(extra[1])
            if args.after:
                payload["after"] = args.after
            resp = api.request(
                "PATCH", f"{base}/steps/{_path_part(extra[0])}", json_body=payload
            )
        elif verb == "remove-step":
            if not extra:
                print("projects: draft remove-step needs <key>", file=sys.stderr)
                return 2
            resp = api.request(
                "DELETE", f"{base}/steps/{_path_part(extra[0])}", json_body=payload
            )
        elif verb == "discard":
            query = (
                f"?expected_version={args.expected_version}"
                if args.expected_version is not None else ""
            )
            resp = api.request("DELETE", f"/{slug}/playbook/drafts/me{query}")
        elif verb == "save":
            if args.note:
                payload["note"] = args.note
            resp = api.request("POST", f"{base}/save", json_body=payload)
        else:
            print(f"projects: unknown draft action {verb!r} (show, set, "
                  "patch-step, remove-step, discard, save)", file=sys.stderr)
            return 2
    except (OSError, ValueError) as exc:
        print(f"projects: cannot read the JSON: {exc}", file=sys.stderr)
        return 2
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
        return 0
    if verb == "discard":
        print("Discarded your working draft.")
    elif verb == "save":
        print(f"Saved your draft as playbook revision {data.get('rev')} — a "
              "proposal. A person makes it active.")
    else:
        _print_draft(data.get("draft"))
    return 0


def _cmd_playbook(api: _Api, args) -> int:
    slug = args.slug
    action = args.playbook_action or "show"
    if action == "show":
        resp = api.request("GET", f"/{slug}/playbook")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        active = data.get("active")
        if not active:
            print("No playbook yet — save one with `playbook save <file.json>`.")
        else:
            print(f"active revision {active.get('rev')}")
            if active.get("body"):
                print(active["body"])
            for step in active.get("steps") or []:
                hold = "  (checkpoint)" if step.get("checkpoint") else ""
                after = (
                    f"  after {','.join(step['after'])}"
                    if step.get("after") else ""
                )
                assignee = f"  [{step['assignee']}]" if step.get("assignee") else ""
                print(f"  - {step.get('key')}: {step.get('title')}"
                      f"{assignee}{after}{hold}")
        pending = [r for r in data.get("revisions") or [] if not r.get("active")]
        if pending:
            print("proposed (not active): "
                  + ", ".join(f"rev {r.get('rev')}" for r in pending))
        return 0
    if action == "save":
        if not args.file_or_rev:
            print(
                "projects: playbook save needs the spec file path",
                file=sys.stderr,
            )
            return 2
        try:
            if args.file_or_rev == "-":
                spec = json.load(sys.stdin)
            else:
                with open(os.path.expanduser(args.file_or_rev), encoding="utf-8") as fh:
                    spec = json.load(fh)
        except (OSError, ValueError) as exc:
            print(f"projects: cannot read playbook file: {exc}", file=sys.stderr)
            return 2
        body: dict[str, Any] = {
            "body": spec.get("body") or "",
            "steps": spec.get("steps") or [],
        }
        if args.note:
            body["note"] = args.note
        resp = api.request("POST", f"/{slug}/playbook", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
        else:
            print(
                f"Saved playbook revision {data.get('rev')} — a proposal. "
                "Activate it with `playbook activate "
                f"{data.get('rev')}`."
            )
        return 0
    if action == "activate":
        if not args.file_or_rev:
            print(
                "projects: playbook activate needs the revision number",
                file=sys.stderr,
            )
            return 2
        try:
            rev = int(args.file_or_rev)
        except ValueError:
            print(
                "projects: playbook activate expects a numeric revision",
                file=sys.stderr,
            )
            return 2
        body = {"note": args.note} if args.note else {}
        resp = api.request(
            "POST", f"/{slug}/playbook/{rev}/activate", json_body=body
        )
        if resp.status_code != 200:
            return _fail(resp)
        print(f"Playbook revision {rev} is now active.")
        return 0
    if action == "draft":
        return _cmd_playbook_draft(api, args)
    if action == "toolsets":
        resp = api.request("POST", f"/{slug}/playbook/toolsets", json_body={})
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        filled = set(data.get("filled") or [])
        print(
            f"Saved playbook revision {data.get('rev')} — rev "
            f"{data.get('from_rev')} with tool lists on {len(filled)} step(s):"
        )
        for step in data.get("steps") or []:
            mark = "+" if step.get("key") in filled else " "
            tools = ", ".join(step.get("toolsets") or []) or "(full tool surface)"
            print(f"  {mark} {step.get('key')}: {tools}")
        print(f"Activate it with `playbook activate {data.get('rev')}`.")
        return 0
    print(f"projects: unknown playbook action: {action}", file=sys.stderr)
    return 2


def _cmd_guidance(api: _Api, args) -> int:
    slug = args.slug
    action = args.guidance_action or "list"
    if action == "list":
        resp = api.request("GET", f"/{slug}/directives")
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
            return 0
        directives = data.get("directives") or []
        if not directives:
            print("No standing instructions.")
        for dv in directives:
            print(f"  [{dv.get('kind')}] {dv.get('body')}  ({dv.get('id')})")
        proposed = data.get("proposed") or []
        if proposed:
            print("Proposed by runs — inactive until a member activates:")
            for dv in proposed:
                print(f"  [{dv.get('kind')}] {dv.get('body')}  ({dv.get('id')})")
        print(f"({data.get('applies_from', 'next run')})")
        return 0
    if action == "add":
        if not args.body_or_id:
            print(
                "projects: guidance add needs the instruction body",
                file=sys.stderr,
            )
            return 2
        body: dict[str, Any] = {"body": args.body_or_id, "kind": args.kind}
        resp = api.request("POST", f"/{slug}/directives", json_body=body)
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
        else:
            print(
                f"Added instruction {data.get('id')} — applies from the "
                f"{data.get('applies_from', 'next run')}."
            )
        return 0
    if action == "retire":
        if not args.body_or_id:
            print(
                "projects: guidance retire needs the instruction id",
                file=sys.stderr,
            )
            return 2
        resp = api.request(
            "POST", f"/{slug}/directives/{args.body_or_id}/retire",
            json_body={},
        )
        if resp.status_code != 200:
            return _fail(resp)
        print(f"Retired instruction {args.body_or_id}.")
        return 0
    if action == "activate":
        if not args.body_or_id:
            print(
                "projects: guidance activate needs the proposed instruction id",
                file=sys.stderr,
            )
            return 2
        resp = api.request(
            "POST", f"/{slug}/directives/{args.body_or_id}/activate",
            json_body={},
        )
        if resp.status_code != 200:
            return _fail(resp)
        data = resp.json()
        if args.json:
            _print_json(data)
        else:
            print(
                f"Activated instruction {args.body_or_id} — applies from the "
                f"{data.get('applies_from', 'next run')}."
            )
        return 0
    print(f"projects: unknown guidance action: {action}", file=sys.stderr)
    return 2


def _cmd_score(api: _Api, args) -> int:
    """``score_user`` (§8.1): human-only, editable — the CLI is the
    operator's terminal, the router's session gate does the refusing."""
    body: dict[str, Any] = {"score": args.score}
    if args.note:
        body["note"] = args.note
    resp = api.request(
        "POST", f"/{args.slug}/runs/{args.run_no}/score", json_body=body
    )
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    if args.json:
        _print_json(data)
    else:
        note = f" — {data['score_note']}" if data.get("score_note") else ""
        print(
            f"Scored run {data.get('scored')} of {args.slug}: "
            f"{data.get('score_user')}/5{note}."
        )
    return 0


def _cmd_run(api: _Api, args) -> int:
    slug = args.slug
    if args.dry_run:
        return _run_dry(api, slug, playbook_rev=args.playbook_rev)
    body: dict[str, Any] = {"trigger": args.trigger}
    if args.playbook_rev:
        body["playbook_rev"] = args.playbook_rev
    if args.from_draft:
        body["from_draft"] = True
    elif args.activate:
        body["activate"] = True
    if args.note:
        body["note"] = args.note
    resp = api.request("POST", f"/{slug}/runs", json_body=body)
    if resp.status_code != 200:
        return _fail(resp)
    data = resp.json()
    card = run_card_line(slug, data)
    if args.json:
        if card:
            data["card"] = card
        _print_json(data)
        return 0
    if data.get("status") == "waiting_for_slot":
        print(data.get("detail") or f"{slug}: the run waits for a free slot.")
        return 0
    run = data.get("run") or {}
    if data.get("activated_rev") is not None:
        print(
            f"Plan v{data['activated_rev']} is active"
            + (" (made active now)." if data.get("plan_changed") else " (it already was).")
        )
    ref = f" ({data['run_ref']})" if data.get("run_ref") else ""
    print(
        f"Run {run.get('run_no')}{ref} opened [{run.get('status')}] on {slug}, "
        f"using plan v{run.get('playbook_rev')}."
    )
    cards = data.get("cards") or []
    if cards:
        print(f"  {len(cards)} card(s) on the board.")
    if data.get("toolsets_dropped") or data.get("skills_dropped"):
        print(
            "  dropped by the host profile: "
            + ", ".join(
                (data.get("toolsets_dropped") or [])
                + (data.get("skills_dropped") or [])
            )
        )
    if data.get("budget_gate"):
        print(f"  budget gate: {data['budget_gate']}")
    if card:
        print(card)
    return 0


def run_card_line(slug: str, data: dict) -> Optional[str]:
    """The line an agent ends its reply with after starting a run; agent-home
    draws the run card: ``[run card: <slug> <run ref> v<rev> activated?]``."""
    run = data.get("run") or {}
    if not data.get("run_ref") or run.get("playbook_rev") is None:
        return None
    parts = [slug, str(data["run_ref"]), f"v{run['playbook_rev']}"]
    if data.get("plan_changed"):
        parts.append("activated")
    return f"[run card: {' '.join(parts)}]"


def _run_dry(api: _Api, slug: str, *, playbook_rev: Optional[int]) -> int:
    """§14: print the cards a run *would* create and the compiled guidance
    block — the single most useful check before turning a schedule on."""
    # The read gate first: an invisible project stays a 404 even in preview.
    resp = api.request("GET", f"/{slug}")
    if resp.status_code != 200:
        return _fail(resp)
    resp = api.request("GET", f"/{slug}/playbook")
    if resp.status_code != 200:
        return _fail(resp)
    playbooks = resp.json()
    playbook = playbooks.get("active")
    if playbook_rev:
        playbook = next(
            (
                r for r in playbooks.get("revisions") or []
                if r.get("rev") == playbook_rev
            ),
            playbook,
        )
    if not playbook or not playbook.get("steps"):
        print(
            "projects: no playbook with steps to preview — save one first.",
            file=sys.stderr,
        )
        return 1

    from hermes_cli import projects_clarify_context, projects_db, projects_run

    with projects_db.connect_closing() as conn:
        project = projects_db.get_project(conn, slug)
        if project is None:
            print(f"projects: no such project: {slug}", file=sys.stderr)
            return 1
        runs = projects_db.list_project_runs(conn, project.id)
        next_run_no = max((r.get("run_no") or 0 for r in runs), default=0) + 1
        guidance = projects_run.compile_guidance(
            project,
            run_no=next_run_no,
            outputs=projects_db.get_project_outputs(conn, project.id),
            deliveries_by_output=projects_run._deliveries_by_output(  # noqa: SLF001
                conn, project.id
            ),
            sample_links=projects_run._sample_links(conn, project.id),  # noqa: SLF001
            directives=projects_db.list_project_directives(conn, project.id),
            last_run=projects_run._previous_run(  # noqa: SLF001
                conn, project.id, next_run_no
            ),
            clarify_lines=projects_clarify_context.clarify_context_lines(
                conn, project.id
            ),
        )
    print(f"# Dry run — what run {next_run_no} of {slug} would start with")
    print("\n## Cards it would create")
    for step in playbook.get("steps") or []:
        hold = "  (checkpoint — holds its successors)" if step.get("checkpoint") else ""
        print(f"  - {step.get('key')}: {step.get('title')}{hold}")
    print("\n## Compiled guidance block")
    print(guidance)
    return 0


# ---------------------------------------------------------------------------
# argparse wiring
# ---------------------------------------------------------------------------


def _run(coro) -> int:
    try:
        return asyncio.run(coro)
    except (RuntimeError, ValueError) as error:
        print(f"projects: {error}", file=sys.stderr)
        return 1


def _cmd_propose_send(args) -> int:
    """A card worker proposes an outgoing message; a person sends it.

    Writes straight to the worker's own card (like a card approval from
    ``tools/approval.py``): no principal, nothing sent.
    """
    from hermes_cli import card_outbound, kanban_db

    task_id = args.task or os.environ.get("HERMES_KANBAN_TASK")
    if not task_id:
        print(
            "projects: propose-send runs on a project card "
            "(--task, default $HERMES_KANBAN_TASK)",
            file=sys.stderr,
        )
        return 2
    if args.body_file:
        try:
            body = _read_description(args.body_file)
        except ValueError:
            print(
                "projects: --body-file must be a readable file path or '-' for stdin",
                file=sys.stderr,
            )
            return 2
    else:
        body = args.body or ""
    run_raw = os.environ.get("HERMES_KANBAN_RUN_ID", "")
    try:
        with kanban_db.connect_closing() as conn:
            proposal = card_outbound.propose(
                conn,
                task_id,
                channel=args.channel,
                target=args.to,
                account=args.account,
                subject=args.subject or "",
                body=body,
                attach=args.attach,
                run_id=int(run_raw) if run_raw.isdigit() else None,
            )
    except ValueError as error:
        print(f"projects: {error}", file=sys.stderr)
        return 1
    if args.json:
        _print_json(proposal)
        return 0
    attached = proposal.get("attachment") or {}
    print(f"Proposed ({proposal['key']}): {proposal['label']}"
          + (f", attaching {attached['name']}" if attached else "") + ".")
    print(
        "Nothing was sent. It is waiting for a person to approve it on this "
        "card. Now call kanban_block with kind=\"needs_input\" and a reason "
        "that starts \"Approval needed:\" and says what the message is, then "
        "stop. Do not send it any other way."
    )
    return 0


async def _dispatch(args: argparse.Namespace) -> int:
    if args.projects_command == "propose-send":
        return _cmd_propose_send(args)
    actor = args.actor
    if args.projects_command == "create" and getattr(args, "from_chat", None):
        try:
            args.chat = await _from_chat(args)
        except (ValueError, PermissionError) as exc:
            print(f"projects: --from-chat: {exc}", file=sys.stderr)
            return 2
        actor = args.chat["user_id"]
    if args.projects_command == "playbook" and getattr(args, "playbook_action", None) == "draft":
        try:
            actor = _draft_actor(actor)
        except PermissionError as exc:
            print(f"projects: playbook draft: {exc}", file=sys.stderr)
            return 2
    chat_turn = None
    if args.projects_command == "run":
        try:
            actor, chat_turn = _run_turn(actor)
        except PermissionError as exc:
            print(f"projects: run: {exc}", file=sys.stderr)
            return 2
    principal = await _resolve_principal(actor)
    api = _Api(principal, as_human=getattr(args, "as_human", False), chat_turn=chat_turn)
    try:
        verb = args.projects_command
        if verb == "list":
            return _cmd_list(api, args)
        if verb == "show":
            return _cmd_show(api, args)
        if verb == "create":
            return _cmd_create(api, args)
        if verb == "schedule":
            return _cmd_schedule(api, args)
        if verb == "link":
            return _cmd_link(api, args)
        if verb == "outputs":
            return _cmd_outputs(api, args)
        if verb == "contacts":
            return _cmd_contacts(api, args)
        if verb == "tools":
            return _cmd_tools(api, args)
        if verb == "members":
            return _cmd_members(api, args)
        if verb == "cards":
            return _cmd_cards(api, args)
        if verb == "card":
            return _cmd_card_add(api, args)
        if verb == "playbook":
            return _cmd_playbook(api, args)
        if verb == "guidance":
            return _cmd_guidance(api, args)
        if verb == "run":
            return _cmd_run(api, args)
        if verb == "runs":
            return _cmd_runs(api, args)
        if verb == "score":
            return _cmd_score(api, args)
        if verb == "retro":
            return _cmd_retro(api, args)
        if verb == "summarise":
            return _cmd_summarise(api, args)
        if verb == "doctor":
            return _cmd_doctor(api, args)
        if verb == "archive":
            return _cmd_archive(api, args)
        if verb == "restore":
            return _cmd_restore(api, args)
        if verb == "duplicate":
            return _cmd_duplicate(api, args)
        if verb == "template":
            return _cmd_template(api, args)
        if verb == "delete":
            return _cmd_delete(api, args)
        print(f"projects: unknown command: {verb}", file=sys.stderr)
        return 2
    finally:
        api.close()


def projects_cli_command(args: argparse.Namespace) -> int:
    return _run(_dispatch(args))


def register_projects_subparser(
    subparsers: argparse._SubParsersAction,
) -> None:
    """Register ``hermes projects`` beside ``todos``, ``incomings``, ``goal``."""
    parser = subparsers.add_parser(
        "projects",
        help="Projects: multi-sitting work with cadence, runs and a record",
        description=(
            "The Projects feature's operator surface (design §14). Reads and "
            "writes go through the same permission gate as the HTTP API. "
            "`hermes project` (singular) remains the folder-workspace "
            "command."
        ),
    )
    parser.add_argument(
        "--actor",
        default=None,
        help="Principal to act as (default: the enrolled owner)",
    )
    parser.add_argument(
        "--as-human",
        action="store_true",
        help=(
            "Claim the human-only surface (§8.1/§8.2) for accepting "
            "outputs, scoring runs and activating directives/playbooks. "
            "Use only when you — the operator — are making the judgement "
            "yourself; an agent must never set this on its own say-so."
        ),
    )
    sub = parser.add_subparsers(dest="projects_command", required=True)

    json_flag = {"action": "store_true", "help": "Machine-readable JSON output"}

    listing = sub.add_parser("list", aliases=["ls"], help="Readable projects")
    listing.add_argument("--status", default="", help="planning|active|paused|done")
    listing.add_argument("--cadence", default="", help="one_off|repeatable|standing")
    listing.add_argument("--health", default="", help="ok|attention|stalled")
    listing.add_argument("--archived", action="store_true")
    listing.add_argument("--limit", type=int, default=50)
    listing.add_argument("--json", **json_flag)

    show = sub.add_parser("show", help="The whole record in one read")
    show.add_argument("slug")
    show.add_argument("--json", **json_flag)

    create = sub.add_parser(
        "create",
        help="Create a project under the §2.2 mandatory contract",
        description=(
            "Refused without goal, description, at least one output and a "
            "host profile. --description reads a file or '-' for stdin."
        ),
    )
    create.add_argument("goal", help="The outcome sentence (≤160 chars)")
    create.add_argument(
        "--description", required=True, help="The brief: a file path or '-'"
    )
    create.add_argument(
        "--output", action="append", required=True, dest="output",
        help="A declared output title (repeatable)",
    )
    create.add_argument("--name", default=None, help="Short label (defaults from goal)")
    create.add_argument(
        "--cadence",
        default=None,
        choices=["one_off", "repeatable", "standing"],
        help=(
            "one_off: finishes once outputs are delivered (default); "
            "repeatable: runs on a recurring schedule (use whenever the user "
            "names a frequency like hourly, daily, every Monday — attach with "
            "--schedule); "
            "standing: never ends, reviewed every review_every, no schedule"
        ),
    )
    create.add_argument(
        "--schedule",
        default=None,
        help=(
            "Recurring cron expression or interval (e.g. '0 8-19 * * *', "
            "'every 1h'); requires --cadence repeatable (stored as pending "
            "until a playbook is active)"
        ),
    )
    create.add_argument(
        "--host-profile", default=None,
        help="The profile runs start in (default: the chat's profile with "
        "--from-chat, else default)"
    )
    create.add_argument("--audience", default=None, help="Who the outputs are for")
    create.add_argument("--goal-id", default=None, help="Linked FG-29 goal id")
    create.add_argument(
        "--from-chat", type=int, default=None, metavar="N",
        help="Started in this chat: quote its owner's last N messages (1-5) "
        "in the project chat, verbatim, and create it as that owner",
    )
    create.add_argument(
        "--chat-summary", default=None,
        help="With --from-chat: one or two sentences on what was asked",
    )
    create.add_argument("--json", **json_flag)

    schedule = sub.add_parser(
        "schedule",
        help="Show, set, clear, pause or resume a repeatable project's schedule",
    )
    schedule.add_argument("slug")
    schedule.add_argument(
        "schedule_action",
        nargs="?",
        default="show",
        choices=["show", "set", "clear", "pause", "resume"],
    )
    schedule.add_argument(
        "value",
        nargs="?",
        default=None,
        help="set: recurring cron expression or interval (e.g. '0 8-19 * * *' or 'every 1h')",
    )
    schedule.add_argument(
        "--reason",
        default=None,
        help="pause: why the schedule is being paused (required, 3–200 chars)",
    )
    schedule.add_argument("--json", **json_flag)

    link = sub.add_parser("link", help="Attach a pointer to a project")
    link.add_argument("slug")
    link.add_argument(
        "--kind", required=True,
        help="file|arrival|todo|goal|memory|conversation|url|sample|reference",
    )
    link.add_argument("--ref", required=True, help="The id or path it points at")
    link.add_argument("--profile", default=None)
    link.add_argument("--label", default=None)
    link.add_argument("--json", **json_flag)

    outputs = sub.add_parser("outputs", help="Declared outputs lifecycle")
    outputs.add_argument("slug")
    outputs.add_argument(
        "outputs_action", nargs="?", default="list",
        choices=["list", "add", "deliver", "accept"],
    )
    outputs.add_argument("title_or_id", nargs="?", default="")
    outputs.add_argument("--spec", default=None)
    outputs.add_argument("--optional", action="store_true")
    outputs.add_argument("--recurring", action="store_true")
    outputs.add_argument("--ref", default=None, help="Delivery pointer")
    outputs.add_argument("--note", default=None)
    outputs.add_argument(
        "--task", default=None,
        help="Card that produced it (default: $HERMES_KANBAN_TASK)",
    )
    outputs.add_argument(
        "--run", default=None,
        help="Run id it belongs to (default: the card's run)",
    )
    outputs.add_argument(
        "--force", action="store_true",
        help="deliver: record it even if the same file and note were "
        "already delivered",
    )
    outputs.add_argument("--json", **json_flag)

    contacts = sub.add_parser("contacts", help="People the work involves")
    contacts.add_argument("slug")
    contacts.add_argument(
        "contacts_action", nargs="?", default="list", choices=["list", "add"]
    )
    contacts.add_argument("name", nargs="?", default="")
    contacts.add_argument("--role", default=None)
    contacts.add_argument("--platform", default=None)
    contacts.add_argument("--address", default=None)
    contacts.add_argument("--json", **json_flag)

    tools = sub.add_parser(
        "tools", help="Toolsets/skills narrowing (never a grant)"
    )
    tools.add_argument("slug")
    tools.add_argument(
        "tools_action", nargs="?", default="show", choices=["show", "set"]
    )
    tools.add_argument("--toolsets", default=None, help="Comma-separated names")
    tools.add_argument("--skills", default=None, help="Comma-separated names")
    tools.add_argument("--json", **json_flag)

    members = sub.add_parser("members", help="Participants: people + profiles")
    members.add_argument("slug")
    members.add_argument("--add", default=None, help="User id to add")
    members.add_argument(
        "--role", default="member", choices=["lead", "member", "viewer"]
    )
    members.add_argument("--json", **json_flag)

    cards = sub.add_parser("cards", help="The project's board")
    cards.add_argument("slug")
    cards.add_argument("--status", default="")
    cards.add_argument("--json", **json_flag)

    card = sub.add_parser("card", help="Card actions")
    card.add_argument("card_action", choices=["add"])
    card.add_argument("slug")
    card.add_argument("title")
    card.add_argument("--assignee", default=None)
    card.add_argument(
        "--from-todo", default=None,
        help="Promote this to-do into the card (§10)",
    )
    card.add_argument("--json", **json_flag)

    propose = sub.add_parser(
        "propose-send",
        help="Propose an outgoing email/WhatsApp from this card; a person "
        "approves before it is sent",
    )
    propose.add_argument(
        "--channel", default="", choices=["", "email", "whatsapp"],
        help="Required, except in a project started from a to-do (defaults "
        "to the source message's channel)",
    )
    propose.add_argument(
        "--to", default="",
        help="Recipient address or number (default in a project started "
        "from a to-do: the source message's sender)",
    )
    propose.add_argument(
        "--account", default="",
        help="Account it leaves from (email account id/address, WhatsApp "
        "bridge); default in a project started from a to-do: the account "
        "the message came in on",
    )
    propose.add_argument("--subject", default=None, help="Email subject")
    body_src = propose.add_mutually_exclusive_group(required=True)
    body_src.add_argument("--body", default=None)
    body_src.add_argument("--body-file", default=None, help="File path or '-'")
    propose.add_argument(
        "--attach", default=None,
        help="A file in the card's workspace to attach (e.g. the invoice PDF)",
    )
    propose.add_argument(
        "--task", default=None, help="Card (default: $HERMES_KANBAN_TASK)"
    )
    propose.add_argument("--json", **json_flag)

    playbook = sub.add_parser("playbook", help="The plan (prose + step DAG)")
    playbook.add_argument("slug")
    playbook.add_argument(
        "playbook_action", nargs="?", default="show",
        choices=["show", "save", "activate", "toolsets", "draft"],
    )
    playbook.add_argument("file_or_rev", nargs="?", default="")
    playbook.add_argument(
        "extra", nargs="*", default=[],
        help="draft: patch-step <key> <json>, remove-step <key>, set <json>",
    )
    playbook.add_argument("--note", default=None)
    playbook.add_argument(
        "--after", default=None, help="draft patch-step: add a new step after KEY"
    )
    playbook.add_argument(
        "--from-rev", type=int, default=None,
        help="draft set: start a new draft from this revision (default: active)",
    )
    playbook.add_argument(
        "--expected-version", type=int, default=None,
        help="draft: refuse the write if the draft changed since this version",
    )
    playbook.add_argument("--json", **json_flag)

    guidance = sub.add_parser("guidance", help="Standing instructions (§5)")
    guidance.add_argument("slug")
    guidance.add_argument(
        "guidance_action", nargs="?", default="list",
        choices=["list", "add", "retire", "activate"],
    )
    guidance.add_argument("body_or_id", nargs="?", default="")
    guidance.add_argument(
        "--kind", default="directive", choices=["directive", "feedback"]
    )
    guidance.add_argument("--json", **json_flag)

    run = sub.add_parser(
        "run",
        help="Start a run now (what the cron job calls)",
        description=(
            "--dry-run prints the cards the run would create and the "
            "compiled guidance block, without opening anything."
        ),
    )
    run.add_argument("slug")
    run.add_argument(
        "--trigger", default="manual",
        choices=["schedule", "manual", "event", "review"],
    )
    run.add_argument("--playbook-rev", type=int, default=None)
    run.add_argument(
        "--from-draft", action="store_true",
        help="save your working draft as a revision, make it active and run it",
    )
    run.add_argument(
        "--activate", action="store_true",
        help="make --playbook-rev active and run it",
    )
    run.add_argument("--note", default=None, help="why this run (shown on it)")
    run.add_argument("--dry-run", action="store_true")
    run.add_argument("--json", **json_flag)

    runs = sub.add_parser("runs", help="The run record")
    runs.add_argument("slug")
    runs.add_argument("--limit", type=int, default=10)
    runs.add_argument("--json", **json_flag)

    score = sub.add_parser(
        "score",
        help="Score a run 1–5 (human-only, editable, §8.1)",
    )
    score.add_argument("slug")
    score.add_argument("run_no", type=int)
    score.add_argument("score", type=int, choices=range(1, 6), metavar="1-5")
    score.add_argument("--note", default=None, help="Why that score")
    score.add_argument("--json", **json_flag)

    retro = sub.add_parser("retro", help="A run's retrospective")
    retro.add_argument("slug")
    retro.add_argument("run_no", type=int)
    retro.add_argument(
        "--write", action="store_true", help="Read the retro from stdin"
    )
    retro.add_argument(
        "--propose", action="append", default=[],
        metavar="KIND=BODY",
        help=(
            "A concrete proposal (repeatable, max 3 — §8.1): kind is "
            "playbook, directive or skill; it lands inactive (§8.2)"
        ),
    )
    retro.add_argument("--json", **json_flag)

    summarise = sub.add_parser(
        "summarise",
        help="Write the rolling 'where this stands' summary (stdin)",
    )
    summarise.add_argument("slug")
    summarise.add_argument("--json", **json_flag)

    doctor = sub.add_parser(
        "doctor", help="Diagnosable breaks (broken schedules, stalls)"
    )
    doctor.add_argument("--slug", default=None)
    doctor.add_argument("--json", **json_flag)

    archive = sub.add_parser(
        "archive",
        help="Shelve a project — reversible, keeps the record, stops it "
             "running (§13)",
    )
    archive.add_argument("slug")
    archive.add_argument(
        "--reason", default=None, help="Why it is being shelved (recorded)"
    )
    archive.add_argument("--json", **json_flag)

    restore = sub.add_parser(
        "restore", help="Bring an archived project back (lands in 'paused')"
    )
    restore.add_argument("slug")
    restore.add_argument("--json", **json_flag)

    duplicate = sub.add_parser(
        "duplicate",
        help="Start a new project with this one's playbook, guidance, outputs "
             "and members — no runs, cards, chat or input files",
    )
    duplicate.add_argument("slug")
    duplicate.add_argument(
        "--name", default=None, help="Name for the copy (default: '<name> (copy)')"
    )
    duplicate.add_argument("--json", **json_flag)

    template = sub.add_parser(
        "template",
        help="Project templates: list, show, save a project as one, use one "
             "to start a project, archive/restore, share with other agents",
    )
    template.add_argument(
        "template_action",
        choices=["list", "show", "save", "use", "archive", "restore", "share"],
    )
    template.add_argument(
        "ref", nargs="?", default="",
        help="Template slug (for save: the project slug to save)",
    )
    template.add_argument("--name", default=None, help="save/use: the new name")
    template.add_argument(
        "--profile", default=None,
        help="list: one agent's templates; save: the owning agent; "
             "use: the agent that hosts the new project",
    )
    template.add_argument(
        "--set", action="append", default=[], metavar="FIELD=VALUE",
        help="use: fill a {field} in the brief (repeatable)",
    )
    template.add_argument(
        "--input", action="append", default=[], metavar="TITLE",
        help="save: a file to ask for each time (repeatable)",
    )
    template.add_argument(
        "--with", dest="with_profile", action="append", default=[],
        metavar="PROFILE", help="share: an agent to share with (repeatable; "
                                "replaces the list)",
    )
    template.add_argument("--archived", action="store_true",
                          help="list: include archived templates")
    template.add_argument("--json", **json_flag)

    delete = sub.add_parser(
        "delete",
        help="Hard delete — only for the genuinely empty mistake "
             "(needs --as-human and --confirm <slug>)",
    )
    delete.add_argument("slug")
    delete.add_argument(
        "--confirm", required=True, help="Must equal the project slug"
    )
    delete.add_argument("--json", **json_flag)

    parser.set_defaults(func=projects_cli_command)


__all__ = ["projects_cli_command", "register_projects_subparser"]
