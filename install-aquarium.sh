#!/usr/bin/env bash
# install-aquarium.sh — install the whole Aquarium stack on a fresh Ubuntu 24.04 VM.
#
# From a git clone (installs exactly that clone; asks for the instance settings):
#   git clone https://github.com/ai-Aquarium/aquarium.git && cd aquarium && sudo ./install-aquarium.sh
#   ./install-aquarium.sh --check      read-only preflight: OS, CPU, memory, disk, ports, DNS
#
# Without a clone:
#   curl -fsSL https://raw.githubusercontent.com/ai-Aquarium/aquarium/develop/install-aquarium.sh \
#     | sudo AQUARIUM_HOME_DOMAIN=home.example.com AQUARIUM_DASHBOARD_DOMAIN=example.com bash -s -- [OPTION]
#
# What to install (one option; default: the clone the script runs from, else --channel stable):
#   --from-checkout       the git clone this script is in, copied to $AQUARIUM_ROOT/hermes-agent
#                         (no download; not signature-verified; updates: scripts/aquarium-update.sh)
#   --version vX.Y.Z      that GitHub release of ai-Aquarium/aquarium
#   --channel stable|beta newest release on the channel (beta includes pre-releases)
#   --from-branch BRANCH  a git checkout of BRANCH (development boxes only; not verified)
# Instance settings (asked once when run in a terminal; saved in /etc/aquarium/aquarium.conf
# and reused by every re-run): --org-name NAME, --home-domain HOST, --dashboard-domain HOST,
# --owner-id LOGIN, --owner-email EMAIL. --yes never asks (defaults fill the gaps).
# A release is installed only after its SHA256SUMS passes a cosign signature check (signed by
# this repo's release workflow for that tag) and the tarball matches it. Releases are unpacked
# root-owned into /opt/aquarium/releases/<version>; /opt/aquarium/current points at the active
# one and $AQUARIUM_ROOT/hermes-agent points at current. Tool versions, the Supabase commit and
# its image digests are pinned in deploy/install/pins.env and supabase-images.lock.
#
# Installs: system packages, Docker, Node 22, uv, Caddy; the Aquarium release (or checkout) and its
# Python/Node dependencies; self-hosted Supabase (Docker Compose); the database roles and
# first owner; the local embedding service (bge-m3) and speech-to-text sidecar (SenseVoice);
# app-mcp; agent-home; the dashboard and gateway; systemd units and the Caddy site with
# automatic TLS. Then runs health checks.
#
# Re-running is safe: generated secrets are kept in $AQUARIUM_ROOT/aquarium-secrets.env
# (root-only) and reused; existing Supabase data and config.yaml are never overwritten.
#
# Settings (environment variables, all optional):
#   AQUARIUM_HOME_DOMAIN       public hostname for agent-home (the app). Unset = no Caddy/TLS,
#                              only SSH is reachable from outside (useful for a test VM).
#   AQUARIUM_DASHBOARD_DOMAIN  public hostname for the operator dashboard.
#   AQUARIUM_OWNER_ID          login name of the first owner            (default: admin)
#   AQUARIUM_ORG_NAME          organization this instance is for        (default: Aquarium)
#   AQUARIUM_OWNER_EMAIL       owner's email, the Let's Encrypt contact (default: none)
#   (each of these five: --option > environment > saved instance settings > prompt > default)
#   AQUARIUM_REPO / AQUARIUM_BRANCH   source for --from-branch (default: ai-Aquarium/aquarium, develop);
#                              setting AQUARIUM_BRANCH alone also selects a branch install
#   AQUARIUM_ROOT              install root                              (default: /opt/data)
#   AQUARIUM_SUPABASE_REF      supabase/supabase commit for the compose files (default: pins.env;
#                              every image it uses must be in deploy/install/supabase-images.lock)
#   AQUARIUM_INSTALLER_REF     git ref to fetch deploy/install/ from when this script is piped
#                              from curl (default: AQUARIUM_BRANCH)
#   AQUARIUM_SKIP_EMBED_MODEL=1  don't download the ~2.3 GB embedding model now
#   AQUARIUM_SKIP_STT_MODEL=1    don't download the ~250 MB speech-to-text model now
set -Eeuo pipefail

ROOT=${AQUARIUM_ROOT:-/opt/data}
REPO_URL=${AQUARIUM_REPO:-https://github.com/ai-Aquarium/aquarium.git}
BRANCH=${AQUARIUM_BRANCH:-develop}
HOME_DOMAIN=${AQUARIUM_HOME_DOMAIN:-}
DASH_DOMAIN=${AQUARIUM_DASHBOARD_DOMAIN:-}
OWNER_ID=${AQUARIUM_OWNER_ID:-admin}
ORG_NAME=${AQUARIUM_ORG_NAME:-}        # these five are final after aq_resolve_instance
OWNER_EMAIL=${AQUARIUM_OWNER_EMAIL:-}
SUPABASE_REF=${AQUARIUM_SUPABASE_REF:-}
APP=$ROOT/hermes-agent
HERMES_HOME_DIR=$ROOT/hermes-home
SUPA=$ROOT/supabase/docker
EMBED=$ROOT/hermes-embed
STT=$ROOT/hermes-stt
SECRETS=$ROOT/aquarium-secrets.env
APP_ENV=$ROOT/hermes.env
UNIT_DIR=/etc/systemd/system
EMBED_MODEL=BAAI/bge-m3
EMBED_REV=5617a9f61b028005a4858fdac845db406aefb181
# SenseVoice-Small int8 (en/zh/yue/ja/ko + emotion/event tags) + silero-vad, the
# same artifacts docs/deployment/local-stt.md's cold rebuild downloads.
STT_RELEASE=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models
STT_MODEL=sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17

log()  { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }
trap 'die "failed at line $LINENO: $BASH_COMMAND"' ERR

# Release/pin/component helpers live in deploy/install/ next to this script; when the script
# is piped from curl there is no "next to", so fetch them from the same ref.
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || true)
HELPERS=$SCRIPT_DIR/deploy/install
# Run from a git clone (not piped): that clone is the default thing to install.
AQ_CHECKOUT=
if [ -n "$SCRIPT_DIR" ] && [ -e "$SCRIPT_DIR/.git" ] && [ -f "$HELPERS/lib.sh" ]; then AQ_CHECKOUT=$SCRIPT_DIR; fi
if [ ! -f "$HELPERS/lib.sh" ]; then
  HELPERS=$(mktemp -d)
  for f in lib.sh pins.env supabase-images.lock; do
    curl -fsSL "https://raw.githubusercontent.com/ai-Aquarium/aquarium/${AQUARIUM_INSTALLER_REF:-$BRANCH}/deploy/install/$f" \
      -o "$HELPERS/$f" || die "cannot fetch deploy/install/$f"
  done
