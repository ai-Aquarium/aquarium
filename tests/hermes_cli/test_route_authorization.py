"""Every dashboard API route says who may call it (security review F2).

The dashboard-auth gate only proves someone is signed in. This test walks the
real route table (``iter_route_contexts`` sees routes inside included routers
and mounted plugins too) and requires each route to be exactly one of:

* declared with a role dependency (``dependencies=_ADMIN`` / ``_OWNER`` /
  ``_TOOLS_MANAGER`` — see ``hermes_cli.route_roles``),
* in ``PUBLIC`` (no sign-in needed),
* in ``SIGNED_IN`` (any signed-in user; the handler scopes data to them), or
* in ``HANDLER_CHECKED`` (the handler enforces the role itself; the named
  check must still be in its source).

A new route that is none of these fails ``test_every_route_declares_who_may_call_it``.
The behaviour tests below send real requests as a member, viewer, admin, owner
and a no-login operator against a throwaway ``HERMES_HOME``.
"""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace

import pytest

OWNER = SimpleNamespace(user_id="root", display="Owner", role="owner", is_owner=True)
ADMIN = SimpleNamespace(user_id="ann", display="Ann", role="admin", is_owner=False)
MEMBER = SimpleNamespace(user_id="mia", display="Mia", role="member", is_owner=False)
VIEWER = SimpleNamespace(user_id="tom", display="Tom", role="viewer", is_owner=False)

#: No sign-in needed (matches ``dashboard_auth`` public paths / SPA shell).
PUBLIC = {
    "GET /api/status",
    "GET /api/config/defaults",
    "GET /api/config/schema",
    "GET /api/model/info",
    "GET /api/dashboard/themes",
    "GET /api/dashboard/plugins",
    "POST /api/cron/fire",
    "POST /api/auth/invitations/redeem",
    "POST /api/auth/invitations/request",
    "POST /api/seminar/survey/state",
    "POST /api/seminar/survey/submit",
    "GET /api/secret-links/{token}",
    "POST /api/secret-links/{token}",
    "GET /login",
    "GET /api/auth/providers",
    "GET /api/branding",
    "GET /api/branding/logo",
    "GET /auth/login",
    "GET /auth/callback",
    "POST /auth/password-login",
    # rotates a session from its refresh-token cookie; a dead/missing RT gets 401
    "POST /auth/refresh",
    "POST /auth/logout",
    # rotates a session from its own refresh-token cookie; 401 without one
    "POST /auth/refresh",
    "GET /{full_path:path}",
    # first_run: one-time owner setup link; refuses everything without a token file
    "POST /api/setup/check",
    "POST /api/setup/owner",
    "POST /api/setup/model",
    "POST /api/setup/region",
    "POST /api/setup/domain",
}

#: The handler enforces the role itself: route -> (role, check in its source).
HANDLER_CHECKED = {
    # upload approvals: only the owner or an admin answers (upload_approvals.decide)
    "POST /api/upload-approvals/{approval_id}/decision": ("admin", "ua.decide"),
    # Project templates: only the agent's owners and admins manage them
    "POST /api/registry/project-templates": ("admin", "_require_template_admin"),
    "GET /api/data/sources/{source_id}/admin-queries": ("admin", "_is_profile_admin"),
    "PATCH /api/registry/project-templates/{ref}": ("admin", "_require_template_admin"),
    "POST /api/registry/project-templates/{ref}/archive": ("admin", "_require_template_admin"),
    "POST /api/registry/project-templates/{ref}/restore": ("admin", "_require_template_admin"),
    "PUT /api/registry/project-templates/{ref}/profiles": ("admin", "_require_template_admin"),
    # FG-03 P3: template layer = the profile's owner/admins; user layer = only the caller
    "PUT /api/triage/layers/file": ("member", "_require_layer_edit"),
    "POST /api/triage/layers/disable": ("member", "_require_layer_edit"),
    "POST /api/triage/layers/reset": ("member", "_require_layer_edit"),
    "PUT /api/triage/layers/care": ("member", "_require_layer_edit"),
    "POST /api/sources/{source_id}/transfer": ("admin", "transfer_source"),
    "POST /api/sources/conflicts/{conflict_id}/resolve": ("admin", "settle_conflict"),
    "POST /api/comms/members": ("admin", "_comms_member_service"),
    "POST /api/comms/members/import": ("admin", "_comms_member_service"),
    "POST /api/comms/members/{user_id}/invitation": ("admin", "_comms_member_service"),
    "DELETE /api/comms/members/{user_id}/invitation": ("admin", "_comms_member_service"),
    "PUT /api/comms/members/{user_id}/role": ("admin", "_comms_member_service"),
    "PUT /api/comms/members/{user_id}/display": ("admin", "_comms_member_service"),
    "POST /api/comms/members/{user_id}/channels": ("admin", "_comms_member_service"),
    "DELETE /api/comms/members/{user_id}/channels": ("admin", "_comms_member_service"),
    "GET /api/comms/members/activity": ("admin", "_comms_member_service"),
    "POST /api/comms/members/{user_id}/deactivate": ("admin", "_comms_set_member_active"),
    "POST /api/comms/members/{user_id}/activate": ("admin", "_comms_set_member_active"),
    "DELETE /api/comms/members/{user_id}": ("admin", "_comms_member_service"),
    # FG-33 local apps: the app's owner, an admin or the owner (AppRuntime.resolve, C2)
    "POST /api/tools/{name}/build": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/start": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/stop": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/restart": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/wake": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/opened": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/logs": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/runtime": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/database": ("member", "_app_tool_call"),
    "DELETE /api/tools/{name}": ("member", "_app_tool_call"),
    # FG-33 P8-2 2.2 (hermes_cli/tools_api.py): reads are C2-scoped; writes need
    # the app's owner, an admin or the owner (decision 9), checked per app.
    "GET /api/tools/{name}": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/hosting": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/hosting/deployments": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/hosting/logs": ("member", "_app_tool_call"),
    "GET /api/tools-hosting": ("member", "_app_tool_call"),
    "POST /api/tools-hosting/adopt": ("member", "_app_tool_call"),
    "GET /api/tools/{name}/mcp": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/enabled": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/config": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/promote": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/icon": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/visibility": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/mcp": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/secrets": ("member", "_app_tool_call"),
    "PUT /api/tools/{name}/egress": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/favicon-refresh": ("member", "_app_tool_call"),
    "POST /api/tools/{name}/feedback": ("member", "_app_tool_call"),
    # FG-33 P8-2 2.4 lifecycle (hermes_cli/app_lifecycle_api.py, mounted by 2.2):
    # the app's owner, an admin or the owner (AppRuntime.resolve, decision 9).
    "POST /api/tools/{name}/archive": ("member", "_lifecycle_call"),
    "POST /api/tools/{name}/restore": ("member", "_lifecycle_call"),
    "POST /api/tools/{name}/purge": ("member", "_lifecycle_call"),
    "PUT /api/access/roles/{role}": ("admin", "_require_role_limits_editor"),
    "PUT /api/agent-home/nav/{role}": ("admin", "_require_role_limits_editor"),
    "GET /api/access/skills": ("admin", "_require_skills_access_editor"),
    "PUT /api/access/skills/{role}": ("admin", "_require_skills_access_editor"),
    "PUT /api/agent-home/uploads": ("admin", "_require_role_limits_editor"),
    "POST /api/profiles/suggestions/{suggestion_id}/adopt": ("owner", "principal.is_owner"),
    "POST /api/profiles/suggestions/{suggestion_id}/dismiss": ("owner", "principal.is_owner"),
    "GET /api/email-accounts": ("owner", "_owner_principal"),
    "GET /api/settings/accounts": ("owner", "principal.is_owner"),
    "PUT /api/settings/accounts": ("owner", "principal.is_owner"),
    "PATCH /api/email-accounts": ("owner", "_owner_principal"),
    # wa_bridge_api: only the person a bridge belongs to (bridge-owners.json;
    # unrecorded bridges = the install owner) sees its QR or controls it
    "GET /api/wa-bridges/{name}/qr": ("bridge person", "_require_bridge_person"),
    "POST /api/wa-bridges/{name}/restart": ("bridge person", "_require_bridge_person"),
    "POST /api/wa-bridges/{name}/stop": ("bridge person", "_require_bridge_person"),
    "POST /api/wa-bridges/{name}/rebind": ("bridge person", "_require_bridge_person"),
    "POST /api/wa-bridges/{name}/test": ("bridge person", "_require_bridge_person"),
    # weixin_api: only the person who started a WeChat login can poll, answer
    # or cancel it, and only a bot's owner can test or disconnect it
    "GET /api/weixin-accounts/login/{login_id}": ("login person", "_own_login"),
    "POST /api/weixin-accounts/login/{login_id}/pin": ("login person", "_own_login"),
    "DELETE /api/weixin-accounts/login/{login_id}": ("login person", "_own_login"),
    "POST /api/weixin-accounts/{source_id}/test": ("bot owner", "_own_source"),
    "DELETE /api/weixin-accounts/{source_id}": ("bot owner", "_own_source"),
    "PATCH /api/registry/goals/entity": ("owner", "principal.is_owner"),
    "GET /api/internal/vpn/folders": ("internal", "_require_app_mcp"),
    "POST /api/internal/vpn/folders/ensure": ("internal", "_require_app_mcp"),
    "POST /api/internal/vpn/folders/import": ("internal", "_require_app_mcp"),
    "POST /api/internal/folder-copies/import": ("internal", "_require_app_mcp"),
    # REA web-app cloning (app_clone_api): requester or owner/admin only
    "GET /api/app-clones/{clone_id}": ("member", "_can_view"),
    "POST /api/app-clones/{clone_id}/retry": ("member", "record.requester != user_id"),
    "PATCH /api/app-clones/{clone_id}/origins": ("member", "record.requester != user_id"),
    "WS /api/pty": ("admin", "_ws_ticket_is_admin"),
    "WS /api/ws": ("admin", "_ws_ticket_is_admin"),
    "WS /api/pub": ("admin", "_ws_ticket_is_admin"),
}

