#!/usr/bin/env bash
# The known-slow triage build for unit 16's canary metric proof: kingswalk:k3d with the same labels, but 12 s before
# the first answer of each HIGH stream. The gate scores MEDIUM detector alarms, so only the canary's Prometheus step
# should see it. Usage: scripts/slow_build.sh, then deploy/k3d.sh rollout TAG kingswalk:slow.
set -euo pipefail
docker build -q -t kingswalk:slow - <<'DOCKERFILE'
FROM kingswalk:k3d
USER root
RUN sed -i 's|^                yield self.send(a, r, stored\[w - 1\], raised)$|                if w == self.model.ws[0] and a.priority == Alarm.PRIORITY_HIGH:\n                    await asyncio.sleep(12)\n&|' kingswalk/triage.py \
 && grep -q "await asyncio.sleep(12)" kingswalk/triage.py && python -m py_compile kingswalk/triage.py
USER app
DOCKERFILE
