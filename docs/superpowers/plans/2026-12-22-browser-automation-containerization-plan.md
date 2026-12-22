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

**Revision note:** this plan was externally reviewed after its first
draft. That review found four blocking bugs and three high-risk gaps,
all confirmed against the actual code before being folded in here (not
taken on faith) — see each task's steps for exactly what changed and why.
The most consequential finding: `.auth_state.json`'s real location is
governed by `PROJECT_ROOT = Path(__file__).resolve().parents[3]` in
`backend/dealercenter_agent/web/runner.py` (three directories above
`backend/`, i.e. the release root) — **not** the CWD-relative
`BrowserConfig.auth_state_path` field, which this plan's first draft
wrongly treated as authoritative. That one correction reshapes the
container's whole directory layout (Task 2) and therefore several other
tasks' exact paths.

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
- `stop_grace_period: 310s` — confirmed required: RQ's `Worker.request_stop`
  (inherited by `SimpleWorker`) already waits for an in-progress job to
  finish on the first SIGTERM rather than killing it
  (`venv/lib/python3.13/site-packages/rq/worker.py`), but Docker's
  default 10s grace period would still SIGKILL the process before that
  job finishes. `PIPELINE_HARD_TIMEOUT_SECONDS = 300`
  (`backend/dealercenter_agent/workflow/jobs.py:68`) is this codebase's
  own already-justified ceiling for one job's runtime — 310s gives RQ's
  graceful path strictly more room than the pipeline's own hard deadline
  ever needs, never less.
- Non-Swarm Compose resource syntax only (`mem_limit`/`mem_reservation`,
  not `deploy.resources`, which is silently ignored outside Swarm mode).
- `--init` (tini as PID 1, zombie-reaping) and `--ipc=host` (Chromium's
  shared-memory needs) are required container flags.
- `network_mode: host` is required — it is what makes `localhost`-based
  Redis/DB config work inside the container with zero code changes.
- **Directory layout must mirror the host's `<release_root>/backend/`
  shape inside the container** — code lives at `/app/backend`, with
  `/app` itself playing the role of `PROJECT_ROOT` (see Task 2). This is
  not a style choice; it's what makes `.auth_state.json` resolve to the
  same place the existing code already expects, unmodified.
- The other three DealerCenterAgent services
  (`dealercenter-web`, `dealercenter-ingestion-worker`,
  `dealercenter-scheduler-tick`) are never touched by this plan.
- The new container's volume MUST be seeded from
  `/opt/dealercenter-agent/shared/.auth_state.json` before first run —
  starting empty reintroduces the exact MFA-churn failure this session
  spent most of its time fixing.
- `invoice_pdfs` is bind-mounted **read-only**, at
  `/app/backend/invoice_pdfs` — matching `dealercenter-ingestion-worker`
  and `dealercenter-workflow-worker`'s shared `WorkingDirectory=.../backend`
  convention, since `StorageConfig.storage_local_path` is a bare relative
  path (`./invoice_pdfs`) resolved against the process's CWD, not an
  absolute one. Confirmed via both systemd units
  (`deploy/systemd/dealercenter-ingestion-worker.service`,
  `deploy/systemd/dealercenter-workflow-worker.service`) sharing the same
  `WorkingDirectory`.
- Images are tagged per release (`dealercenter-workflow-worker:<release
  timestamp>`), never built or run as a single mutable `:latest` — see
  Task 9. Old images are pruned the same way old release directories
  already are, given the 24 GB-free disk budget.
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
  isn't moving. Task 7 defines what "the container is actually
  processing" means instead of "the process is alive."
- **Cutover window where no worker is running at all**: stopping the
  host-native service and starting the container are two separate
  commands — Task 8's rollback step must be fast and already rehearsed,
  not improvised at cutover time.
- **Volume seeding ordering and naming**: Task 5 must write to the exact
  same volume the Compose service actually mounts — Compose prefixes
  volume names with the project name by default, so an unpinned volume
  name in `docker-compose.yml` and a manually-run `docker volume`
  command in Task 5 can silently refer to two different volumes, leaving
  the real one empty. Task 4 pins the volume's literal name explicitly;
  Task 5 is ordered strictly before any container start.
