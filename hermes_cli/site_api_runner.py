"""API tables for Sites: read a site's JSON API on the server, with the login's token.

A recipe with ``"source": "api"`` has no browser steps. Each entity names one
GET request under the recipe's ``base_url``; the runner adds the login's API
token (never written in the recipe), follows page links on the same origin,
waits and retries when rate-limited, and yields the same
:class:`~hermes_cli.site_recipe_runner.ExtractedItem` records as a browser run,
so designs, previews, refreshes, cursors and removal work unchanged.

Read-only by construction: only GET is ever sent, and request paths that look
like data-changing actions are refused.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import urlencode, urljoin, urlparse

logger = logging.getLogger(__name__)

AUTH_SCHEMES = ("basic", "bearer", "header", "none")
_HEADER_VARS = ("login", "label", "username")
_FORBIDDEN_HEADERS = ("authorization", "cookie", "host", "content-length", "proxy-authorization")
_RETRY_STATUS = (429, 500, 502, 503, 504)
DEFAULT_TIMEOUT_S = 60
DEFAULT_MAX_RETRIES = 4
MAX_RETRY_WAIT_S = 120
DEFAULT_MAX_BYTES = 20_000_000
DEFAULT_MAX_PAGES = 100_000
_VAR = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

# fetch(url, headers, timeout) -> (status, response headers, body bytes)
Fetch = Callable[[str, Mapping[str, str], float], Tuple[int, Mapping[str, str], bytes]]


def _urllib_fetch(url: str, headers: Mapping[str, str], timeout: float) -> Tuple[int, Mapping[str, str], bytes]:
    req = urllib.request.Request(url, headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310 - origin checked by the caller
            return res.status, dict(res.headers), res.read(DEFAULT_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read(4096)


def is_api_recipe(recipe: Any) -> bool:
    return isinstance(recipe, Mapping) and recipe.get("source") == "api"


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------


def _column_problems(at: str, columns: Any) -> List[str]:
    from hermes_cli.site_recipe_runner import COLUMN_TYPES

    if not isinstance(columns, dict) or not columns:
        return [f"{at}: needs 'columns' {{name: {{'field': 'dotted.path'}}}}"]
    out = []
    for name, spec in columns.items():
        if not isinstance(spec, dict) or not isinstance(spec.get("field"), str):
            out.append(f"{at}.columns.{name}: needs 'field' (a dotted path, or $item / $parent.* / $node.* / $path.* / $leaf)")
        elif spec.get("type", "text") not in COLUMN_TYPES:
            out.append(f"{at}.columns.{name}: type must be one of {', '.join(COLUMN_TYPES)}")
    return out


def api_recipe_problems(recipe: Mapping[str, Any]) -> List[str]:
    """Every problem in an API recipe (empty list = runnable)."""
    from hermes_cli.site_recipe_runner import KINDS, MODES, RECIPE_VERSION, is_forbidden_url

    problems: List[str] = []
    if recipe.get("version") != RECIPE_VERSION:
        problems.append(f"version must be {RECIPE_VERSION}")
    base = recipe.get("base_url")
    parsed = urlparse(base) if isinstance(base, str) else None
    if not parsed or parsed.scheme != "https" or not parsed.netloc:
        problems.append("base_url must be an absolute https URL (the API's origin)")
    api = recipe.get("api") or {}
    if not isinstance(api, dict):
        problems.append("api must be an object")
        api = {}
    if api.get("auth", "basic") not in AUTH_SCHEMES:
        problems.append(f"api.auth must be one of {', '.join(AUTH_SCHEMES)}")
    if api.get("auth") == "header" and not isinstance(api.get("auth_header"), str):
        problems.append("api.auth 'header' needs 'auth_header' (the header that carries the token)")
    headers = api.get("headers") or {}
    if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
        problems.append("api.headers must be an object of strings")
    else:
        bad = [h for h in headers if str(h).lower() in _FORBIDDEN_HEADERS]
        if bad:
            problems.append(f"api.headers {bad} cannot be given (the token is added from the login)")
        for value in headers.values():
            for var in _VAR.findall(value):
                if var not in _HEADER_VARS:
                    problems.append(f"api.headers: unknown template {{{{{var}}}}} (use {', '.join(_HEADER_VARS)})")
    for name in ("min_interval_ms", "max_retries", "timeout_s"):
        if name in api and (isinstance(api[name], bool) or not isinstance(api[name], int) or api[name] < 0):
            problems.append(f"api.{name} must be a non-negative integer")
    entities = recipe.get("entities")
    if not isinstance(entities, dict) or not entities:
        return problems + ["entities must be a non-empty object {name: {...}}"]
    order = list(entities)
    for name, ent in entities.items():
        at = f"entities.{name}"
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", str(name)):
            problems.append(f"{at}: name must be lower_snake_case (a-z, 0-9, _), max 63 chars")
        if not isinstance(ent, dict):
            problems.append(f"{at}: must be an object")
            continue
        if ent.get("kind") not in KINDS:
            problems.append(f"{at}: kind must be 'variable' or 'fixed'")
        key = ent.get("key")
        if ent.get("kind") == "variable" and not (isinstance(key, list) and key and all(isinstance(k, str) for k in key)):
            problems.append(f"{at}: a variable entity needs a 'key' (the columns that identify a row)")
        if ent.get("mode") is not None and ent.get("mode") not in MODES:
            problems.append(f"{at}: mode must be 'incremental' or 'full'")
        req = ent.get("request")
        if not isinstance(req, dict) or not isinstance(req.get("path"), str) or not req["path"].startswith("/"):
            problems.append(f"{at}.request: needs 'path' starting with '/' (under base_url)")
            req = {}
        elif "//" in req["path"] or is_forbidden_url(req["path"]):
            problems.append(f"{at}.request: path {req['path']!r} looks like a data-changing action or another host")
        for var in _VAR.findall(str(req.get("path", ""))):
            if var != "item":
                problems.append(f"{at}.request: unknown template {{{{{var}}}}} in path (only {{{{item}}}})")
        if "{{item}}" in str(req.get("path", "")).replace(" ", "") and not req.get("for_each"):
            problems.append(f"{at}.request: {{{{item}}}} needs 'for_each'")
        params = req.get("params") or {}
        if not isinstance(params, dict) or not all(isinstance(v, (str, int, float, bool)) for v in params.values()):
            problems.append(f"{at}.request: 'params' must be an object of strings/numbers")
        if req.get("cursor_param") is not None:
            if not isinstance(req["cursor_param"], str):
                problems.append(f"{at}.request: 'cursor_param' must be a string")
            if not ent.get("cursor"):
                problems.append(f"{at}: 'cursor_param' needs the entity's 'cursor' column")
        each = req.get("for_each")
        if each is not None:
            if not isinstance(each, dict) or not isinstance(each.get("entity"), str) or not isinstance(each.get("column"), str):
                problems.append(f"{at}.request.for_each: needs 'entity' and 'column'")
            elif each["entity"] not in order or order.index(each["entity"]) >= order.index(name):
                problems.append(f"{at}.request.for_each: entity {each['entity']!r} must come earlier in the recipe")
            elif each.get("where") is not None and not (
                isinstance(each["where"], dict) and isinstance(each["where"].get("column"), str)
                and isinstance(each["where"].get("gt"), (int, float)) and not isinstance(each["where"]["gt"], bool)
            ):
                problems.append(f"{at}.request.for_each.where: needs 'column' and a number 'gt'")
        for opt in ("records", "next", "explode"):
            if opt in ent and not isinstance(ent[opt], str):
                problems.append(f"{at}: '{opt}' must be a dotted path")
        walk = ent.get("walk")
        if walk is not None and (not isinstance(walk, dict) or not isinstance(walk.get("children"), str)):
            problems.append(f"{at}.walk: needs 'children' (the key holding child nodes)")
        problems.extend(_column_problems(at, ent.get("columns")))
        cursor = ent.get("cursor")
        if cursor and isinstance(ent.get("columns"), dict) and cursor not in ent["columns"]:
            problems.append(f"{at}: cursor {cursor!r} is not one of its columns")
    return problems


# --------------------------------------------------------------------------
# running
# --------------------------------------------------------------------------


def _dig(value: Any, path: str) -> Any:
    from hermes_cli.site_recipe_runner import _dig as dig

    return dig(value, path)


def _field(spec_field: str, rec: Any, frame: Mapping[str, Any]) -> Any:
    if spec_field == "$item":
        return frame.get("item")
    if spec_field == "$leaf":
        return frame.get("leaf")
    for prefix in ("$parent", "$node", "$path"):
        if spec_field == prefix or spec_field.startswith(prefix + "."):
            rest = spec_field[len(prefix) + 1:]
            if prefix == "$path":
                names = [_dig(n, rest) for n in frame.get("ancestors", [])] + [_dig(rec, rest)]
                return " > ".join(str(n) for n in names if n not in (None, ""))
            target = frame.get("parent") if prefix == "$parent" else (frame.get("ancestors") or [None])[-1]
            return _dig(target, rest) if target is not None else None
    return _dig(rec, spec_field)


class _ApiRun:
    def __init__(self, recipe: Mapping[str, Any], credential: Any, report: Any, fetch: Fetch,
                 sleep: Callable[[float], None]):
        self.recipe = recipe
        self.api = recipe.get("api") or {}
        self.report = report
        self._fetch = fetch
        self._sleep = sleep
        self._last = 0.0
        base = urlparse(str(recipe["base_url"]))
        self.origin = f"{base.scheme}://{base.netloc}"
        cred = credential if isinstance(credential, Mapping) else {}
        self.token = str(cred.get("api_token") or "")
        auth = self.api.get("auth", "basic")
        if auth != "none" and not self.token:
            from hermes_cli.site_recipe_runner import LoginFailed

            raise LoginFailed("this login has no API token saved")
        vars_ = {k: str(cred.get(k) or "") for k in _HEADER_VARS}
        self.headers = {"Accept": "application/json"}
        for k, v in (self.api.get("headers") or {}).items():
            self.headers[str(k)] = _VAR.sub(lambda m: vars_.get(m.group(1), ""), v)
        if auth == "basic":
            self.headers["Authorization"] = "Basic " + self.token
        elif auth == "bearer":
            self.headers["Authorization"] = "Bearer " + self.token
        elif auth == "header":
            self.headers[str(self.api["auth_header"])] = self.token
        self.values: Dict[str, List[Any]] = {}

    def redact(self, text: str) -> str:
        if self.token:
            text = text.replace(self.token, "[redacted]")
            text = text.replace(base64.b64encode(self.token.encode()).decode(), "[redacted]")
        return text

    def get(self, url: str) -> Any:
        from hermes_cli.site_recipe_runner import LoginFailed, RecipeError

        if not (url == self.origin or url.startswith(self.origin + "/")):
            raise RecipeError(f"refused to follow {urlparse(url).netloc or url!r}: not {self.origin}")
        retries = int(self.api.get("max_retries", DEFAULT_MAX_RETRIES))
        gap = int(self.api.get("min_interval_ms", 0)) / 1000
        timeout = float(self.api.get("timeout_s", DEFAULT_TIMEOUT_S))
        for attempt in range(retries + 1):
            wait = self._last + gap - time.monotonic()
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            try:
                status, headers, body = self._fetch(url, self.headers, timeout)
            except Exception as exc:  # noqa: BLE001 - network errors are retried
                if attempt == retries:
                    raise RecipeError(self.redact(f"GET {urlparse(url).path} failed: {type(exc).__name__}: {exc}"))
                self._sleep(min(MAX_RETRY_WAIT_S, 2 ** attempt))
                continue
            self.report.pages += 1
            if status in (401, 403):
                raise LoginFailed(f"the API refused this login's token (HTTP {status})")
            if status in _RETRY_STATUS and attempt < retries:
                after = {k.lower(): v for k, v in (headers or {}).items()}.get("retry-after")
                try:
                    delay = float(after) if after is not None else 2 ** (attempt + 1)
                except ValueError:
                    delay = 2 ** (attempt + 1)
                self.report.warnings.append(f"GET {urlparse(url).path}: HTTP {status}; retried after {delay:.0f}s")
                self._sleep(min(MAX_RETRY_WAIT_S, max(0.0, delay)))
                continue
            if status != 200:
                snippet = self.redact(body[:200].decode("utf-8", "replace"))
                raise RecipeError(f"GET {urlparse(url).path} answered HTTP {status}: {snippet}")
            if len(body) > DEFAULT_MAX_BYTES:
                raise RecipeError(f"GET {urlparse(url).path} answered more than {DEFAULT_MAX_BYTES} bytes")
            try:
                return json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                raise RecipeError(f"GET {urlparse(url).path} did not answer JSON")
        raise RecipeError(f"GET {urlparse(url).path}: still failing after {retries} retries")

    def records(self, ent: Mapping[str, Any], data: Any) -> Iterator[Tuple[Any, Dict[str, Any]]]:
        from hermes_cli.site_recipe_runner import RecipeError

        found = _dig(data, str(ent.get("records") or ""))
        if found is None and ent.get("records"):
            found = []
        if not isinstance(found, list):
            raise RecipeError(f"records {ent.get('records') or '(top level)'!r} is not a list")
        walk = ent.get("walk")
        explode = ent.get("explode")

        def nodes(items: Sequence[Any], ancestors: List[Any]) -> Iterator[Tuple[Any, Dict[str, Any]]]:
            for node in items:
                kids = _dig(node, str(walk["children"])) or []
                yield node, {"ancestors": ancestors, "leaf": not kids}
                if isinstance(kids, list) and kids:
                    yield from nodes(kids, ancestors + [node])

        for rec, frame in (nodes(found, []) if walk else ((r, {}) for r in found)):
            if explode:
                for child in _dig(rec, explode) or []:
                    yield child, {**frame, "parent": rec}
            else:
                yield rec, frame

    def entity(self, name: str, ent: Mapping[str, Any], cursor: Any, row_limit: Optional[int]
               ) -> Iterator[Any]:
        from hermes_cli.site_recipe_runner import ExtractedItem, RecipeError, _BadValue, build_key, convert_value

        req = ent["request"]
        columns: Mapping[str, Mapping[str, Any]] = ent["columns"]
        key_cols = list(ent.get("key") or [])
        cursor_col = ent.get("cursor")
        params = {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in (req.get("params") or {}).items()}
        if cursor is not None and req.get("cursor_param"):
            value = str(cursor)
            if req.get("cursor_date_only"):
                value = value[:10]
            params[str(req["cursor_param"])] = value
        each = req.get("for_each")
        if each:
            if each["entity"] not in self.values:
                raise RecipeError(f"needs {each['entity']!r} in the same refresh (it lists what to read)")
            items: List[Any] = self.values[each["entity"]]
        else:
            items = [None]
        keep = [c for e in self.recipe["entities"].values()
                for c in [((e.get("request") or {}).get("for_each") or {})]
                if c.get("entity") == name]
        collect = {(c["column"], (c.get("where") or {}).get("column"), (c.get("where") or {}).get("gt")) for c in keep}
        count = 0
        for item in items:
            path = str(req["path"]).replace("{{item}}", str(item)) if item is not None else str(req["path"])
            url: Optional[str] = urljoin(self.origin, path) + (("?" + urlencode(params)) if params else "")
            seen_pages = 0
            while url:
                try:
                    data = self.get(url)
                except RecipeError as exc:
                    if not (each and each.get("skip_errors")):
                        raise
                    self.report.warnings.append(f"{name}: skipped {item}: {self.redact(str(exc))[:200]}")
                    break
                rows = 0
                for rec, frame in self.records(ent, data):
                    frame = {**frame, "item": item}
                    record: Dict[str, Any] = {}
                    for col, spec in columns.items():
                        try:
                            record[col] = convert_value(_field(spec["field"], rec, frame), spec)
                        except _BadValue as exc:
                            self.report.warnings.append(f"{name}: {col}: {exc}; stored as null")
                            record[col] = None
                    rows += 1
                    key = build_key(record, key_cols) if key_cols else name
                    if key is None:
                        self.report.warnings.append(f"{name}: skipped a row with an empty key {key_cols}")
                        continue
                    for col, where_col, gt in collect:
                        if record.get(col) in (None, ""):
                            continue
                        if where_col and not (isinstance(record.get(where_col), (int, float))
                                              and record[where_col] > gt):
                            continue
                        values = self.values.setdefault(name, [])
                        if record[col] not in values:
                            values.append(record[col])
                    self.report.rows[name] = self.report.rows.get(name, 0) + 1
                    if cursor_col and record.get(cursor_col) is not None:
                        best = self.report.cursors.get(name)
                        if best is None or str(record[cursor_col]) > str(best):
                            self.report.cursors[name] = record[cursor_col]
                    count += 1
                    yield ExtractedItem(name, ent["kind"], key, record)
                    if row_limit and count >= row_limit:
                        return
                seen_pages += 1
                nxt = _dig(data, str(ent["next"])) if ent.get("next") and isinstance(data, Mapping) else None
                if not rows or not nxt or seen_pages >= DEFAULT_MAX_PAGES:
                    break
                url = urljoin(url, str(nxt))


def run_api_recipe(
    recipe: Mapping[str, Any],
    credential: Any,
    *,
    names: Sequence[str],
    mode: str,
    cursors: Mapping[str, Any],
    report: Any,
    row_limit: Optional[int] = None,
    fetch: Optional[Fetch] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Iterator[Any]:
    """Yield every record of ``names`` from the API; fill ``report`` like a browser run."""
    from hermes_cli.site_recipe_runner import LoginFailed, RecipeRunError

    run = _ApiRun(recipe, credential, report, fetch or _urllib_fetch, sleep)
    entities = recipe["entities"]
    for name in names:
        ent = entities[name]
        use_cursor = mode == "incremental" and ent.get("mode", "incremental") != "full"
        cursor = cursors.get(name) if use_cursor else None
        incremental = cursor is not None and bool((ent.get("request") or {}).get("cursor_param"))
        capped = False
        try:
            for item in run.entity(name, ent, cursor, row_limit):
                yield item
            capped = bool(row_limit) and report.rows.get(name, 0) >= row_limit
        except LoginFailed:
            raise
        except Exception as exc:  # noqa: BLE001 - one entity failing keeps the others
            report.failed[name] = run.redact(f"{type(exc).__name__}: {exc}")
            report.cursors.pop(name, None)
            logger.warning("site api recipe %s/%s failed: %s", recipe.get("site"), name, report.failed[name])
            continue
        report.completed.append(name)
        report.rows.setdefault(name, 0)
        if capped:
            report.capped.append(name)
            report.cursors.pop(name, None)
            report.warnings.append(f"{name}: stopped after {row_limit} records (row limit)")
        elif not incremental and ent.get("removal_safe", True) is not False:
            if report.rows.get(name):
                report.full_entities.append(name)
            else:
                report.warnings.append(f"{name}: not a full load, so no rows are marked removed: no records")
    if report.failed:
        raise RecipeRunError(report)
