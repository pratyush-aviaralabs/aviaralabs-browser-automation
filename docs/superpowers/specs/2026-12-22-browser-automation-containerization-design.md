# Browser Automation Containerization — Design

## Intent and why

Aviara Labs is building Flowhub, an in-house alternative to Gumloop, on
the same Azure VM that already runs DealerCenterAgent. Flowhub will run
browser automation for 4-5 separate organizations, each logging into
different third-party apps with different credentials. Those sessions
must never leak into each other, and neither Flowhub nor DealerCenterAgent
may degrade the other's throughput or reliability.

This design covers only the containerization of browser-executing worker
processes — packaging the thing that drives Playwright/Chromium into an
isolated, resource-capped unit per organization, and proving the pattern
by migrating DealerCenterAgent's own browser worker into it first. It
does **not** cover Flowhub's workflow engine, webhook ingestion, or
org-onboarding UI — those are a separate, later design.

## Goals

- One Docker container per organization, each holding that org's own
  persistent session/credential state, isolated from every other org's
  container by default (separate filesystem, separate cgroup, separate
  volume — nothing shared to audit or wipe).
- DealerCenterAgent's existing browser-driving worker
  (`dealercenter-workflow-worker`) becomes the first container, proving
  the pattern end-to-end before any Flowhub org container is built.
- DealerCenterAgent's current behavior, performance, and operational
  model (systemd supervision, `journalctl`, the existing deploy/rollback
  flow for its other three services) are preserved untouched outside of
  the one service being migrated.
- Both DealerCenterAgent's load (~500 invoices/day) and Flowhub's
  (~2-3x that many runs/day across its orgs) run smoothly without
  either starving the other, on the current 2 vCPU / 7.7 GB VM.
- A repeatable pattern: adding the next org is "copy a Compose service
  block, point it at that org's credentials and queue," not bespoke work.

## Non-goals (explicitly out of scope for this design)

- Flowhub's webhook/API layer, its workflow definition format, or how
  organizations get onboarded — a separate design, by your instruction.
- Multi-VM or Kubernetes-style horizontal scaling. One VM, Docker only.
- A container registry / CI image-publishing pipeline. Images are built
  directly on the VM, same spirit as the current deploy.sh.
- Changing how DealerCenterAgent's other three services
  (`dealercenter-web`, `dealercenter-ingestion-worker`,
  `dealercenter-scheduler-tick`) run — none of them drive a browser, so
  none of them need to move into this containerization.

## Anti-goals

- A design that only "works" at 4-5 orgs today but requires a rewrite at
  10. The per-org container model scales by adding services, not by
  changing the model.
- Silent resource contention: if DealerCenterAgent's container is ever
  starved by a Flowhub org's container's CPU/memory use, or vice versa,
  that is a design defect, not an acceptable trade-off.
- Introducing swarm/orchestrator complexity (Compose `deploy:` blocks,
  which are silently ignored outside Swarm mode) that looks like it's
  enforcing limits but isn't.

## Constraints (confirmed against the real VM and codebase)

- **VM**: 2 vCPUs (AMD EPYC), 7.7 GB RAM (6.4 GB currently free), 30 GB
  disk (24 GB free), Ubuntu 24.04 ("noble"). Already running Postgres 16,
  Redis 7.0.15, and the three non-browser DealerCenterAgent services.
  Docker is not installed — clean slate.
- **Measured cost of one active browser session today**: 300-500+ MB RSS
  across Chromium's process cluster (main process, zygotes, GPU process,
  network utility, renderer), double-digit % CPU bursts on a 2-core box.
  This is the real number the resource limits below are built from, not
  a guess.
- **Playwright is pinned at `1.55.0`** (`backend/requirements.txt`) — the
  container image tag must match this exactly, per Playwright's own
  compatibility rule (mismatched browser binary vs. driver version is a
  known source of subtle failures).
- **Redis** (`redis://localhost:6379/0`) and **Postgres** are both
  reached via `localhost` today, configured purely through `.env`
  (`QueueConfig.redis_url`, `DBConfig.database_url`) — nothing hardcodes
  a host-network assumption, but nothing currently handles reaching
  `localhost` from inside an isolated container either.