fi
# shellcheck source=deploy/install/lib.sh
. "$HELPERS/lib.sh"
# shellcheck source=deploy/install/pins.env
. "$HELPERS/pins.env"
SUPABASE_REF=${SUPABASE_REF:-$SUPABASE_COMMIT}
aq_parse_args "$@"
if [ "$SOURCE_MODE" = help ]; then
  cat <<'USAGE'
usage: install-aquarium.sh [SOURCE] [SETTINGS] [--yes] [--check]
  SOURCE    --from-checkout (default when run from a git clone) | --version vX.Y.Z
            | --channel stable|beta | --from-branch BRANCH
  SETTINGS  --org-name NAME --home-domain HOST --dashboard-domain HOST
            --owner-id LOGIN --owner-email EMAIL   (asked for when missing, saved for re-runs)
  --yes     never ask; missing settings take their defaults
  --check   only report whether this server is ready (OS, CPU, memory, disk, ports, DNS)
USAGE
  exit 0
fi
# Instance settings live in /etc/aquarium/aquarium.conf; GIT_INSTALL = code comes from git.
GIT_INSTALL=0
if [ "$SOURCE_MODE" = branch ] || [ "$SOURCE_MODE" = checkout ]; then GIT_INSTALL=1; fi
if [ "$CHECK_ONLY" = 1 ]; then
  ASSUME_YES=1
  aq_resolve_instance || exit 1
  echo "Preflight (read-only; nothing is changed):"
  if aq_preflight "$HOME_DOMAIN" "$DASHBOARD_DOMAIN"; then exit 0; else exit 1; fi
fi
as_hermes() { sudo -u hermes -H env HERMES_HOME="$HERMES_HOME_DIR" "$@"; }
rand() { openssl rand -hex "${1:-24}"; }
# uv-managed Pythons must live outside /root so the hermes account can run the venvs.
export UV_PYTHON_INSTALL_DIR=/usr/local/share/uv/python
mkvenv() {  # mkvenv DIR: (re)create a 3.11 venv the hermes account can execute
  if ! { [ -x "$1/bin/python" ] && sudo -u hermes "$1/bin/python" -V >/dev/null 2>&1; }; then
    rm -rf "$1" && uv venv -q "$1" --python 3.11
  fi
}
fix_paths() { sed "s#/opt/data/hermes-agent#$APP#g; s#/opt/data/hermes-embed#$EMBED#g; s#/opt/data/hermes-stt#$STT#g"; }

# ---------------------------------------------------------------- 0. preflight
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"
. /etc/os-release
[ "${ID:-}" = ubuntu ] || die "Ubuntu required (found ${ID:-unknown})"
aq_resolve_instance || die "instance settings are not valid (see above)"
DASH_DOMAIN=$DASHBOARD_DOMAIN
log "Preflight"
aq_preflight "$HOME_DOMAIN" "$DASH_DOMAIN" || die "this server is not ready (FAIL lines above)"
mkdir -p "$ROOT"
if [ "$SOURCE_MODE" = checkout ]; then
  BRANCH=$(aq_git "$AQ_CHECKOUT" rev-parse --abbrev-ref HEAD)
  REPO_URL=$(aq_git "$AQ_CHECKOUT" remote get-url origin 2>/dev/null || echo "$REPO_URL")
fi
# Saved before anything else, so a re-run after a failure asks nothing again.
aq_save_instance DATA_ROOT="$ROOT" INSTALL_SOURCE="$SOURCE_MODE" \
  BRANCH="$([ "$GIT_INSTALL" = 1 ] && echo "$BRANCH")"

# ---------------------------------------------------------------- 1. system packages
log "System packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg git build-essential python3-dev \
  openssl jq rsync sudo ufw tesseract-ocr debian-keyring debian-archive-keyring apt-transport-https \
  docker.io docker-compose-v2
systemctl enable --now docker
# Only SSH and the Caddy ports are public; everything else listens on 127.0.0.1.
# The dashboard binds 0.0.0.0 so its login gate is on (as in prod); ufw keeps :9119 closed.
ufw default deny incoming >/dev/null
ufw allow OpenSSH >/dev/null && ufw allow 80/tcp >/dev/null && ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null

# Exact versions from deploy/install/pins.env.
aq_install_node
aq_install_uv
if [ -n "$HOME_DOMAIN$DASH_DOMAIN" ]; then aq_install_caddy; fi
log "Automatic security updates and SSH check"
aq_enable_unattended_upgrades
aq_ssh_check
if [ "$(swapon --noheadings | wc -l)" -eq 0 ] && [ ! -f /swapfile ]; then
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

# ---------------------------------------------------------------- 2. service account + secrets
log "Service account and secrets"
id hermes >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/hermes --shell /usr/sbin/nologin hermes
# The agent's terminal commands run as hermes-tools (deploy/hermes-tools-exec): a separate
# user cannot read the gateway's environment (/proc/<pid>/environ) or hermes's secret files.
id hermes-tools >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/hermes-tools \
  --shell /usr/sbin/nologin hermes-tools
