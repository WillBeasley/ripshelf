#!/bin/sh
# Run the backend on simulated drives (recorded MakeMKV logs), with state in var/fake/.
# Picks up the TMDB key from ripshelf.env (or the older var/ripshelf.env) if present.
set -eu
cd "$(dirname "$0")/.."
for f in var/ripshelf.env ripshelf.env; do
    if [ -f "$f" ]; then set -a; . "./$f"; set +a; fi
done
export RIPSHELF_ENV_FILE=/dev/null
export RIPSHELF_FAKE_HARDWARE=1
export RIPSHELF_DATA_DIR=var/fake/data RIPSHELF_SCRATCH_DIR=var/fake/scratch RIPSHELF_LIBRARY_DIR=var/fake/library
export RIPSHELF_PORT="${RIPSHELF_PORT:-8381}"
export RIPSHELF_SCAN_TIMEOUT_S="${RIPSHELF_SCAN_TIMEOUT_S:-30}" RIPSHELF_POLL_INTERVAL_S=1
export RIPSHELF_FAKE_RIP_SECONDS="${RIPSHELF_FAKE_RIP_SECONDS:-60}"
# Trays that open on Eject and take a moment to close, as real ones do.
export RIPSHELF_FAKE_TRAYS="${RIPSHELF_FAKE_TRAYS:-1}"
# A pretend network scanner, served by the backend itself.
export RIPSHELF_SCANNER_ENABLED="${RIPSHELF_SCANNER_ENABLED:-1}"
export RIPSHELF_SCANNER_URL="${RIPSHELF_SCANNER_URL:-http://127.0.0.1:$RIPSHELF_PORT/fake-escl/eSCL}"
# A pretend vision model (OpenAI-compatible), also served by the backend.
export RIPSHELF_VISION_MODE="${RIPSHELF_VISION_MODE:-struggles}"
export RIPSHELF_VISION_URL="${RIPSHELF_VISION_URL:-http://127.0.0.1:$RIPSHELF_PORT/fake-vision}"
export RIPSHELF_VISION_MODEL="${RIPSHELF_VISION_MODEL:-fake-vl}"
# Its label reading, from the button in Review.
export RIPSHELF_LABEL_AI="${RIPSHELF_LABEL_AI:-manual}"
mkdir -p var/fake/library
exec .venv/bin/ripshelf