- **Session persistence**: `BrowserConfig.auth_state_path` defaults to
  `./.auth_state.json`, relative to the process's working directory —
  today that's a symlink into `/opt/dealercenter-agent/shared/`, shared
  across releases. Each org's container needs its own equivalent, never
  shared with another org's.
- **No firewall service is active** (`ufw: inactive`) — perimeter control
  is presumably at the Azure NSG level, not host iptables. Containers
  need outbound internet (to reach DealerCenter.net, and whatever sites
  Flowhub orgs target) with no extra host-level firewall work implied by
  this design.
- RQ's worker (`scripts/run_workflow_worker.py`) uses `SimpleWorker`,
  which processes jobs in-process without forking per job — the only
  real forking happening is Playwright's own Chromium process tree, so
  zombie-reaping is specifically a Chromium concern, not an RQ one.

## Approaches considered

Covered in conversation; recorded here for the record:

1. **Ephemeral container per job.** Rejected — throws away session/cookie
   reuse, reintroducing the exact MFA-churn failure mode just fixed for
   DealerCenterAgent this session, for every org, on every run.
2. **Warm shared pool, wiped between jobs.** Rejected at this scale (4-5
   orgs) — solves a throughput problem that doesn't exist yet, in
   exchange for a harder, easier-to-get-subtly-wrong isolation guarantee
   (a wipe step that must be provably complete every time, forever).
3. **One persistent container per organization.** **Chosen.** Directly
   extends the session-persistence pattern already proven in
   DealerCenterAgent (`.auth_state.json`), gives the strongest and
   simplest isolation (separate container, separate volume, separate
   cgroup — nothing to share, nothing to wipe), and at 4-5 orgs costs
   nothing meaningful in idle resources, since the container's browser
   process only runs while actively processing a queued job.

## Decisions made

### Image: one Dockerfile, built from the official Playwright image

Base: `mcr.microsoft.com/playwright/python:v1.55.0-noble` — version-tag
matched to the pinned `playwright==1.55.0`, OS flavor matched to the
VM's own Ubuntu 24.04 ("noble") so no surprise library skew. This image
already bundles Chromium, its system dependencies, and a non-root
`pwuser` — it avoids the current deploy.sh's per-release
`playwright install chromium` step entirely, since the browser binary is
baked into the image at build time, not fetched on every deploy.

Multi-stage build:

```dockerfile
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble AS base
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
USER pwuser
ENTRYPOINT ["python", "scripts/run_workflow_worker.py"]
```

(Exact COPY scope and whether a `.dockerignore` is needed — e.g.
excluding `venv/`, `__pycache__/`, test directories — is left to the
builder; the existing deploy.sh's rsync exclude list is the reference.)

**Why bake the browser into the image rather than install at container
start**: identical to why Playwright recommends it — reproducible,
faster container start (no network fetch before a job can run), and one
less thing that can silently drift between the image and what's
actually running.

### Container runtime flags (per Playwright's own Docker guidance,
confirmed via current best-practice research — sources below)

- `--init` — supplies `tini` as PID 1 inside the container, which reaps
  the zombie Chromium sub-processes (zygote, GPU process, utility,
  renderer) that a long-running worker will otherwise accumulate over
  hundreds of jobs/day. This is a real, not theoretical, concern at 500
  invoices/day.
