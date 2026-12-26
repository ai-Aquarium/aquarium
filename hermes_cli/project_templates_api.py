"""Project templates over HTTP (``/api/registry/project-templates``).

Who may do what:

* **Use** a template (list it, read it, start a project from it): anyone
  enrolled in one of the agents it belongs to or is shared with, and the
  box owners/admins.
* **Manage** it (create, save a project as one, edit, share, archive):
  the agent's owners and admins only — the box-wide ``owner``/``admin``
  roles. A project lead or member cannot publish a template.

A template the caller may not use is a 404, like a project they may not
read.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request

from hermes_cli import project_templates, projects_api, projects_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/registry/project-templates")


def _known_profiles() -> set[str]:
    return {p.name for p in projects_api._profile_homes()}  # noqa: SLF001


def _profile_name(raw: Any, *, what: str = "profile") -> str:
    from hermes_cli.profiles import normalize_profile_name

    try:
        name = normalize_profile_name(str(raw or ""))
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{what} must not be empty")
    if name not in _known_profiles():
        raise HTTPException(status_code=422, detail=f"unknown agent profile: {name}")
    return name


async def _require_template_admin(request: Request):
    """The manage gate: box owner/admin, always the acting principal."""
    principal = await projects_api._principal_write(request)  # noqa: SLF001
    if not projects_api._instance_admin(principal):  # noqa: SLF001
        raise HTTPException(
            status_code=403,
            detail="only the agent's owners and admins manage its templates",
        )
    return principal


async def _visible_profiles(principal) -> Optional[set[str]]:
    """``None`` = every profile (admin); else the caller's enrolled ones."""
    if projects_api._instance_admin(principal):  # noqa: SLF001
        return None
    return await projects_api._enrolled_profiles(principal.user_id)  # noqa: SLF001


def _visible(template: dict, profiles: Optional[set[str]]) -> bool:
    return profiles is None or bool(profiles & set(template.get("profiles") or []))


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        body = {}
    return body if isinstance(body, dict) else {}


def _get_sync(ref: str) -> Optional[dict]:
    with projects_db.connect_closing() as conn:
        if ref in project_templates.BUILTIN_TEMPLATE_SLUGS:
            known = sorted(_known_profiles())
            owner = "default" if "default" in known else (known[0] if known else "default")
            shared = [p for p in known if p != owner]
            project_templates.ensure_builtin_templates(
                conn, owner_profile=owner, shared_profiles=shared, slugs=[ref]
            )
        return project_templates.get_template(conn, ref)


async def _require_visible(request: Request, ref: str):
    principal = await projects_api._principal_read(request)  # noqa: SLF001
    template = await asyncio.to_thread(_get_sync, ref)
    profiles = await _visible_profiles(principal)
    if template is None or not _visible(template, profiles):
        raise HTTPException(status_code=404, detail="template not found")
    return template, principal, profiles


def _can_manage(principal) -> bool:
    return projects_api._instance_admin(principal)  # noqa: SLF001


@router.get("")
async def list_templates_route(request: Request) -> dict[str, Any]:
    """Templates the caller may use; ``?agent=`` narrows to one agent profile
    (not ``?profile=``, which a profile-bound client adds to every call),
    ``?archived=true`` adds archived ones (managers only)."""
    principal = await projects_api._principal_read(request)  # noqa: SLF001
    profile = (request.query_params.get("agent") or "").strip() or None
    if profile:
        from hermes_cli.profiles import normalize_profile_name

        profile = normalize_profile_name(profile)
    archived = request.query_params.get("archived") in ("1", "true", "yes")
    manage = _can_manage(principal)
    profiles = await _visible_profiles(principal)

    def _sync() -> list[dict]:
        with projects_db.connect_closing() as conn:
            return project_templates.list_templates(
                conn, profile=profile, include_archived=archived and manage
            )

    items = [t for t in await asyncio.to_thread(_sync) if _visible(t, profiles)]
    return {
        "items": items,
        "builtins": project_templates.list_builtin_templates(),
        "can_manage": manage,
    }