#: Any signed-in user; the handler limits what they see or change to their own
#: data (chat scope, principal, project membership).
SIGNED_IN = {
    # user_prefs: the acting person's own language; no user id is taken from the request
    "GET /api/me/preferences",
    "PUT /api/me/preferences",
    # FG-35 aquarium: the box-wide snapshot + idle setting, and the caller's own creature
    "GET /api/aquarium/snapshot",
    # Shared work queue: members/viewers get a read-only redacted view and their own place in line
    "GET /api/work-queue",
    "GET /api/work-queue/my-position",
    # REA web-app cloning (app_clone_api): list scopes members to own clones; start creates a pending_approval row
    "GET /api/app-clones",
    "POST /api/app-clones",
    "GET /api/aquarium/settings",
    "GET /api/me/creature",
    "PUT /api/me/creature",
    # own login only (session subject, never a body id): password + two-factor
    "GET /api/account/security",
    "POST /api/account/password",
    "POST /api/account/two-factor/start",
    "POST /api/account/two-factor/confirm",
    "POST /api/account/two-factor/disable",
    "POST /api/account/two-factor/recovery-codes",
    # fastapi.applications: API schema pages
    "GET /openapi.json",
    "GET /docs",
    "GET /docs/oauth2-redirect",
    "GET /redoc",
    # capacity: free space on the upload disk (read)
    "GET /api/capacity/upload-storage",
    # memory_oauth: memory-provider OAuth status (read)
    "GET /api/memory/providers/{provider}/oauth/status",
    # access: whose data the caller may pick (FG-38 P4); reads re-check scope
    "GET /api/access/viewable-people",
    # memory_explorer: memory rows filtered to what the caller may read
    "GET /api/memory/explorer/summary",
    "GET /api/memory/explorer/rows",
    "GET /api/memory/explorer/projection",
    "POST /api/memory/explorer/projection/query",
    "GET /api/memory/explorer/projects",
    # folder_links_api: the caller's own folder links (FG-40); rules in folder_links
    "GET /api/memory/folder-links",
    "GET /api/memory/folder-links/sources",
    "POST /api/memory/folder-links",
    "DELETE /api/memory/folder-links/{link_id}",
    "POST /api/memory/folder-links/{link_id}/sync",
    "POST /api/memory/explorer/memories/{memory_id}/move",
    "GET /api/memory/explorer/documents",
    # files_api: file registry rows scoped to the caller
    "GET /api/browse/places",
    "GET /api/browse/list",
    "GET /api/browse/file",
    "PUT /api/browse/file",
    "POST /api/browse/save",
    "GET /api/registry/files",
    "GET /api/registry/files/surfaces",
    "POST /api/registry/files/register",
    "GET /api/registry/files/by-path",
    "GET /api/registry/files/{asset_id}",
    "GET /api/registry/files/{asset_id}/link",
    "PUT /api/registry/files/{asset_id}/content",
    # incomings_api: incomings scoped to the caller
    "GET /api/registry/incomings",
    "GET /api/registry/incomings/facets",
    "GET /api/registry/incomings/attention-count",
    "GET /api/registry/incomings/{item_id}",
    "POST /api/registry/incomings/{item_id}/tags",
    "DELETE /api/registry/incomings/{item_id}/tags/{tag_id}",
    "POST /api/registry/incomings/{item_id}/remember",
    "POST /api/registry/incomings/{item_id}/attention",
    # todos_api: to-dos scoped to the caller
    "GET /api/registry/todos",
    "GET /api/registry/todos/facets",
    "POST /api/registry/todos",
    "GET /api/registry/todos/{todo_id}",
    "GET /api/registry/todos/{todo_id}/draft",
    "PATCH /api/registry/todos/{todo_id}/draft",
    "POST /api/registry/todos/{todo_id}/start",
    "POST /api/registry/todos/{todo_id}/start-task",
    "PATCH /api/registry/todos/{todo_id}",
    "POST /api/registry/todos/{todo_id}/stage",
    "POST /api/registry/todos/{todo_id}/complete",
    "POST /api/registry/todos/{todo_id}/snooze",
    "POST /api/registry/todos/{todo_id}/unsnooze",
    "POST /api/registry/todos/{todo_id}/promote",
    # personal_mcp: the caller's own MCP servers (owner checks in the handler)
    "GET /api/mcp/personal",
    "POST /api/mcp/personal",
    "DELETE /api/mcp/personal/{name}",
    "POST /api/mcp/personal/{name}/test",
    "GET /api/mcp/personal/catalog",
    "POST /api/mcp/personal/{name}/oauth/start",
    "GET /api/mcp/personal/{name}/oauth/status",
    "POST /api/mcp/personal/{name}/oauth/redirect",
    "POST /api/mcp/personal/{name}/oauth/cancel",
    # credentials_api: the caller's own credentials
    "GET /api/credentials",
    "GET /api/credentials/{provider}/{name}",
    "PUT /api/credentials/{provider}/{name}",
    "PATCH /api/credentials/{provider}/{name}",
    "DELETE /api/credentials/{provider}/{name}",
    # FG-37: owner check inside (403 for someone else's request)
    "POST /api/secret-requests/{request_id}",
    # upload approvals: anyone asks; requester/admin read; only the requester spends
    "POST /api/upload-approvals",
    "GET /api/upload-approvals/{approval_id}",
    "POST /api/upload-approvals/{approval_id}/consume",
    # email_mailboxes_api: the caller's own IMAP/SMTP mailboxes
    "GET /api/email/mailboxes",
    "PUT /api/email/mailboxes/{address}",
    "DELETE /api/email/mailboxes/{address}",
    "POST /api/email/mailboxes/{address}/test",
    # sources_api (FG-03): the caller's own sources; owner checks in the store
    "GET /api/sources",
    "POST /api/sources",
    "PUT /api/sources/{source_id}/routes/{profile}",
    "DELETE /api/sources/{source_id}",
    "PATCH /api/sources/{source_id}",
    "GET /api/sources/conflicts",
    "GET /api/sources/decisions",
    "GET /api/sources/comparisons",
    # data_dictionary_api: the handler checks the caller's access to the source (404 otherwise)
    "GET /api/data/sources",
    "GET /api/data/sources/{source_id}",
    "GET /api/data/sources/{source_id}/versions",
    "GET /api/data/sources/{source_id}/versions/{version}",
    "POST /api/data/sources/{source_id}/draft",
    "POST /api/data/sources/{source_id}/feedback",
    "POST /api/data/sources/{source_id}/draft/approve",
    "DELETE /api/data/sources/{source_id}/draft",
    "POST /api/data/sources/{source_id}/versions/{version}/restore",
    "GET /api/data/sources/{source_id}/grants",
    "POST /api/data/sources/{source_id}/grants",
    "DELETE /api/data/sources/{source_id}/grants",
    "GET /api/data/sources/{source_id}/tables",
    "GET /api/data/sources/{source_id}/tables/{table}",
    "POST /api/data/sources/{source_id}/check",
    "GET /api/data/sources/{source_id}/study-schemas",
    "PUT /api/data/sources/{source_id}/study-schemas",
    "PUT /api/data/sources/{source_id}/assignee",
    # Improve dictionary: owner, profile admin or box owner, checked in the handler (403/404)
    "GET /api/data/sources/{source_id}/improve",
    "POST /api/data/sources/{source_id}/improve",
    "DELETE /api/data/sources/{source_id}/improve",
    "GET /api/data/sources/{source_id}/eval-questions",
    "POST /api/data/sources/{source_id}/eval-questions",
    "PUT /api/data/sources/{source_id}/eval-questions/{question_id}",
    "DELETE /api/data/sources/{source_id}/eval-questions/{question_id}",
    # site_sources_api: the handler checks the caller's grant on the site (404 otherwise)
    "GET /api/sites/settings",
    "GET /api/sites",
    "POST /api/sites",
    "GET /api/sites/{site_id}",
    "PATCH /api/sites/{site_id}",
    "DELETE /api/sites/{site_id}",
    "GET /api/sites/{site_id}/designs",
    "POST /api/sites/{site_id}/designs/{version}/approve",
    "GET /api/sites/{site_id}/grants",
    "POST /api/sites/{site_id}/grants",
    "DELETE /api/sites/{site_id}/grants",
    "POST /api/sites/{site_id}/logins",
    "PATCH /api/sites/{site_id}/logins/{name}",
    "DELETE /api/sites/{site_id}/logins/{name}",
    "POST /api/sites/{site_id}/refresh",
    "GET /api/sites/{site_id}/runs",
    "GET /api/sites/{site_id}/tables",
    "GET /api/sites/{site_id}/tables/{entity}",
    "GET /api/sites/{site_id}/tables/{entity}/export",
    "GET /api/sites/{site_id}/history/{entity}/{key:path}",
    # Sign in with live browser: the handler allows only the site's owner
    "POST /api/sites/{site_id}/live-sign-in",
    "GET /api/sites/{site_id}/live-sign-in",
    "DELETE /api/sites/{site_id}/live-sign-in",
    "GET /api/sites/{site_id}/live-sign-in/screen",
    "POST /api/sites/{site_id}/live-sign-in/input",
    "POST /api/sites/{site_id}/live-sign-in/save",
    # mssql_connections_api: the caller's own SQL Server connections
    "GET /api/mssql/connections",
    "PUT /api/mssql/connections/{name}",
    "DELETE /api/mssql/connections/{name}",
    "POST /api/mssql/connections/{name}/test",
    # db_connections_api: the caller's own MySQL / SQLite connections
    "GET /api/db/connections",
    "PUT /api/db/connections/{engine}/{name}",
    "DELETE /api/db/connections/{engine}/{name}",
    "POST /api/db/connections/{engine}/{name}/test",
    # winrm_connections_api: the caller's own Windows servers (PowerShell)
    "GET /api/winrm/connections",
    "PUT /api/winrm/connections/{name}",
    "DELETE /api/winrm/connections/{name}",
    "POST /api/winrm/connections/{name}/test",
    "POST /api/credentials/google/start",
    "POST /api/credentials/google/complete",
    "POST /api/credentials/google/{name}/refresh",
    # telegram_bot_api: the caller's own Telegram bot
    "GET /api/telegram-bot",
    "PUT /api/telegram-bot",
    "DELETE /api/telegram-bot",
    "POST /api/telegram-bot/test",
    "POST /api/telegram-bot/link/start",
    "POST /api/telegram-bot/link/check",
    "DELETE /api/telegram-bot/link",
    # wa_bridge_api: the caller's own bridges (others' only as a status for
    # owner/admin); adding one makes it the caller's
    "GET /api/wa-bridges",
    "POST /api/wa-bridges",
    # weixin_api: the caller's own WeChat bots (others' only as a status for
    # owner/admin); a login binds the scanned bot to the caller
    "GET /api/weixin-accounts",
    "POST /api/weixin-accounts/login",
    # triage status: the caller's own mailboxes / numbers / calendars only
    "GET /api/triage/status",
    "GET /api/triage/skill-file",
    "GET /api/triage/skill-file/history",
    # FG-03 P3 triage skill layers: the caller's own layer in the scoped
    # profile; template writes are checked in the handler (see HANDLER_CHECKED)
    "GET /api/triage/layers",
    "GET /api/triage/layers/file",
    "GET /api/triage/layers/diff",
    "GET /api/triage/layers/history",
    # vpn_api: the caller's own VPN folders
    "GET /api/vpn/folders",
    "POST /api/vpn/folders",
    "PUT /api/vpn/folders/{name}",
    "DELETE /api/vpn/folders/{name}",
    "POST /api/vpn/folders/{name}/test",
    "POST /api/vpn/folders/{name}/sync",
    "POST /api/vpn/folders/{name}/disconnect",
    "GET /api/vpn",
    "POST /api/vpn/{name}/connect",
    "POST /api/vpn/{name}/disconnect",
    "POST /api/vpn/{name}/test",
    "POST /api/vpn/{name}/trust",
    # goals_api: goal reads
    "GET /api/registry/goals/entity",
    "GET /api/registry/goals/purpose",
    # goals_atlas_api: one goal's atlas; C2 scope applies (invisible = 404)
    "GET /api/registry/goals/{goal_id}/atlas",
    "GET /api/registry/goals/{goal_id}/atlas/versions/{version}",
    # goals_atlas_api writes: a verified human (_require_human) who may write
    # the goal (goal_activations._require_writable); invisible = 404
    "POST /api/registry/goals/{goal_id}/atlas/suggestions/{sid}/activate",
    "POST /api/registry/goals/{goal_id}/atlas/suggestions/{sid}/decline",
    "POST /api/registry/goals/{goal_id}/atlas/versions/{version}/restore",
    # "Evaluate now": any verified human starts the same pass the nightly timer
    # runs; the status reports only running/exit_code, not the log tail
    "POST /api/registry/goals/atlas/suggest-run",
    "GET /api/registry/goals/atlas/suggest-run/status",
    # goal_measurements_api: reads are C2-scoped; writes go through
    # _writable_goal (verified human + goal write access)
    "GET /api/registry/goals/{goal_id}/measurements",
    "GET /api/registry/goals/{goal_id}/measurements/suggest",
    "PUT /api/registry/goals/{goal_id}/measurements",
    "POST /api/registry/goals/{goal_id}/metrics",
    "PATCH /api/registry/goals/{goal_id}/metrics/{name}",
    "DELETE /api/registry/goals/{goal_id}/metrics/{name}",
    "POST /api/registry/goals/{goal_id}/metrics/{name}/primary",
    # projects_categories_api: shared board columns any signed-in user manages
    "GET /api/registry/project-categories",
    "POST /api/registry/project-categories",
    "PATCH /api/registry/project-categories/{category_id}",
    "DELETE /api/registry/project-categories/{category_id}",
    # refs_api: resolves through the projects read gate; invisible is 404
    "GET /api/refs/{ref}",
    # projects_api: project membership and project role checked per project
    "GET /api/registry/projects",
    "POST /api/registry/projects",
    # Task mode: create + plan + start, under the same create/activate gates
    "POST /api/registry/projects/quick-task",
    "POST /api/registry/projects/{slug}/quick-task/start",
    "GET /api/registry/projects/doctor",
    "GET /api/registry/projects/running-cards",
    "GET /api/registry/projects/pinned-models",
    "GET /api/registry/projects/app-link/options",
    "POST /api/registry/projects/app-link",
    "DELETE /api/registry/projects/app-link",
    "GET /api/registry/project-pins",
    "PUT /api/registry/project-pins",
    "GET /api/registry/projects/{slug}",
    "GET /api/registry/projects/{slug}/memory-counts",
    "PATCH /api/registry/projects/{slug}",
    "POST /api/registry/projects/{slug}/archive",
    "POST /api/registry/projects/{slug}/restore",
    "POST /api/registry/projects/{slug}/duplicate",
    # Project templates: using one is gated on the agents it is shared with
    "GET /api/registry/project-templates",
    "GET /api/registry/project-templates/{ref}",
    "POST /api/registry/project-templates/{ref}/use",
    "DELETE /api/registry/projects/{slug}",
    "POST /api/registry/projects/{slug}/outputs",
    "PATCH /api/registry/projects/{slug}/outputs/{output_id}",
    "DELETE /api/registry/projects/{slug}/outputs/{output_id}",
    "POST /api/registry/projects/{slug}/outputs/{output_id}/deliver",
    "POST /api/registry/projects/{slug}/outputs/{output_id}/accept",
    "POST /api/registry/projects/{slug}/members",
    "DELETE /api/registry/projects/{slug}/members/{user_id}",
    "POST /api/registry/projects/{slug}/profiles",
    "DELETE /api/registry/projects/{slug}/profiles/{name}",
    "POST /api/registry/projects/{slug}/contacts",
    "PATCH /api/registry/projects/{slug}/contacts/{contact_id}",
    "DELETE /api/registry/projects/{slug}/contacts/{contact_id}",
    "POST /api/registry/projects/{slug}/links",
    "DELETE /api/registry/projects/{slug}/links",
    "POST /api/registry/projects/{slug}/external-apps",
    "DELETE /api/registry/projects/{slug}/external-apps",
    "GET /api/registry/projects/{slug}/board",
    "GET /api/registry/projects/{slug}/assignable-profiles",
    "GET /api/registry/projects/{slug}/events",
    "GET /api/registry/projects/{slug}/log",
    "POST /api/registry/projects/{slug}/summarise",
    "POST /api/registry/projects/{slug}/cards",
    "GET /api/registry/projects/{slug}/cards/{task_id}",
    "GET /api/registry/projects/{slug}/cards/{task_id}/stream",
    "PATCH /api/registry/projects/{slug}/cards/{task_id}",
    "POST /api/registry/projects/{slug}/cards/{task_id}/reclaim",
    "POST /api/registry/projects/{slug}/cards/{task_id}/stop",
    "GET /api/registry/projects/{slug}/playbook",
    "POST /api/registry/projects/{slug}/playbook",
    "POST /api/registry/projects/{slug}/playbook/toolsets",
    "POST /api/registry/projects/{slug}/playbook/draft",
    "GET /api/registry/projects/{slug}/playbook/draft",
    "POST /api/registry/projects/{slug}/playbook/{rev}/activate",
    "POST /api/registry/projects/{slug}/playbook/{rev}/first-run",
    "POST /api/registry/projects/{slug}/playbook/{rev}/rebase",
    "DELETE /api/registry/projects/{slug}/playbook/{rev}",
    "GET /api/registry/projects/{slug}/playbook/drafts",
    "GET /api/registry/projects/{slug}/playbook/drafts/me",
    "PUT /api/registry/projects/{slug}/playbook/drafts/me",
    "PATCH /api/registry/projects/{slug}/playbook/drafts/me/steps/{key}",
    "DELETE /api/registry/projects/{slug}/playbook/drafts/me/steps/{key}",
    "POST /api/registry/projects/{slug}/playbook/drafts/me/save",
    "DELETE /api/registry/projects/{slug}/playbook/drafts/{user_id}",
    "GET /api/registry/projects/{slug}/directives",
    "POST /api/registry/projects/{slug}/directives",
    "POST /api/registry/projects/{slug}/directives/{directive_id}/retire",
    "POST /api/registry/projects/{slug}/directives/{directive_id}/activate",
    "GET /api/registry/projects/{slug}/runs",
    "GET /api/registry/projects/{slug}/runs/{run_no}",
    "POST /api/registry/projects/{slug}/runs",
    "POST /api/registry/projects/{slug}/runs/{run_no}/continue",
    "POST /api/registry/projects/{slug}/runs/{run_no}/resume",
    "POST /api/registry/projects/{slug}/runs/{run_no}/cancel",
    "GET /api/registry/projects/{slug}/runs/{run_no}/stream",
    "GET /api/registry/projects/{slug}/events/stream",
    "GET /api/registry/projects/{slug}/runs/{run_no}/activity",
    "POST /api/registry/projects/{slug}/runs/{run_no}/stop",
    "POST /api/registry/projects/{slug}/runs/{run_no}/retro",
    "POST /api/registry/projects/{slug}/runs/{run_no}/score",
    "PATCH /api/registry/projects/{slug}/tools",
    "PATCH /api/registry/projects/{slug}/autonomy",
    "PUT /api/registry/projects/{slug}/schedule",
    "POST /api/registry/projects/{slug}/schedule/pause",
    "POST /api/registry/projects/{slug}/schedule/resume",
    "POST /api/registry/projects/{slug}/schedule/resume-prompt/{run_id}/dismiss",
    "DELETE /api/registry/projects/{slug}/schedule",
    "GET /api/registry/projects/{slug}/doctor",
    # iteration batches + requirement versions: project read/write per project
    "GET /api/registry/projects/{slug}/batches",
    "POST /api/registry/projects/{slug}/batches",
    "PATCH /api/registry/projects/{slug}/batches/{batch_id}",
    "GET /api/registry/projects/{slug}/requirements/versions",
    "POST /api/registry/projects/{slug}/requirements/versions",
    "GET /api/registry/projects/{slug}/requirements/versions/{rev}",
    # --- B1 projects_skills_api: project read (D6 summary) per project; run
    # details/candidate bodies need `lab` re-resolved in each profile; dismiss
    # needs project write or host-profile `lab` ---
    "GET /api/registry/projects/{slug}/skills",
    "POST /api/registry/projects/{slug}/skills/candidates/{candidate_id}/dismiss",
    # --- end B1 ---
    # projects_ask_api: project membership checked per project
    "POST /api/registry/projects/{slug}/ask",
    # projects_chat_api: project membership checked per project; members read
    # the group chat, viewers never post, only the caller's own
    # conversations are linked
    "GET /api/registry/projects/{slug}/chat/timeline",
    "POST /api/registry/projects/{slug}/chat/prepare",
    "POST /api/registry/projects/{slug}/chat/messages",
    "POST /api/registry/projects/{slug}/chat/progress",
    # only a file its sender attached in the group chat, for people on the
    # project (viewers included) or an instance admin
    "GET /api/registry/projects/{slug}/chat/media",
    # projects_clarify_api: project membership checked per project
    "GET /api/registry/projects/{slug}/clarify",
    "POST /api/registry/projects/{slug}/clarify/questions",
    "POST /api/registry/projects/{slug}/clarify/answers",
    "POST /api/registry/projects/{slug}/clarify/confirm",
    # projects_outputs_api: project membership checked per project
    "GET /api/registry/projects/{slug}/artifacts",
    "GET /api/registry/projects/{slug}/artifacts/{artifact_id}/content",
    # projects_live_api: project membership checked per project
    "GET /api/registry/projects/{slug}/cards/{task_id}/activity",
    # projects_changes_api: project membership checked per project
    "GET /api/registry/projects/{slug}/changes",
    "POST /api/registry/projects/{slug}/changes",
    "POST /api/registry/projects/{slug}/changes/{change_id}/draft",
    "POST /api/registry/projects/{slug}/changes/{change_id}/approve",
    # projects_board_api: project membership checked per project
    "GET /api/registry/projects/{slug}/board/context",
    "POST /api/registry/projects/{slug}/cards/approve",
    "POST /api/registry/projects/{slug}/cards/{task_id}/unblock",
    "POST /api/registry/projects/{slug}/cards/{task_id}/approvals",
    # web_server: reads, and per-user chat/notification/goal/audio actions scoped by the handler
    "GET /api/media",
    "GET /api/system/stats",
    "GET /api/curator",
    "GET /api/learning/graph",
    "GET /api/learning/node",
    "GET /api/portal",
    "GET /api/comms/whoami",
    "GET /api/auth/my-profiles",
    "GET /api/comms/people/{user_id}/profiles",
    "GET /api/comms/members",
    "GET /api/comms/directory",
    "GET /api/comms/notifications",
    "POST /api/comms/notifications/{notification_id}/answer",
    "POST /api/comms/notifications/{notification_id}/snooze",
    "GET /api/comms/goals",
    "POST /api/comms/goals",
    "PUT /api/comms/goals/{goal_id}/priority",
    "POST /api/comms/goals/{goal_id}/links",
    "POST /api/comms/goals/{goal_id}/advance",
    "POST /api/comms/goals/{goal_id}/close",
    "GET /api/comms/goals/{goal_id}/context",
    "GET /api/comms/changes",
    "GET /api/comms/traces",
    "GET /api/comms/traces/{trace_id}",
    "GET /api/core/manifest",
    "GET /api/gts/graph",
    "GET /api/webview/session",
    "POST /api/webview/session",
    "DELETE /api/webview/session",
    "POST /api/webview/action",
    "POST /api/webview/approval/{approval_id}",
    "POST /api/comms/changes/{change_ref}/undo",
    "POST /api/comms/changes/{change_ref}/redo",
    "GET /api/comms/memory",
    "GET /api/hermes/update/check",
    "POST /api/audio/transcribe",
    "GET /api/audio/elevenlabs/voices",
    "POST /api/audio/speak",
    "GET /api/sessions",
    "GET /api/profiles/sessions",
    "GET /api/sessions/search",
    "GET /api/config",
    "GET /api/onboarding/readiness",
    # get-ready: P2 checklist; handler scopes to the caller, 403s install-wide
    # items for members/viewers
    "GET /api/get-ready",
    "POST /api/get-ready/{item}/test",
    "GET /api/model/options",
    "GET /api/model/recommended-default",
    "GET /api/model/auxiliary",
    "GET /api/model/fallback",
    "GET /api/model/moa",
    "POST /api/sessions/bulk-delete",
    "GET /api/sessions/empty/count",
    "DELETE /api/sessions/empty",
    "GET /api/sessions/stats",
    "GET /api/sessions/lead",
    "GET /api/sessions/tags",
    "POST /api/sessions/tags",
    "DELETE /api/sessions/tags/{tag_id}",
    # session pins: the caller's own pins in the addressed profile; chat scope
    "POST /api/sessions/{session_id}/pin",
    "GET /api/sessions/pin-suggestions",
    "POST /api/sessions/pin-suggestions/dismiss",
    "GET /api/sessions/{session_id}",
    "GET /api/sessions/{session_id}/latest-descendant",
    "GET /api/sessions/{session_id}/messages",
    "GET /api/sessions/{session_id}/tags",
    "POST /api/sessions/{session_id}/tags",
    "DELETE /api/sessions/{session_id}/tags/{tag_id}",
    "POST /api/sessions/{session_id}/tags/suggest",
    "POST /api/sessions/{session_id}/chat",
    "POST /api/sessions/{session_id}/chat/stream",
    "GET /api/sessions/{session_id}/active_run",
    "GET /api/activity/running",
    "GET /api/activity/scheduled",
    "GET /api/activity/finished",
    "POST /api/activity/finished/seen",
    "POST /api/activity/finished/dismiss",
    "POST /api/activity/finished/clear",
    "GET /api/me/tool-pins",
    "PUT /api/me/tool-pins",
    "GET /api/needs-you",
    "POST /api/sessions/{session_id}/chat/stream/attach",
    "POST /api/sessions/{session_id}/chat/stream/cancel",
    "POST /api/sessions/{session_id}/chat/stream/steer",
    "POST /api/sessions/{session_id}/chat/stream/queue/remove",
    "POST /v1/runs/{run_id}/approval",
    "POST /api/sessions",
    "DELETE /api/sessions/{session_id}",
    "PATCH /api/sessions/{session_id}",
    "GET /api/sessions/{session_id}/export",
    "POST /api/sessions/prune",
    "GET /api/cron/jobs",
    "GET /api/mcp/servers",
    "GET /api/mcp/servers/{name}/oauth/status",
    "GET /api/tools",
    "GET /api/tools/{name}/health",
    "GET /api/tools/changes",
    "GET /api/tools/quota",
    "GET /api/mcp/catalog",
    "GET /api/memory",
    "GET /api/skills/hub/sources",
    "GET /api/skills/hub/search",
    "GET /api/skills/hub/browse",
    "GET /api/skills/hub/preview",
    "GET /api/skills/hub/scan",
    "GET /api/profiles/active",
    "GET /api/profiles/{name}/soul",
    "GET /api/capacity",
    "GET /api/profiles/suggestions",
    "GET /api/tools/toolsets",
    "GET /api/access/roles",
    # the caller's own skills permissions in the addressed profile
    "GET /api/access/skills/me",
    # caller-scoped: own effective list; per-role lists only for owner/admin
    "GET /api/agent-home/nav",
    # Settings → Uploads: the upload size limit (the composer pre-checks it)
    "GET /api/agent-home/uploads",
    "GET /api/tools/toolsets/{name}/config",
    "GET /api/tools/computer-use/status",
    "GET /api/analytics/usage",
    "GET /api/analytics/models",
    "GET /api/analytics/models/performance",
    "WS /api/events",
    "GET /api/dashboard/font",
    "GET /dashboard-plugins/{plugin_name}/{file_path:path}",
    # dashboard_auth.routes: the caller's own login session
    "GET /api/auth/me",
    "POST /api/auth/ws-ticket",
    # recordings_api: audio recordings scoped to the signed-in caller
    # (audio-archive pipeline; gated_auth_middleware enforces sign-in)
    "POST /api/recordings",
    "POST /api/recordings/{recording_id}/segments",
    "POST /api/recordings/{recording_id}/finalize",
    "POST /api/recordings/{recording_id}/abort",
    "GET /api/recordings",
    "GET /api/recordings/{recording_id}",
    "GET /api/recordings/{recording_id}/audio",
    "PATCH /api/recordings/{recording_id}",
    "DELETE /api/recordings/{recording_id}",
    "POST /api/recordings/import",
}


