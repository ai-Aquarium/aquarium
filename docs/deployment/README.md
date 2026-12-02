# The `hermes-systest` deployment — handover

> **Production is the Hetzner box (CX43, nbg1, `<prod-host>`), reached by SSH.**
> How to reach and deploy it lives in `production/PRODUCTION.md` in the private
> `ai-Aquarium/aquarium-ops` repo — read that first. The captured deployment is still
> *named* `hermes-systest` (every `--deployment` argument below), but the
> Alibaba cn-hongkong box of that name was decommissioned at the 2026-08-20
> cutover. The box inventory, services, timers and checks below were
> re-verified on the Hetzner box on 2026-12-02; the history paragraphs
> describe how each piece came to be and are kept as history.

Written for an agent or engineer picking this up cold, with no session history.
It states what exists, what is verified, what is *not*, and where the detail
lives. The per-topic documents are authoritative for procedure; this file is
authoritative for **what is currently true of the live box**.

Last verified: 2026-12-02, application at `b649ee6d2` (what the box runs; the
repo moves ahead of it — the box is deployed by whoever merges, not by this
document).

That line is **checked**, not a promise: `deploy_state.py handover` reports this
document as stale once anything it describes — `deploy/`, `deploy_state.py`,
`backup_secrets.py`, `check_runtime_drift.py` — changes after the document was
last written. The deploy prints the result and the weekly timer reports it. It
went three deploys stale before that existed.

Staleness is deliberately *not* "this sha is not HEAD": every deploy moves HEAD,
so that fires on every deploy forever — including the deploy shipping the doc
update, whose merge sha cannot be known while the doc is being written — and an
always-red check gets muted, which is how this document went stale in the first
place. Being a few feature commits behind HEAD is the document's *normal* state
and says nothing at all: it was a note until 2026-08-16, and that note printed
on every deploy for four days to report that nothing was wrong — amber that
never turns green is read as background colour, and the drift finding prints on
the same line. The one behind-HEAD case still reported is a documented revision
this history does not contain, which means the doc was verified against a
different line of development and its claims cannot be placed at all.

Re-verify the claims below before moving the line forward: a fresh date on stale
prose is worse than an old date.

## Read these in this order

| Document | Answers |
|---|---|
| this file | what exists, what is verified, what is missing |
| `pickup-2026-08-21.md` | the last arc's fixes, the traps they came from, what is open |
| `deployment-path.md` | capture/render/check, the offsite backup, cold rebuild |
| `deploy-credential.md` | the three deploy keys and why only one may write |
| `runtime-drift.md` | interpreter/package pinning and the weekly timer |
| `os-patching.md` | unattended upgrades and the `needrestart` exemption |
| `mcp-approval-gating.md` | which MCP tools require human approval |
| `production/PRODUCTION.md` in `ai-Aquarium/aquarium-ops` | how to reach the box (SSH) and deploy it |
| `../../.agents/skills/testing-hermes-systest-box/SKILL.md` | historical: the decommissioned Alibaba box (no SSH) |
| `../testing/uat-hermes-systest.md` | the acceptance suite to run against a deployed revision |

## The box

```
instance      Hetzner CX43, nbg1 (<prod-host>); deployment name still `hermes-systest`
service user  hermes          (unprivileged; nothing Hermes runs is root)
interpreter   /opt/data/hermes-agent/.venv/bin/python  — Python 3.12.3
age           1.1.1  (/usr/bin/age)
```

Paths, and which of them are reproducible:

