# Browser Automation Containerization Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move `dealercenter-workflow-worker` — the only DealerCenterAgent
service that drives a browser — from a host-native systemd process into
a Docker container, with zero change to its behavior, and prove it stable
under manual, real-invoice verification before cutover.

**Architecture:** One Dockerfile built from the official, version-pinned
Playwright image; one Docker Compose service (non-Swarm resource syntax);
one systemd unit wrapping `docker compose up` so existing ops tooling
(`systemctl`, `journalctl`) keeps working. The container reuses
`network_mode: host` so `redis://localhost:6379/0` and the existing
`DATABASE_URL` work completely unchanged — zero application code changes
anywhere in this plan.

**Tech Stack:** Docker CE, Docker Compose (v2, non-Swarm), the official
`mcr.microsoft.com/playwright/python` image, systemd, the existing
DealerCenterAgent Python/FastAPI/RQ/Postgres/Redis stack unchanged.

**Spec:** `docs/superpowers/specs/2026-12-22-browser-automation-containerization-design.md`

## Global Constraints

- VM: 2 vCPUs, 7.7 GB RAM, 30 GB disk (24 GB free), Ubuntu 24.04
  ("noble"). Docker is not installed yet.
- Image tag must match the pinned `playwright==1.55.0`
  (`backend/requirements.txt`) exactly:
  `mcr.microsoft.com/playwright/python:v1.55.0-noble`.
- `mem_limit: 1536m`, `mem_reservation: 512m`, **no `cpus` cap** — per
  the spec's explicit reasoning (don't throttle the one workload this VM
  already runs reliably, uncapped, before there's a second container to
  protect it from).
- Non-Swarm Compose resource syntax only (`mem_limit`/`mem_reservation`,
  not `deploy.resources`, which is silently ignored outside Swarm mode).
- `--init` (tini as PID 1, zombie-reaping) and `--ipc=host` (Chromium's
  shared-memory needs) are required container flags, confirmed via the
  spec's own research — not optional hardening.
- `network_mode: host` is required — it is what makes `localhost`-based
  Redis/DB config work inside the container with zero code changes.
- The other three DealerCenterAgent services
  (`dealercenter-web`, `dealercenter-ingestion-worker`,
  `dealercenter-scheduler-tick`) are never touched by this plan.
- The new container's volume MUST be seeded from
  `/opt/dealercenter-agent/shared/.auth_state.json` before first run —
  starting empty reintroduces the exact MFA-churn failure this session
  spent most of its time fixing.
- `invoice_pdfs` is bind-mounted **read-only** — the container only ever
  reads a PDF to upload it, never writes one.
- No application code changes anywhere in this plan. If a task's
  verification step reveals a code change is needed, stop and flag it —
  don't silently patch code inside an infra plan.
- Nothing in this plan builds the first Flowhub org service — the
  Dockerfile/Compose structure this plan produces must be extendable by
  "add a service block" later, but adding that block is out of scope
  here.

## Review Focus

- **Health-check false positive**: the existing deploy.sh health check
  (`curl http://127.0.0.1:8000/theme.css`) is for the web service, which
  isn't moving. A naive port into this plan would check nothing real for
  a worker container — Task 7 defines what "the container is actually
  processing" means instead of "the process is alive."
- **Cutover window where no worker is running at all**: stopping the
  host-native service and starting the container are two separate
  commands — if the container fails to start, queued jobs sit
  unprocessed with no worker running. Task 8's rollback step must be
  fast and already rehearsed, not improvised at cutover time.
