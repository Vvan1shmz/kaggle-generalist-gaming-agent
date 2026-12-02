#!/usr/bin/env bash
# Single aggregate check. The Loop Engineering checker runs this via `make check`.
# Each check prints a one-line result; failures keep their full output above it.
set -u
cd "$(dirname "$0")/.."

PY="${PYTHON:-python3}"
failed=0
summary=()

run_check() {
  local name="$1"
  shift
  echo "=== check: ${name} ==="
  if "$@"; then
    summary+=("${name}: PASS")
  else
    summary+=("${name}: FAIL")
    failed=1
  fi
}

run_check syntax "$PY" -m compileall -q agent submission tests scripts
run_check import "$PY" -c "from submission.agent import Agent; Agent(); print('import ok: submission.agent.Agent')"
run_check unit "$PY" -m unittest discover -s tests -t . -v

# Placeholder: 4-game smoke needs xvfb + headed Chromium (infra black box, milestone M3).
# It must stay SKIPPED until implemented; it must never report PASS without running games.
if [ "${GGA_SMOKE:-0}" = "1" ]; then
  run_check smoke bash scripts/smoke_4games.sh
else
  echo "=== check: smoke ==="
  echo "smoke: SKIPPED (placeholder; set GGA_SMOKE=1 once scripts/smoke_4games.sh is implemented)"
  summary+=("smoke: SKIPPED (placeholder)")
fi

echo
echo "=== summary ==="
printf '%s\n' "${summary[@]}"
if [ "$failed" -ne 0 ]; then
  echo "RESULT: FAILED"
  exit 1
fi
echo "RESULT: OK (SKIPPED items were not run)"