def _route_keys(route):
    methods = getattr(route, "methods", None)
    if not methods:
        return [f"WS {route.path}"]
    return [f"{m} {route.path}" for m in sorted(methods) if m != "HEAD"]


def _route_contexts(routes) -> list:
    """Every effective route. Newer FastAPI keeps included routers nested
    (``iter_route_contexts`` walks them); older FastAPI copies them flat into
    ``app.routes`` with the router's dependencies merged in."""
    try:
        from fastapi.routing import iter_route_contexts
    except ImportError:
        return [r for r in routes if hasattr(r, "path") and hasattr(r, "endpoint")]
    return list(iter_route_contexts(routes))


def undeclared_routes(app) -> list[str]:
    """Routes in ``app`` that declare no role and are in no allowlist."""
    from hermes_cli.route_roles import declared_role

    missing = []
    for ctx in _route_contexts(app.routes):
        if declared_role(ctx):
            continue
        for key in _route_keys(ctx):
            if key not in PUBLIC and key not in SIGNED_IN and key not in HANDLER_CHECKED:
                missing.append(key)
    return missing


@pytest.fixture(autouse=True)
def _isolate_hermes_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    try:
        import hermes_constants

        monkeypatch.setattr(hermes_constants, "get_hermes_home", lambda: tmp_path)
    except (ImportError, AttributeError):
        pass
    return tmp_path


