# Browser Automation Containerization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move `dealercenter-workflow-worker` — the only DealerCenterAgent
service that drives a browser — from a host-native systemd process into
a Docker container, with zero change to its behavior, and prove it stable
under manual, real-invoice verification before cutover.

**Architecture:** One Dockerfile built from the official, version-pinned
Playwright image, with its internal directory layout mirroring the
host's real absolute paths exactly
(`/opt/dealercenter-agent/current/backend/...`); one Docker Compose
service bind-mounting the actual `/opt/dealercenter-agent/shared/`
directory at that same absolute path — no seeded copy, no named volume;
one systemd unit as the sole process supervisor. The container reuses
`network_mode: host` so `redis://localhost:6379/0` and the existing
`DATABASE_URL` work completely unchanged — zero application code changes
anywhere in this plan.

**Revision history:** this is the third draft. The first was reviewed and
found four blocking bugs plus three high-risk gaps (entrypoint-override
on test commands, volume naming, pwuser permissions, missing env,
`invoice_pdfs` path, graceful shutdown, image tagging) — fixed in the
second draft. A second review of *that* draft found three more blockers
(a broken `IMAGE_TAG` handoff into systemd, a forked session file, and a
deploy-ordering bug that could resurrect a second live worker) plus
further high-risk gaps, several confirmed only by reading real code
(`session_state.py`'s actual save mechanism) and the live VM (the real
`.env`'s `STORAGE_LOCAL_PATH`, the `dealercenter` user's UID/GID, and the
host's actual default systemd stop timeout). All of that is folded in
here. The single biggest change: **the named volume and its seeding step
are deleted entirely**, replaced by bind-mounting the real, live
`/opt/dealercenter-agent/shared/` directory — which happens to also be
where `storage_data` (invoice PDFs) already lives, confirmed via the real
`.env` on the VM, not assumed from the code's bare default.

**Tech Stack:** Docker CE, Docker Compose (v2, non-Swarm), the official
`mcr.microsoft.com/playwright/python` image, systemd, the existing
DealerCenterAgent Python/FastAPI/RQ/Postgres/Redis stack unchanged.

**Spec:** `docs/superpowers/specs/2026-12-22-browser-automation-containerization-design.md`

## Global Constraints

- VM: 2 vCPUs, 7.7 GB RAM, 30 GB disk (24 GB free), Ubuntu 24.04
  ("noble"). Docker is not installed yet.
- **Confirmed on the live VM**: `dealercenter` is `uid=999, gid=988`. The
  container runs as this exact UID:GID — not `pwuser`, not root — so its
  file access to the bind-mounted `shared/` directory matches, byte for
  byte, what the host-native process already has today. No chowning,
  no seeding, nothing to keep in sync.
- **Confirmed on the live VM**: the real `/opt/dealercenter-agent/shared/.env`
  sets `STORAGE_LOCAL_PATH="/opt/dealercenter-agent/shared/storage_data"`
  — an absolute path, not the code's bare relative default. `local_pdf_path`
  values in the database are therefore absolute host paths, and the
  container must present that exact same absolute path, not a relative
  or renamed one.
- **Confirmed on the live VM**: `.env` and `.auth_state.json` are
  symlinks at the release root
  (`/opt/dealercenter-agent/current/.env` ->
  `/opt/dealercenter-agent/shared/.env`, same pattern for
  `.auth_state.json`) — not inside `backend/`. This matches
  `PROJECT_ROOT = Path(__file__).resolve().parents[3]` in
  `backend/dealercenter_agent/web/runner.py` exactly: three directories
  above `backend/`, i.e. the release root.
- **Confirmed on the live VM**: `DefaultTimeoutStopUSec=1min 30s`. The
  *old*, still-installed `dealercenter-workflow-worker.service` has no
  override, so a `systemctl stop` against it while a job is running can
  SIGKILL that job after 90s — jobs can legitimately run up to
  `PIPELINE_HARD_TIMEOUT_SECONDS = 300` seconds
  (`backend/dealercenter_agent/workflow/jobs.py:68`). Task 7 Step 1
  confirms the worker is idle before stopping it — this is not
  optional.
- **Confirmed by reading the code**: `session_state.py`'s `save_state()`
  does a direct `path.write_text(...)`, not a temp-file-and-rename — so
  a bind-mounted *file* would not get silently replaced by that specific
  mechanism. This plan bind-mounts the whole `shared/` *directory*
  regardless, both because that's what makes `storage_data` resolve
  correctly too, and because it's the only way to guarantee the
  container and the host-native web app (which also reads/writes
  `.auth_state.json`, via its own "Login / Refresh Session" button) are
  always looking at the exact same file, never a diverging copy.
- `mem_limit: 1536m`, `mem_reservation: 512m`, **no `cpus` cap** — don't
  throttle the one workload this VM already runs reliably, uncapped,
  before there's a second container to protect it from.
- `stop_grace_period: 310s` in Compose, `TimeoutStopSec=320` in the new
  systemd unit — RQ's `Worker.request_stop` (inherited by `SimpleWorker`,
  confirmed in `venv/.../rq/worker.py`) already waits for an
  in-progress job to finish on the first SIGTERM; these numbers just
  give Docker and systemd enough room to let that actually happen,
  bounded by the same 300s the codebase already treats as this job's
  ceiling.
