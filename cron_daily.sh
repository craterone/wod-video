#!/usr/bin/env bash
set -Eeuo pipefail
cd /workspace/wod-video

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S %Z')" "$*"; }

# Prevent overlapping daily and manual cron-triggered runs.
exec 9>/tmp/wod-video-cron.lock
if ! flock -n 9; then
  log 'Another WOD job is running; skip this invocation.'
  exit 0
fi

PREFLIGHT_ONLY=0
EXTRA_ARGS=()
for arg in "$@"; do
  case "$arg" in
    --preflight-only)
      PREFLIGHT_ONLY=1
      ;;
    --wecom-only)
      EXTRA_ARGS+=(--wecom-only)
      ;;
    -f|--force|--allow-duplicate)
      EXTRA_ARGS+=(--force)
      ;;
    *)
      log "ERROR: Unknown argument: $arg"
      exit 1
      ;;
  esac
done

# Cron starts with a minimal environment. Load .env and/or .cron_env explicitly.
ENV_LOADED=0
set -a
if [[ -f .env ]]; then
  source ./.env
  ENV_LOADED=1
fi
if [[ -f .cron_env ]]; then
  source ./.cron_env
  ENV_LOADED=1
fi
set +a
if [[ "$ENV_LOADED" -eq 0 ]]; then
  log 'ERROR: Neither .env nor .cron_env found.'
  exit 1
fi

# Cron does not inherit the interactive proxy environment. Set the known local proxies.
export HTTP_PROXY=http://127.0.0.1:3128 HTTPS_PROXY=http://127.0.0.1:3128
export ALL_PROXY=socks5h://127.0.0.1:1080
export http_proxy="$HTTP_PROXY" https_proxy="$HTTPS_PROXY" all_proxy="$ALL_PROXY"
# Ensure proxy TLS interception CA is available in cron’s minimal environment.
export REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
export CURL_CA_BUNDLE="$REQUESTS_CA_BUNDLE" SSL_CERT_FILE="$REQUESTS_CA_BUNDLE"

if [[ -z "${GROQ_API_KEY:-}" ]]; then
  log 'ERROR: GROQ_API_KEY missing; aborting before video generation.'
  exit 1
fi

if [[ -z "${TWIG_API_KEY:-}" ]]; then
  log 'ERROR: TWIG_API_KEY missing; aborting before video generation.'
  exit 1
fi

log 'Daily WOD job preflight starting.'

# Validate Groq and Twig API credentials and network access before rendering.
if ! .venv/bin/python - <<'PY'
import os, requests, sys
from wod_source import resolve_twig_api_url

ok = True
try:
    response = requests.get(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]},
        timeout=20,
    )
    print("Groq authenticated preflight HTTP", response.status_code)
    if response.status_code != 200:
        ok = False
except Exception as exc:
    print("Groq preflight error:", type(exc).__name__, str(exc)[:200])
    ok = False

try:
    twig_url = resolve_twig_api_url()
    response = requests.get(
        twig_url,
        headers={
            "Authorization": "Bearer " + os.environ["TWIG_API_KEY"],
            "Accept": "application/json",
        },
        timeout=20,
    )
    print("Twig API authenticated preflight HTTP", response.status_code)
    if response.status_code != 200:
        ok = False
except Exception as exc:
    print("Twig API preflight error:", type(exc).__name__, str(exc)[:200])
    ok = False

sys.exit(0 if ok else 1)
PY
then
  log 'ERROR: Preflight failed; aborting.'
  exit 1
fi

if [[ "$PREFLIGHT_ONLY" -eq 1 ]]; then
  log 'Preflight passed; test mode exiting without generating/sending.'
  exit 0
fi

log 'Daily WOD job starting (fresh Groq vocabulary required).'
if [[ ${#EXTRA_ARGS[@]} -gt 0 ]]; then
  .venv/bin/python -u src/generate_and_send.py --refresh-vocab "${EXTRA_ARGS[@]}"
else
  .venv/bin/python -u src/generate_and_send.py --refresh-vocab
fi
log 'Daily WOD job completed successfully.'