def _contexts():
    from hermes_cli.web_server import app

    return _route_contexts(app.routes)


def test_every_route_declares_who_may_call_it():
    from hermes_cli.web_server import app

    missing = undeclared_routes(app)
    assert not missing, (
        "These routes say nothing about who may call them. Add "
        "dependencies=_ADMIN (or _OWNER) for anything that changes the whole "
        "profile or reaches the host, or list them in PUBLIC / SIGNED_IN / "
        f"HANDLER_CHECKED in this test with a reason: {missing}"
    )


def test_a_new_route_without_a_role_is_caught():
    """Proof the check fails closed: an unlisted route on a real app is reported."""
    from fastapi import APIRouter, FastAPI

    from hermes_cli.route_roles import ADMIN

    app = FastAPI()
    router = APIRouter()

    @app.put("/api/brand-new-setting")
    async def brand_new_setting():
        return {}

    @app.put("/api/brand-new-gated-setting", dependencies=ADMIN)
    async def brand_new_gated_setting():
        return {}

    @router.post("/api/brand-new-router-thing")
    async def brand_new_router_thing():
        return {}

    app.include_router(router)
    missing = undeclared_routes(app)
    assert "PUT /api/brand-new-setting" in missing
    assert "POST /api/brand-new-router-thing" in missing
    assert "PUT /api/brand-new-gated-setting" not in missing