@router.get("/{ref}")
async def get_template_route(request: Request) -> dict[str, Any]:
    """One template: its method, versions, and the projects started from it
    that the caller can see."""
    template, principal, profiles = await _require_visible(
        request, request.path_params["ref"]
    )
    manage = _can_manage(principal)
    if template["archived"] and not manage:
        raise HTTPException(status_code=404, detail="template not found")

    def _sync() -> dict:
        with projects_db.connect_closing() as conn:
            revs = project_templates.list_revs(conn, template["id"])
            started = project_templates.projects_started_from(conn, template["id"])
            visible = []
            for p in started:
                if manage or p["owner_user_id"] == principal.user_id:
                    visible.append(p)
                    continue
                project = projects_db.get_project(conn, p["id"])
                role = projects_api._member_role_sync(  # noqa: SLF001
                    conn, p["id"], principal.user_id
                )
                pprofiles = projects_db.get_project_profiles(conn, p["id"])
                if projects_api._can_read(  # noqa: SLF001
                    project, role, principal, profiles or set(), pprofiles
                ):
                    visible.append(p)
        return {"revs": revs, "projects": [
            {k: v for k, v in p.items() if k != "owner_user_id"} for p in visible
        ]}

    extra = await asyncio.to_thread(_sync)
    return {**template, **extra, "can_manage": manage}


@router.post("")
async def create_template_route(request: Request) -> dict[str, Any]:
    """Create a template, blank (``method``) or from a project
    (``from_project``: its method, none of its record)."""
    principal = await _require_template_admin(request)
    body = await _body(request)
    name = body.get("name")
    owner = body.get("owner_profile")
    from_project = str(body.get("from_project") or "").strip()
    icon = body.get("icon")
    shared = body.get("shared_with") or []
    if not isinstance(shared, list):
        raise HTTPException(status_code=422, detail="shared_with must be a list")
    shared = [_profile_name(p) for p in shared]

    if from_project:
        project, _role, _profiles, _p = await projects_api._require_read_slug(  # noqa: SLF001
            request, from_project
        )
        owner_name = _profile_name(owner or project.host_profile or "default",
                                   what="owner_profile")

        def _from_project_sync() -> dict:
            with projects_db.connect_closing() as conn:
                tid = project_templates.template_from_project(
                    conn, project.id, created_by=principal.user_id,
                    name=name, owner_profile=owner_name,
                    inputs=body.get("inputs"), icon=icon,
                )
                if shared:
                    project_templates.set_shared_profiles(
                        conn, tid, shared, by=principal.user_id
                    )
                return project_templates.get_template(conn, tid)

        sync = _from_project_sync
    else:
        owner_name = _profile_name(owner, what="owner_profile")
        method = body.get("method")

        def _blank_sync() -> dict:
            with projects_db.connect_closing() as conn:
                tid = project_templates.create_template(
                    conn, name=name, owner_profile=owner_name, payload=method,
                    created_by=principal.user_id, icon=icon, shared_with=shared,
                )
                return project_templates.get_template(conn, tid)

        sync = _blank_sync
    try:
        template = await asyncio.to_thread(sync)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {**template, "created": True}


@router.patch("/{ref}")
async def patch_template_route(request: Request) -> dict[str, Any]:
    """Rename / re-icon in place; a changed ``method`` is a new version.
    Projects already started keep the version they started from."""
    principal = await _require_template_admin(request)
    ref = request.path_params["ref"]
    body = await _body(request)
    method = body.get("method")
    if method is not None and not isinstance(method, dict):
        raise HTTPException(status_code=422, detail="method must be an object")

    def _sync() -> tuple[Optional[dict], Optional[int]]:
        with projects_db.connect_closing() as conn:
            current = project_templates.get_template(conn, ref)
            if current is None:
                return None, None
            rev = project_templates.update_template(
                conn, current["id"], by=principal.user_id,
                name=body.get("name"), icon=body.get("icon"),
                method=method, note=(str(body.get("note") or "").strip() or None),
            )
            return project_templates.get_template(conn, current["id"]), rev

    try:
        template, rev = await asyncio.to_thread(_sync)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if template is None:
        raise HTTPException(status_code=404, detail="template not found")
    return {**template, "new_rev": rev}


