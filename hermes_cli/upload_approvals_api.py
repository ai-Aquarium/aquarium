"""Upload approvals (``hermes_cli.upload_approvals``) over HTTP.

* ``POST /api/upload-approvals`` ``{surface, target, files: [{name, size}]}``
  — ask before uploading files over the no-approval limit (any signed-in
  person; an owner's or admin's own request is approved at once).
* ``GET /api/upload-approvals/{id}`` — its status, for its requester or an
  owner/admin.
* ``POST /api/upload-approvals/{id}/decision`` ``{approve: bool}`` — owner or
  admin answers.
* ``POST /api/upload-approvals/{id}/consume`` ``{name, size, key}`` — an
  upload route spends the approval for one file, as the requester.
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
    if not isinstance(name, str) or not isinstance(size, int) or isinstance(size, bool):
        return JSONResponse({"detail": "send {\"name\", \"size\"}"}, status_code=400)
    key = body.get("key") if isinstance(body.get("key"), str) else None
    try:
        return ua.consume(approval_id, principal, name=name, size=size, key=key).public()
    except ua.UploadApprovalError as exc:
        return _error(exc)