def test_allowlists_have_no_stale_or_double_entries():
    from hermes_cli.route_roles import declared_role

    declared, undeclared = set(), set()
    for ctx in _contexts():
        (declared if declared_role(ctx) else undeclared).update(_route_keys(ctx))
    listed = PUBLIC | SIGNED_IN | set(HANDLER_CHECKED)
    assert not (listed - undeclared - declared), sorted(listed - undeclared - declared)
    assert not (listed & declared), (
        "already declare a role; drop them from the allowlist",
        sorted(listed & declared),
    )
    assert not (PUBLIC & SIGNED_IN) and not (PUBLIC & set(HANDLER_CHECKED))
    assert not (SIGNED_IN & set(HANDLER_CHECKED))


def test_handler_checked_routes_still_contain_their_check():
    for ctx in _contexts():
        for key in _route_keys(ctx):
            if key in HANDLER_CHECKED:
                _role, marker = HANDLER_CHECKED[key]
                assert marker in inspect.getsource(ctx.endpoint), (key, marker)


def test_public_api_routes_match_the_login_gate_allowlist():
    from hermes_cli.dashboard_auth.middleware import _path_is_public

    for key in PUBLIC:
        path = key.split(" ", 1)[1]
        if "{" not in path:
            assert _path_is_public(path), key
        elif path.startswith("/api/") and path.count("{") == 1 and path.endswith("}"):
            assert _path_is_public(path.split("{", 1)[0] + "sample-token"), key


