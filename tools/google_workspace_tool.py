"""Google APIs on the signed-in person's own connected Google accounts.

The agent-side half of Settings -> Connected accounts (Google). The OAuth
tokens stay in the credential store and in this process: the tool refreshes
them, sends the request and returns the result, so the agent's terminal never
sees a token, ``DATABASE_URL`` or the service-role key. It only ever acts for
the person the tool call is bound to, and only on the ``google-oauth2``
entries that person owns (the box owner included: never someone else's).

``request`` is any Gmail / Calendar / Drive / Sheets / Docs / People
REST call; ``download`` saves a response (a Drive file, an export, a Gmail
attachment) to a local file and ``upload`` sends a local file to Drive, both
inside the person's own folder. Deleting anything or changing who a Drive
file is shared with needs the person's approval in the chat first.

Service-gated: it only appears once the box has a Google OAuth client
(Get ready -> Google, step A).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import re
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from tools.registry import registry

PROVIDER = "google"
KIND = "google-oauth2"
ACTIONS = ("list_accounts", "request", "download", "upload")
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
#: Google API hosts the tool calls with a person's token. The OAuth token
#: endpoints are not here, and nothing else ever gets the Authorization header.
API_HOSTS = frozenset({
    "www.googleapis.com",
    "gmail.googleapis.com",
    "calendar-json.googleapis.com",
    "drive.googleapis.com",
    "sheets.googleapis.com",
    "docs.googleapis.com",
    "slides.googleapis.com",
    "people.googleapis.com",
    "forms.googleapis.com",
})
#: Redirect targets a download may follow, without the Authorization header.
REDIRECT_SUFFIXES = (".googleusercontent.com", ".googleapis.com")
GMAIL_ATTACHMENT = re.compile(r"/gmail/v1/users/[^/]+/messages/[^/]+/attachments/[^/]+$")
BLOCKED_PATH_PREFIXES = ("/oauth2", "/identitytoolkit", "/upload/oauth2")
MAX_RESPONSE_CHARS = 60000
MAX_TRANSFER_BYTES = 200 * 1024 * 1024
CHUNK = 1024 * 1024
HTTP_TIMEOUT = 60.0
#: Seconds a refreshed access token is reused (Google issues 3600).
TOKEN_TTL = 50 * 60
#: Google-native files have no bytes of their own; download exports them.
NATIVE_EXPORTS = {
    "application/vnd.google-apps.document": ("application/pdf", ".pdf"),
    "application/vnd.google-apps.spreadsheet": ("text/csv", ".csv"),
    "application/vnd.google-apps.presentation": ("application/pdf", ".pdf"),
    "application/vnd.google-apps.drawing": ("image/png", ".png"),
}

SCHEMA = {
    "name": "google_workspace",
    "description": (
        "Call Google APIs (Gmail, Calendar, Drive, Sheets, Docs, People) "
        "on the signed-in person's own Google accounts connected under Settings -> "
        "Connected accounts. The token is applied for you: never look for Google "
        "tokens in files, the database or the environment. Actions: list_accounts; "
        "request (one REST call: method + url such as "
        "'https://gmail.googleapis.com/gmail/v1/users/me/messages', or a path like "
        "'drive/v3/files' or 'calendar/v3/users/me/calendarList', with params and "
        "a JSON body; returns the JSON); download (save a response to a local "
        "file: file_id downloads a Drive file, exporting Docs/Sheets/Slides, or "
        "give url for any other GET; Gmail attachments are decoded); upload (send a local "
        "file to Drive, or replace a file's content with file_id). Files must be "
        "in the person's own folder. Deleting and changing Drive sharing ask the "
        "person to approve first; confirm before sending email."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(ACTIONS)},
            "account": {
                "type": "string",
                "description": "Google account email; optional when the person has exactly one.",
            },
            "method": {"type": "string", "enum": list(METHODS), "description": "request: default GET."},
            "url": {
                "type": "string",
                "description": "request/download: Google API URL or path (e.g. 'drive/v3/files/ID/copy').",
            },
            "params": {"type": "object", "description": "request/download: query parameters."},
            "body": {"type": "object", "description": "request: JSON body."},
            "file_id": {"type": "string", "description": "download: Drive file id; upload: file to replace."},
            "export_mime": {
                "type": "string",
                "description": "download: export type for a Google Doc/Sheet/Slide (default pdf/csv/pdf).",
            },
            "path": {
                "type": "string",
                "description": "download: file to write; upload: file to send. Relative paths start in your own folder.",
            },
            "name": {"type": "string", "description": "upload: Drive file name (default: the local name)."},
            "parent": {"type": "string", "description": "upload: Drive folder id."},
            "mime_type": {"type": "string", "description": "upload: content type (guessed when omitted)."},
        },
        "required": ["action"],
    },
}


class GoogleToolError(Exception):
    pass


def check_google_requirements() -> bool:
    try:
        from hermes_cli.google_oauth import resolve_google_client

        return resolve_google_client() is not None
    except Exception:  # noqa: BLE001 - no client, no tool
        return False


def _result(**data: Any) -> str:
    return json.dumps({"success": True, **data}, ensure_ascii=False, default=str)


def _error(message: str) -> str:
    return json.dumps({"success": False, "error": message}, ensure_ascii=False)


async def _principal():
    from hermes_cli.access import Principal, normalize_role
    from tools.access_policy import current_principal_binding

    user_id, role, trusted_local = current_principal_binding()
    if user_id:
        return Principal(user_id=user_id, display=user_id, role=normalize_role(role))
    if trusted_local:
        # The local CLI is run by the box owner; it acts on the owner's accounts.
        from hermes_cli.credential_store import default_credential_store

        store = default_credential_store()
        if store.backend != "supabase":
            return Principal(user_id="owner", display="owner", role="owner")
        from hermes_cli.access import PrincipalStore

        owner = await PrincipalStore(store._store).get_owner()
        if owner is not None:
            return owner
    raise GoogleToolError("no signed-in person is bound to this request")


async def own_accounts(principal: Any) -> list:
    """The caller's OWN Google accounts — never another person's, owner included."""
    from hermes_cli.credential_store import default_credential_store

    entries = await default_credential_store().list(principal)
    return [
        e for e in entries
        if e.provider == PROVIDER and e.kind == KIND and e.owner_user_id == principal.user_id
    ]


def _pick(entries: list, account: Optional[str]):
    if not entries:
        raise GoogleToolError(
            "no Google account is connected; connect one in Settings -> Connected accounts"
        )
    if account:
        wanted = account.strip().lower()
        for entry in entries:
            if entry.name.lower() == wanted:
                return entry
        raise GoogleToolError(
            "no connected Google account with that address; yours are "
            + ", ".join(e.name for e in entries)
        )
    if len(entries) > 1:
        raise GoogleToolError(
            "several Google accounts are connected; pass account= one of "
            + ", ".join(e.name for e in entries)
        )
    return entries[0]


# ---------------------------------------------------------------- tokens

_tokens: Dict[Tuple[str, str, str], Tuple[str, float]] = {}


def _token_key(entry: Any, refresh: Optional[str] = None) -> Tuple[str, str, str]:
    # Keyed on the refresh token too, so a reconnected account never reuses the old grant.
    if refresh is None:
        refresh = str(entry.payload.get("refresh_token") or "")
    return (entry.owner_user_id, entry.name, hashlib.sha256(refresh.encode()).hexdigest())


def _forget_token(entry: Any) -> None:
    _tokens.pop(_token_key(entry), None)


async def _access_token(entry: Any) -> str:
    """A live access token for *entry*, refreshed and written back as needed."""
    key = _token_key(entry)
    cached = _tokens.get(key)
    if cached and cached[1] > time.time():
        return cached[0]
    from hermes_cli.credential_store import default_credential_store
    from hermes_cli.google_oauth import GoogleOAuthError, refresh_access_token

    payload = entry.payload
    old_refresh = str(payload.get("refresh_token") or "")
    if not old_refresh:
        raise GoogleToolError(
            f"'{entry.name}' has no refresh token; reconnect it in Settings -> Connected accounts"
        )
    try:
        doc = await asyncio.to_thread(
            refresh_access_token,
            client_id=str(payload.get("client_id") or ""),
            client_secret=str(payload.get("client_secret") or ""),
            refresh_token=old_refresh,
        )
    except GoogleOAuthError as exc:
        raise GoogleToolError(
            f"Google refused to refresh '{entry.name}' ({exc}); reconnect it in "
            "Settings -> Connected accounts"
        ) from None
    token = str(doc.get("access_token") or "")
    if not token:
        raise GoogleToolError(f"Google returned no access token for '{entry.name}'")
    fragment = {"token": token}
    if doc.get("refresh_token"):
        fragment["refresh_token"] = doc["refresh_token"]
    try:
        await default_credential_store().update_tokens(
            PROVIDER,
            entry.name,
            owner_user_id=entry.owner_user_id,
            old_refresh_token=old_refresh,
            payload_fragment=fragment,
        )
    except Exception:  # noqa: BLE001 - the in-memory token still works
        pass
    ttl = min(TOKEN_TTL, max(60, int(doc.get("expires_in") or 3600) - 300))
    _tokens[key] = (token, time.time() + ttl)
    if doc.get("refresh_token"):
        _tokens[_token_key(entry, str(doc["refresh_token"]))] = _tokens[key]
    return token


# ---------------------------------------------------------------- HTTP


def api_url(raw: Any, params: Any = None) -> str:
    """The full https URL for *raw* (URL or path), or GoogleToolError."""
    text = str(raw or "").strip()
    if not text:
        raise GoogleToolError("url is required")
    if "://" not in text:
        text = "https://www.googleapis.com/" + text.lstrip("/")
    parts = urllib.parse.urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in API_HOSTS or parts.username or parts.password:
        raise GoogleToolError("url must be a Google API address (https://*.googleapis.com/...)")
    if parts.port not in (None, 443):
        raise GoogleToolError("url must use the default https port")
    path = urllib.parse.unquote(parts.path or "/")
    if ".." in path.split("/") or path.lower().startswith(BLOCKED_PATH_PREFIXES):
        raise GoogleToolError("that Google endpoint is not available")
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    if params is not None:
        if not isinstance(params, Mapping):
            raise GoogleToolError("params must be an object")
        for k, v in params.items():
            values = v if isinstance(v, list) else [v]
            for item in values:
                if isinstance(item, bool):
                    item = "true" if item else "false"
                query.append((str(k), str(item)))
    if any(k.lower() in ("access_token", "key") for k, _ in query):
        raise GoogleToolError("the token is added for you; do not pass access_token or key")
    return urllib.parse.urlunsplit(
        ("https", host, parts.path or "/", urllib.parse.urlencode(query), "")
    )


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # noqa: ANN002, ANN003
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _open(req: urllib.request.Request):
    return _opener.open(req, timeout=HTTP_TIMEOUT)


def _http(method: str, url: str, token: str, *, data: Optional[bytes] = None,
          headers: Optional[Dict[str, str]] = None, follow: bool = False):
    """``(status, headers, response)``; the caller reads and closes response.

    Redirects are followed only when *follow*, only to Google hosts, and
    without the Authorization header once the host is not a Google API host.
    """
    hdrs = {"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"}
    hdrs.update(headers or {})
    for _hop in range(5):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            resp = _open(req)
            return resp.status, resp.headers, resp
        except urllib.error.HTTPError as exc:
            if follow and exc.code in (301, 302, 303, 307, 308) and exc.headers.get("Location"):
                target = urllib.parse.urljoin(url, exc.headers["Location"])
                host = (urllib.parse.urlsplit(target).hostname or "").lower()
                if not target.startswith("https://") or not host.endswith(REDIRECT_SUFFIXES):
                    raise GoogleToolError("Google redirected the download somewhere unexpected") from None
                if host not in API_HOSTS:
                    hdrs.pop("Authorization", None)
                url, method, data = target, "GET", None
                continue
            return exc.code, exc.headers, exc
    raise GoogleToolError("too many redirects")


def _read_capped(resp: Any, limit: int) -> bytes:
    data = resp.read(limit + 1)
    resp.close()
    return data


def _decode_body(raw: bytes, content_type: str) -> Tuple[Any, bool]:
    text = raw.decode("utf-8", errors="replace")
    truncated = len(text) > MAX_RESPONSE_CHARS
    if "json" in (content_type or "") and not truncated:
        try:
            return json.loads(text), False
        except ValueError:
            pass
    return text[:MAX_RESPONSE_CHARS], truncated


def _google_error(status: int, raw: bytes) -> str:
    try:
        err = json.loads(raw.decode("utf-8", errors="replace")).get("error")
        message = err.get("message") if isinstance(err, dict) else err
    except (ValueError, AttributeError):
        message = raw.decode("utf-8", errors="replace")[:500]
    return f"Google API error {status}: {message or 'no detail'}"


async def _call(entry: Any, method: str, url: str, **kw: Any):
    """``_http`` with this account's token, retrying once on a stale token."""
    for attempt in (0, 1):
        token = await _access_token(entry)
        status, headers, resp = await asyncio.to_thread(_http, method, url, token, **kw)
        if status != 401 or attempt:
            return status, headers, resp
        resp.close()
        _forget_token(entry)
    raise AssertionError("unreachable")