- **Volume seeding ordering**: if the Compose service's first `docker
  compose up` happens before the `.auth_state.json` copy, the container
  could start, see an empty/missing file, and either crash or (worse)
  silently proceed to a fresh-login path — Task 5 orders this explicitly
  before Task 7's first container start.
- **Read-only mount permission mismatch**: the official Playwright image
  runs as non-root (`pwuser`); the host's `invoice_pdfs` directory is
  owned by the `dealercenter` user. A read-only bind mount can still 403
  under mismatched UID/GID even though both are "the app's own files" —
  Task 4's verification step explicitly checks a real read, not just
  that the mount succeeded.
- **Silent log growth at 500 invoices/day**: without the `json-file`
  `max-size`/`max-file` options actually taking effect, this is a
  24 GB-free disk that fills over weeks, not days — Task 4's
  verification step confirms rotation is configured, not just declared.

---

### Task 1: Install Docker on the VM

**Files:**
- None (host package installation only).

**Interfaces:**
- Produces: a working `docker` CLI and daemon on the VM, available to
  every later task.

- [ ] **Step 1: Install Docker CE via the distro's `apt` package** (not
  the convenience script — simpler unattended-upgrade behavior on
  Ubuntu, per the spec's "what's left to the builder" note)

Run (on the VM, via SSH, with sudo): the standard Ubuntu 24.04 Docker CE
`apt` install sequence (add Docker's official `apt` repository and GPG
key, `apt install docker-ce docker-ce-cli containerd.io docker-compose-plugin`).

- [ ] **Step 2: Verify the daemon is running and Compose v2 is available**

Run: `sudo systemctl is-active docker && docker compose version`
Expected: `active`, and a Compose version string (v2.x — `docker compose`,
not the standalone `docker-compose` v1 binary).

- [ ] **Step 3: Verify the current `dealercenter` service user can run
  Docker without sudo** (needed so later systemd units and manual
  verification don't require root for every `docker` command)

Run: `sudo usermod -aG docker dealercenter && newgrp docker` (or a fresh
login), then as that user: `docker ps`
Expected: an empty container list, no permission error.

- [ ] **Step 4: Commit**

Nothing to commit — this is a host-level package install, not a
repository change. Note the install in the plan's own ledger instead
(no code artifact exists for this task).

---

### Task 2: Write the Dockerfile

**Files:**
- Create: `backend/Dockerfile`
- Create: `backend/.dockerignore`

**Interfaces:**
- Consumes: `backend/requirements.txt` (pinned `playwright==1.55.0`),
  `backend/scripts/run_workflow_worker.py` (the entrypoint).
- Produces: a buildable image tagged `dealercenter-workflow-worker:latest`,
  consumed by Task 3's build and Task 4's Compose service.

- [ ] **Step 1: Write `backend/.dockerignore`**

Exclude at minimum: `venv/`, `__pycache__/`, `*.pyc`, `tests/`,
`.pytest_cache/`, `.git/` (if the build context is the repo root — scope
the build context to `backend/` instead, matching deploy.sh's own rsync
exclude list for what's already known to be safe to exclude).

- [ ] **Step 2: Write `backend/Dockerfile`**

```dockerfile
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble AS base
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
USER pwuser
ENTRYPOINT ["python", "scripts/run_workflow_worker.py"]
```

(Image tag, WORKDIR, and ENTRYPOINT are pinned by the spec; nothing else
about layer ordering or `pip` flags is prescribed — write it idiomatically.)

- [ ] **Step 3: Commit**

```bash
cd backend
git add Dockerfile .dockerignore
git commit -m "add Dockerfile for the workflow-run worker"
```

---

### Task 3: Build the image and smoke-test it

**Files:**
- None (verification only — no new files).

**Interfaces:**
- Consumes: Task 2's `backend/Dockerfile`.
- Produces: a confirmed-working `dealercenter-workflow-worker:latest`
  image, consumed by Task 4.

- [ ] **Step 1: Build the image on the VM**

Run (from `backend/` on the VM, after rsync-ing the current release's
code there the same way deploy.sh already does):
`docker build -t dealercenter-workflow-worker:latest .`
Expected: build completes with no errors; final layer is `USER pwuser`.

- [ ] **Step 2: Smoke-test that Chromium actually launches inside the
  container** (confirms the image has everything `PlaywrightDriver`
  needs, before wiring up Redis/queues at all)

Run: `docker run --rm --init --ipc=host dealercenter-workflow-worker:latest python -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(headless=True, args=['--no-sandbox']); print('launched:', b.version); b.close(); p.stop()"`
Expected: prints `launched: <chromium version string>`, exits 0 — no
crash, no `/dev/shm` OOM.