```
/opt/data/hermes-agent            application checkout      git, `develop`
  agent-home/agent-home.env       the phone app's secrets   0600, git-ignored, backups only
/opt/data/hermes-home-staging     HERMES_HOME               config in state repo, secrets in backups
/opt/data/hermes-user             hermes user home
/opt/data/deploy-hermes.sh        the deploy tool           deploy/hermes-deploy.sh in git
/opt/data/deploy/                 root-only, 0700
  state-secrets.env               deployment secret values  offsite backup only
  backup-recipient.env            the age public recipient   not secret; recreate from the key
/opt/data/hermes-deploy-state     sanitized state, read-only clone
/opt/data/hermes-deploy-backups   encrypted bundles, write clone
/opt/data/backups                 per-deploy and manual snapshots — NOT a backup system, see below
/usr/local/sbin/                  root-owned helpers, installed by hand (see "Root-owned copies")
/etc/sudoers.d/                   hermes-vpn, hermes-tools, hermes-backup, hermes-security-check,
                                  aquarium-apps, aquarium-upgrade, aquarium-fleet — reviewed copies
                                  in deploy/sudoers.d; aicoder-deploy (hand-installed, not in git:
                                  lets `aicoder` run only /opt/data/deploy-hermes.sh)
/opt/data/vpn-files/              network-folder mounts (0755 root; each mount owned by hermes)
/run/hermes-vpn/<slug>/           per-VPN / per-folder runtime state (state.json), tmpfs
```

Three git remotes, three separate deploy keys, exactly one of which may write:

```
ai-Aquarium/aquarium                  public   source        read-only key
ai-Aquarium/aquarium-deploy-state     private  what the box should look like   read-only key
ai-Aquarium/aquarium-deploy-backups   private  age ciphertext                  WRITE key
```

The state key is read-only deliberately: a box that could push would be able to
rewrite the record used to detect its own drift. The backup key must write, which
is why the bundles are in a different repository from the state — a deploy key
cannot be scoped to a subdirectory.

## What runs

17 enabled long-running services, all as `hermes` — which was untrue for a
day, see below:

```
hermes-gateway        hermes-dashboard      hermes-digest        hermes-escalation
hermes-wa-bridge-personal    hermes-wa-bridge-connectar   hermes-wa-batcher    hermes-wa-triage
hermes-email-poller   hermes-email-batcher  hermes-email-triage  hermes-embed
hermes-calendar-poller       hermes-calendar-triage       hermes-seminar-outreach
hermes-storytellar    (gateway for the `storytellar-author` profile)
agent-home            (the phone PWA — note the name, see below)
```

This box is also the fleet controller (Settings → Fleet, `/etc/aquarium/fleet.json`):
it reaches the other Aquarium boxes, such as HSD, over the fleet SSH key.
`PRODUCTION.md` lists them; each is deployed separately.

Also on the box but outside the `hermes-*`/`agent-home*` globs: `app-mcp`, the
web server `caddy`, the FG-33 app egress proxy `aquarium-app-egress-proxy`
(enabled but not running, see Known gaps) and per-app `aquarium-app@<name>`
units (FG-33; none running at this verification). VPN
tunnels run as transient `hermes-vpn-<slug>` units created by the VPN helper
and exist only while connected.

`hermes-calendar-triage` ran as **root** from 2026-08-11 to 2026-08-12: it was
installed by hand, its unit was in no repository, and the 2026-07-31
de-privileging drop-ins could not cover a unit that did not exist yet. Nothing
reported it — `deploy_state.py check` walked the snapshot's units and never
asked the box what *else* was installed, so a unit the snapshot had never seen
was invisible by construction. Both calendar units and a
`10-unprivileged.conf` for the triage agent are now captured state, and
`deploy/hermes-calendar-triage.service` exists so a rebuild does not repeat it.