- **A single supervisor, not two**: `restart: "no"` in Compose,
  `Restart=always` in the systemd unit. Compose's own restart policy and
  systemd's can disagree about who's in charge after an unexpected
  container exit — systemd is the one source of truth here.
- **`IMAGE_TAG` is read from a file, not an inherited shell variable**:
  `EnvironmentFile=/opt/dealercenter-agent/shared/docker-worker.env`,
  rewritten by `deploy.sh` on every release. `systemctl restart` does
  not inherit the deploying shell's environment — a variable exported
  in `deploy.sh` right before the restart command is invisible to the
  restarted unit. This also makes the tag durable across a plain reboot,
  not just a deploy.
- Non-Swarm Compose resource syntax only (`mem_limit`/`mem_reservation`,
  not `deploy.resources`, which is silently ignored outside Swarm mode).
- `--init` (tini as PID 1, zombie-reaping) and `--ipc=host` (Chromium's
  shared-memory needs) are required container flags.
- `network_mode: host` is required — it is what makes `localhost`-based
  Redis/DB config work inside the container with zero code changes.
- **Deploy-flow changes (Task 6) happen before cutover (Task 8), not
  after.** `disable`-ing the old systemd unit only blocks it from
  starting at boot — it does not stop a manual `systemctl restart`. If
  the old unit's name were still sitting in `deploy.sh`'s `$SERVICES`
  list at cutover time, any deploy landing in between would restart it
  right back into existence, running a second live worker against the
  same queue and the same DealerCenter session lock.
- The other three DealerCenterAgent services
  (`dealercenter-web`, `dealercenter-ingestion-worker`,
  `dealercenter-scheduler-tick`) are never touched by this plan.
- No application code changes anywhere in this plan. If a task's
  verification step reveals a code change is needed, stop and flag it.
- Nothing in this plan builds the first Flowhub org service — the
  Dockerfile/Compose structure this plan produces must be extendable by
  "add a service block" later, but adding that block is out of scope
  here.

## Review Focus

- **Health-check false positive**: the existing deploy.sh health check
  (`curl http://127.0.0.1:8000/theme.css`) is for the web service, which
  isn't moving. Task 7 defines what "the container is actually
  processing" means instead of "the process is alive."
- **A deploy resurrecting a second live worker**: covered above under
  Global Constraints — Task 6 (deploy-flow change) is ordered strictly
  before Task 8 (cutover) for exactly this reason.
- **A smoke test writing to the real, live session file**: every
  verification step before Task 7 that touches `/opt/dealercenter-agent/shared/`
  is read-only. The first real write-path exercise happens in Task 7,
  under controlled conditions (old worker already confirmed stopped and
  idle), not as a side effect of an earlier "does this even work" check.
- **The old unit's stop timeout vs. a live job's real duration**: Task 7
  Step 1 confirms zero jobs are currently running (via RQ's own started-job
  registry, not a guess) before stopping the old worker — not just
  "probably fine right now."
- **An untested rollback**: Task 8 rehearses the exact rollback command
  sequence *before* cutover, not merely documents that one exists.

---

### Task 1: Install Docker on the VM

**Files:**
- None (host package installation only).

**Interfaces:**
- Produces: a working `docker` CLI and daemon on the VM, available to
  every later task.

- [ ] **Step 1: Install Docker CE via the distro's `apt` package**

Run (on the VM, via SSH, with sudo): the standard Ubuntu 24.04 Docker CE
`apt` install sequence (add Docker's official `apt` repository and GPG
key, `apt install docker-ce docker-ce-cli containerd.io docker-compose-plugin`).

- [ ] **Step 2: Verify the daemon is running and Compose v2 is available**

Run: `sudo systemctl is-active docker && docker compose version`
Expected: `active`, and a Compose version string (v2.x).

- [ ] **Step 3: Verify the `dealercenter` user can run Docker without sudo**

Run: `sudo usermod -aG docker dealercenter && newgrp docker`, then as
that user: `docker ps`
Expected: an empty container list, no permission error.