- **Smoke-test commands accidentally starting a real worker**: with an
  exec-form `ENTRYPOINT`, `docker run image python -c "..."` does not
  override the entrypoint — it appends as arguments to
  `run_workflow_worker.py`, which would start a real worker against the
  live queue, on host networking, before seeding has happened. Every ad
  hoc verification command in Tasks 3-4 that isn't meant to start the
  real worker uses `--entrypoint` explicitly.
- **Non-root permission mismatch on the seeded session file**: the
  official image runs as `pwuser`, not root; a freshly-created Docker
  volume's mount point is root-owned by default, and files seeded into
  it via a throwaway root container inherit that. Task 5 confirms
  `pwuser`'s actual UID and chowns the seeded files to match, then
  verifies a real read **and** write as that exact user — not just that
  the copy command exited zero.

---

### Task 1: Install Docker on the VM

**Files:**
- None (host package installation only).

**Interfaces:**
- Produces: a working `docker` CLI and daemon on the VM, available to
  every later task.

- [ ] **Step 1: Install Docker CE via the distro's `apt` package** (not
  the convenience script — simpler unattended-upgrade behavior on
  Ubuntu)

Run (on the VM, via SSH, with sudo): the standard Ubuntu 24.04 Docker CE
`apt` install sequence (add Docker's official `apt` repository and GPG
key, `apt install docker-ce docker-ce-cli containerd.io docker-compose-plugin`).

- [ ] **Step 2: Verify the daemon is running and Compose v2 is available**

Run: `sudo systemctl is-active docker && docker compose version`
Expected: `active`, and a Compose version string (v2.x — `docker compose`,
not the standalone `docker-compose` v1 binary).

- [ ] **Step 3: Verify the current `dealercenter` service user can run
  Docker without sudo**

Run: `sudo usermod -aG docker dealercenter && newgrp docker` (or a fresh
login), then as that user: `docker ps`
Expected: an empty container list, no permission error.

- [ ] **Step 4: Commit**

Nothing to commit — this is a host-level package install, not a
repository change.

---

### Task 2: Write the Dockerfile

**Files:**
- Create: `backend/Dockerfile`
- Create: `backend/.dockerignore`

**Interfaces:**
- Consumes: `backend/requirements.txt` (pinned `playwright==1.55.0`),
  `backend/scripts/run_workflow_worker.py` (the entrypoint).
- Produces: a buildable image tagged `dealercenter-workflow-worker:build`
  (re-tagged per-release in Task 9), with this exact directory shape,
  consumed by every later task:
  - `/app/backend/` — the application code (image-owned, rebuilt every
    deploy)
  - `/app/.auth_state.json`, `/app/.env` — symlinks into `/app/state/`
    (volume-owned, persists across deploys)
  - `/app/state/` — the mount point for the named volume holding the
    real session/env files

**Why this layout, not a flatter one** (the actual bug the external
review caught): `runner.py` resolves `.auth_state.json` via
`Path(__file__).resolve().parents[3]` — three directories above
`backend/`, i.e. whatever directory is `backend/`'s *parent* on the
host. A container that `COPY`s code straight into `/app` and mounts a
volume at `/app/shared` gets this wrong on both counts: the parents[3]
math lands outside `/app` entirely, and even if it didn't, mounting a
volume directly at `/app` would silently absorb the code `COPY`ed there
into the volume on first run, permanently shadowing every future image
rebuild. Nesting code under `/app/backend` and using symlinks for the
two state files are what make the existing, unmodified
`parents[3]`-based resolution land exactly on the volume, without
ever letting the volume own the code path.

- [ ] **Step 1: Write `backend/.dockerignore`**

Exclude at minimum: `venv/`, `__pycache__/`, `*.pyc`, `tests/`,
`.pytest_cache/`, `.git/`, and **`.env*`** — the last one specifically so
no secret ever gets baked into an image layer via `COPY`, regardless of
whether a stray `.env` file exists in the build context.

- [ ] **Step 2: Write `backend/Dockerfile`**