# Admin-grade routes named in the review (and a sample of each family). Body
# shapes are realistic so owner/admin requests reach the handler.
ADMIN_ROUTES = [
    ("put", "/api/agent-home/nav/member", {"hidden": ["graph"]}),
    ("put", "/api/agent-home/uploads", {"max_bytes": 2 * 1024**3}),
    ("put", "/api/env", {"key": "OPENAI_API_KEY", "value": "sk-test"}),
    ("delete", "/api/env", {"key": "OPENAI_API_KEY"}),
    ("post", "/api/env/reveal", {"key": "OPENAI_API_KEY"}),
    ("get", "/api/env", None),
    ("put", "/api/config", {"config": {}}),
    ("get", "/api/config/raw", None),
    ("put", "/api/config/raw", {"yaml_text": "model: {}\n"}),
    ("post", "/api/model/set", {"scope": "main", "provider": "openrouter", "model": "x"}),
    ("put", "/api/model/fallback", {"providers": []}),
    ("post", "/api/providers/refresh-keys", None),
    ("post", "/api/hermes/update", None),
    ("get", "/api/files", None),
    ("post", "/api/fs/write-text", {"path": "/tmp/x", "content": "x"}),
    ("get", "/api/logs", None),
    ("post", "/api/gateway/restart", None),
    ("get", "/api/profiles", None),
    ("post", "/api/profiles", {"name": "evil"}),
    ("get", "/api/profiles/stats", None),
    ("put", "/api/profiles/default/creature", {"creature": "octopus"}),
    ("put", "/api/profiles/default/display-name", {"display_name": "Main"}),
    ("post", "/api/skills/hub/install", {"identifier": "x"}),
    ("get", "/api/skills/details?name=x", None),
    ("post", "/api/memory/providers/honcho/oauth/start", None),
    ("post", "/api/mcp/servers", {"name": "evil", "command": "/bin/sh", "args": ["-c", "id"]}),
    ("get", "/api/security-basics", None),
    ("get", "/api/software-upgrade", None),
    ("post", "/api/software-upgrade/start", {"version": "v1.0.0", "password": "x"}),
    ("post", "/api/software-upgrade/finish", None),
]