- [ ] **Step 4: Commit**

Nothing to commit — host-level package install, not a repository change.

---

### Task 2: Write the Dockerfile

**Files:**
- Create: `backend/Dockerfile`
- Create: `backend/.dockerignore`

**Interfaces:**
- Consumes: `backend/requirements.txt` (pinned `playwright==1.55.0`),
  `backend/scripts/run_workflow_worker.py` (the entrypoint).
- Produces: an image whose internal layout exactly mirrors the host —
  code baked in at `/opt/dealercenter-agent/current/backend/`, with
  `.env` and `.auth_state.json` as symlinks (baked into the image,
  pointing at paths that only resolve once `shared/` is bind-mounted at
  runtime) into `/opt/dealercenter-agent/shared/` — consumed by every
  later task.

**Why mirror absolute host paths instead of an `/app`-style layout**:
confirmed on the VM that `STORAGE_LOCAL_PATH` is set to the absolute path
`/opt/dealercenter-agent/shared/storage_data`, and that `PROJECT_ROOT`
resolves to the absolute release root. A container with its own,
different path scheme would need either code changes (out of scope) or
a second translation layer to make those absolute values resolve inside
it. Mirroring the host's real paths means neither is needed — the exact
same config, unmodified, just works.

- [ ] **Step 1: Write `backend/.dockerignore`**

Exclude at minimum: `venv/`, `__pycache__/`, `*.pyc`, `tests/`,
`.pytest_cache/`, `.git/`, and `.env*` (defense in depth — no `.env`
should exist in this build context at all, but nothing should ever bake
one into an image layer if it did).

- [ ] **Step 2: Write `backend/Dockerfile`**

```dockerfile
# syntax=docker/dockerfile:1
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble AS base
WORKDIR /opt/dealercenter-agent/current/backend
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt
COPY . .
RUN ln -sfn /opt/dealercenter-agent/shared/.env \
      /opt/dealercenter-agent/current/.env \
    && ln -sfn /opt/dealercenter-agent/shared/.auth_state.json \
      /opt/dealercenter-agent/current/.auth_state.json
ENV HOME=/tmp
ENV PYTHONPATH=/opt/dealercenter-agent/current/backend
ENTRYPOINT ["python", "scripts/run_workflow_worker.py"]
```

(Confirmed locally, 2026-12-22: a BuildKit cache mount for pip's own
download cache, rather than `--no-cache-dir`, since the mount is
excluded from the final image layer regardless — no image-size cost,
but future rebuilds that *do* need to re-run this step (e.g. after a
`requirements.txt` change) reuse already-downloaded wheels instead of
re-fetching them over the network. Verified: build completed in ~65s
with the base image already cached; the follow-up rebuild that
introduced this cache mount took ~2 minutes, since the mount itself was
empty on its first-ever use — the benefit shows up on the *next*
rebuild after this one, not this one.)

**One fix here caught only by reading the old unit, not by inspecting
this Dockerfile in isolation**: `ENV
PYTHONPATH=/opt/dealercenter-agent/current/backend` — confirmed by
re-reading `deploy/systemd/dealercenter-workflow-worker.service`: it
sets this exact `Environment=` line, which the container does not
inherit from anywhere else. Without it, `python
scripts/run_workflow_worker.py` cannot resolve `from
dealercenter_agent...` imports at all — this isn't a subtle runtime
edge case, it's an immediate crash on the very first container start.

(No defensive `chmod` on the code directory: checked every call site of
`driver.screenshot()` against the actual `workflow_run` pipeline code —
it's never called there at all, confirmed, not assumed — so there's
nothing that writes under `backend/` at runtime to protect, and no
reason to loosen permissions beyond what's actually needed.)

No `USER` directive — the container runs as `dealercenter`'s UID:GID via
Compose's `user:` field instead, so no named user needs to exist in the
image at all. `HOME=/tmp` is set explicitly because UID 999 has no
passwd entry inside the container and therefore no default home
directory; Chromium already receives its own explicit `--user-data-dir`
from the existing driver code, so this is a cheap safety net, not a
load-bearing fix — Task 3 Step 1 confirms it's sufficient.

- [ ] **Step 3: Commit**

```bash
cd backend
git add Dockerfile .dockerignore
git commit -m "add Dockerfile for the workflow-run worker"
```

---

### Task 3: Build the image and smoke-test it (read-only against real state)

**Files:**
- None (verification only).

**Interfaces:**
- Consumes: Task 2's Dockerfile.
- Produces: a confirmed-working image, consumed by Task 4.

- [ ] **Step 1: Build the image and confirm Chromium launches, running
  as `dealercenter`'s UID, with `HOME=/tmp`** — use `--entrypoint python`
  explicitly; the Dockerfile's exec-form `ENTRYPOINT` would otherwise
  silently append any bare command as arguments to
  `run_workflow_worker.py` instead of replacing it

Run: `docker build -t dealercenter-workflow-worker:smoketest -f backend/Dockerfile backend`, then:
`docker run --rm --init --ipc=host --user 999:988 --entrypoint python dealercenter-workflow-worker:smoketest -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(headless=True, args=['--no-sandbox']); print('launched:', b.version); b.close(); p.stop()"`

Expected: prints `launched: <chromium version string>`, exits 0 — no
crash, no permission error from running as an unmapped UID.

- [ ] **Step 2: Verify the image's Playwright version matches the pinned
  package exactly, and compare the image's Python version against the
  VM's real venv** (confirmed on the VM: the current venv runs Python
  `3.12.3` — not assumed, checked directly via
  `venv/bin/python3 --version`. A different minor version inside the
  image wouldn't necessarily break anything, since the image installs
  all dependencies fresh rather than reusing the VM's venv, but a
  pinned package lacking a wheel for whatever version the base image
  ships would surface right here, not three tasks later)