# ---------------------------------------------------------------- approval


def needs_approval(method: str, url: str, body: Any = None) -> bool:
    """Deleting, trashing, clearing a calendar and Drive sharing changes."""
    path = urllib.parse.urlsplit(url).path.rstrip("/")
    if method == "DELETE":
        return True
    if isinstance(body, Mapping) and body.get("trashed") is True:
        return True
    if "/drive/" in path and ("/permissions" in path or path.endswith("/trash")):
        return True
    if "/gmail/" in path and (path.endswith("/batchDelete") or path.endswith("/trash")):
        return True
    if "/calendar/" in path and path.endswith("/clear"):
        return True
    return False


def _approve(entry: Any, method: str, url: str, body: Any) -> Optional[str]:
    try:
        from tools.approval import request_elicitation_consent_detailed

        shown = json.dumps(body, ensure_ascii=False)[:1000] if body else ""
        decision, reason = request_elicitation_consent_detailed(
            f"Google account '{entry.name}': {method} {url}" + (f"\n{shown}" if shown else ""),
            f"The agent wants to change '{entry.name}' on Google (delete or sharing).",
            surface="google-workspace",
        )
    except Exception:  # noqa: BLE001 - fail closed
        decision, reason = "error", "error"
    if decision == "accept":
        return None
    return (
        f"The change on '{entry.name}' was not approved ({reason}), so it was not made. "
        "Ask the person before trying again."
    )


