# Mac mini Residential Proxy Setup for Aquarium Sites

Use this kit when a website's bot protection (e.g. Cloudflare Turnstile) rejects your Aquarium server's datacenter IP. It runs a zero-dependency local SOCKS5 proxy on your Mac mini and forwards it to your Aquarium box over a locked-down SSH reverse tunnel — no inbound ports opened on your Mac mini or office router.

## Architecture

```text
Aquarium Box (Playwright / Live Sign-in)
  └─ socks5://127.0.0.1:10801
       └─ SSH reverse tunnel (-R 127.0.0.1:10801:127.0.0.1:10801)
            └─ Mac mini socks5_proxy.py (127.0.0.1:10801, public IPs only)
                 └─ Target website (sees Mac mini's residential/office IP)
```

---

## Step 1 — Run on the Mac mini (Local Agent)

1. Ensure this repository is cloned on the Mac mini (or pull `develop`).
2. Start the local SOCKS5 proxy and generate the dedicated SSH key:
   ```bash
   chmod +x scripts/site-proxy/setup-mac-proxy.sh
   ./scripts/site-proxy/setup-mac-proxy.sh --local-only
   ```
3. Confirm it prints `Local SOCKS5 OK — egress IP: <your-office-ip>` and copy the printed `~/.ssh/aquarium_site_proxy_ed25519.pub` public key.

---

## Step 2 — Authorize the Locked-Down Tunnel User on the Aquarium Box (Server Admin / Devin)

Create a restricted `siteproxy` account on `<aquarium-box-host>` that **cannot** open a shell and can **only** bind `127.0.0.1:10801`:

```bash
sudo useradd -r -m -s /usr/sbin/nologin siteproxy 2>/dev/null || true
sudo install -d -m 700 -o siteproxy -g siteproxy /home/siteproxy/.ssh
# Append the Mac mini's public key with strict restrictions:
echo 'restrict,port-forwarding,permitlisten="127.0.0.1:10801" <PASTE_MAC_MINI_PUBKEY_HERE>' \
  | sudo tee -a /home/siteproxy/.ssh/authorized_keys >/dev/null
sudo chown siteproxy:siteproxy /home/siteproxy/.ssh/authorized_keys
sudo chmod 600 /home/siteproxy/.ssh/authorized_keys
```

Also ensure `sshd` allows remote forwarding for `siteproxy` (in `/etc/ssh/sshd_config.d/90-aquarium-siteproxy.conf`):

```text
Match User siteproxy
    AllowTcpForwarding remote
    GatewayPorts no
    PermitTTY no
    X11Forwarding no
    ForceCommand /bin/false
```

Reload sshd: `sudo systemctl reload ssh || sudo systemctl reload sshd`.

---

## Step 3 — Start the Persistent Reverse Tunnel on the Mac mini (Local Agent)

1. First accept the server's host key once (`ssh-keyscan -H <aquarium-box-host> >> ~/.ssh/known_hosts`).
2. Install and start the auto-reconnecting reverse-tunnel LaunchAgent:
   ```bash
   ./scripts/site-proxy/setup-mac-proxy.sh --host <aquarium-box-host> --user siteproxy --port 10801
   ```
3. Verify the tunnel is connected on the Mac mini:
   ```bash
   launchctl list | grep com.aquarium.site-proxy
   tail -n 20 ~/Library/Logs/aquarium-site-proxy/tunnel.err.log
   ```

---

## Step 4 — Enable the Proxy for the Site on the Aquarium Box

Add the site slug under `sites.proxies` in `/opt/data/hermes-home/config.yaml`:

```yaml
sites:
  proxies:
    backmarket_portal: "socks5://127.0.0.1:10801"
```

Verify from the Aquarium box:

```bash
curl -fsS --socks5-hostname 127.0.0.1:10801 https://api.ipify.org
```

Restart `hermes-dashboard` (if needed), then open **Sites → Back Market Portal** and click **Sign in**. Both **Live Sign-in** and scheduled browser refreshes for `backmarket_portal` will route through your Mac mini's IP while all other Sites continue using the server directly.

## Troubleshooting

- **Check Mac mini logs:** `tail -n 50 ~/Library/Logs/aquarium-site-proxy/socks5.err.log ~/Library/Logs/aquarium-site-proxy/tunnel.err.log`
- **Prevent Mac mini sleep:** `sudo pmset -a sleep 0 displaysleep 10` (or keep Energy Saver awake on AC power) so scheduled crawls can reach the proxy.
- **Uninstall on Mac mini:**
  ```bash
  launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/com.aquarium.site-proxy.tunnel.plist 2>/dev/null || true
  launchctl bootout "gui/$(id -u)" ~/Library/LaunchAgents/com.aquarium.site-proxy.socks5.plist 2>/dev/null || true
  rm -f ~/Library/LaunchAgents/com.aquarium.site-proxy.*.plist
  rm -rf ~/.local/share/aquarium-site-proxy ~/Library/Logs/aquarium-site-proxy
  ```