- `--ipc=host` — Chromium shares memory across its own process cluster;
  Docker's default `/dev/shm` cap (64 MB) is too small and is Playwright's
  own documented cause of in-container Chromium crashes under load. The
  current code already passes `--disable-dev-shm-usage` to Chromium
  (visible in `PlaywrightDriver`'s launch args) as a workaround — keep
  that, but add `--ipc=host` at the container level too, since the
  combination is what Playwright's own docs recommend for production
  containers, not disable-dev-shm-usage alone.
- `--network host` — the single biggest simplification this design
  leans on. With host networking, `redis://localhost:6379/0` and the
  existing `DATABASE_URL` work **completely unchanged** inside the
  container — no NAT, no `host.docker.internal` plumbing, no config
  changes to `QueueConfig`/`DBConfig` at all. The trade-off (no network
  namespace isolation between containers) is irrelevant here: the
  isolation requirement is about credentials/session data, not network
  traffic, and these are outbound-only worker processes with no
  listening port to protect.
- `--no-sandbox` on the Chromium launch — unchanged from today's
  behavior (the host already runs this way). Documented trade-off: this
  skips Chromium's OS-level sandboxing, acceptable for a tool that only
  ever points the browser at known, trusted first-party sites
  (DealerCenter.net, and whatever a given Flowhub org's target app is),
  never arbitrary/untrusted content. Flagged here as a conscious
  decision carried forward, not revisited in this design.

### Per-org state isolation

Each org's container gets its own named Docker volume (or bind mount,
mirroring the current `shared/` convention) holding:

- `.env` (that org's `DATABASE_URL` — see "Data model note" below —
  `REDIS_URL`, credentials/API keys)
- `.auth_state.json` (that org's Playwright session state)

Nothing is mounted read-write across more than one container. For
DealerCenterAgent's migration specifically, this volume replaces
`/opt/dealercenter-agent/shared/` for the one service being containerized
— the other three services keep using `shared/` exactly as they do today.

**A third path the container also needs, caught in builder review**:
`FileUploadTool` reads `local_pdf_path` off disk and uploads it —
that file is written by the host-native ingestion worker and web app
into `StorageConfig.storage_local_path` (default `./invoice_pdfs`),
neither of which is moving into a container. This isn't
credential/session data, so sharing it doesn't weaken the isolation
this design is actually protecting — bind-mount the existing
`invoice_pdfs` directory into DealerCenterAgent's container,
**read-only** (the container only ever reads a PDF to upload it; it
never writes one). A Flowhub org added later gets its own, separate
`storage_local_path`/volume for its own ingestion path — this only
needs stating, not solving, since that ingestion design is deferred.

**Data model note**: this design doesn't change *where* DealerCenterAgent's
data lives (same Postgres database, same Redis instance) — only *how the
worker process that touches a browser runs*. Whether Flowhub's orgs each
get their own schema/database or share infrastructure with separate
table scoping is a data-layer decision for the (explicitly deferred)
workflow/webhook design, not this one. This design only needs each org's
container to be handed the right `DATABASE_URL`/`REDIS_URL` via its own
`.env` — it doesn't need to know what's on the other end of those URLs.

### A second organization on the same target app (e.g. a second DealerCenter org)

Confirmed by checking the codebase, not assumed: this is the *cheapest*
kind of new org to add, because it needs no new Tool code at all — same
image, same `LoginTool`/`SearchInvoiceTool`/`CostAddTool` selectors, just
a new Compose service pointed at different config:

- **Container/session isolation**: already covered by the per-org
  container structure above — new service, its own `.env`, its own
  `.auth_state.json` volume. Nothing extra needed.
- **Database isolation**: already supported with zero new work.
  `DBConfig.database_schema` (`DATABASE_SCHEMA` env var,
  `backend/dealercenter_agent/db/engine.py`) already sets Postgres's
  `search_path` at the connection level — built for an unrelated reason
  (isolating this app's tables from a different app sharing the same
  Supabase project in dev), but it scopes *every* table this app
  touches (`Invoice`, `WorkflowRun`, `GmailMfaConnection`,
  `DealerCenterCredentials`, all of it), confirmed to cover both ORM
  queries and Alembic's reflection-based migrations, with zero model
  changes. Point the second org's container at its own schema (same
  Postgres instance is fine) and its rows are automatically,
  completely separate from the first org's.
- **Queue isolation**: each container's worker needs its own RQ queue
  name — parameterize the `workflow_run` queue name via env var so two
  orgs' jobs never cross-dequeue.
- **A real gap, found by checking, not assumed**: the cross-process
  session lock in `backend/dealercenter_agent/queue/session_lock.py`
  (`LOCK_KEY = "dealercenter_agent:active_dealercenter_session"`) is a
  single hardcoded Redis key, with no org scoping. It exists to stop
  two Playwright sessions from fighting over *one shared DealerCenter
  account* — confirmed live (2026-11-17) that two concurrent logins to
  the same account corrupted the shared session file. A second org on
  a *different* DealerCenter account has zero actual collision risk
  with the first, but as the code stands today, both containers would
  still serialize behind this one shared key, needlessly blocking each
  other's runs. **This is a small, real code change required before a
  second DealerCenter-automating org can run smoothly alongside the
  first** — scope `LOCK_KEY` per org (e.g. an env var such as
  `SESSION_LOCK_KEY`, defaulting to today's exact value so the existing
  single-org deployment is unaffected) — not an infra change, and not
  part of this design's containerization work, but a prerequisite to
  flag now so it isn't discovered the hard way when a second DealerCenter
  org actually shows up. No code is being changed as part of this design
  document; this is scoped as a to-do for whenever that second org is
  actually being onboarded.

### Orchestration: Docker Compose, supervised by systemd

One `docker-compose.yml`, one service per org, because:

- Declarative, versioned in git, matches how every other part of this
  project is already managed.
- Adding the next org is adding a service block, not inventing new
  tooling.
- The Compose file is driven by a systemd unit (`ExecStart=docker compose
  up`), so `systemctl`/`journalctl` keep working the way the team
  already operates this VM — Compose doesn't replace systemd here, it
  sits one level below it.

Resource limits use the **non-Swarm Compose syntax** deliberately —
`deploy.resources` is silently ignored outside Swarm mode, which would
look like a working limit and not be one:

```yaml
services:
  dealercenter-workflow-worker:
    build: ./dealercenter
    image: dealercenter-workflow-worker:latest
    container_name: dealercenter-workflow-worker
    init: true
    ipc: host
    network_mode: host
    restart: unless-stopped
    mem_limit: 1536m
    mem_reservation: 512m
    # No cpus cap for DealerCenterAgent's container initially — see
    # note below.
    volumes:
      - dealercenter_shared:/app/shared
      - /opt/dealercenter-agent/shared/invoice_pdfs:/app/invoice_pdfs:ro
    logging:
      driver: json-file
      options:
        max-size: "20m"
        max-file: "5"

volumes:
  dealercenter_shared:
```

**Why `mem_limit: 1536m` and no `cpus` cap, rather than the tighter
numbers floated earlier in conversation** — caught correctly in builder
review: the measured 300-500 MB/session figure is an observed average,
not a confirmed peak, and this session's own commit history is almost
entirely about getting retry-safety and partial-failure handling right
(verifying dialog-close, failing clearly instead of silently, avoiding
double-submission). An OOM-kill mid-job is not a new failure mode this
design introduces — a job dying mid-flight for any reason (unhandled
exception, VM reboot) is already something `CostAddTool`'s memo-based
duplicate check and `VerifyCostAddTool` have to tolerate today, with or
without a container. But a hard cap set too tight, on day one, before any
real observation under the container, would turn an already-handled
"job died, retry is safe" case into a *routinely triggered* one — and
tighten a cap no one has data for yet. So: start generous (1536m, well
above the single-session baseline, enough for several times the measured
figure), keep `mem_reservation: 512m` as a soft early-warning signal
(visible in `docker stats`, not an enforced kill), and only tighten
`mem_limit` — or add a `cpus` cap — once there's a second (Flowhub)
container actually competing for the box's 2 cores and real peak numbers
to size both containers against. Capping DealerCenterAgent's container
before there's anything to protect it from risks exactly the "goal
violation" the design promises not to cause: visibly throttling the
one workload this VM already runs reliably today, uncapped, in order to
guard against a contention problem that doesn't exist yet.

Later, the first Flowhub org service is added the same way, with its own
`mem_limit`/`cpus`/volume — at that point, with two containers actually
sharing the box, real `docker stats` data from DealerCenterAgent's
container informs both containers' limits, rather than either being a
round-number guess.

### Resource budget across the whole VM

With Postgres + Redis + the three un-containerized services + host OS
overhead already accounting for roughly 1-1.5 GB today, the remaining
~6 GB is enough for DealerCenterAgent's container's generous 1536m
`mem_limit` (which, per the note above, is headroom, not expected
steady-state use) plus 2-3 Flowhub org containers at a few hundred MB
each, running concurrently, without over-committing the box. The two
CPU cores are the tighter resource of the two and are deliberately left
uncapped for now, exactly because there isn't yet a second container to
protect from — real `cpus` limits for both DealerCenterAgent's and the
first Flowhub org's containers get set together, from observed data,
once that second container exists. This is **not** a claim that 5 containers can
all run a browser at full tilt simultaneously forever — it's a claim
that the realistic overlap (a handful of orgs occasionally having a job
in flight at the same moment, each processing one job at a time per
container) fits comfortably. If Flowhub's real volume turns out heavier
than "2-3x daily runs," the next lever is either a VM resize or adding a
second worker container per busy org pulling from the same org's queue —
both are additions to this design, not revisions of it.

### Migration plan for DealerCenterAgent (this design's actual deliverable)

1. Install Docker on the VM (one-time, `apt`-based, standard Docker CE).
2. Write the Dockerfile + Compose file above; build the image locally on
   the VM. **Seed the new volume from the existing shared state before
   first run**: copy `/opt/dealercenter-agent/shared/.auth_state.json`
   into the new volume (not an empty start) — the entire justification
   for the per-org-container approach over the ephemeral-container
   approach is preserving session state across restarts; starting the
   new container with no session would trigger the exact fresh-login/MFA
   churn the chosen approach exists to avoid, on the very first job
   after cutover.
3. Stand up the container **pointed at the same Redis queue
   (`workflow_run`) and same database** the host-native worker uses —
   but with the host-native `dealercenter-workflow-worker` systemd
   service **stopped** first, so there is never a moment where two
   workers are both pulling from the same queue (RQ doesn't double-
   process a job, but running both serves no purpose and doubles the
   chance of colliding on the DealerCenter-account session lock).
4. **Manual verification phase, as you asked for**: with the container
   running and the host-native service stopped, run real invoices
   through it (the same read-only/dry-run verification pattern used
   throughout today's session — `auto_save=False` checks, live login
   verification, etc.) and confirm identical behavior to the host-native
   version: login, search, cost-add, file-upload, the full pipeline.
5. Only once that's confirmed stable: this container becomes the
   permanent replacement for the systemd-managed
   `dealercenter-workflow-worker` service. The old systemd service
   definition is left in place (disabled, not deleted) as a fast
   rollback path — `systemctl stop` the container, `systemctl start` the
   old service — until you're confident enough to remove it outright.
6. Update the deploy flow: a new release still rsyncs code and runs
   migrations exactly as today; the one change is that step "restart
   services" for this one worker becomes "rebuild and restart the
   container" instead of "restart the systemd unit directly." The other
   three services' deploy steps are untouched.
7. Only after step 5 is confirmed stable do we build the first Flowhub
   org's container, as a new Compose service following the exact same
   Dockerfile/flags/volume pattern, with that org's own credentials and
   queue name.

## What's left to the builder

- Exact `.dockerignore` contents and `COPY` scope for the image (minimize
  image size; the rsync exclude list in the current deploy.sh is the
  reference for what's already known to be safe to exclude).
- The precise systemd unit wrapping `docker compose up` (unit name,
  `WorkingDirectory`, `ExecStop`), following the naming convention of the
  existing four `dealercenter-*.service` units.
- Whether to install Docker via the distro's `apt` package or Docker's
  own `get-docker.sh` convenience script — either is fine on Ubuntu
  24.04; pick whichever the team has used before, or default to the
  distro package for simpler unattended-upgrade behavior.
- The exact health-check equivalent for the containerized worker
  (today's `curl http://127.0.0.1:8000/theme.css` check is for the web
  service, which isn't moving — the worker needs its own "is it actually
  processing" signal, e.g. `docker compose ps` plus a check that the RQ
  queue is being drained, not just that the container process is alive).

## Sources

- [Docker — Playwright official docs](https://playwright.dev/docs/docker)
- [Playwright Docker: Image Tags, IPC, and CI Setup](https://app.thetestingacademy.com/blog/playwright-docker-guide)
- [Why do Playwright and Puppeteer run out of memory (OOM) in Docker / Kubernetes?](https://plainenglish.io/docker/why-do-playwright-and-puppeteer-run-out-of-memory-oom-in-docker-kubernetes-z2v838)
- [Playwright and Chromium in Docker Production: A Practical Guide](https://thomasbourimech.com/blog/en/playwright-chromium-docker-production/)
- [How to Specify Memory & CPU Limits in Docker Compose Version 3 (Without Swarm Mode)](https://www.codestudy.net/blog/how-to-specify-memory-cpu-limit-in-docker-compose-version-3/)
- [Docker Compose Resource Limits for a Small VPS](https://selfhostable.dev/blog/docker-compose-resource-limits-small-vps/)