```dockerfile
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble AS base
WORKDIR /app
COPY requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY . backend/
RUN mkdir -p /app/state \
    && ln -s /app/state/.auth_state.json /app/.auth_state.json \
    && ln -s /app/state/.env /app/.env \
    && chown -R pwuser:pwuser /app
WORKDIR /app/backend
USER pwuser
ENTRYPOINT ["python", "scripts/run_workflow_worker.py"]
```

(`ln -s` targets a file that doesn't exist yet inside the image — that's
fine; a symlink just needs to exist as a directory entry, it doesn't
need to resolve until the volume is actually mounted at runtime.)

- [ ] **Step 3: Confirm `pwuser`'s UID/GID** (needed exactly as written,
  not guessed, by Task 5's seeding step)

Run: `docker build -t dealercenter-workflow-worker:build -f backend/Dockerfile backend && docker run --rm dealercenter-workflow-worker:build id pwuser`
Expected: prints `uid=N(pwuser) gid=M(pwuser) ...` — record the exact
`N`/`M` for Task 5.

- [ ] **Step 4: Commit**

```bash
cd backend
git add Dockerfile .dockerignore
git commit -m "add Dockerfile for the workflow-run worker"
```

---

### Task 3: Smoke-test the image

**Files:**
- None (verification only — no new files).

**Interfaces:**
- Consumes: Task 2's `dealercenter-workflow-worker:build` image.
- Produces: a confirmed-working image, consumed by Task 4.

- [ ] **Step 1: Confirm Chromium actually launches inside the container**
  — **using `--entrypoint` explicitly**, not a bare command (Review
  Focus: the exec-form `ENTRYPOINT` would otherwise append this as
  arguments to `run_workflow_worker.py` and start a real worker)

Run: `docker run --rm --init --ipc=host --entrypoint python dealercenter-workflow-worker:build -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(headless=True, args=['--no-sandbox']); print('launched:', b.version); b.close(); p.stop()"`
Expected: prints `launched: <chromium version string>`, exits 0.

- [ ] **Step 2: Verify the image's Playwright version matches the pinned
  package exactly**

Run: `docker run --rm --entrypoint python dealercenter-workflow-worker:build -c "import playwright; print(playwright.__version__)"`
Expected: `1.55.0`.

- [ ] **Step 3: Verify the symlink structure resolves correctly once a
  volume is actually present** (confirms Task 2's directory-layout fix
  before anything depends on it)

Run: `docker run --rm -v /tmp/smoke-test-state:/app/state --entrypoint python dealercenter-workflow-worker:build -c "import pathlib; open('/app/state/.auth_state.json','w').write('{}'); print(pathlib.Path('/app/.auth_state.json').read_text())"`
Expected: prints `{}` — proves the symlink at `/app/.auth_state.json`
correctly resolves through to the mounted volume, exactly as
`runner.py`'s `parents[3]` resolution will see it. Clean up
`/tmp/smoke-test-state` afterward.

- [ ] **Step 4: Commit**

Nothing new to commit — this task only verifies Task 2's artifact. If
any step fails, fix the Dockerfile and re-run this task before
proceeding.

---

### Task 4: Write the Compose service

**Files:**
- Create: `backend/docker-compose.yml`

**Interfaces:**
- Consumes: Task 2's image; the existing
  `/opt/dealercenter-agent/current/backend/invoice_pdfs` directory
  (read-only mount); a new named volume `dealercenter_workflow_shared`.
- Produces: a `docker compose up`-able service, consumed by Task 6's
  systemd unit and Task 7's verification phase. **Does not start a real
  container as part of this task** — see Step 3.

- [ ] **Step 1: Write `backend/docker-compose.yml`**

```yaml
services:
  dealercenter-workflow-worker:
    image: dealercenter-workflow-worker:${IMAGE_TAG:-build}
    container_name: dealercenter-workflow-worker
    init: true
    ipc: host
    network_mode: host
    restart: unless-stopped
    stop_grace_period: 310s
    mem_limit: 1536m
    mem_reservation: 512m
    env_file:
      - /opt/dealercenter-agent/shared/.env
    volumes:
      - dealercenter_workflow_shared:/app/state
      - /opt/dealercenter-agent/current/backend/invoice_pdfs:/app/backend/invoice_pdfs:ro
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "5"

volumes:
  dealercenter_workflow_shared:
    name: dealercenter_workflow_shared
```

