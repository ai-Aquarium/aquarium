#!/usr/bin/env bash
# Set up a persistent local SOCKS5 proxy + SSH reverse tunnel on macOS so an
# Aquarium box can route a specific Site's browser traffic through this Mac's
# residential/office IP.
#
# Usage:
#   ./setup-mac-proxy.sh --host <aquarium-box-host> [--user siteproxy] [--port 10801] [--ssh-port 22] [--local-only]

set -euo pipefail

AQUARIUM_HOST=""
SSH_USER="siteproxy"
PROXY_PORT="10801"
SSH_PORT="22"
LOCAL_ONLY="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) AQUARIUM_HOST="$2"; shift 2 ;;
    --user) SSH_USER="$2"; shift 2 ;;
    --port) PROXY_PORT="$2"; shift 2 ;;
    --ssh-port) SSH_PORT="$2"; shift 2 ;;
    --local-only) LOCAL_ONLY="true"; shift ;;
    -h|--help)
      sed -n '2,8p' "$0"
      exit 0
      ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${HOME}/.local/share/aquarium-site-proxy"
LAUNCH_AGENTS_DIR="${HOME}/Library/LaunchAgents"
LOG_DIR="${HOME}/Library/Logs/aquarium-site-proxy"
KEY_PATH="${HOME}/.ssh/aquarium_site_proxy_ed25519"
PYTHON_BIN="$(command -v python3)"

mkdir -p "${INSTALL_DIR}" "${LAUNCH_AGENTS_DIR}" "${LOG_DIR}" "${HOME}/.ssh"
chmod 700 "${HOME}/.ssh"

cp "${SCRIPT_DIR}/socks5_proxy.py" "${INSTALL_DIR}/socks5_proxy.py"
chmod 755 "${INSTALL_DIR}/socks5_proxy.py"

# 1. Install and start the local SOCKS5 LaunchAgent (loopback-only).
SOCKS_PLIST="${LAUNCH_AGENTS_DIR}/com.aquarium.site-proxy.socks5.plist"
cat > "${SOCKS_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.aquarium.site-proxy.socks5</string>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>${INSTALL_DIR}/socks5_proxy.py</string>
    <string>--host</string>
    <string>127.0.0.1</string>
    <string>--port</string>
    <string>${PROXY_PORT}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/socks5.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/socks5.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "${SOCKS_PLIST}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "${SOCKS_PLIST}"
sleep 1

echo "== Verifying local SOCKS5 proxy on 127.0.0.1:${PROXY_PORT} =="
EGRESS_IP="$(curl -fsS --max-time 15 --socks5-hostname "127.0.0.1:${PROXY_PORT}" https://api.ipify.org)"
echo "Local SOCKS5 OK — egress IP: ${EGRESS_IP}"

# 2. Generate a dedicated ED25519 SSH key for the reverse tunnel.
if [[ ! -f "${KEY_PATH}" ]]; then
  ssh-keygen -t ed25519 -N "" -C "aquarium-site-proxy@$(hostname -s)" -f "${KEY_PATH}"
fi
PUBKEY="$(cat "${KEY_PATH}.pub")"

echo ""
echo "== Dedicated SSH public key (${KEY_PATH}.pub) =="
echo "${PUBKEY}"
echo ""

if [[ "${LOCAL_ONLY}" == "true" || -z "${AQUARIUM_HOST}" ]]; then
  echo "Local SOCKS5 proxy is running. Re-run with --host <aquarium-box-host> once the public key above is installed on the Aquarium box."
  exit 0
fi

# 3. Install and start the persistent SSH reverse-tunnel LaunchAgent.
TUNNEL_PLIST="${LAUNCH_AGENTS_DIR}/com.aquarium.site-proxy.tunnel.plist"
cat > "${TUNNEL_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.aquarium.site-proxy.tunnel</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/ssh</string>
    <string>-N</string>
    <string>-T</string>
    <string>-o</string>
    <string>BatchMode=yes</string>
    <string>-o</string>
    <string>IdentitiesOnly=yes</string>
    <string>-o</string>
    <string>ExitOnForwardFailure=yes</string>
    <string>-o</string>
    <string>ServerAliveInterval=30</string>
    <string>-o</string>
    <string>ServerAliveCountMax=3</string>
    <string>-i</string>
    <string>${KEY_PATH}</string>
    <string>-p</string>
    <string>${SSH_PORT}</string>
    <string>-R</string>
    <string>127.0.0.1:${PROXY_PORT}:127.0.0.1:${PROXY_PORT}</string>
    <string>${SSH_USER}@${AQUARIUM_HOST}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>StandardOutPath</key>
  <string>${LOG_DIR}/tunnel.out.log</string>
  <key>StandardErrorPath</key>
  <string>${LOG_DIR}/tunnel.err.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "${TUNNEL_PLIST}" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "${TUNNEL_PLIST}"

echo "== Reverse tunnel LaunchAgent installed =="
echo "Tunnel target: ${SSH_USER}@${AQUARIUM_HOST}:${SSH_PORT} -> 127.0.0.1:${PROXY_PORT}"
echo "Logs: ${LOG_DIR}/tunnel.err.log"
