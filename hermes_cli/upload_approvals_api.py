"""Upload approvals (``hermes_cli.upload_approvals``) over HTTP.

* ``POST /api/upload-approvals`` ``{surface, target, files: [{name, size}],
  no_approval_max_bytes?}`` — ask before uploading files over the
  no-approval limit (any signed-in person; an owner's or admin's own request
  is approved at once). ``no_approval_max_bytes`` is the BFF's effective
  limit (a legacy ``AGENT_HOME_UPLOAD_MAX_BYTES`` override); it can only lower
  the saved one.
* ``GET /api/upload-approvals/{id}`` — its status, for its requester or an
  owner/admin.
* ``POST /api/upload-approvals/{id}/decision`` ``{approve: bool}`` — owner or
  admin answers.
* ``POST /api/upload-approvals/{id}/consume`` ``{name, size, surface, target,
  key}`` — an upload route spends the approval for one file going to the
  approved destination, as the requester.
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from hermes_cli import upload_approvals as ua

_log = logging.getLogger(__name__)

PREFIX = "/api/upload-approvals"
router = APIRouter(prefix=PREFIX)


async def _principal(request: Request):
    from hermes_cli.web_server import _comms_resolve_principal

    return await _comms_resolve_principal(request, allow_as=False)


async def _body(request: Request):
    try:
        body = json.loads((await request.body()) or b"{}")
    except (ValueError, UnicodeDecodeError):
        return None
    return body if isinstance(body, dict) else None


def _error(exc: ua.UploadApprovalError) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)


def _limits() -> tuple[int, int]:
    from hermes_cli.web_server import _agent_home_upload_settings

    settings = _agent_home_upload_settings()
    return settings["max_bytes"], settings["approved_max_bytes"]


@router.post("")
async def create_upload_approval(request: Request):
    principal = await _principal(request)
    body = await _body(request)
    if body is None:
        return JSONResponse({"detail": "body must be a JSON object"}, status_code=400)
    no_approval_max, hard_max = _limits()
    lower = body.get("no_approval_max_bytes")
    if isinstance(lower, int) and not isinstance(lower, bool) and 0 < lower < no_approval_max:
        no_approval_max = lower
    try:
        row = ua.create(
            principal,
            surface=str(body.get("surface") or ""),
            target=body.get("target") if isinstance(body.get("target"), str) else None,
            files=body.get("files"),
            no_approval_max=no_approval_max,
            hard_max=hard_max,
        )
    except ua.UploadApprovalError as exc:
        return _error(exc)
    _log.info(
        "upload approval %s %s by %s: %d file(s), %d bytes",
        row.id, row.status, row.requester_user_id, len(row.files), row.total_bytes,
    )
    return row.public()


@router.get("/{approval_id}")
async def get_upload_approval(approval_id: str, request: Request):
    principal = await _principal(request)
    try:
        return ua.get(approval_id, principal).public()
    except ua.UploadApprovalError as exc:
        return _error(exc)


@router.post("/{approval_id}/decision")
async def decide_upload_approval(approval_id: str, request: Request):
    principal = await _principal(request)
    body = await _body(request)
    if body is None or not isinstance(body.get("approve"), bool):
        return JSONResponse({"detail": "send {\"approve\": true|false}"}, status_code=400)
    try:
        row = ua.decide(approval_id, principal, approve=body["approve"])
    except ua.UploadApprovalError as exc:
        return _error(exc)
    _log.info("upload approval %s %s by %s", row.id, row.status, row.decided_by)
    return row.public()


@router.post("/{approval_id}/consume")
async def consume_upload_approval(approval_id: str, request: Request):
    principal = await _principal(request)
    body = await _body(request)
    name = body.get("name") if body else None
    size = body.get("size") if body else None
    surface = body.get("surface") if body else None
    if (
        not isinstance(name, str)
        or not isinstance(size, int)
        or isinstance(size, bool)
        or not isinstance(surface, str)
    ):
        return JSONResponse({"detail": "send {\"name\", \"size\", \"surface\", \"target\"}"}, status_code=400)
    target = body.get("target") if isinstance(body.get("target"), str) else None
    key = body.get("key") if isinstance(body.get("key"), str) else None
    try:
        return ua.consume(
            approval_id, principal, name=name, size=size, surface=surface, target=target, key=key,
        ).public()
    except ua.UploadApprovalError as exc:
        return _error(exc)