- [ ] **Step 3: Verify the image's Playwright version matches the pinned
  package exactly** (mismatched driver/browser versions are a known,
  subtle Playwright failure mode per the spec's own constraint)

Run: `docker run --rm dealercenter-workflow-worker:latest python -c "import playwright; print(playwright.__version__)"`
Expected: `1.55.0`.

- [ ] **Step 4: Commit**

Nothing new to commit — this task only verifies Task 2's artifact. If
Step 2 or 3 fails, fix the Dockerfile (back in Task 2) and re-run this
task before proceeding; don't carry a broken image forward.

---

### Task 4: Write the Compose service

**Files:**
- Create: `backend/docker-compose.yml`

**Interfaces:**
- Consumes: Task 3's verified `dealercenter-workflow-worker:latest`
  image; the existing `/opt/dealercenter-agent/shared/invoice_pdfs`
  directory (read-only mount); a new named volume
  `dealercenter_workflow_shared`.
- Produces: a `docker compose up`-able service, consumed by Task 6's
  systemd unit and Task 7's verification phase.

- [ ] **Step 1: Write `backend/docker-compose.yml`**

```yaml
services:
  dealercenter-workflow-worker:
    image: dealercenter-workflow-worker:latest
    container_name: dealercenter-workflow-worker
    init: true
    ipc: host
    network_mode: host
    restart: unless-stopped
    mem_limit: 1536m
    mem_reservation: 512m
    volumes:
      - dealercenter_workflow_shared:/app/shared
      - /opt/dealercenter-agent/shared/invoice_pdfs:/app/invoice_pdfs:ro
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "5"

volumes:
  dealercenter_workflow_shared:
```

(Exact values for `mem_limit`/`mem_reservation`/`max-size`/`max-file` are
pinned by the spec — don't retune them in this task.)

- [ ] **Step 2: Verify the mounted `invoice_pdfs` path is actually
  readable as the container's non-root user** (Review Focus: UID/GID
  mismatch between the image's `pwuser` and the host's `dealercenter`
  owner can 403 a read-only mount even when `docker compose config`
  shows no error)

Run: `docker compose -f backend/docker-compose.yml run --rm dealercenter-workflow-worker python -c "import os; print(os.listdir('/app/invoice_pdfs')[:3])"`
Expected: prints a list of filenames (or `[]` if currently empty) — no
`PermissionError`. If it 403s, fix via matching UID/GID (`--user` in the
Dockerfile or compose service, aligned to the host `dealercenter` user's
UID) before proceeding — this is a configuration fix within this task,
not a deferred issue.

- [ ] **Step 3: Verify log rotation options actually apply** (Review
  Focus: a declared-but-inert logging config is indistinguishable from
  no config until checked)

Run: `docker inspect dealercenter-workflow-worker --format '{{json .HostConfig.LogConfig}}'` (after a `docker compose up -d` / `down`)
Expected: JSON showing `"Type":"json-file"` and
`"Config":{"max-file":"5","max-size":"20m"}`.

- [ ] **Step 4: Commit**

```bash
cd backend
git add docker-compose.yml
git commit -m "add docker-compose service for the workflow-run worker"
```

---

### Task 5: Seed the volume from existing session state

**Files:**
- None (one-time data migration on the VM — no repository files).

**Interfaces:**
- Consumes: `/opt/dealercenter-agent/shared/.auth_state.json` (the
  existing, live session state).
- Produces: the `dealercenter_workflow_shared` volume populated with
  `.auth_state.json` at `/app/shared/.auth_state.json`, consumed by
  every later task that starts this container.

- [ ] **Step 1: Copy the existing session file into the new volume**
  (MUST happen before the container's first real run — Review Focus:
  seeding order)

Run: `docker run --rm -v dealercenter_workflow_shared:/app/shared -v /opt/dealercenter-agent/shared:/host-shared:ro alpine cp /host-shared/.auth_state.json /app/shared/.auth_state.json`

- [ ] **Step 2: Verify the file landed with the right content**

Run: `docker run --rm -v dealercenter_workflow_shared:/app/shared alpine cat /app/shared/.auth_state.json | head -c 200`
Expected: recognizable JSON (`{"cookies":...` or similar), not empty,
not an error.

- [ ] **Step 3: Commit**

Nothing to commit — this is VM-local data state, not a repository
change.

---

### Task 6: Write the systemd unit

**Files:**
- Create: `deploy/systemd/dealercenter-workflow-worker-docker.service`
  (alongside the existing four `deploy/systemd/dealercenter-*.service`
  files)

**Interfaces:**
- Consumes: Task 4's `backend/docker-compose.yml`.
- Produces: a `systemctl`-managed unit, consumed by Task 7's
  verification and Task 8's cutover.

- [ ] **Step 1: Write the systemd unit file**

`ExecStart=/usr/bin/docker compose -f /opt/dealercenter-agent/current/backend/docker-compose.yml up`,
`ExecStop=/usr/bin/docker compose -f /opt/dealercenter-agent/current/backend/docker-compose.yml down`,
`WorkingDirectory=/opt/dealercenter-agent/current/backend`,
`Restart=on-failure`, naming convention matching the existing four units
(exact unit filename and user/group left to the builder — follow
whatever the other four do).

- [ ] **Step 2: Install and enable it (not started yet)**

Run: `sudo cp deploy/systemd/dealercenter-workflow-worker-docker.service /etc/systemd/system/ && sudo systemctl daemon-reload`
Expected: no errors; `systemctl status dealercenter-workflow-worker-docker`
shows `inactive (dead)`, not `not-found`.

- [ ] **Step 3: Commit**

```bash
git add deploy/systemd/dealercenter-workflow-worker-docker.service
git commit -m "add systemd unit for the containerized workflow worker"
```

---

### Task 7: Manual verification phase (no cutover yet)

**Files:**
- None (operational verification only).

**Interfaces:**
- Consumes: everything from Tasks 1-6.
- Produces: a confirmed-safe container, the precondition for Task 8's
  cutover.

- [ ] **Step 1: Stop the host-native worker, start the container** (never
  both at once — Global Constraints: avoids two workers colliding on the
  same DealerCenter session lock)

Run: `sudo systemctl stop dealercenter-workflow-worker && sudo systemctl start dealercenter-workflow-worker-docker`
Expected: host-native service `inactive`; new unit `active (running)`;
`docker compose ps` shows the container `Up`.

- [ ] **Step 2: Confirm the container is actually draining the real
  `workflow_run` queue** (Review Focus: a running container process is
  not proof it's doing anything — this is the real health-check, not a
  port check)

Run: enqueue or wait for one real invoice; watch
`docker compose logs -f dealercenter-workflow-worker`
Expected: log lines showing the job picked up and
`LoginTool`/`SearchInvoiceTool`/`CostAddTool`/`FileUploadTool` running,
matching the exact log shape the host-native worker already produces.

- [ ] **Step 3: Run the full pipeline against a real invoice and confirm
  identical behavior to host-native** (the manual verification you asked
  for — same read-only/dry-run pattern used throughout this session:
  confirm login reuses the seeded session, search/cost-add/file-upload
  all succeed or fail exactly as they would have host-native)

Expected: the invoice reaches the same terminal state (`PROCESSED` /
`PROCESSED_BUT_NEED_TO_VALIDATE` / a correctly-attributed failure) it
would have under the host-native worker — no new failure category
introduced by containerization itself.

- [ ] **Step 4: Confirm resource behavior under one real job** (sanity
  check against the spec's generous-on-purpose limits, not a tuning
  exercise)

Run: `docker stats dealercenter-workflow-worker --no-stream` during a
real job
Expected: memory usage well under the 1536m `mem_limit` — if it's
anywhere close, stop and flag it before proceeding to Task 8, don't
assume the number was right.

- [ ] **Step 5: Commit**

Nothing to commit — this task is pure verification. If every step
passes, proceed to Task 8. If any step fails, stop, roll back
(`systemctl stop dealercenter-workflow-worker-docker && systemctl start
dealercenter-workflow-worker`), and fix the specific failing piece before
re-attempting this task.

---

### Task 8: Cutover

**Files:**
- None (service-state change only).

**Interfaces:**
- Consumes: Task 7's passed verification.
- Produces: the container as the permanent, production worker.

- [ ] **Step 1: Disable (not delete) the old host-native service** —
  explicit rollback path per the design

Run: `sudo systemctl disable dealercenter-workflow-worker`
Expected: unit is disabled but still installed; `systemctl start
dealercenter-workflow-worker` would still work manually if needed.

- [ ] **Step 2: Enable the Docker-based unit to survive reboots**

Run: `sudo systemctl enable dealercenter-workflow-worker-docker`
Expected: enabled; confirm with `systemctl is-enabled
dealercenter-workflow-worker-docker` → `enabled`.

- [ ] **Step 3: Confirm steady-state over a realistic window** (not a
  single job — the actual daily volume this design is sized for)

Observe `docker compose logs` and the Invoices/Workflow Runs dashboard
over several hours of real traffic.
Expected: failure-category mix matches what the host-native worker
already produced for the same traffic shape — no new containerization-
specific failure category appears.

- [ ] **Step 4: Commit**

Nothing to commit — this is a deployment-state change, recorded in this
checklist, not a code change.

---

### Task 9: Update the deploy flow for this one service

**Files:**
- Modify: `deploy/deploy.sh`

**Interfaces:**
- Consumes: Task 4's `docker-compose.yml`, Task 6's systemd unit name.
- Produces: a deploy flow where a new release rebuilds and restarts the
  container for this one service, while the other three services'
  restart step is completely unchanged.

- [ ] **Step 1: Split the "restart services" step in `deploy/deploy.sh`**

The existing step restarts all four services identically
(`sudo systemctl restart $SERVICES`). Change only this one service's
restart to: `docker compose -f "$RELEASE_DIR/backend/docker-compose.yml"
build && sudo systemctl restart dealercenter-workflow-worker-docker`,
leaving the other three services' restart command untouched.

- [ ] **Step 2: Verify a full deploy dry-run rebuilds the image and
  restarts only the container, not a mix-up of both paths**

Run the deploy script against a release that has no code changes (a
no-op content-wise) and confirm: the three host-native services restart
via `systemctl restart` exactly as before; the worker's container is
rebuilt and restarted via `docker compose`; the health check step (left
as-is, since it checks the web service) still passes.
Expected: deploy completes; `docker compose ps` shows a freshly-started
container (new `CONTAINER ID` / recent `STATUS`); the other three
services' PIDs are the ones that changed, not the container.

- [ ] **Step 3: Commit**

```bash
git add <the modified deploy script>
git commit -m "route the workflow-worker's deploy step through docker compose"
```

---

## Closing Checks

- Confirm the other three services' systemd units, deploy steps, and
  `shared/` symlink usage are byte-for-byte unchanged by this plan —
  diff them against their pre-plan state if there's any doubt.
- Confirm `docker-compose.yml` has no hardcoded path that would break if
  a second org's service block is added later (the design's explicit
  requirement that this structure extend without rework) — paths should
  be relative to the compose file or parameterized, not assuming this is
  the only service in the file forever.
- The `session_lock.py` `LOCK_KEY` scoping gap noted in the design is
  **not** a task in this plan — it's a prerequisite for a second
  DealerCenter-automating org, out of scope until that org is actually
  being onboarded.