# ---------------------------------------------------------------- files


def _local_path(raw: Any) -> Path:
    from tools.access_policy import check_file_access, current_files_root

    text = str(raw or "").strip()
    if not text:
        raise GoogleToolError("path is required")
    path = Path(os.path.expanduser(text))
    if not path.is_absolute():
        root = current_files_root()
        if root is None:
            from hermes_constants import get_hermes_home

            root = Path(get_hermes_home()) / "workspaces"
        path = root / path
    path = Path(os.path.realpath(path))
    err = check_file_access(path)
    if err:
        raise GoogleToolError(err)
    return path


def _write_target(raw: Any) -> Path:
    from agent.file_safety import is_write_denied
    from tools.access_policy import current_principal_binding, denied_tools

    user_id, role, trusted_local = current_principal_binding()
    if "write_file" in denied_tools(user_id, role, trusted_local=trusted_local):
        raise GoogleToolError("your role may not save files here; ask the owner for access")
    path = _local_path(raw)
    if is_write_denied(str(path)):
        raise GoogleToolError(f"writing to {path} is not allowed")
    if path.is_dir():
        raise GoogleToolError(f"{path} is a folder; give a file name")
    return path


def _free_name(path: Path) -> Path:
    """*path*, or ``name (n).ext`` when a file of that name already exists."""
    n = 1
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        n += 1
    return candidate