@pytest.fixture
def acting(monkeypatch):
    """``acting["as"]`` is the logged-in principal (``None`` → no login)."""
    from hermes_cli import web_server

    state = {"as": OWNER}

    async def _fake_principal(request, *, allow_as=False):
        return state["as"] or OWNER

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _fake_principal)
    monkeypatch.setattr(
        web_server,
        "_comms_session_subject",
        lambda request: state["as"].user_id if state["as"] else "",
    )
    return state


@pytest.fixture
def client(acting):
    from starlette.testclient import TestClient

    from hermes_cli.web_server import _SESSION_HEADER_NAME, _SESSION_TOKEN, app

    c = TestClient(app, raise_server_exceptions=False)
    c.headers[_SESSION_HEADER_NAME] = _SESSION_TOKEN
    return c


def _call(client, method, path, body):
    if body is None:
        return client.request(method.upper(), path)
    return client.request(method.upper(), path, json=body)


@pytest.mark.parametrize("who", [MEMBER, VIEWER], ids=["member", "viewer"])
@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES, ids=[f"{m} {p}" for m, p, _ in ADMIN_ROUTES])
def test_member_and_viewer_get_403_on_admin_routes(client, acting, who, method, path, body):
    acting["as"] = who
    resp = _call(client, method, path, body)
    assert resp.status_code == 403, (path, resp.status_code, resp.text[:200])


def test_secret_reveal_and_env_write_blocked_for_member(client, acting, tmp_path):
    from hermes_cli.config import load_env, save_env_value

    save_env_value("OPENAI_API_KEY", "sk-real-secret")
    acting["as"] = MEMBER
    reveal = client.post("/api/env/reveal", json={"key": "OPENAI_API_KEY"})
    assert reveal.status_code == 403
    assert "sk-real-secret" not in reveal.text
    write = client.put("/api/env", json={"key": "OPENAI_API_KEY", "value": "sk-evil"})
    assert write.status_code == 403
    assert load_env().get("OPENAI_API_KEY") == "sk-real-secret"


@pytest.mark.parametrize("who", [OWNER, ADMIN, None], ids=["owner", "admin", "no-login"])
def test_owner_admin_and_operator_can_still_write_env(client, acting, who):
    from hermes_cli.config import load_env

    acting["as"] = who
    resp = client.put("/api/env", json={"key": "OPENAI_API_KEY", "value": "sk-owner"})
    assert resp.status_code == 200, resp.text
    assert load_env().get("OPENAI_API_KEY") == "sk-owner"
    revealed = client.post("/api/env/reveal", json={"key": "OPENAI_API_KEY"})
    assert revealed.status_code == 200 and revealed.json().get("value") == "sk-owner"