Run: `docker run --rm --entrypoint python dealercenter-workflow-worker:smoketest -c "import importlib.metadata, sys; print(importlib.metadata.version('playwright')); print(sys.version)"`
(`playwright.__version__` doesn't exist as a direct attribute — use
`importlib.metadata.version(...)` to read the installed package
version.)
Expected: `1.55.0`, and a Python version line — compare it against the
VM's confirmed `3.12.3`.

**Confirmed locally, 2026-12-22**: `1.55.0` and `3.12.3 (main, Aug 14
2025, 17:47:21) [GCC 13.3.0]` — an exact match with the VM's real venv,
not just "no wheel-availability problem." The version-mismatch concern
from the earlier review is fully resolved, not merely informational.

- [ ] **Step 3: Confirm the symlinks resolve correctly against the real,
  live `shared/` directory — AND confirm it's the real code path the
  worker actually uses, not an assumption about which one it uses** —
  read-only, does not write anything

Confirmed by reading `workflow/jobs.py` directly: the worker does not
use `BrowserConfig.auth_state_path` at all (that field is unused dead
code for this purpose) — it imports `_load_saved_state` straight from
`web/runner.py` (`from ..web.runner import ... _load_saved_state`), the
exact same function the web app's own session-refresh flow uses. So the
real test is whether *that* function, called the way the worker actually
calls it, resolves correctly inside the container — not a hardcoded
path guess:

Run: `docker run --rm --user 999:988 -v /opt/dealercenter-agent/shared:/opt/dealercenter-agent/shared:ro --entrypoint python dealercenter-workflow-worker:smoketest -c "from dealercenter_agent.web.runner import STATE_FILE, _load_saved_state; print(STATE_FILE); state = _load_saved_state(); print('cookies:', len(state.get('cookies', [])) if state else None); import pathlib; print(pathlib.Path('/opt/dealercenter-agent/shared/storage_data').is_dir())"`
Expected: `STATE_FILE` prints `/opt/dealercenter-agent/current/.auth_state.json`;
`cookies:` prints a nonzero count (the real session's actual cookie
count, not just a nonzero byte length); `storage_data` check prints
`True`. If `_load_saved_state()` returns `None` or the cookie count is
`0`, stop — the real function the worker calls isn't seeing the real
session, regardless of what a path-string check would have shown.

- [ ] **Step 4: Confirm the app's own config classes load correctly
  inside the container** (fails fast and clearly if `PYTHONPATH` or the
  symlinked `.env` isn't actually working, instead of discovering it via
  a confusing crash deep in Task 7) — read-only, prints only
  non-secret fields

Run: `docker run --rm --user 999:988 -v /opt/dealercenter-agent/shared:/opt/dealercenter-agent/shared:ro --entrypoint python dealercenter-workflow-worker:smoketest -c "from dealercenter_agent.config import DBConfig, QueueConfig; db = DBConfig(); q = QueueConfig(); print('db_backend:', db.db_backend); print('database_url set:', bool(db.database_url)); print('redis_url:', q.redis_url)"`
Expected: prints `db_backend: postgresql` (or whatever this deployment's
real value is), `database_url set: True`, and the real `redis_url` — no
import errors, no empty/default values silently masking a config that
didn't actually load.

- [ ] **Step 5: Commit**

Nothing new to commit — this task only verifies Task 2's artifact.

---

### Task 4: Write the Compose service

**Files:**
- Create: `backend/docker-compose.yml`

**Interfaces:**
- Consumes: Task 3's verified image; the real, live
  `/opt/dealercenter-agent/shared/` directory (read-write — it's exactly
  what the host-native process already reads and writes today).
