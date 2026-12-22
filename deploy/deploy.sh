#!/usr/bin/env bash
# Run ON THE VM, as a user with sudo rights, after a new release's code
# has already been rsync'd into /opt/dealercenter-agent/releases/<ts>/.
#
# Usage:
#   ./deploy.sh /opt/dealercenter-agent/releases/2026-11-19-093000
#
# What it does, in order (see docs/deployment/azure-vm-deployment-plan.md
# for the full reasoning behind this ordering):
#   1. Symlink the shared secrets/session file into the new release.
#   2. Build its own venv + install deps + Playwright's Chromium
#      BROWSER BINARY (not the OS-level deps — those are a one-time,
#      system-wide `playwright install-deps` run as root during
#      bootstrap, not per-release; see bootstrap.sh/the deployment
#      plan. Confirmed required (2026-11-18): `install --with-deps`
#      needs root for the apt step, but the dealercenter service user
#      deliberately has no sudo rights — running it unprivileged fails
#      outright, and running it via sudo puts the browser under
#      root's own cache dir, not dealercenter's, where the app
#      actually looks for it at runtime). Only the three host-native
#      services (web, ingestion-worker, scheduler-tick) actually need
#      this venv — the workflow worker's own dependencies are installed
#      inside its Docker image instead (see step 3).
#   3. Build + tag the workflow-run worker's Docker image, keyed to this
#      release's own directory name, and write that tag to the file the
#      containerized worker's systemd unit reads via EnvironmentFile= —
#      durable across both deploys and plain reboots, not just visible
#      to this shell.
#   4. Run `alembic upgrade head` against the real DB — BEFORE this
#      release is live, so a bad migration never takes the site down,
#      it just fails the deploy with the old release still running.
#   5. Atomically flip the `current` symlink.
#   6. Restart the three host-native services normally, and
#      try-restart BOTH workflow-worker units (host-native and
#      Docker) — try-restart, not restart, because `systemctl restart`
#      on an INACTIVE unit starts it: before cutover the Docker unit is
#      inactive, so a plain restart here would start a second live
#      worker alongside the host-native one; after a rollback the same
#      thing would happen in reverse. try-restart is a no-op on
#      whichever unit is currently inactive, so this is correct in all
#      three states (pre-cutover, post-cutover, mid-rollback) with the
#      same two lines. Fails the deploy outright if neither worker ends
#      up active.
#   7. Health-check the new release; roll back automatically if it
#      fails to come up (including writing the previous release's
#      image tag back, so a rollback that lands on the containerized
#      worker runs the previous, known-good image, not the new one).
#   8. Prune old releases AND old workflow-worker images/build cache,
#      keeping only current + the one before it.
set -euo pipefail

BASE=/opt/dealercenter-agent
SHARED="$BASE/shared"
SERVICES="dealercenter-web dealercenter-ingestion-worker dealercenter-scheduler-tick"
IMAGE_TAG_FILE="$SHARED/docker-worker.env"

# try-restart (never restart) on both workflow-worker units — restart on an
# inactive unit STARTS it, which would run both at once around a cutover or
# rollback boundary. Exactly one of the two is expected to be active at any
# given time; this fails the deploy if that invariant doesn't hold.
restart_workflow_workers() {
  sudo systemctl try-restart dealercenter-workflow-worker
  sudo systemctl try-restart dealercenter-workflow-worker-docker
  if ! systemctl is-active --quiet dealercenter-workflow-worker \
     && ! systemctl is-active --quiet dealercenter-workflow-worker-docker; then
    echo "NEITHER workflow worker is active — aborting" >&2
    exit 1
  fi
}

if [ $# -ne 1 ]; then
  echo "usage: $0 <release-dir>" >&2
  exit 1
fi
RELEASE_DIR="$1"
if [ ! -d "$RELEASE_DIR" ]; then
  echo "release dir not found: $RELEASE_DIR" >&2
  exit 1
fi

echo "==> Deploying $RELEASE_DIR"
RELEASE_TAG="$(basename "$RELEASE_DIR")"

echo "--> [1/8] Symlinking shared files"
ln -sfn "$SHARED/.env" "$RELEASE_DIR/.env"
ln -sfn "$SHARED/.auth_state.json" "$RELEASE_DIR/.auth_state.json"

echo "--> [2/8] Building venv and installing dependencies"
cd "$RELEASE_DIR/backend"
python3 -m venv venv
venv/bin/pip install --upgrade pip --quiet
venv/bin/pip install -r requirements.txt --quiet
venv/bin/python -m playwright install chromium

echo "--> [3/8] Building and tagging the workflow-run worker's Docker image"
docker build -t "dealercenter-workflow-worker:$RELEASE_TAG" \
  -f "$RELEASE_DIR/backend/Dockerfile" "$RELEASE_DIR/backend"
echo "IMAGE_TAG=$RELEASE_TAG" | sudo -u dealercenter tee "$IMAGE_TAG_FILE" > /dev/null

echo "--> [4/8] Running migrations (old release still live — a failure here stops here, nothing goes live)"
venv/bin/python -m alembic upgrade head

echo "--> [5/8] Flipping current -> $RELEASE_DIR"
ln -sfn "$RELEASE_DIR" "$BASE/current"

echo "--> [6/8] Restarting services"
sudo systemctl restart $SERVICES
restart_workflow_workers

echo "--> [7/8] Health check"
sleep 3
if curl -sf -o /dev/null http://127.0.0.1:8000/theme.css; then
  echo "    health check passed"
else
  echo "    HEALTH CHECK FAILED — rolling back"
  PREVIOUS=$(ls -1dt "$BASE"/releases/*/ | sed -n '2p')
  if [ -z "$PREVIOUS" ]; then
    echo "    no previous release to roll back to — manual intervention needed" >&2
    exit 1
  fi
  ln -sfn "${PREVIOUS%/}" "$BASE/current"
  # Write the PREVIOUS release's image tag back — otherwise a rollback
  # that lands on the containerized worker would try-restart it still
  # pointed at the new, broken release's tag, defeating the rollback.
  echo "IMAGE_TAG=$(basename "${PREVIOUS%/}")" | sudo -u dealercenter tee "$IMAGE_TAG_FILE" > /dev/null
  sudo systemctl restart $SERVICES
  restart_workflow_workers
  echo "    rolled back to ${PREVIOUS%/}"
  exit 1
fi

echo "--> [8/8] Pruning old releases, images, and build cache (keeping current + previous only)"
ls -1dt "$BASE"/releases/*/ | tail -n +3 | xargs -r rm -rf
KEEP_TAGS=$(ls -1dt "$BASE"/releases/*/ | head -2 | xargs -n1 basename)
for image_tag in $(docker images --format '{{.Tag}}' dealercenter-workflow-worker); do
  if ! grep -qx "$image_tag" <<< "$KEEP_TAGS"; then
    docker rmi "dealercenter-workflow-worker:$image_tag" || true
  fi
done
docker builder prune -f --filter "until=168h" > /dev/null

echo "==> Deploy complete. Live release: $(readlink -f "$BASE/current")"