def _read_source(raw: Any) -> Path:
    from agent.file_safety import get_read_block_error

    path = _local_path(raw)
    blocked = get_read_block_error(str(path))
    if blocked:
        raise GoogleToolError(blocked)
    if not path.is_file():
        raise GoogleToolError(f"file not found: {path}")
    size = path.stat().st_size
    if size > MAX_TRANSFER_BYTES:
        raise GoogleToolError(f"file is larger than {MAX_TRANSFER_BYTES // (1024 * 1024)} MB")
    return path


def _content_length(resp: Any) -> Optional[int]:
    headers = getattr(resp, "headers", None)
    if headers is None or headers.get("Content-Encoding"):
        return None
    try:
        return int(headers.get("Content-Length"))
    except (TypeError, ValueError):
        return None


def _save_stream(resp: Any, dest: Path) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.part")
    total = 0
    try:
        with open(tmp, "wb") as fh:
            while True:
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_TRANSFER_BYTES:
                    raise GoogleToolError(
                        f"download is larger than {MAX_TRANSFER_BYTES // (1024 * 1024)} MB"
                    )
                fh.write(chunk)
        expected = _content_length(resp)
        if expected is not None and total != expected:
            raise GoogleToolError(
                f"the download stopped early ({total} of {expected} bytes); try again"
            )
        os.replace(tmp, dest)
    finally:
        resp.close()
        if tmp.exists():
            tmp.unlink()
    return total