- Produces: a `docker compose up`-able service, consumed by Task 5's
  systemd unit and Task 7's verification phase. Writing this file does
  not start a container.

- [ ] **Step 1: Write `backend/docker-compose.yml`**

```yaml
services:
  dealercenter-workflow-worker:
    image: dealercenter-workflow-worker:${IMAGE_TAG:?IMAGE_TAG must be set}
    container_name: dealercenter-workflow-worker
    user: "999:988"
    init: true
    ipc: host
    network_mode: host
    restart: "no"
    stop_grace_period: 310s
    volumes:
      - /opt/dealercenter-agent/shared:/opt/dealercenter-agent/shared
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "5"
    mem_limit: 1536m
    mem_reservation: 512m
```

**What changed from the previous draft, and why:**
- No named volume, no seeding — a single bind mount of the real
  `shared/` directory, read-write, at the identical absolute path the
  code already expects. This is what eliminates the session-forking bug:
  there is only ever one `.auth_state.json`, read and written by
  whichever process (container or host-native web app) touches it, same
  as today.
- `user: "999:988"` — confirmed `dealercenter`'s real UID:GID on the VM.
  No `env_file:` directive either: the code's own
  `load_dotenv`/pydantic-settings `env_file` mechanisms already read
  `.env` directly off disk via the symlink — Compose doesn't need to
  inject anything.
- `${IMAGE_TAG:?...}` — fails loudly if `IMAGE_TAG` isn't set, rather
  than silently falling back to some default tag that may not be the
  release that was just built (see Task 6's `EnvironmentFile=` fix for
  how it actually gets set at runtime).
- `restart: "no"` — systemd, via `Restart=always` on the unit (Task 5),
  is the single supervisor; Compose does not independently decide to
  restart the container behind systemd's back.
- `stop_grace_period: 310s` — see Global Constraints.

- [ ] **Step 2: Validate the Compose file statically, without starting
  anything**

Run: `IMAGE_TAG=smoketest docker compose -f backend/docker-compose.yml config`
Expected: prints the fully-resolved config with no errors.

- [ ] **Step 3: Confirm the bind-mounted `shared/` directory is actually
  readable as `dealercenter`'s UID — still read-only, still against the
  real directory, but via the exact mount Compose will use**

Run: `docker run --rm --user 999:988 -v /opt/dealercenter-agent/shared:/opt/dealercenter-agent/shared:ro --entrypoint python dealercenter-workflow-worker:smoketest -c "import os; print(os.listdir('/opt/dealercenter-agent/shared/storage_data')[:3])"`
Expected: prints a list of filenames (or `[]`) — no `PermissionError`.

- [ ] **Step 4: Confirm log rotation options are set correctly** (static
  check)

Run: `IMAGE_TAG=smoketest docker compose -f backend/docker-compose.yml config | grep -A3 logging`
Expected: shows `driver: json-file`, `max-size: "20m"`, `max-file: "5"`.

- [ ] **Step 5: Commit**

```bash
cd backend
git add docker-compose.yml
git commit -m "add docker-compose service for the workflow-run worker"
```

---

### Task 5: Write the systemd unit

**Files:**
- Create: `deploy/systemd/dealercenter-workflow-worker-docker.service`

**Interfaces:**
- Consumes: Task 4's `backend/docker-compose.yml`.
- Produces: a `systemctl`-managed unit, consumed by Task 6, Task 7, and
  Task 8.

- [ ] **Step 1: Write the systemd unit file**

```ini
[Unit]
Description=DealerCenter Agent - workflow run worker (containerized)
After=network.target redis-server.service postgresql.service docker.service
Wants=redis-server.service postgresql.service
Requires=docker.service

[Service]
Type=simple
WorkingDirectory=/opt/dealercenter-agent/current/backend
EnvironmentFile=/opt/dealercenter-agent/shared/docker-worker.env
ExecStart=/usr/bin/docker compose -f /opt/dealercenter-agent/current/backend/docker-compose.yml up
ExecStop=/usr/bin/docker compose -f /opt/dealercenter-agent/current/backend/docker-compose.yml down
Restart=always
RestartSec=3
TimeoutStopSec=320

[Install]
WantedBy=multi-user.target
```

(`EnvironmentFile=` is what makes `IMAGE_TAG` available to `docker
compose` here — `/opt/dealercenter-agent/shared/docker-worker.env` is
written by `deploy.sh`, not by this task; see Task 6. `Restart=always`
matches the Global Constraints' single-supervisor decision. `User=`/
`Group=` are intentionally omitted — Docker itself is what needs root
or the `docker` group, not this unit's own process; the container's
*internal* identity is `user: "999:988"` in Compose, which is a
separate thing.)