@pytest.mark.parametrize("method,path,body", ADMIN_ROUTES, ids=[f"{m} {p}" for m, p, _ in ADMIN_ROUTES])
def test_admin_routes_do_not_403_for_an_admin(client, acting, method, path, body):
    if path == "/api/software-upgrade/start":
        pytest.skip("needs a password sign-in; admin start is covered by test_software_upgrade_api")
    if path == "/api/software-upgrade/finish":
        pytest.skip("runs the root helper; admin finish is covered by test_software_upgrade_api")
    if path == "/api/software-upgrade":
        pytest.skip("runs the root helper; admin read is covered by test_software_upgrade_api")
    if path in ("/api/hermes/update", "/api/gateway/restart", "/api/skills/hub/install",
                "/api/memory/providers/honcho/oauth/start", "/api/profiles", "/api/fs/write-text"):
        pytest.skip("side effect on the host; the gate itself is covered by test_role_gate_unit")
    acting["as"] = ADMIN
    resp = _call(client, method, path, body)
    assert resp.status_code != 403, (path, resp.text[:200])


def test_member_keeps_signed_in_reads(client, acting):
    acting["as"] = MEMBER
    for path in ("/api/config", "/api/model/options", "/api/tools/toolsets", "/api/mcp/servers"):
        assert client.get(path).status_code != 403, path


def test_single_user_install_without_datastore_keeps_access(client, monkeypatch):
    from hermes_cli import web_server

    async def _unconfigured(request, *, allow_as=False):
        raise web_server._CommsNotConfigured("no DSN")

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _unconfigured)
    monkeypatch.setattr(web_server, "_comms_session_subject", lambda request: "someone")
    assert client.put("/api/env", json={"key": "OPENAI_API_KEY", "value": "v"}).status_code == 200


def test_role_gate_unit():
    """The shared dependency: owner/admin pass, member/viewer 403, no login passes."""
    from fastapi import HTTPException

    from hermes_cli import route_roles, web_server

    def run(who, role="admin"):
        req = SimpleNamespace()
        orig = (web_server._comms_session_subject, web_server._comms_resolve_principal)

        async def _principal(request, *, allow_as=False):
            return who

        web_server._comms_session_subject = lambda r: who.user_id if who else ""
        web_server._comms_resolve_principal = _principal
        try:
            dep = route_roles.require_admin if role == "admin" else route_roles.require_owner
            asyncio.run(dep(req))
            return "ok"
        except HTTPException as exc:
            return exc.status_code
        finally:
            web_server._comms_session_subject, web_server._comms_resolve_principal = orig

    assert [run(w) for w in (OWNER, ADMIN, MEMBER, VIEWER, None)] == ["ok", "ok", 403, 403, "ok"]
    assert [run(w, "owner") for w in (OWNER, ADMIN, MEMBER, None)] == ["ok", 403, 403, "ok"]


@pytest.mark.parametrize(
    "who,expected",
    [(OWNER, True), (ADMIN, True), (MEMBER, False), (VIEWER, False)],
    ids=["owner", "admin", "member", "viewer"],
)
def test_terminal_websocket_ticket_needs_admin(monkeypatch, who, expected):
    from hermes_cli import web_server

    async def _principal(request, *, allow_as=False):
        assert request.state.session.user_id == who.user_id
        return who

    monkeypatch.setattr(web_server, "_comms_resolve_principal", _principal)
    ws = SimpleNamespace(state=SimpleNamespace(ws_ticket={"user_id": who.user_id}))
    assert asyncio.run(web_server._ws_ticket_is_admin(ws)) is expected


def test_terminal_websocket_without_ticket_user_keeps_access():
    from hermes_cli import web_server

    ws = SimpleNamespace(state=SimpleNamespace())
    assert asyncio.run(web_server._ws_ticket_is_admin(ws)) is True


# --- agent-home BFF routes -------------------------------------------------
# ``agent-home/src/lib/auth/route-roles.test.ts`` makes every BFF route declare
# a role. This side checks the two tables agree: a BFF handler that calls an
# API-client method hitting an owner/admin Python route must itself be
# labelled admin/owner, so a member gets a clear 403 before anything is sent.
# Skills routes may instead be labelled ``skill:<action>`` (Settings → Skills
# permissions): the BFF then refuses a role without that permission up front.

_REPO = __import__("pathlib").Path(__file__).resolve().parents[2]
_AGENT_HOME = _REPO / "agent-home" / "src"


def _python_admin_route_patterns():
    import re

    from hermes_cli.route_roles import declared_role

    out = []
    for ctx in _contexts():
        if declared_role(ctx) and getattr(ctx, "methods", None):
            rx = "^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(ctx.path)) + "$"
            out.append((set(ctx.methods), re.compile(rx), ctx.path))
    return out


def _client_methods_hitting_admin_routes():
    """``HermesApiClient`` method name -> the owner/admin Python route it calls."""
    import re

    src = (_AGENT_HOME / "lib" / "api" / "client.ts").read_text()
    admin = _python_admin_route_patterns()
    hits = {}
    for m in re.finditer(r"\n  (?:async )?(\w+)\(", src):
        end = src.find("\n  }\n", m.end())
        body = src[m.end():end]
        method = re.search(r'method:\s*"(\w+)"', body)
        verb = method.group(1) if method else "GET"
        for pm in re.finditer(r'[`"](/(?:api|v1)/[^`"]*)[`"]', body):
            path = re.sub(r"\$\{[^}]*\}", "X", pm.group(1)).split("?")[0]
            for methods, rx, route in admin:
                if verb in methods and rx.match(path):
                    hits[m.group(1)] = route
    return hits


def test_bff_routes_that_proxy_admin_routes_are_admin_only():
    import json
    import re

    roles = json.loads((_AGENT_HOME / "lib" / "auth" / "route-roles.json").read_text())
    admin_methods = _client_methods_hitting_admin_routes()
    assert "setEnvVar" in admin_methods and "setModelAssignment" in admin_methods
    wrong = []
    for file in (_AGENT_HOME / "app" / "api").rglob("route.ts"):
        route = "/" + file.parent.relative_to(_AGENT_HOME / "app").as_posix()
        src = file.read_text()
        found = list(re.finditer(r"export (?:async )?function (GET|POST|PUT|PATCH|DELETE)\b", src))
        for i, m in enumerate(found):
            body = src[m.end(): found[i + 1].start() if i + 1 < len(found) else len(src)]
            key = f"{m.group(1)} {route}"
            for name, py_route in admin_methods.items():
                role = roles.get(key) or ""
                gated = role in ("admin", "owner") or (route.startswith("/api/skills") and role.startswith("skill:"))
                if re.search(rf"\.{name}\(", body) and not gated:
                    wrong.append((key, name, py_route, role))
    assert not wrong, wrong