def _save_attachment(resp: Any, dest: Path) -> int:
    """Gmail returns attachments as JSON with base64url ``data``; save the bytes."""
    raw = _read_capped(resp, MAX_TRANSFER_BYTES * 4 // 3 + 4096)
    try:
        encoded = str(json.loads(raw.decode()).get("data") or "")
        data = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except (ValueError, AttributeError, binascii.Error):
        raise GoogleToolError("Gmail returned an attachment that could not be decoded") from None
    if len(data) > MAX_TRANSFER_BYTES:
        raise GoogleToolError(f"download is larger than {MAX_TRANSFER_BYTES // (1024 * 1024)} MB")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex[:8]}.part")
    tmp.write_bytes(data)
    os.replace(tmp, dest)
    return len(data)


# ---------------------------------------------------------------- actions


async def _request(entry: Any, args: Mapping[str, Any]) -> Dict[str, Any]:
    method = str(args.get("method") or "GET").upper()
    if method not in METHODS:
        raise GoogleToolError(f"method must be one of {', '.join(METHODS)}")
    url = api_url(args.get("url"), args.get("params"))
    body = args.get("body")
    if body is not None and not isinstance(body, (Mapping, list)):
        raise GoogleToolError("body must be a JSON object")
    if "/upload/" in urllib.parse.urlsplit(url).path:
        raise GoogleToolError("use action=upload to send a file")
    if needs_approval(method, url, body):
        refusal = await asyncio.to_thread(_approve, entry, method, url, body)
        if refusal:
            raise GoogleToolError(refusal)
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    status, resp_headers, resp = await _call(entry, method, url, data=data, headers=headers)
    raw = await asyncio.to_thread(_read_capped, resp, MAX_RESPONSE_CHARS * 4)
    if status >= 400:
        message = _google_error(status, raw)
        if status == 403 and urllib.parse.urlsplit(url).hostname == "gmail.googleapis.com" and (
            "has not been used" in message or "is disabled" in message
        ):
            message += (
                " For mail, use the email_mailbox tool with mailbox="
                f"'{entry.name}' (search, read, draft, send, reply): it reaches "
                "Gmail over IMAP/SMTP and does not need the Gmail API."
            )
        raise GoogleToolError(message)
    response, truncated = _decode_body(raw, resp_headers.get("Content-Type", ""))
    out: Dict[str, Any] = {"status": status, "response": response}
    if truncated:
        out["truncated"] = True
        out["hint"] = "the response was cut; narrow it with fields=/maxResults or use action=download"
    return out