- [ ] **Step 2: Create the environment file this unit depends on, with a
  placeholder value, so the unit can be installed and validated before
  Task 6 wires up the real deploy-time writer**

Run: `sudo install -o dealercenter -g dealercenter -m 600 /dev/null /opt/dealercenter-agent/shared/docker-worker.env && echo 'IMAGE_TAG=smoketest' | sudo tee /opt/dealercenter-agent/shared/docker-worker.env`

- [ ] **Step 3: Install the unit — do not enable it yet** (enabling
  early would mean a reboot before Task 8's cutover starts both workers
  at boot; enabling happens explicitly in Task 8 Step 3, once cutover is
  actually decided)

Run: `sudo cp deploy/systemd/dealercenter-workflow-worker-docker.service /etc/systemd/system/ && sudo systemctl daemon-reload`
Expected: no errors; `systemctl status dealercenter-workflow-worker-docker`
shows `inactive (dead)`, not `not-found`; `systemctl is-enabled
dealercenter-workflow-worker-docker` shows `disabled`.

- [ ] **Step 4: Commit**

```bash
git add deploy/systemd/dealercenter-workflow-worker-docker.service
git commit -m "add systemd unit for the containerized workflow worker"
```

---

### Task 6: Update the deploy flow — before cutover, not after

**Files:**
- Modify: `deploy/deploy.sh`

**Interfaces:**
- Consumes: Task 4's `docker-compose.yml`, Task 5's systemd unit name
  and `EnvironmentFile=` path.
- Produces: a deploy flow where a new release builds a per-release
  image tag, writes it to the file the systemd unit reads, and restarts
  the container for this one service — while **removing the old,
  host-native `dealercenter-workflow-worker` from the services this
  script restarts**, so that service can never be resurrected by a
  later deploy once cutover (Task 8) happens.

**This task happens before Task 8's cutover, deliberately** — see Global
Constraints for exactly why.

- [ ] **Step 1: Add an image build + tag step, keyed to the release
  directory's own timestamp**

In `deploy/deploy.sh`, add: `docker build -t "dealercenter-workflow-worker:$(basename "$RELEASE_DIR")" -f "$RELEASE_DIR/backend/Dockerfile" "$RELEASE_DIR/backend"` —
absolute paths anchored to `$RELEASE_DIR`, not relative ones, since the
script `cd`s into `$RELEASE_DIR/backend` earlier for the (unrelated)
venv-build step for the other three services, and a relative `backend`
path here would silently depend on exactly where in the script this
line happens to run.

- [ ] **Step 2: Write the tag to the file the systemd unit's
  `EnvironmentFile=` reads**

Add: `echo "IMAGE_TAG=$(basename "$RELEASE_DIR")" | sudo -u dealercenter tee /opt/dealercenter-agent/shared/docker-worker.env`
— this is what makes the tag durable across both deploys and plain
reboots, not just visible to the one shell that happened to run the
deploy.

- [ ] **Step 3: Remove `dealercenter-workflow-worker` from `$SERVICES`,
  restart both worker units with `try-restart`, and fail loudly if
  neither ends up active** (Review Focus / Blocker: `systemctl restart`
  on an *inactive* unit **starts** it — before cutover, the container
  unit is inactive, so a plain `restart` here would start it while the
  host-native worker is still live; after a rollback, the same thing
  would happen in reverse. `try-restart` is a no-op on whichever unit is
  currently inactive, so this is correct in all three states — before
  cutover, after cutover, and during a rollback — with the same two
  lines)

Change `$SERVICES` to the three untouched services only. Add, as its own
step:

```bash
sudo systemctl try-restart dealercenter-workflow-worker
sudo systemctl try-restart dealercenter-workflow-worker-docker
if ! systemctl is-active --quiet dealercenter-workflow-worker \
   && ! systemctl is-active --quiet dealercenter-workflow-worker-docker; then
  echo "NEITHER workflow worker is active after deploy — aborting" >&2
  exit 1
fi
```

- [ ] **Step 4: Add image AND build-cache pruning alongside the existing
  release pruning**

Immediately after the existing "prune old releases, keep current +
previous" step: keep only the two `dealercenter-workflow-worker` images
matching the current and previous release's tags, remove the rest; also
run `docker builder prune -f --filter "until=168h"` (or similar) so the
build cache doesn't grow unbounded on the 24 GB-free disk alongside the
tagged images themselves.

