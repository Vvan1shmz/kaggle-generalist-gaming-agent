#!/usr/bin/env bash
# Placeholder for the 4-game practice smoke (off_line, blarglike, cavebots, asteroid_capitalist).
#
# Intended implementation (infra black box, milestone M3 in the next-phase plan):
#   export PLAYWRIGHT_BROWSERS_PATH=<kit>/browsers LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe
#   # do NOT set GGA_HEADLESS: headless SwiftShader loses WebGL on blarglike/cavebots
#   cd <competition data dir>
#   for g in off_line blarglike cavebots asteroid_capitalist; do
#     xvfb-run -a python3 -m gga.runner --game "$g" --agent "$REPO/submission/agent.py" --minutes 1 --out "$OUT/$g"
#   done
#   # then summarize: launched ok, menu dwell seconds, illegal actions, steps, load time
#
# Until implemented this exits non-zero so it can never be mistaken for a pass.
echo "smoke_4games.sh: not implemented yet (requires xvfb + competition kit)" >&2
exit 2
