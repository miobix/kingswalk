#!/usr/bin/env bash
# The known-worse triage build for unit 15's gate proof: kingswalk:k3d with one bug, the specialist reading each
# signal from its neighbour's column. Usage: scripts/worse_build.sh, then deploy/k3d.sh rollout TAG kingswalk:worse.
set -euo pipefail
docker build -q -t kingswalk:worse - <<'DOCKERFILE'
FROM kingswalk:k3d
USER root
RUN sed -i 's|((x\[:w\] - self.mu) / self.sd)|((np.roll(x[:w], -1, axis=1) - self.mu) / self.sd)|' kingswalk/specialist.py \
 && grep -q "np.roll(x\[:w\], -1, axis=1)" kingswalk/specialist.py
USER app
DOCKERFILE