- [ ] **Step 5: Verify a full deploy dry-run, and confirm the container
  isn't crash-looping, not just technically "active" for a moment**
  (Review Focus: `systemctl is-active` checked immediately after a
  restart can read `active` even if the container crashed and systemd's
  `Restart=always`/`RestartSec=3` already cycled it once — a crash-loop
  can look healthy for the split second the check runs)

Run the deploy script against a release with no code changes. Then,
*waiting several seconds first* (long enough for at least one
`RestartSec=3` cycle to have occurred if it were going to crash-loop):
`systemctl show dealercenter-workflow-worker-docker -p NRestarts`
Expected: deploy completes; a new image tagged with that release's
timestamp exists; `/opt/dealercenter-agent/shared/docker-worker.env`
contains that same tag; the three untouched services' PIDs changed as
before; at most two `dealercenter-workflow-worker` images remain.
`NRestarts=0` (or whatever it was before this deploy, unchanged) — if it
incremented, the container is crash-looping, not healthy, regardless of
what a single `is-active` check shows.
**Also expected, proving `try-restart`'s no-op behavior**: the host-native
worker (still active) restarted, but `dealercenter-workflow-worker-docker`
(still inactive at this point — Task 8 hasn't happened) stayed inactive —
confirm with `systemctl is-active dealercenter-workflow-worker-docker` →
`inactive`, not `active`.

- [ ] **Step 6: Commit**

```bash
git add deploy/deploy.sh
git commit -m "route the workflow-worker's deploy step through docker compose, tagged per release, before cutover"
```

**Two gaps found only by actually running this dry-run on the VM, not by
reading the plan or the script** — `dealercenter` has no general sudo
rights (confirmed via the existing sudoers file, scoped to exact
command strings, not prefixes): (1) `sudo -u dealercenter tee ...`
inside a script that already runs *as* `dealercenter` fails outright —
fixed by writing `IMAGE_TAG_FILE` directly, no `sudo` needed since the
script's own identity already owns that file; (2) narrowing `$SERVICES`
to three names changed the exact command string
`sudo systemctl restart $SERVICES` produces, which no longer matched
the existing sudoers entry (scoped to the old four-service combo) —
fixed by adding one more additive sudoers rule for the new three-service
combination, plus a rule for `try-restart` on both workflow-worker
units (neither `try-restart` nor the Docker unit's name existed in the
sudoers file before this plan). All three rules live in
`/etc/sudoers.d/dealercenter-workflow-worker-docker`, confirmed via
`visudo -c` and `sudo -u dealercenter sudo -l`. Both failures happened
*before* any live service was touched (`set -euo pipefail` aborted
cleanly each time) — confirmed via `systemctl is-active` showing zero
disruption before investigating further.

---

### Task 7: Manual verification phase (no cutover yet)

**Files:**
- None (operational verification only).

**Interfaces:**
- Consumes: everything from Tasks 1-6.
- Produces: a confirmed-safe container, the precondition for Task 8.

- [ ] **Step 0: Give the old unit a stop-timeout drop-in before touching
  it at all** (Review Focus: the idle check in Step 1 has an
  unavoidable gap between "checked" and "stopped" — a queued job could
  start in that window. The 90s default
  (`DefaultTimeoutStopUSec`, confirmed on the VM) is the thing that
  would actually hurt if that happens; this closes it directly rather
  than relying on timing alone, and also protects Task 8's rollback
  rehearsal)

Run: `sudo mkdir -p /etc/systemd/system/dealercenter-workflow-worker.service.d && printf '[Service]\nTimeoutStopSec=320\n' | sudo tee /etc/systemd/system/dealercenter-workflow-worker.service.d/override.conf && sudo systemctl daemon-reload`
Expected: `systemctl show dealercenter-workflow-worker -p TimeoutStopUSec`
now shows `5min 20s`, not the default `1min 30s`.

- [ ] **Step 1: Confirm the old worker is actually idle, then stop it
  and start the container**

Run, before stopping anything: `cd /opt/dealercenter-agent/current/backend && venv/bin/python3 -c "from rq.registry import StartedJobRegistry; from dealercenter_agent.queue.connection import get_workflow_run_queue; q = get_workflow_run_queue(); print(len(StartedJobRegistry(queue=q).get_job_ids()))"`
Expected: `0`. If it's not zero, wait and recheck rather than stopping
the old worker anyway. Once confirmed idle:
`sudo systemctl stop dealercenter-workflow-worker && sudo systemctl start dealercenter-workflow-worker-docker`
Expected: host-native service `inactive`; new unit `active (running)`;
`docker compose -f backend/docker-compose.yml --env-file /opt/dealercenter-agent/shared/docker-worker.env ps` shows the container `Up`.

- [ ] **Step 2: Confirm the seeded — really, the shared, never-forked —
  session was picked up**

Watch `docker compose -f backend/docker-compose.yml --env-file /opt/dealercenter-agent/shared/docker-worker.env logs -f
dealercenter-workflow-worker` through the next `LoginTool` run.
Expected: `reused_session: true`. If `false`, stop: something about the
bind mount or symlink resolution is wrong.

- [ ] **Step 3: Confirm the container is actually draining the real
  `workflow_run` queue**

Expected: log lines showing a real invoice's job picked up and
`LoginTool`/`SearchInvoiceTool`/`CostAddTool`/`FileUploadTool` running,
matching the exact log shape the host-native worker already produces.

- [ ] **Step 4: Run the full pipeline against one specific, named
  invoice and confirm identical behavior to host-native** — pick an
  invoice you can safely reconcile by hand if something goes wrong, and
  name, in the task's own notes, who is responsible for checking
  DealerCenter afterward for a possible duplicate cost entry

Expected: the invoice reaches the same terminal state it would have
under the host-native worker.

- [ ] **Step 5: Confirm `storage_data` serves a real upload, not just a
  directory listing**

Expected: `FileUploadTool` succeeds reading the real PDF for whatever
invoice Step 4 processed.

- [ ] **Step 6: Confirm a mid-job restart doesn't get killed early —
  using a specific, reconcilable test invoice, not whatever real job
  happens to be in flight**

Trigger a run against a chosen test invoice; while it's actively
mid-`CostAddTool`, run: `sudo systemctl restart dealercenter-workflow-worker-docker`
Expected: logs show the in-progress job completing before the container
actually stops. If it gets killed anyway, `stop_grace_period` or
`TimeoutStopSec` is too short; fix and retest.

- [ ] **Step 7: Confirm log rotation is actually applied**

Run: `docker inspect dealercenter-workflow-worker --format '{{json .HostConfig.LogConfig}}'`
Expected: `"Type":"json-file"`, `"max-file":"5"`, `"max-size":"20m"`.

- [ ] **Step 8: Confirm resource behavior under one real job**

Run: `docker stats dealercenter-workflow-worker --no-stream` during a
real job.
Expected: memory usage well under the 1536m `mem_limit` — if it's
anywhere close, stop and flag it before proceeding.

- [ ] **Step 9: Commit**

Nothing to commit — pure verification. If every step passes, proceed to
Task 8. If any step fails, roll back
(`systemctl stop dealercenter-workflow-worker-docker && systemctl start
dealercenter-workflow-worker`) and fix the specific failing piece before
re-attempting this task.

---

### Task 8: Cutover, with the rollback rehearsed first

**Files:**
- None (service-state change only).

**Interfaces:**
- Consumes: Task 7's passed verification (and Task 6's deploy-flow
  change, already in place).