# hermes is in the hermes-tools group (not the other way round) so the gateway can read the
# working-directory and snapshot files a command leaves behind; hermes-tools still can't read hermes's.
usermod -aG hermes-tools hermes
install -d -m 700 -o root -g root "$ROOT/deploy"
touch "$SECRETS" && chmod 600 "$SECRETS"
secret() {  # secret NAME [value]: read from the secrets file, else set it once
  local name=$1 val
  val=$(sed -n "s/^$name=//p" "$SECRETS" | tail -1)
  if [ -z "$val" ]; then val=${2:-$(rand)}; echo "$name=$val" >> "$SECRETS"; fi
  printf '%s' "$val"
}
PG_PASSWORD=$(secret POSTGRES_PASSWORD)
JWT_SECRET=$(secret JWT_SECRET "$(rand 32)")
SESSION_SECRET=$(secret AGENT_HOME_SESSION_SECRET "$(rand 32)")
APP_MCP_SECRET=$(secret APP_MCP_TICKET_SECRET "$(rand 32)")
APPS_TICKET_SECRET=$(secret AGENT_HOME_APPS_TICKET_SECRET "$(rand 32)")
READ_DB_PASSWORD=$(secret HERMES_APP_READ_DB_PASSWORD)
APP_DB_PASSWORD=$(secret HERMES_APP_DB_PASSWORD)
SITE_ADMIN_DB_PASSWORD=$(secret HERMES_SITE_ADMIN_DB_PASSWORD)
DASH_AUTH_SECRET=$(secret DASHBOARD_BASIC_AUTH_SECRET "$(rand 32)")
TENANT=$(secret POOLER_TENANT_ID aquarium)
jwt() {  # jwt ROLE: HS256 Supabase key, valid 10 years
  python3 - "$JWT_SECRET" "$1" <<'PY'
import base64, hashlib, hmac, json, sys, time
b = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=").decode()
now = int(time.time())
h = b(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
p = b(json.dumps({"role": sys.argv[2], "iss": "supabase", "iat": now, "exp": now + 10 * 365 * 86400}).encode())
s = b(hmac.new(sys.argv[1].encode(), f"{h}.{p}".encode(), hashlib.sha256).digest())
print(f"{h}.{p}.{s}")
PY
}
ANON_KEY=$(secret SUPABASE_ANON_KEY "$(jwt anon)")
SERVICE_KEY=$(secret SUPABASE_SERVICE_ROLE_KEY "$(jwt service_role)")

# ---------------------------------------------------------------- 3. application checkout
if [ "$SOURCE_MODE" = branch ]; then
  log "Aquarium source ($REPO_URL @ $BRANCH, unverified development install)"
  [ ! -L "$APP" ] || die "$APP points at a release install; install a release with --version instead"
  if [ ! -d "$APP/.git" ]; then
    git clone --branch "$BRANCH" "$REPO_URL" "$APP"
  else
    git -C "$APP" fetch -q origin "$BRANCH" && git -C "$APP" merge -q --ff-only "origin/$BRANCH"
  fi
  git config --system --add safe.directory "$APP" 2>/dev/null || true
elif [ "$SOURCE_MODE" = checkout ]; then
  log "Aquarium source (this clone: $AQ_CHECKOUT @ $BRANCH $(aq_git "$AQ_CHECKOUT" rev-parse --short HEAD), unverified development install)"
  [ ! -L "$APP" ] || die "$APP points at a release install; install a release with --version instead"
  aq_sync_checkout "$AQ_CHECKOUT" "$APP"
  git config --system --get-all safe.directory 2>/dev/null | grep -qxF "$APP" \
    || git config --system --add safe.directory "$APP" 2>/dev/null || true
else
  aq_check_compat_path "$APP"
  VERSION=$(aq_resolve_version)
  log "Aquarium release $VERSION (signature + checksum verified)"
  if [ ! -d "$AQ_OPT/releases/$VERSION" ]; then
    DL=$(mktemp -d)
    aq_download_release "$VERSION" "$DL"
    COSIGN=$(aq_install_cosign)
    aq_verify_release "$COSIGN" "$DL" "$VERSION"
    aq_unpack_release "$DL/$(aq_tarball_name "$VERSION")" "$VERSION"
    rm -rf "$DL"
  fi
  aq_activate_release "$VERSION" "$APP"
fi

log "Python dependencies"
cd "$APP"
mkvenv "$APP/.venv"
# app-mcp runs from its folder (python -m app_mcp.server) on this venv; install only its deps.
# Extras + pins match the production venv (it carried ~30 packages beyond the lock).
uv pip install -q --python .venv/bin/python \
  -e ".[all,dev,messaging,app-push,documents,mssql,winrm,edge-tts,bedrock,sites]" \
  "mcp>=1.26,<2" "websockets>=15,<16" google-genai==2.13.0 pymupdf==1.28.2 pymysql==1.2.0 \
  pytesseract==0.3.13 tabulate==0.10.0 tornado==6.5.7 numpy==2.4.3
# Headless Chromium for site-source refreshes ([sites] installs the playwright package).
bash deploy/install-site-browser "$APP/.venv/bin/python" hermes

log "Node dependencies and builds (agent-home, dashboard)"
# A release ships agent-home and the dashboard prebuilt; build only what is missing.
if [ "$GIT_INSTALL" = 1 ] || [ ! -d node_modules ]; then npm ci --no-audit --no-fund --silent; fi
if [ "$GIT_INSTALL" = 1 ] || [ ! -f hermes_cli/web_dist/index.html ]; then (cd web && npm run build); fi
if [ "$GIT_INSTALL" = 1 ] || [ ! -f agent-home/.next/BUILD_ID ]; then npm run build --workspace agent-home; fi
chmod +x agent-home/deploy/start.sh
# WhatsApp bridge dependencies (the service account cannot write into a release).
(cd scripts/whatsapp-bridge && npm ci --no-audit --no-fund --silent --omit=dev)

log "VPN helper and office file-share support"
aq_install_vpn_support "$APP"
aq_install_security_check "$APP"
# Local apps (FG-33): app/build units and slices, the root helper and its sudoers rule.
aq_install_app_runtime "$APP" "$HERMES_HOME_DIR"

# ---------------------------------------------------------------- 4. Supabase
log "Supabase (self-hosted, Docker Compose)"
if [ ! -f "$SUPA/docker-compose.yml" ]; then
  rm -rf "$ROOT/supabase/src"
  aq_fetch_supabase "$SUPABASE_REF" "$ROOT/supabase/src"
  mkdir -p "$SUPA" && cp -a "$ROOT/supabase/src/docker/." "$SUPA/"
  aq_pin_compose_images "$SUPA/docker-compose.yml" "$HELPERS/supabase-images.lock"
  cp "$SUPA/.env.example" "$SUPA/.env"
fi
chmod 600 "$SUPA/.env"
set_env() {  # set_env FILE KEY VALUE (replace or append)
  local f=$1 k=$2 v=$3
  if grep -q "^$k=" "$f"; then
    python3 - "$f" "$k" "$v" <<'PY'
import sys
f, k, v = sys.argv[1:]
lines = open(f).read().splitlines()
open(f, "w").write("\n".join(f"{k}={v}" if l.startswith(k + "=") else l for l in lines) + "\n")
PY
  else echo "$k=$v" >> "$f"; fi
}
# Upstream .env pins COMPOSE_FILE, which stops Compose auto-loading the loopback override.
set_env "$SUPA/.env" COMPOSE_FILE docker-compose.yml:docker-compose.override.yml
set_env "$SUPA/.env" POSTGRES_PASSWORD "$PG_PASSWORD"
set_env "$SUPA/.env" JWT_SECRET "$JWT_SECRET"
set_env "$SUPA/.env" ANON_KEY "$ANON_KEY"
set_env "$SUPA/.env" SERVICE_ROLE_KEY "$SERVICE_KEY"
set_env "$SUPA/.env" DASHBOARD_USERNAME supabase
set_env "$SUPA/.env" DASHBOARD_PASSWORD "$(secret SUPABASE_STUDIO_PASSWORD)"
set_env "$SUPA/.env" SECRET_KEY_BASE "$(secret SUPABASE_SECRET_KEY_BASE "$(rand 32)")"
set_env "$SUPA/.env" VAULT_ENC_KEY "$(secret SUPABASE_VAULT_ENC_KEY "$(rand 16)")"
set_env "$SUPA/.env" PG_META_CRYPTO_KEY "$(secret SUPABASE_PG_META_CRYPTO_KEY "$(rand 16)")"
set_env "$SUPA/.env" LOGFLARE_PUBLIC_ACCESS_TOKEN "$(secret LOGFLARE_PUBLIC_ACCESS_TOKEN)"
set_env "$SUPA/.env" LOGFLARE_PRIVATE_ACCESS_TOKEN "$(secret LOGFLARE_PRIVATE_ACCESS_TOKEN)"
set_env "$SUPA/.env" POOLER_TENANT_ID "$TENANT"
set_env "$SUPA/.env" FILE_SIZE_LIMIT 5368709120
set_env "$SUPA/.env" SITE_URL "https://${HOME_DOMAIN:-localhost}"
set_env "$SUPA/.env" API_EXTERNAL_URL "http://127.0.0.1:8000"
set_env "$SUPA/.env" SUPABASE_PUBLIC_URL "http://127.0.0.1:8000"
set_env "$SUPA/.env" DISABLE_SIGNUP true
# Docker-published ports bypass ufw, so keep the API gateway and pooler on loopback.
cat > "$SUPA/docker-compose.override.yml" <<'YML'
services:
  api-gw:
    ports: !override
      - 127.0.0.1:${API_GW_HTTP_PORT:-${KONG_HTTP_PORT:-8000}}:8000/tcp
  supavisor:
    ports: !override
      - 127.0.0.1:${POSTGRES_PORT}:5432
      - 127.0.0.1:${POOLER_PROXY_PORT_TRANSACTION}:6543
YML
(cd "$SUPA" && docker compose pull -q && docker compose up -d)
log "Waiting for Postgres"
for _ in $(seq 1 90); do
  docker exec supabase-db pg_isready -U postgres -h localhost >/dev/null 2>&1 && break; sleep 5
done
docker exec supabase-db pg_isready -U postgres -h localhost >/dev/null || die "supabase-db not ready"
DB_PORT=$(sed -n 's/^POSTGRES_PORT=//p' "$SUPA/.env"); DB_PORT=${DB_PORT:-5432}
DATABASE_URL="postgresql://postgres.$TENANT:$PG_PASSWORD@127.0.0.1:$DB_PORT/postgres"
for _ in $(seq 1 60); do
  db_ok=0
  "$APP/.venv/bin/python" -c "import asyncio,asyncpg,sys;asyncio.run(asyncpg.connect(sys.argv[1]))" "$DATABASE_URL" 2>/dev/null && db_ok=1 && break
  sleep 5
done
[ "$db_ok" = 1 ] || die "cannot connect to Postgres through the Supabase pooler"
# Services, the gateway and the agent's database commands log in as the limited hermes_app
# role (no table changes, no Supabase auth/storage/vault, no other schemas). The postgres
# address above is the schema owner's; it only goes into root's db-admin.env (step 6).
APP_DATABASE_URL="postgresql://hermes_app.$TENANT:$APP_DB_PASSWORD@127.0.0.1:$DB_PORT/postgres"

# ---------------------------------------------------------------- 5. Hermes home + config
log "Agent home and config.yaml"
install -d -o hermes -g hermes -m 750 "$HERMES_HOME_DIR" "$HERMES_HOME_DIR/workspaces"
umask 077
cat > "$APP_ENV" <<ENV
DATABASE_URL=$APP_DATABASE_URL
SUPABASE_URL=http://127.0.0.1:8000
SUPABASE_SERVICE_ROLE_KEY=$SERVICE_KEY
# Member logins: the dashboard "supabase" auth provider verifies GoTrue tokens with these.
SUPABASE_ANON_KEY=$ANON_KEY
SUPABASE_JWT_SECRET=$JWT_SECRET
HERMES_HOME=$HERMES_HOME_DIR
ENV
umask 022
chown root:hermes "$APP_ENV" && chmod 640 "$APP_ENV"
# Model/provider API keys go in $HERMES_HOME/.env (secrets only), added by the operator.
[ -f "$HERMES_HOME_DIR/.env" ] || install -o hermes -g hermes -m 600 /dev/null "$HERMES_HOME_DIR/.env"

as_hermes "$APP/.venv/bin/python" - "$OWNER_ID" "$DASH_AUTH_SECRET" <<'PY'
import os, secrets, sys
from pathlib import Path
import yaml
from plugins.dashboard_auth.basic import hash_password
owner, secret = sys.argv[1:]
path = Path(os.environ["HERMES_HOME"]) / "config.yaml"
cfg = yaml.safe_load(path.read_text()) if path.exists() else {}
cfg = cfg or {}
def default(d, key, value):
    d.setdefault(key, value)
    return d[key]
default(cfg, "datastore", {"mode": "prod", "supabase_app": {"dsn": "${DATABASE_URL}"}})
# New installs keep DATABASE_URL out of the agent's shell; written explicitly so
# deploy-hermes.sh's switch for boxes set up before F16 leaves it alone.
default(cfg, "security", {}).setdefault("terminal_database_credentials", False)
mem = default(cfg, "memory", {})
mem.setdefault("provider", "supabase_pgvector")
mem.setdefault("embedding", {"provider": "local_http", "endpoint": "http://127.0.0.1:8791",
                             "model": "BAAI/bge-m3", "dim": 1024, "timeout_seconds": 120})
mem.setdefault("rag", {"enabled": True})
basic = default(default(cfg, "dashboard", {}), "basic_auth", {})
if not basic.get("password_hash"):
    # Random placeholder nobody knows; the owner sets the real password from the
    # one-time setup link printed at the end (hermes_cli/first_run.py).
    basic.update(username=owner, password_hash=hash_password(secrets.token_urlsafe(32)), secret=secret)
path.write_text(yaml.safe_dump(cfg, sort_keys=False))
path.chmod(0o600)
PY
chown -R hermes:hermes "$HERMES_HOME_DIR"

# ---------------------------------------------------------------- 6. database roles + first owner
log "Database roles and first owner"
# Run `hermes` as the service account with the app env (DATABASE_URL etc.) loaded.
run_env() { sudo -u hermes -H bash -c 'set -a; . "$0"; set +a; exec "$@"' "$APP_ENV" "$@"; }
hermes_db() { run_env "$APP/.venv/bin/hermes" "$@"; }
cd "$APP"
# A fresh database has no app schema yet. `hermes db migrate` creates the schemas, every
# table and row rule, pgvector and the non-BYPASSRLS hermes_app role's grants, as the
# schema owner, plus agent-home's private media bucket (SUPABASE_* from $APP_ENV). That owner address lives only in root's /etc/aquarium/db-admin.env and
# reaches the migrate process over stdin; deploy/hermes-deploy.sh re-runs it on each deploy.
# Membership is skipped: `GRANT hermes_app TO CURRENT_USER` kills the backend on self-hosted
# Supabase (see ensure_app_role), so agent-home reads through the agent_home_app LOGIN role.
# pgvector is created here, once, before any service starts: on first boot the dashboard,
# gateway and app-mcp each run `CREATE EXTENSION IF NOT EXISTS vector` at the same moment,
# and all but one fail with a duplicate-key error on pg_extension.
install -d -m 700 /etc/aquarium
( umask 077; printf 'HERMES_DB_ADMIN_URL=%s\nHERMES_APP_DB_PASSWORD=%s\nHERMES_APP_READ_DB_PASSWORD=%s\nHERMES_SITE_ADMIN_DB_PASSWORD=%s\n' \
    "$DATABASE_URL" "$APP_DB_PASSWORD" "$READ_DB_PASSWORD" "$SITE_ADMIN_DB_PASSWORD" > /etc/aquarium/db-admin.env )
chown root:root /etc/aquarium/db-admin.env
chmod 600 /etc/aquarium/db-admin.env
# Also makes hermes_app and agent_home_app login roles with the passwords in that file.
run_env "$APP/.venv/bin/python" -I -m hermes_cli.db_migrate --dsn-stdin < /etc/aquarium/db-admin.env
# pg_net leaves its tables open to every login, so app-data questions would be refused;
# only supabase_admin can close them (deploy/hermes-deploy.sh re-runs this).
bash deploy/hermes-lock-pg-net || aq_warn "could not lock down pg_net; app-data questions stay refused"
# `owner show` exits 0 even when no owner is set, so test its output.
hermes_db owner show 2>/dev/null | grep -q "^Owner:" || hermes_db owner init "$OWNER_ID" --display "$OWNER_ID"
hermes_db owner alias "$OWNER_ID" >/dev/null 2>&1 || true

# ---------------------------------------------------------------- 7. embedding service
log "Embedding service ($EMBED_MODEL)"
install -d -o hermes -g hermes "$EMBED" "$EMBED/models"
mkvenv "$EMBED/venv"
uv pip install -q --python "$EMBED/venv/bin/python" --index-url https://download.pytorch.org/whl/cpu torch==2.13.0
uv pip install -q --python "$EMBED/venv/bin/python" sentence-transformers==5.7.0 transformers==5.15.1 \
  fastapi==0.141.1 uvicorn==0.52.4 huggingface-hub==1.28.0
if [ "${AQUARIUM_SKIP_EMBED_MODEL:-0}" != 1 ]; then
  sudo -u hermes -H "$EMBED/venv/bin/python" -c "
from huggingface_hub import snapshot_download
snapshot_download('$EMBED_MODEL', revision='$EMBED_REV', cache_dir='$EMBED/models')"
fi

# ---------------------------------------------------------------- 8. speech-to-text service
log "Speech-to-text service (SenseVoice int8, sherpa-onnx)"
# Sibling of the embedding service: own venv, own model dir, a loopback-only unit.
# These are the same steps docs/deployment/local-stt.md documents for a cold rebuild.
install -d -o hermes -g hermes "$STT" "$STT/models"
mkvenv "$STT/venv"
uv pip install -q --python "$STT/venv/bin/python" "sherpa-onnx>=1.13,<3"
if [ "${AQUARIUM_SKIP_STT_MODEL:-0}" != 1 ]; then
  if [ ! -f "$STT/models/sense-voice-int8/model.int8.onnx" ]; then
    curl -fL "$STT_RELEASE/$STT_MODEL.tar.bz2" -o /tmp/sense-voice.tar.bz2
    tar -xf /tmp/sense-voice.tar.bz2 -C "$STT/models/"
    [ -d "$STT/models/sense-voice-int8" ] || mv "$STT/models/$STT_MODEL" "$STT/models/sense-voice-int8"
    rm -f /tmp/sense-voice.tar.bz2
  fi
  [ -f "$STT/models/silero_vad.onnx" ] || curl -fL "$STT_RELEASE/silero_vad.onnx" -o "$STT/models/silero_vad.onnx"
  chown -R hermes:hermes "$STT/models"
fi
# The archive the scan worker and the recordings API share; closed like the other
# raw stores (deploy/hermes-close-data). The unit's ExecStartPre recreates it too.
install -d -o hermes -g hermes -m 700 \
  "$ROOT/recordings" "$ROOT/recordings/incoming" "$ROOT/recordings/live" \
  "$ROOT/recordings/processed" "$ROOT/recordings/transcripts"
fix_paths < deploy/hermes-stt.service > "$UNIT_DIR/hermes-stt.service"
# --as names the principal transcripts ingest under; the shipped unit carries the
# original box's owner, a fresh install files them under this install's owner.
fix_paths < deploy/hermes-recordings-scan.service \
  | sed -e "s#/opt/data/recordings#$ROOT/recordings#g" \
        -e "s#/opt/data/hermes-home#$HERMES_HOME_DIR#g" \
        -e "s#/opt/data/hermes.env#$APP_ENV#g" \
        -e "s/--as leo_owner/--as $OWNER_ID/" \
  > "$UNIT_DIR/hermes-recordings-scan.service"
install -m 644 deploy/hermes-recordings-scan.timer "$UNIT_DIR/hermes-recordings-scan.timer"
# Same opt-out as the embedding model: the service is installed but the weights are
# not on disk yet, so --offline would forbid the first start from fetching them.
if [ "${AQUARIUM_SKIP_STT_MODEL:-0}" = 1 ]; then sed -i 's/ --offline//' "$UNIT_DIR/hermes-stt.service"; fi
systemctl daemon-reload
if [ "${AQUARIUM_SKIP_STT_MODEL:-0}" != 1 ]; then
  systemctl enable --now hermes-stt
else
  # Without the weights the service cannot serve yet; enable it for boot but do not
  # crash-loop it now. Start it once the documented download has been done.
  systemctl enable -q hermes-stt
  echo "  note: AQUARIUM_SKIP_STT_MODEL=1 — model download deferred; see docs/deployment/local-stt.md"
fi
systemctl enable -q --now hermes-recordings-scan.timer

# ---------------------------------------------------------------- 9. agent-home + app-mcp env
log "agent-home and app-mcp settings"
AH_DB_URL="postgresql://agent_home_app.$TENANT:$READ_DB_PASSWORD@127.0.0.1:$DB_PORT/postgres"
# Secrets stay outside the checkout, root:root 0600: systemd reads them as root
# for the units, the hermes user (and the agent's shell) can't (review F16).
install -d -m 700 /etc/aquarium
umask 077
cat > /etc/aquarium/agent-home.env <<ENV
AGENT_HOME_SESSION_SECRET=$SESSION_SECRET
DATABASE_URL=$AH_DB_URL
SUPABASE_URL=http://127.0.0.1:8000
SUPABASE_ANON_KEY=$ANON_KEY
SUPABASE_SERVICE_ROLE_KEY=$SERVICE_KEY
AGENT_HOME_APP_MCP_SECRET=$APP_MCP_SECRET
AGENT_HOME_APPS_TICKET_SECRET=$APPS_TICKET_SECRET
AGENT_HOME_API_URL=http://127.0.0.1:9119
AGENT_HOME_DATASTORE_MODE=prod
PORT=3100
ENV
sed -e "s/^APP_MCP_TICKET_SECRET=.*/APP_MCP_TICKET_SECRET=$APP_MCP_SECRET/" \
  -e "s#^HERMES_HOME=.*#HERMES_HOME=$HERMES_HOME_DIR#" app-mcp/deploy/app-mcp.env.example > /etc/aquarium/app-mcp.env
umask 022
chmod 600 /etc/aquarium/agent-home.env /etc/aquarium/app-mcp.env
# Code is root's (deploy-hermes.sh runs as root and refuses a checkout hermes
# can edit, F13); hermes gets only the agent-home cache.
if [ "$GIT_INSTALL" = 1 ]; then
  chown -R root:root "$APP" && chmod -R go-w "$APP"
  install -d -o hermes -g hermes "$APP/agent-home/.next/cache"
else
  aq_release_writable_dirs "$APP"
  chown -R root:root "$APP/.venv"
fi

# ---------------------------------------------------------------- 10. systemd
log "systemd units"
fix_paths < agent-home/deploy/agent-home.service > $UNIT_DIR/agent-home.service
fix_paths < app-mcp/deploy/app-mcp.service > $UNIT_DIR/app-mcp.service
# app-mcp's coverage ledger and its nightly sweep; copied as is (`aquarium update` keeps them
# equal to the release, see APP_MCP_UNITS in deploy/aquarium.py).
# Releases before them (--version) ship none of the three.
APPMCP_SWEEP=0
if [ -f deploy/app-mcp-ledger.conf ]; then
  APPMCP_SWEEP=1
  install -d -m 755 $UNIT_DIR/app-mcp.service.d
  install -m 644 deploy/app-mcp-ledger.conf $UNIT_DIR/app-mcp.service.d/50-coverage-ledger.conf
  install -m 644 deploy/hermes-appmcp-hint-sweep.service $UNIT_DIR/hermes-appmcp-hint-sweep.service
  install -m 644 deploy/hermes-appmcp-hint-sweep.timer $UNIT_DIR/hermes-appmcp-hint-sweep.timer
fi
fix_paths < deploy/hermes-embed.service > $UNIT_DIR/hermes-embed.service
# Template only (one instance per linked phone); see the unit file for how to start one.
fix_paths < deploy/hermes-wa-bridge@.service | sed "s#/opt/data/hermes-home#$HERMES_HOME_DIR#g" \
  > "$UNIT_DIR/hermes-wa-bridge@.service"
install -d -m 700 /etc/aquarium
# ProtectHome hides ~hermes, so point the Hugging Face cache/token lookups at the model dir.
sed -i "/^\[Service\]/a Environment=HF_HOME=$EMBED/hf" $UNIT_DIR/hermes-embed.service
sed -i "/^\[Service\]/a UMask=0007" $UNIT_DIR/agent-home.service $UNIT_DIR/app-mcp.service
if [ "${AQUARIUM_SKIP_EMBED_MODEL:-0}" = 1 ]; then sed -i 's/ --offline//' $UNIT_DIR/hermes-embed.service; fi
for svc in dashboard gateway; do
  if [ $svc = dashboard ]; then
    desc="Aquarium dashboard API (:9119, agent-home auth bridge)"
    cmd="$APP/.venv/bin/hermes dashboard --skip-build --host 0.0.0.0 --port 9119 --no-open"
    stop=20
  else
    desc="Aquarium messaging gateway"
    cmd="$APP/.venv/bin/hermes gateway run"
    # Same budget as `hermes gateway install` (max(60, drain) + 30): room to drain chats.
    stop=90
  fi
  cat > $UNIT_DIR/hermes-$svc.service <<UNIT
[Unit]
Description=$desc
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
User=hermes
Group=hermes
# New files in HERMES_HOME stay closed to other users (deploy/hermes-tools-setup).
UMask=0007
WorkingDirectory=$APP
Environment=PATH=$APP/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
EnvironmentFile=$APP_ENV
ExecStart=$cmd
Restart=always
RestartSec=5
KillMode=mixed
TimeoutStopSec=$stop

[Install]
WantedBy=multi-user.target
UNIT
done
install -m 755 deploy/hermes-deploy.sh "$ROOT/deploy-hermes.sh"
install -m 755 -o root -g root deploy/aquarium.py /usr/local/sbin/aquarium
# Offsite backups from Get ready: exact `aquarium offsite <verb>` commands only. Nothing runs
# until the owner saves a storage target there (no timer or unit exists before that).
visudo -cqf deploy/sudoers.d/hermes-backup
install -m 440 -o root -g root deploy/sudoers.d/hermes-backup /etc/sudoers.d/hermes-backup
visudo -cqf deploy/sudoers.d/aquarium-upgrade
install -m 440 -o root -g root deploy/sudoers.d/aquarium-upgrade /etc/sudoers.d/aquarium-upgrade
# Agent terminal commands run as hermes-tools (terminal.run_as): root-owned helpers, the
# sudoers rule, the `hermes` allowlist and folder access in HERMES_HOME; see the script header.
bash deploy/hermes-tools-setup --hermes-home "$HERMES_HOME_DIR" --hermes-bin "$APP/.venv/bin/hermes" \
  --env-file "$APP_ENV" --enable --backup-dir /var/backups/hermes-tools-install >/dev/null
systemctl daemon-reload
systemctl enable -q hermes-embed hermes-dashboard hermes-gateway app-mcp agent-home
systemctl restart hermes-embed hermes-stt hermes-dashboard hermes-gateway app-mcp agent-home
if [ $APPMCP_SWEEP = 1 ]; then systemctl enable -q --now hermes-appmcp-hint-sweep.timer; fi
# Local apps (FG-33): point the watcher at this box's checkout, HERMES_HOME, and
# DB credentials via a drop-in (keeping the base unit byte-equal for deploy checks),
# then enable the health/idle watcher and daily DB copy pruner timers.
if [ -f "$UNIT_DIR/aquarium-apps-watch.service" ]; then
  install -d -m 755 "$UNIT_DIR/aquarium-apps-watch.service.d"
  cat > "$UNIT_DIR/aquarium-apps-watch.service.d/50-install.conf" <<UNIT
[Service]
WorkingDirectory=$APP
Environment=HERMES_HOME=$HERMES_HOME_DIR
EnvironmentFile=$APP_ENV
EnvironmentFile=-$HERMES_HOME_DIR/.env
ExecStart=
ExecStart=$APP/.venv/bin/python -I -m hermes_cli.app_watch
UNIT
  systemctl daemon-reload
fi
for t in aquarium-apps-watch.timer aquarium-apps-copies-prune.timer; do
  if [ -f "$UNIT_DIR/$t" ]; then systemctl enable -q --now "$t"; fi
done
# Local apps (FG-33): start both prod & dev Postgres clusters on fresh installs so
# local apps and web-app cloning work out of the box without a manual root step.
if [ "${AQUARIUM_SKIP_APPS_CLUSTER:-0}" != 1 ] && [ -f "$APP/deploy/install/apps-db/docker-compose.yml" ]; then
  log "Local-apps database clusters (prod + dev)"
  /usr/local/sbin/aquarium apps cluster up all \
    || aq_warn "could not start local-apps database clusters; run: sudo aquarium apps cluster up all"
fi

# ---------------------------------------------------------------- 11. Caddy
if [ -n "$HOME_DOMAIN$DASH_DOMAIN" ]; then
  log "Caddy + TLS"
  sse='@sse path /api/chat/stream /api/chat/attach /api/sessions/*/chat/stream*'
  {
    # Admin API only on a unix socket that only caddy/root can open: on 127.0.0.1:2019
    # any local user (the agent's shell is one) could rewrite every route (review F24).
    # `systemctl reload caddy` still works: `caddy reload` reads this address from the file.
    printf '{\n\tadmin unix//var/lib/caddy/admin.sock|0600\n'
    # Let's Encrypt sends certificate problems to this address.
    if [ -n "$OWNER_EMAIL" ]; then printf '\temail %s\n' "$OWNER_EMAIL"; fi
    printf '}\n\n'
    [ -n "$HOME_DOMAIN" ] && cat <<CADDY
$HOME_DOMAIN {
    $sse
    handle @sse {
        reverse_proxy 127.0.0.1:3100 {
            flush_interval -1
        }
    }
    @app_mcp_ws path /app-mcp/ws /app-mcp/folders/ws
    handle @app_mcp_ws {
        reverse_proxy 127.0.0.1:9221
    }
    # FG-33 local apps: only Caddy's forward_auth subrequest may reach /api/apps/auth.
    handle /api/apps/auth* {
        respond "Not found" 404
    }
    @aquarium_apps path /apps /apps/* /apps-dev /apps-dev/*
    handle @aquarium_apps {
        import /etc/caddy/apps.d/*.caddy
        respond "Not found" 404
    }
    handle {
        encode zstd gzip
        reverse_proxy 127.0.0.1:3100
    }
}
CADDY
    [ -n "$DASH_DOMAIN" ] && cat <<CADDY
$DASH_DOMAIN {
    $sse
    handle @sse {
        reverse_proxy 127.0.0.1:9119 {
            flush_interval -1
        }
    }
    handle {
        encode zstd gzip
        reverse_proxy 127.0.0.1:9119
    }
}
CADDY
  } > /etc/caddy/Caddyfile
  install -d -m 755 /etc/caddy/apps.d
  caddy validate --config /etc/caddy/Caddyfile >/dev/null
  # restart, not reload: a running caddy still listens on the old admin address.
  systemctl enable -q caddy && systemctl restart caddy
fi

# Re-run migrate once the services are up (idempotent): it re-grants the read-only
# agent-home role on every row-ruled table, then agent-home restarts to pick it up.
sleep 20
run_env "$APP/.venv/bin/python" -I -m hermes_cli.db_migrate --dsn-stdin < /etc/aquarium/db-admin.env >/dev/null
systemctl restart agent-home

# ---------------------------------------------------------------- 12. health checks
log "Health checks"
fail=0
check() { if eval "$2" >/dev/null 2>&1; then echo "  ok    $1"; else echo "  FAIL  $1"; fail=1; fi; }
sleep 10
for u in hermes-embed hermes-dashboard hermes-gateway app-mcp agent-home; do
  for _ in $(seq 1 12); do systemctl is-active -q "$u" && break; sleep 5; done
  check "service $u active" "systemctl is-active -q $u"
done
if [ "${AQUARIUM_SKIP_STT_MODEL:-0}" != 1 ]; then
  for _ in $(seq 1 12); do systemctl is-active -q hermes-stt && break; sleep 5; done
  check "service hermes-stt active" "systemctl is-active -q hermes-stt"
fi
check "supabase containers healthy" "[ \$(docker ps --filter health=unhealthy -q | wc -l) -eq 0 ]"
check "postgres reachable (pooler)" "'$APP/.venv/bin/python' -c \"import asyncio,asyncpg;asyncio.run(asyncpg.connect('$DATABASE_URL'))\""
for _ in $(seq 1 24); do curl -sf -o /dev/null http://127.0.0.1:3100/login && break; sleep 5; done
check "agent-home :3100/login" "curl -sf -o /dev/null http://127.0.0.1:3100/login"
check "dashboard :9119" "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:9119/ | grep -qE '^(200|302|401)$'"
if [ "${AQUARIUM_SKIP_EMBED_MODEL:-0}" != 1 ]; then
  for _ in $(seq 1 36); do curl -sf -m 30 -X POST http://127.0.0.1:8791/embed -H 'Content-Type: application/json' -d '{"texts":["ok"]}' -o /dev/null && break; sleep 5; done
  check "embedding :8791" "curl -sf -m 30 -X POST http://127.0.0.1:8791/embed -H 'Content-Type: application/json' -d '{\"texts\":[\"ok\"]}'"
fi
if [ "${AQUARIUM_SKIP_STT_MODEL:-0}" != 1 ]; then
  for _ in $(seq 1 24); do curl -sf -m 10 -o /dev/null http://127.0.0.1:8792/health && break; sleep 5; done
  check "stt :8792/health" "curl -sf -m 10 -o /dev/null http://127.0.0.1:8792/health"
fi
[ -n "$HOME_DOMAIN" ] && check "https://$HOME_DOMAIN/login" "curl -sf -o /dev/null https://$HOME_DOMAIN/login"

ORIGIN=${HOME_DOMAIN:+https://$HOME_DOMAIN}
ORIGIN=${ORIGIN:-http://127.0.0.1:3100}
SETUP_LINK=$(hermes_db setup-link --origin "$ORIGIN" 2>/dev/null) || SETUP_LINK="(could not create one; run the command below)"
cat <<DONE

Aquarium installed for $ORG_NAME (${HOME_DOMAIN:-http://127.0.0.1:3100}).
  Owner setup : open this one-time link within 24 hours to set the owner's email and password:
                $SETUP_LINK
                New link (cancels the old one): sudo -u hermes -H bash -c 'set -a; . $APP_ENV; set +a; $APP/.venv/bin/hermes setup-link --origin $ORIGIN'
  Settings    : $AQ_INSTANCE_CONF (domains, owner; re-runs reuse it)
  Secrets     : $SECRETS (root only); service env files in /etc/aquarium/*.env (root only)
  Models      : add your model provider API key(s) (e.g. OPENROUTER_API_KEY=...) to
                $HERMES_HOME_DIR/.env, then: systemctl restart hermes-gateway hermes-dashboard
  Health      : sudo aquarium doctor    Logs: sudo aquarium logs [service]
DONE
if [ "$GIT_INSTALL" = 1 ]; then
  echo "  Update      : sudo $APP/scripts/aquarium-update.sh $BRANCH   (fetches $BRANCH, rebuilds, restarts)"
else
  echo "  Version     : $VERSION  (update: sudo aquarium update)"
fi
exit $fail