**What changed from a naive first draft, and why, per the external
review:**
- `name: dealercenter_workflow_shared` under the volume definition —
  without it, Compose silently prefixes the volume with the project name
  (e.g. `backend_dealercenter_workflow_shared`), so Task 5's manually-run
  `docker volume`/seed commands and this service's actual mount would
  refer to two *different* volumes. The literal name must be pinned.
- `env_file` pointing at the existing shared `.env` supplies
  `DATABASE_URL`/`REDIS_URL`/credentials as real process environment
  variables before the entrypoint even runs — the first draft had no
  environment source configured at all, which would have crashed the
  container immediately on every config access.
- `invoice_pdfs` mounts at `/app/backend/invoice_pdfs`, matching the
  WORKDIR the process actually runs from (see Task 2) — not `/app/invoice_pdfs`,
  which doesn't match where `StorageConfig.storage_local_path`'s relative
  path actually resolves.
- `stop_grace_period: 310s` — see Global Constraints.
- `image:` uses a `${IMAGE_TAG:-build}` variable rather than a hardcoded
  tag, so Task 9 can parameterize it per release without rewriting this
  file.

- [ ] **Step 2: Validate the Compose file statically, without starting
  anything** (Review Focus: a premature `docker compose up` here would
  start a real worker, on host networking, against the live queue,
  before Task 5 has seeded the session — don't)

Run: `docker compose -f backend/docker-compose.yml config`
Expected: prints the fully-resolved config with no errors — confirms
YAML/interpolation correctness without starting a container.

- [ ] **Step 3: Confirm the read-only `invoice_pdfs` mount is actually
  readable as `pwuser`** (Review Focus: UID/GID mismatch can 403 a
  mount even when `config` shows no error) — this is the one command in
  this task that does start a (short-lived, `--rm`) container, but it
  runs the real entrypoint's *image* with an overridden command, not
  `docker compose up`, so it never touches the live queue

Run: `docker run --rm --entrypoint python -v /opt/dealercenter-agent/current/backend/invoice_pdfs:/app/backend/invoice_pdfs:ro -w /app/backend dealercenter-workflow-worker:${IMAGE_TAG:-build} -c "import os; print(os.listdir('invoice_pdfs')[:3])"`
Expected: prints a list of filenames (or `[]` if currently empty) — no
`PermissionError`. If it 403s, add a matching `--user <uid>:<gid>` (from
Task 2 Step 3's recorded values) to this service and recheck before
proceeding.

- [ ] **Step 4: Confirm log rotation options are set correctly** (static
  check, no container needed)

Run: `docker compose -f backend/docker-compose.yml config | grep -A3 logging`
Expected: shows `driver: json-file`, `max-size: "20m"`, `max-file: "5"`.
The *actual, applied* rotation gets its real-world confirmation in Task
7, once the container is legitimately running for the first time.

- [ ] **Step 5: Commit**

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
- Consumes: `/opt/dealercenter-agent/shared/.auth_state.json`,
  `/opt/dealercenter-agent/shared/.env` (the existing, live state); Task
  2 Step 3's recorded `pwuser` UID/GID.
- Produces: the `dealercenter_workflow_shared` volume populated with
  both files at the correct paths and ownership, consumed by every
  later task that starts this container.

**Must run strictly before Task 7's first real container start** (Review
Focus: seeding order) — and must target the **literal volume name**
`dealercenter_workflow_shared` that Task 4 pinned, not a
Compose-project-prefixed variant.

- [ ] **Step 1: Copy both existing state files into the volume**

Run: `docker run --rm -v dealercenter_workflow_shared:/app/state -v /opt/dealercenter-agent/shared:/host-shared:ro alpine sh -c "cp /host-shared/.auth_state.json /host-shared/.env /app/state/"`

- [ ] **Step 2: Chown the seeded files to `pwuser`'s exact UID/GID from
  Task 2 Step 3** (Review Focus: a freshly-created volume's mount point,
  and anything copied into it via a root container, is root-owned by
  default — `pwuser` cannot read, let alone later re-write, a
  root-owned `.auth_state.json`)

Run: `docker run --rm -v dealercenter_workflow_shared:/app/state alpine chown <uid>:<gid> /app/state/.auth_state.json /app/state/.env` (substituting the exact values recorded in Task 2 Step 3).

- [ ] **Step 3: Verify both a read and a write as the real container
  user** (not just that the copy/chown commands exited zero — Review
  Focus: prove the permission actually works, don't infer it)

Run: `docker run --rm -v dealercenter_workflow_shared:/app/state --entrypoint python dealercenter-workflow-worker:build -c "import pathlib; p = pathlib.Path('/app/state/.auth_state.json'); content = p.read_text(); p.write_text(content); print('read+write OK, length', len(content))"`
Expected: prints `read+write OK, length <N>` with no `PermissionError` —
confirms `pwuser` can both read the seeded session and persist an
updated one later, exactly as the real worker will need to.

- [ ] **Step 4: Commit**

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
`Restart=on-failure`, `TimeoutStopSec=320` (matching the Compose
service's own `stop_grace_period` plus a small margin, so systemd itself
doesn't SIGKILL the whole `docker compose` process tree before Docker's
own graceful stop has had its full window) — naming/user/group
otherwise matching the existing four units.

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
- Consumes: everything from Tasks 1-6, including Task 5's already-seeded
  volume.
- Produces: a confirmed-safe container, the precondition for Task 8's
  cutover.

- [ ] **Step 1: Stop the host-native worker, start the container** (never
  both at once)

Run: `sudo systemctl stop dealercenter-workflow-worker && sudo systemctl start dealercenter-workflow-worker-docker`
Expected: host-native service `inactive`; new unit `active (running)`;
`docker compose -f backend/docker-compose.yml ps` shows the container
`Up`.

- [ ] **Step 2: Confirm the seeded session was actually picked up, not a
  fresh login** (direct proof the Task 2/5 directory-layout fix works
  end to end, not just in isolation)

Watch `docker compose -f backend/docker-compose.yml logs -f
dealercenter-workflow-worker` through the next `LoginTool` run.
Expected: `reused_session: true` in the logged result — if it's `false`
here, stop: the seeding or the symlink path is wrong, and proceeding
would trigger the exact MFA-churn failure this design exists to avoid.

- [ ] **Step 3: Confirm the container is actually draining the real
  `workflow_run` queue** (the real health-check, not a port check)

Expected: log lines showing a real invoice's job picked up and
`LoginTool`/`SearchInvoiceTool`/`CostAddTool`/`FileUploadTool` running,
matching the exact log shape the host-native worker already produces.

- [ ] **Step 4: Run the full pipeline against a real invoice and confirm
  identical behavior to host-native**

Expected: the invoice reaches the same terminal state it would have
under the host-native worker — no new failure category introduced by
containerization itself.

- [ ] **Step 5: Confirm the read-only `invoice_pdfs` mount serves a real
  upload, not just a directory listing** (Task 4 Step 3 proved the mount
  is readable; this proves `FileUploadTool` can actually use it)

Expected: `FileUploadTool` succeeds reading the real PDF for whatever
invoice Step 4 processed — not `local_pdf_path does not exist`.

- [ ] **Step 6: Confirm a mid-job restart doesn't get killed early**
  (direct test of the `stop_grace_period` fix — Global Constraints)

While a real job is actively running (mid-`CostAddTool`, say), run:
`sudo systemctl restart dealercenter-workflow-worker-docker`
Expected: logs show the in-progress job completing (RQ's graceful
`request_stop` path) before the container actually stops — not an
abrupt kill mid-job. If it gets killed anyway, `stop_grace_period` or
the systemd unit's `TimeoutStopSec` is too short; fix and retest before
proceeding.

- [ ] **Step 7: Confirm log rotation is actually applied, not just
  configured** (Task 4 Step 4 only confirmed the declared config)

Run: `docker inspect dealercenter-workflow-worker --format '{{json .HostConfig.LogConfig}}'`
Expected: JSON showing `"Type":"json-file"` and
`"Config":{"max-file":"5","max-size":"20m"}`.

- [ ] **Step 8: Confirm resource behavior under one real job**

Run: `docker stats dealercenter-workflow-worker --no-stream` during a
real job.
Expected: memory usage well under the 1536m `mem_limit` — if it's
anywhere close, stop and flag it before proceeding to Task 8.

- [ ] **Step 9: Commit**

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

- [ ] **Step 1: Disable (not delete) the old host-native service**

Run: `sudo systemctl disable dealercenter-workflow-worker`
Expected: unit is disabled but still installed; `systemctl start
dealercenter-workflow-worker` would still work manually if needed.

- [ ] **Step 2: Enable the Docker-based unit to survive reboots**

Run: `sudo systemctl enable dealercenter-workflow-worker-docker`
Expected: `systemctl is-enabled dealercenter-workflow-worker-docker` →
`enabled`.

- [ ] **Step 3: Confirm steady-state over a realistic window**

Observe `docker compose logs` and the Invoices/Workflow Runs dashboard
over several hours of real traffic.
Expected: failure-category mix matches what the host-native worker
already produced for the same traffic shape.

- [ ] **Step 4: Commit**

Nothing to commit — this is a deployment-state change, recorded in this
checklist, not a code change.

---

### Task 9: Update the deploy flow for this one service

**Files:**
- Modify: `deploy/deploy.sh`

**Interfaces:**
- Consumes: Task 4's `docker-compose.yml`, Task 6's systemd unit name.
- Produces: a deploy flow where a new release builds a per-release
  image tag and restarts the container for this one service, while the
  other three services' restart step is completely unchanged.

**Why per-release tags, not `:latest`** (per the external review): a
single mutable tag means "roll back the code" requires a full rebuild
from the previous release's source — slower and riskier exactly when
you need a fast rollback. Tagging by release timestamp, matching the
existing `releases/<timestamp>/` directory convention this script
already uses, means rollback is just "point the systemd unit's
`IMAGE_TAG` at the previous tag and restart," and old images get pruned
the same way old release directories already are.

- [ ] **Step 1: Add an image build + tag step, keyed to the release
  directory's own timestamp**

In `deploy/deploy.sh`, alongside the existing venv-build step for this
service, add: `docker build -t "dealercenter-workflow-worker:$(basename "$RELEASE_DIR")" -f backend/Dockerfile backend`.

- [ ] **Step 2: Split the "restart services" step**

The existing step restarts all four services identically
(`sudo systemctl restart $SERVICES`). Change only this one service's
restart to: set `IMAGE_TAG=$(basename "$RELEASE_DIR")` in the
environment `docker compose -f "$RELEASE_DIR/backend/docker-compose.yml"
up` reads, then `sudo systemctl restart dealercenter-workflow-worker-docker` —
leaving the other three services' restart command untouched.

- [ ] **Step 3: Add image pruning alongside the existing release pruning**

Immediately after the existing "prune old releases, keep current +
previous" step, prune `dealercenter-workflow-worker` images the same
way: keep only the two images matching the current and previous
release's tags, remove the rest (`docker image prune` scoped to this
repository, or an explicit `docker rmi` of anything not matching either
kept tag).

- [ ] **Step 4: Verify a full deploy dry-run rebuilds the image, tags it
  correctly, and restarts only the container**

Run the deploy script against a release with no code changes.
Expected: deploy completes; a new image tagged with that release's
timestamp exists (`docker images | grep dealercenter-workflow-worker`);
`docker compose ps` shows a freshly-started container referencing that
exact tag; the other three services' PIDs are the ones that changed,
not the container; at most two `dealercenter-workflow-worker` images
remain afterward.

- [ ] **Step 5: Commit**

```bash
git add deploy/deploy.sh
git commit -m "route the workflow-worker's deploy step through docker compose, tagged per release"
```

---

## Closing Checks

- Confirm the other three services' systemd units, deploy steps, and
  `shared/` symlink usage are byte-for-byte unchanged by this plan.
- Confirm `docker-compose.yml` has no hardcoded path that would break if
  a second org's service block is added later — paths should be
  relative to the compose file or parameterized, not assuming this is
  the only service in the file forever.
- The `session_lock.py` `LOCK_KEY` scoping gap noted in the design is
  **not** a task in this plan — it's a prerequisite for a second
  DealerCenter-automating org, out of scope until that org is actually
  being onboarded.