- Produces: the container as the permanent, production worker.

- [ ] **Step 1: Rehearse the rollback sequence before committing to
  cutover** (Review Focus: an untested rollback is not a real rollback
  path)

With the container still the active worker from Task 7, actually run:
`sudo systemctl stop dealercenter-workflow-worker-docker && sudo systemctl start dealercenter-workflow-worker`,
confirm the host-native worker picks up real traffic correctly (repeat
Task 7 Steps 2-3 against it), then switch back:
`sudo systemctl stop dealercenter-workflow-worker && sudo systemctl start dealercenter-workflow-worker-docker`.
Expected: both directions work cleanly, with `reused_session: true`
either way (confirming, again, that there's no forked state to go stale
in either direction).

- [ ] **Step 2: Disable (not delete) the old host-native service**

Run: `sudo systemctl disable dealercenter-workflow-worker`
Expected: unit disabled but still installed.

- [ ] **Step 3: Enable the Docker-based unit to survive reboots**

Run: `sudo systemctl enable dealercenter-workflow-worker-docker`
Expected: `systemctl is-enabled dealercenter-workflow-worker-docker` →
`enabled`.

- [ ] **Step 4: Confirm steady-state over a realistic window**

Observe `docker compose logs` and the Invoices/Workflow Runs dashboard
over several hours of real traffic.
Expected: failure-category mix matches what the host-native worker
already produced for the same traffic shape.

- [ ] **Step 5: Commit**

Nothing to commit — a deployment-state change, recorded in this
checklist.

---

## Closing Checks

- Confirm the other three services' systemd units, deploy steps, and
  `shared/` symlink usage are byte-for-byte unchanged by this plan.
- Confirm `docker-compose.yml` has no hardcoded path that would break if
  a second org's service block is added later.
- The `session_lock.py` `LOCK_KEY` scoping gap noted in the design is
  **not** a task in this plan — it's a prerequisite for a second
  DealerCenter-automating org, out of scope until that org is actually
  being onboarded.