**That blind spot is closed as of 2026-08-16** (#272): `check` enumerates the
box with the manifest's own `unit_globs` and reports every installed unit *and
drop-in* the snapshot does not contain, naming the account it would run as
(`runs as root (no User=)` when it declares none). It was found the same way it
was born — two new `hermes-review-pass` units sat on the box uncaptured and the
check said "no drift". A unit installed by hand is no longer outside every
check we have, but it is still outside the *reviewed* one until someone captures
it: the finding is drift, and capture is the fix.

`hermes-calendar-poller` was installed on 2026-08-11. Before that only the
triage half of the calendar pipeline had a unit, so nothing fetched events:
`calendar_events` sat empty for weeks and the Inbox showed no meetings. Its
OAuth comes from the Workspace MCP credential store rather than `GCAL_*`
environment variables — see `CALENDAR_IMPLEMENTATION.md`.

`hermes-embed` is the loopback embedding service the layer-4 memory tier calls;
see `local-embeddings.md`.

`hermes-telegram-triage` (FG-03 P6) is the Telegram counterpart of
`hermes-wa-triage`, and is not on the box yet. Install it the way
`hermes-calendar-triage` was installed: `deploy/hermes-telegram-triage.service`
into `/etc/systemd/system/`, its `10-unprivileged.conf` drop-in,
`systemctl enable --now`, then capture. Once it is enabled the deploy restarts it
with the other `hermes-*` units. It is safe to run while
`triage.agent.telegram` is `off` (the default): every pass leaves the batch
files untouched. Setting it to `agent` in `config.yaml` takes effect on the
next pass. `/opt/data/telegram-messages` is closed to the terminal user by
`hermes-close-data` like the other raw channel stores.

**`agent-home` is the one service not named `hermes-*`**, which is exactly how it
spent ten days invisible: until FG-23 phase A0 (2026-08-05) it ran as **root**
from a *second clone* (`/opt/data/agent-home-app`, frozen at PR #62, serving a
build from 2026-07-27) that the deploy never entered and the `hermes-*` capture
glob could not see. Now:

```
unit         agent-home.service   User=hermes, ProtectSystem=strict, ProtectHome=yes
WorkingDir   /opt/data/hermes-agent/agent-home     the main checkout
public       https://<agent-home-host> → Caddy → 127.0.0.1:3100
build        deploy rebuilds it when agent-home/ or package-lock.json moves
capture      DEFAULT_UNIT_GLOBS = ("hermes-*", "agent-home*")
```

It serves a *compiled* Next.js bundle, so a source change that is not rebuilt is
invisible however green the deploy looks; `agent-home/.next/BUILD_ID` mtime is
the tell. It is an npm **workspace** of the root `package.json` — install and
build from the repo root (`npm ci && npm run build --workspace agent-home`), never
from inside `agent-home/`, which would create a second unhoisted dep tree.

Six `hermes-*` timers, plus two FG-33 app timers:

```
hermes-drift-check.timer         Mondays 09:00   four checks, reports only on drift
hermes-secret-backup.timer       daily 04:30     encrypted credential backup, pushes
hermes-memory-projection.timer   daily 03:00     refits the memory explorer's 2-D map
hermes-review-pass.timer         Mondays 08:00   the learning loop's review moment
hermes-rag-ingest.timer          daily           document ingest for retrieval
hermes-appmcp-hint-sweep.timer   daily 06:30     app-mcp hint-gap sweep (below)
aquarium-apps-watch.timer        every 5 min     per-app CPU/limits watch (FG-33)
aquarium-apps-copies-prune.timer daily           drops app DB copies unused 90 days
```

Folder links (FG-40) need no timer: the dashboard's own lifespan loop checks
them every 5 minutes, beside the network-folder copy loop.

All times are box-local (UTC on the Hetzner box), with a randomized delay.

`hermes-appmcp-hint-sweep.timer` (nightly 06:30) reads app-mcp's coverage ledger
(`/var/lib/app-mcp`, granted by the `app-mcp.service.d/50-coverage-ledger.conf`
drop-in from `deploy/app-mcp-ledger.conf`) and raises one Needs-You card for
controls the agent saw without a `data-appmcp-hint` and pages without a guide
(`app-mcp/app_mcp/sweep.py`). The three files are box-agnostic: `install-aquarium.sh`
installs them, and `aquarium update` / Settings → Software upgrade adds them to any
box that runs app-mcp (and removes them again if that upgrade rolls back).
`deploy-hermes.sh` does not install them; on a git-layout box run once:
`install -Dm644 deploy/app-mcp-ledger.conf /etc/systemd/system/app-mcp.service.d/50-coverage-ledger.conf`,
`install -m644 deploy/hermes-appmcp-hint-sweep.{service,timer} /etc/systemd/system/`,
then `systemctl daemon-reload && systemctl restart app-mcp && systemctl enable --now hermes-appmcp-hint-sweep.timer`.
This box has had them installed since 2026-11.

The review pass is the clock for FG-29/FG-30/FG-31: it generates the monthly
profile suggestion, alerts on sibling-goal conflicts and delivers the weekly
digest as a notification. Until it existed, every one of those outputs was
reachable only by someone typing a command, so on this box none of them was
ever produced — `generate_suggestion()`'s only caller was the interactive CLI.
Generation self-gates to monthly inside the function, so the timer is weekly and
the digest's dedupe key is the ISO week.

The projection fit is a whole-corpus SVD, so it can never run in a page
request; without the timer the map would keep showing the corpus as it was the
day someone last ran the command by hand, and every memory written since would
be counted as "N new" and drawn nowhere.

The weekly unit runs four `ExecStart` lines in order, added as drop-ins so the
captured base unit stays byte-identical:

1. `check_runtime_drift.py` — interpreter and package baseline
2. `deploy_state.py check` — config, `.env` key names, credential modes, the
   captured units, and any `hermes-*`/`agent-home*` unit or drop-in installed
   on the box that the snapshot has never seen
3. `backup_secrets.py verify` — backup freshness, coverage, and that it is
   actually *offsite*
4. `deploy_state.py handover --notify` — whether this document still describes
   the deployed revision

Confirm the drop-in set with `systemctl cat hermes-drift-check.service`; the
fourth line is captured state like the others. It was written on 2026-08-05 but
only *installed* on 2026-08-12 — for a week this document described a check the
box was not running, which is the same failure one level up. A drop-in is
installed when it appears in `systemctl cat`, not when it is merged.

`SuccessExitStatus=0 1` matters: drift is signalled by exit 1, and without it
drift in the first check would stop the other two from running. Silence means
clean — a report only arrives on Telegram when something is wrong.

## The three layers, and the one question each answers

```
runtime drift    "is the interpreter/packages what we pinned?"
state check      "does this box still match the reviewed record of itself?"
backup verify    "if this box vanished, could we rebuild it?"
```

The state check is the answer to the original problem: a hand-edit to
`config.yaml` — by an operator, a deploy step, or the agent acting on an
instruction in a message — now shows up as a weekly finding instead of being
invisible. It never overwrites, because Hermes rewrites its own `config.yaml`
from ~30 call sites and a render-on-deploy scheme would silently discard a change
made from Telegram.

## Reproducing the box from nothing

Full steps are in `deployment-path.md` ("Cold rebuild"). The shape:

1. Clone the source over its deploy key, `develop`.
2. Clone the state repo over *its* deploy key (`git config --system --add
   safe.directory` on it, or root-owned clone lookups fail for `hermes`).
3. `deploy_state.py render` the config from the snapshot plus the secrets file.
4. Restore `.env` and every interactive credential from the newest bundle in the
   backup repo — needs the private age key, which is not on the box.
5. Install the captured systemd units and drop-ins, `daemon-reload`, enable.
6. Run all three checks. A clean result means this box matches the working one.

Steps 3 and 4 are the only ones that need something not in a repository: the
root-owned `state-secrets.env` (itself in the backup) and the private age key.

## What is verified, and what is not

Verified on the live box, not in a fixture. The list below is cumulative; the
lines re-checked at this verification (2026-12-02, `b649ee6d2`, Hetzner box)
are marked ✔:

- ✔ 17 enabled long-running units — the 16 `hermes-*` above plus `agent-home` —
  all `active`, and `systemctl show -p User` reads `hermes` for **every one of
  them**. `agent-home` runs from the main checkout with `ProtectSystem=strict`,
  `ProtectHome=yes`.
- ✔ The timers in the table above are enabled and have fired on schedule.
- ✔ `hermes-drift-check.service` has exactly the four `ExecStart` lines listed,
  in that order, with `User=hermes` and `SuccessExitStatus=0 1`; its last run
  ended `Result=success`.
- ✔ The installed deploy script is byte-identical to `deploy/hermes-deploy.sh`.
- ✔ `deploy OK (b649ee6d2)`, with agent-home built in `.next-build` and swapped
  in at restart; every root-owned helper in `/usr/local/sbin` and every
  `/etc/sudoers.d` rule matches its reviewed copy in `deploy/`.
  `deploy/sudoers.d/hermes-wa-bridge` and `hermes-wa-bridge-add` are not
  installed (adding a WhatsApp bridge from Settings is not enabled here).
- ✔ `backup_secrets.py verify`: "Offsite backup on hermes-systest is current".
- ✔ Interpreter Python 3.12.3, `age` 1.1.1, Ubuntu 24.04.4.
- ✔ `datastore show` reports `app_prod` and `app_dev` claimed by
  `/opt/data/hermes-home-staging`.
- The state key cannot push. **Not true now:** the box's clone is 3 capture
  commits ahead of `origin/main` (model/fallback/app-MCP changes) — see Known
  gaps.
- **Not true now:** the checkout is not clean — untracked files exist (see
  Known gaps).
- A deploy removes what the new revision deleted or renamed away, and names
  any file left untracked in the checkout (silent when there are none).
- A deploy run from a stale installed copy says so.
- An uncaptured unit and an uncaptured drop-in are each reported as drift,
  naming the account they would run as; capturing them clears it.
- `render` reproduces the live `config.yaml` byte-for-byte.
- The weekly unit completes as `hermes` with `Result=success`.
- The first bundle pushed: 17 files, 8.7 KB ciphertext, `age-encryption.org/v1`.
- An independent clone of the backup repo contains only the bundle and the index,
  and greps clean for `ghp_`, `GOCSPX`, `ya29`, `1//`, `AKIA`, `sk-`, the Telegram
  token, `postgresql://` and `AGE-SECRET`.
- `verify` reports drift — not success — when a bundle exists locally but the
  push failed. This was a real bug (#91); a local file next to the secrets it
  protects is not a backup.
- The memory explorer answers as the owner over a real dashboard session:
  `/summary`, `/rows`, `/projection` and `/documents` all 200, scoped to
  `leo_owner`, with the fitted PCA map returning its points.
- The phone app's memory page answers through its BFF as the owner: `/memory`
  200 (37 memories, 20 never recalled), `/api/memory/{rows,projection,query}`
  200, query placement returning 5 neighbours; every route 401 without a cookie
  and 401 with a one-byte-tampered one. Hermes tokens stay server-side.
- The deploy prints `deploy OK (<sha>)` and reports all 14 long-running units
  plus `agent-home`. Until 2026-08-05 it exited **3 on every successful deploy**
  and reported 2 of them: `hermes-*` matched the timer-invoked oneshots, and
  `is-active` on a finished oneshot exits 3 under `set -e` (#113). A deploy also
  no longer *runs* those oneshots — check their `ExecMainStartTimestamp` across a
  deploy.
- The `git fetch` is retried three times, and a persistent failure prints
  `FETCH FAILED after 3 attempts — nothing deployed, box unchanged at <sha>`
  (#210). One `github.com:22` connect timeout from `cn-hongkong` used to abort
  the deploy amid otherwise ordinary output, so a caller reading the tail could
  conclude a deploy had happened while the box never moved.
- Profile→schema isolation holds live (FG-27, 2026-08-12): a `--clone` reports
  the **shared** database with **distinct** schemas, three profiles query that
  one Postgres concurrently with disjoint `principals`, a profile pointed at
  another's schema is refused on connect, and `hermes datastore split-profile`
  moves a whole schema with verified row counts. Every box `hermes` invocation
  must pass `HERMES_HOME=/opt/data/hermes-home-staging`: unset, it resolves
  `$HOME/.hermes` — a real, empty, core-only home — and answers coherently about
  a deployment nobody uses (`datastore show` → "not configured").
- The map **renders** in a real browser (confirmed by Leo on the live phone URL,
  2026-08-05). This needed a human: `MemoryMap` fetches client-side, so server
  HTML contains no `<circle>` and `curl` cannot see a single dot — and the bug
  fixed in #112 was precisely a rendering-geometry one, drawing every point
  outside the SVG viewport. "The JSON is right" was not proof.

**The dashboard login subject must be aliased to a principal.** The basic-auth
provider mints sessions whose subject is the configured *username* (`admin`),
which is not a principal — so every principal-scoped page answered
`409 Authenticated, but no principal is enrolled for this user.` until:

```bash
hermes owner alias admin      # links the login subject to the owner principal
```

Identity lives in `app_prod` (`principals`, `principal_aliases`) regardless of
the datastore mode, because channels and the web surface share one identity
space; memories live in the *configured* mode's schema — `app_prod` since the
2026-08 prod-schema move (`datastore.mode: prod`, and `app_dev` still holds 109
older rows that the prod schema does not see). Both
facts are easy to trip over and neither is obvious from an error message.

**Not verified: nobody has decrypted a bundle.** The box holds only the public
recipient by design, so a restore can only be proved by the key holder. Until
someone runs the `restore` in `deployment-path.md` against a real bundle and
compares, "we have backups" is a belief. Do this periodically, not once.

## Known gaps, stated plainly

Open at the 2026-12-02 verification:

- **`deploy_state.py check` reports 171 findings nobody has captured.** Most
  are `config.yaml` keys set from Settings or chat since the last capture
  (`agent.max_turns`, `agent_home.nav.roles.*`, …). The rest: a
  `hermes-tools-umask.conf` drop-in on every `hermes-*` unit and `agent-home`,
  `agent-home.service.d/fg33-apps.conf`, `hermes-gateway.service.d/20-database-url.conf`,
  changed `hermes-gateway.service` and `agent-home.service`, and a new
  `APP_MCP_HERMES_TOKEN` secret. All came from merged features or owner
  settings; the fix is a capture plus an off-box commit, not removal.
- **`hermes-embed.service` lags its reviewed copy.** The installed unit has no
  `--rerank-model` and `MemoryMax=3G`; `deploy/hermes-embed.service` loads
  `bge-reranker-v2-m3` too and needs `MemoryMax=6G`. The deploy does not
  install unit files, so `/rerank` is merged but not live here until someone
  installs the unit (`install -m644 deploy/hermes-embed.service /etc/systemd/system/`,
  `daemon-reload`, restart) and captures.
- **`aquarium-app-egress-proxy` restart-loops.** Enabled, but every start since
  at least 2026-11-28 fails with `226/NAMESPACE`: its
  `BindReadOnlyPaths=/run/aquarium-egress/proxy` source does not exist
  (166,915 restarts at this verification). No local app runs here, so nothing
  depends on it yet; either create the source directory or disable the unit.
- **The state clone has 3 unpushed captures** (model, fallback and app-MCP
  changes), unchanged since 2026-11-17. Finish them off-box as described below.
- **Untracked files in the checkout** (`agent-home/public/canva-tmp-*`,
  `agent-home/public/icanlearn-p01.png`, `agent-home/src/app/api/screenshot/`,
  `app-mcp/app-mcp.env`, `cuhk-t2026*`). The env file is expected; the rest are
  agent leftovers to review and remove.
- **Runtime baseline lags the box:** `check_runtime_drift.py` notes Python
  3.12.3 against a 3.11.15 baseline, and flags the interpreter's bundled OpenSSL
  as below baseline.

- **Data is not backed up.** The bundle holds credentials only. `state.db`,
  the layer-4 memory rows, the interaction ledger, session history and WhatsApp
  message archives are excluded — large, constantly
  changing, and not what makes a rebuild impossible. Full-disk ECS snapshots are
  the right tool and are **not** set up.
- **`/opt/data/backups` is not a backup system.** Manual snapshots, on the same
  volume as the live data, with no timer. As of 2026-08-03 it contained no
  credentials at all despite documentation once claiming otherwise. Do not rely
  on it; it is kept only as history.
- **A lost private age key is unrecoverable.** That is the deliberate trade for a
  box that reads untrusted WhatsApp and email being unable to decrypt its own
  backup history.
- **The weekly `verify` runs unprivileged**, so it reports the root-only secrets
  file as *unverified* rather than covered. The daily backup runs as root and
  does cover it — check the index if you need proof.
- **The offsite destination is a private GitHub repo** (chosen on the old
  Alibaba box, where OSS was unavailable).
- **Which units are supposed to be *running* is not captured state.** The
  snapshot holds unit files and drop-ins — their content — and `check` compares
  those plus anything installed the snapshot has never seen. Nothing records
  `is-enabled`/`is-active`, so on 2026-08-20 twelve units (gateway, digest,
  escalation, email, WhatsApp, calendar) were stopped **and disabled** for 21
  hours and the check reported no drift the whole time — while `agent-home`,
  the dashboard and the public URL kept answering 200, so no probe noticed
  either. `disabled` also means a reboot would not have restored them. Until
  the enabled/active set is captured and compared, a box visit must ask
  `systemctl is-enabled`/`is-active` per unit and never infer liveness from a
  port. See `pickup-2026-08-21.md`.
- **Only `hermes-systest` is captured.** Everything is parameterized by
  `--deployment`, but other installations (for example ones set up with
  `install-aquarium.sh`) have no captured state.
- **The box cannot publish its own state.** `capture` commits locally and the
  push fails ("marked as read only") — deliberate, so a compromised box cannot
  rewrite the record used to detect its drift. It is also silent: a state commit
  once sat unpushed for a whole deploy cycle, and two more did between 2026-08-15
  and 2026-08-16. Finish it off-box (`format-patch origin/main..main` → apply in
  a session clone → push → `reset --hard origin/main` on the box once the trees
  match) and confirm `git log origin/main..main` on the box is empty. It was
  not empty at this verification: the 3 captures above are still waiting.

## If you change anything on the box

```bash
PY=/opt/data/hermes-agent/.venv/bin/python
STATE=/opt/data/hermes-deploy-state
cd /opt/data/hermes-agent
sudo $PY scripts/deploy_state.py --state-root $STATE capture \
  --deployment hermes-systest \
  --hermes-home /opt/data/hermes-home-staging \
  --deploy-script /opt/data/deploy-hermes.sh \
  --secrets-out /opt/data/deploy/state-secrets.env \
  --credential-glob 'google-workspace/credentials/*.json' \
  --credential-glob 'whatsapp/session-*/creds.json' \
  --credential-glob 'mcp-tokens/*.json'
```

Every argument is required: `capture` with a missing `--hermes-home` exits 2 and
writes nothing, so a state trail can quietly stop being updated. It did — no
capture ran between 2026-08-05 and 2026-08-12, and the weekly check answered
with 16 findings that were all just "nobody captured", which is exactly the
noise that gets a real finding ignored.

The other arguments used to fail the opposite way, which was worse. They decide
*coverage*, and a forgotten one exited 0: on 2026-08-16 a capture run without
`--credential-glob`, `--deploy-script` and `--secrets-out` dropped 15 credential
files and the deploy script's hash out of the record, and the next check
reported "no drift" about files it was no longer looking at. `capture` now
refuses to record less than the previous capture did, naming the argument that
went missing; `--allow-narrowing` is there for when the coverage is genuinely
gone rather than forgotten.

Then commit the diff in the state repo **from a session, not from the box** — the
box's key is read-only. The `git diff` there is the review: it names the MCP
server that appeared, the approval pattern that changed, the tool that was
enabled. Rotating a secret needs no capture; the daily backup notices the changed
content digest and writes a new bundle by itself.

Two rules worth restating because they are easy to break by accident: never
render straight onto a running box's `config.yaml`, and never give the box write
access to the state repo.

## Deploying a code change

Production is reached by SSH; the exact host and key are in
`production/PRODUCTION.md` (private `ai-Aquarium/aquarium-ops`), never in this
public repo.

### Prerequisites

- The production SSH key (see `PRODUCTION.md`).
- Git push access to `ai-Aquarium/aquarium` (the `develop` branch requires
  pull requests — a direct `git push origin develop` is rejected by a repository
  rule).

### The full flow

```bash
# 1. Branch, commit, push, open a PR against develop, merge it.
# 2. Deploy develop (takes 2-10 minutes; run it detached if your SSH may drop)
ssh root@<prod-host> '/opt/data/deploy-hermes.sh develop'
# 3. Read the tail: `deploy OK (<sha>)`, then any *STALE* lines (below).
```

### What the deploy script does

`/opt/data/deploy-hermes.sh` (the reviewed copy in `deploy/hermes-deploy.sh`):

1. Checks for unexpected local modifications (aborts if any exist — a hotfix
   must never be silently clobbered).
2. Fetches `origin/develop` (three attempts, backing off) and fast-forwards; a
   fetch that never succeeds aborts with `nothing deployed, box unchanged`.
3. Deletes the files the new revision removed, and lists any file left
   untracked in the checkout.
4. `pip install -e .` (reinstalls the package).
5. Rebuilds the dashboard bundle (`web/`) only when `web/` changed.
6. Rebuilds the agent-home bundle only when `agent-home/` or `package-lock.json`
   changed — a `next build` with full TypeScript type checking, which is
   stricter than vitest's esbuild. It builds into `agent-home/.next-build`,
   beside the live `.next`, so the running server never serves a half-built
   bundle (that broke pages mid-deploy until 2026-12-02).
7. Locks Supabase `pg_net` away from app logins (`deploy/hermes-lock-pg-net`;
   a failure only warns).
8. Fixes ownership and restarts all enabled `hermes-*` services. `agent-home`
   is stopped, the staged bundle is moved over `.next`, and it is started
   again; without a staged build the old bundle stays.
9. Verifies every unit is `active`, then prints
   `deploy OK (<sha>)  backup: /opt/data/backups/deploy-<ts>` or exits 1.
10. Runs `deploy_state.py handover` (reports this document's staleness, never
   blocks).
11. Compares each **root-owned copy** with the revision it just deployed and
    prints a `... STALE` line with the exact `install` command for any that
    differ (below).
12. Installs `deploy/aquarium.py` over `/usr/local/sbin/aquarium` when they
    differ (the one root-owned copy the deploy keeps in sync itself), and says
    `AQUARIUM ADMIN COMMAND MISSING` if it is absent.
13. Prints `DEPLOY TOOL STALE` if the running deploy script differs from
    `deploy/hermes-deploy.sh`. **The deploy tool does not deploy itself**, and
    it is reported rather than self-applied: a script that overwrites itself
    while bash is still reading it is its own class of bug.

### Root-owned copies

The deploy runs the code as `hermes` and never writes root-owned files, so a
merged change to any of these does nothing until someone installs it by hand
— and the deploy still says `deploy OK`. Install with the line the deploy
prints (`install -m 755 -o root -g root deploy/<file> /usr/local/sbin/<name>`,
or `-m 440` for sudoers rules), after copying the old file into
`/opt/data/backups/`:

```
/usr/local/sbin/hermes-vpn-helper       deploy/hermes-vpn-helper       VPN tunnels, network folders, host routes
/usr/local/sbin/aquarium                deploy/aquarium.py             admin command, upgrades (synced by the deploy)
/usr/local/sbin/hermes-wa-bridge-add    deploy/hermes-wa-bridge-add    add a WhatsApp bridge from Settings
/usr/local/sbin/hermes-tools-exec, hermes-tools-cli, hermes-security-check
/usr/local/sbin/aquarium-app-helper, aquarium-app-egress, aquarium-app@ units
/etc/sudoers.d/*                        deploy/sudoers.d/*
/etc/systemd/system/hermes-*.service    deploy/hermes-*.service        unit files: install, daemon-reload, capture
/opt/data/deploy-hermes.sh              deploy/hermes-deploy.sh
```

### Common pitfalls

- **`develop` requires pull requests.** Always branch → PR → merge.
- **vitest passes but `tsc` fails.** The deploy's `next build` runs `tsc`
  (strict). Run `npx tsc --noEmit` in `agent-home/` before pushing if you
  changed `.ts`/`.tsx` files.
- **`deploy OK` is not the whole result.** Read the lines after it: a `STALE`
  root-owned copy means the feature that depends on it is not live yet.
- **HSD and other installations are separate boxes.** `PRODUCTION.md` lists
  which box is which; never deploy one when asked for the other.