async def _download(entry: Any, args: Mapping[str, Any]) -> Dict[str, Any]:
    file_id = str(args.get("file_id") or "").strip()
    meta: Dict[str, Any] = {}
    if file_id:
        quoted = urllib.parse.quote(file_id, safe="")
        meta_url = api_url(
            f"drive/v3/files/{quoted}",
            {"fields": "id,name,mimeType,size", "supportsAllDrives": "true"},
        )
        status, _h, resp = await _call(entry, "GET", meta_url)
        raw = await asyncio.to_thread(_read_capped, resp, 65536)
        if status >= 400:
            raise GoogleToolError(_google_error(status, raw))
        meta = json.loads(raw.decode())
        mime = str(meta.get("mimeType") or "")
        if mime in NATIVE_EXPORTS:
            export_mime = str(args.get("export_mime") or NATIVE_EXPORTS[mime][0])
            url = api_url(f"drive/v3/files/{quoted}/export", {"mimeType": export_mime})
        elif mime.startswith("application/vnd.google-apps."):
            raise GoogleToolError(f"a {mime} cannot be downloaded; pass export_mime=")
        else:
            url = api_url(f"drive/v3/files/{quoted}", {"alt": "media", "supportsAllDrives": "true"})
    else:
        url = api_url(args.get("url"), args.get("params"))
    raw_path = args.get("path")
    if not raw_path:
        name = str(meta.get("name") or file_id or "download").replace("/", "_")
        if file_id and str(meta.get("mimeType")) in NATIVE_EXPORTS and not Path(name).suffix:
            name += NATIVE_EXPORTS[str(meta["mimeType"])][1]
        dest = _free_name(_write_target(name))
    else:
        dest = _write_target(raw_path)
    status, _h, resp = await _call(entry, "GET", url, follow=True)
    if status >= 400:
        raw = await asyncio.to_thread(_read_capped, resp, 65536)
        raise GoogleToolError(_google_error(status, raw))
    if GMAIL_ATTACHMENT.search(urllib.parse.urlsplit(url).path):
        size = await asyncio.to_thread(_save_attachment, resp, dest)
    else:
        size = await asyncio.to_thread(_save_stream, resp, dest)
    out: Dict[str, Any] = {"path": str(dest), "bytes": size}
    if meta:
        out.update(file_id=meta.get("id"), name=meta.get("name"), mimeType=meta.get("mimeType"))
    return out


async def _upload(entry: Any, args: Mapping[str, Any]) -> Dict[str, Any]:
    src = _read_source(args.get("path"))
    mime = str(args.get("mime_type") or mimetypes.guess_type(src.name)[0] or "application/octet-stream")
    file_id = str(args.get("file_id") or "").strip()
    metadata: Dict[str, Any] = {}
    if not file_id or args.get("name"):
        metadata["name"] = str(args.get("name") or src.name)
    if args.get("parent") and not file_id:
        metadata["parents"] = [str(args["parent"])]
    fields = {"fields": "id,name,mimeType,size,webViewLink", "supportsAllDrives": "true",
              "uploadType": "resumable"}
    if file_id:
        method = "PATCH"
        url = api_url(f"upload/drive/v3/files/{urllib.parse.quote(file_id, safe='')}", fields)
    else:
        method = "POST"
        url = api_url("upload/drive/v3/files", fields)
    size = src.stat().st_size
    status, headers, resp = await _call(
        entry, method, url, data=json.dumps(metadata).encode(),
        headers={"Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": mime, "X-Upload-Content-Length": str(size)},
    )
    raw = await asyncio.to_thread(_read_capped, resp, 65536)
    if status >= 400:
        raise GoogleToolError(_google_error(status, raw))
    session = headers.get("Location") or ""
    if not session:
        raise GoogleToolError("Google did not start the upload")
    api_url(session)  # the session URL must stay on a Google API host
    data = await asyncio.to_thread(src.read_bytes)
    status, _h, resp = await _call(entry, "PUT", session, data=data, headers={"Content-Type": mime})
    raw = await asyncio.to_thread(_read_capped, resp, 65536)
    if status >= 400:
        raise GoogleToolError(_google_error(status, raw))
    return {"file": json.loads(raw.decode() or "{}"), "bytes": size}


async def google_workspace_tool(args: Mapping[str, Any], **_kw: Any) -> str:
    action = str(args.get("action") or "")
    if action not in ACTIONS:
        return _error(f"action must be one of {', '.join(ACTIONS)}")
    try:
        entries = await own_accounts(await _principal())
        if action == "list_accounts":
            return _result(accounts=[
                {"account": e.name, "services": list(e.services or []),
                 "scopes": list(e.payload.get("scopes") or [])}
                for e in entries
            ])
        entry = _pick(entries, args.get("account"))
        if action == "request":
            return _result(account=entry.name, **await _request(entry, args))
        if action == "download":
            return _result(account=entry.name, **await _download(entry, args))
        return _result(account=entry.name, **await _upload(entry, args))
    except GoogleToolError as exc:
        return _error(str(exc))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return _error(f"Google request failed: {type(exc).__name__}: {exc}")


registry.register(
    name="google_workspace",
    toolset="google_workspace",
    schema=SCHEMA,
    handler=google_workspace_tool,
    check_fn=check_google_requirements,
    is_async=True,
    emoji="🟦",
)