async def _set_archived(request: Request, archived: bool) -> dict[str, Any]:
    ref = request.path_params["ref"]

    def _sync() -> Optional[dict]:
        with projects_db.connect_closing() as conn:
            current = project_templates.get_template(conn, ref)
            if current is None:
                return None
            project_templates.set_archived(conn, current["id"], archived)
            return project_templates.get_template(conn, current["id"])

    template = await asyncio.to_thread(_sync)
    if template is None:
        raise HTTPException(status_code=404, detail="template not found")
    return template


@router.post("/{ref}/archive")
async def archive_template_route(request: Request) -> dict[str, Any]:
    """Hide the template from the pickers; its projects are untouched."""
    await _require_template_admin(request)
    return await _set_archived(request, True)


@router.post("/{ref}/restore")
async def restore_template_route(request: Request) -> dict[str, Any]:
    await _require_template_admin(request)
    return await _set_archived(request, False)


@router.put("/{ref}/profiles")
async def share_template_route(request: Request) -> dict[str, Any]:
    """Replace the other agents the template is shared with."""
    principal = await _require_template_admin(request)
    ref = request.path_params["ref"]
    body = await _body(request)
    raw = body.get("profiles")
    if not isinstance(raw, list):
        raise HTTPException(status_code=422, detail="profiles must be a list")
    names = [_profile_name(p) for p in raw]

    def _sync() -> Optional[dict]:
        with projects_db.connect_closing() as conn:
            current = project_templates.get_template(conn, ref)
            if current is None:
                return None
            project_templates.set_shared_profiles(
                conn, current["id"], names, by=principal.user_id
            )
            return project_templates.get_template(conn, current["id"])

    template = await asyncio.to_thread(_sync)
    if template is None:
        raise HTTPException(status_code=404, detail="template not found")
    return template


@router.post("/{ref}/use")
async def use_template_route(request: Request) -> dict[str, Any]:
    """Start a new project from the template: its method, an empty record.

    Body: ``name`` (optional), ``host_profile`` (defaults to the owning
    agent; must be one the template is available to and, for a non-admin,
    one the caller is enrolled in) and ``values`` for the brief's fields.
    """
    principal = await projects_api._principal_write(request)  # noqa: SLF001
    ref = request.path_params["ref"]
    template = await asyncio.to_thread(_get_sync, ref)
    profiles = await _visible_profiles(principal)
    if template is None or not _visible(template, profiles):
        raise HTTPException(status_code=404, detail="template not found")
    if template["archived"]:
        raise HTTPException(
            status_code=409, detail="this template is archived; restore it first"
        )
    body = await _body(request)
    host = body.get("host_profile")
    host = _profile_name(host, what="host_profile") if host else template["owner_profile"]
    if host not in template["profiles"]:
        raise HTTPException(
            status_code=422, detail=f"this template is not available to {host}"
        )
    if profiles is not None and host not in profiles:
        raise HTTPException(status_code=403, detail=f"you cannot use {host}")
    values = body.get("values") or {}
    if not isinstance(values, dict):
        raise HTTPException(status_code=422, detail="values must be an object")
    name = str(body.get("name") or "").strip() or None

    def _sync() -> dict:
        with projects_db.connect_closing() as conn:
            pid = project_templates.use_template(
                conn, template["id"], owner_user_id=principal.user_id,
                name=name, host_profile=host, values=values,
            )
            fresh = projects_db.get_project(conn, pid)
            return projects_api._project_payload(  # noqa: SLF001
                fresh, extra={"created": True, "template": template["slug"]}
            )

    try:
        return await asyncio.to_thread(_sync)
    except project_templates.TemplateArchived as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
