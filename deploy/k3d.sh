#!/usr/bin/env bash
# KingsWalk on k3d. Usage: deploy/k3d.sh up [local|ci] | smoke | down | delete-with-data
set -euo pipefail
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")/.."

CLUSTER=kingswalk
NODE_IMAGE=kingswalk-k3s-node:v1.35.5-cuda12.8.1
STOCK_IMAGE=rancher/k3s:v1.35.5-k3s1@sha256:2074403abe1bded11ef3dde09d457e13be8e0b64c218b1c4f8269b4565cfbc65
k() { kubectl --context "k3d-$CLUSTER" -n kingswalk "$@"; }

up() {
  local mode=${1:-local} image overlay gpus=()
  if [ "$mode" = ci ]; then
    image=$STOCK_IMAGE overlay=deploy/k8s/ci
  else
    docker build -q -t "$NODE_IMAGE" deploy/k3d/node
    image=$NODE_IMAGE overlay=deploy/k8s/base gpus=(--gpus all)
  fi
  docker build -q -t kingswalk:k3d .
  if ! k3d cluster list "$CLUSTER" >/dev/null 2>&1; then
    # Docker Desktop runs cgroup v1, which kubelet 1.35 refuses unless told otherwise.
    k3d cluster create "$CLUSTER" --image "$image" "${gpus[@]}" --servers 1 --agents 0 --no-lb \
      --api-port 127.0.0.1:6560 -p "127.0.0.1:8030:30020@server:0:direct" \
      --k3s-arg "--kubelet-arg=fail-cgroupv1=false@server:*" \
      --kubeconfig-update-default --kubeconfig-switch-context=false --wait --timeout 240s
  else
    k3d cluster start "$CLUSTER" --wait --timeout 240s
  fi
  k3d image import kingswalk:k3d -c "$CLUSTER"
  kubectl --context "k3d-$CLUSTER" apply -k "$overlay"
  # Same tag after a rebuild: restart so pods pick up the imported image.
  k rollout restart deployment
  # rollout status waits for the new pods; "wait Available" passes on the old ones.
  for r in $(k get statefulset,deployment -o name); do k rollout status "$r" --timeout=300s; done
  # The NodePort can still route to a terminating pod for a moment.
  curl -fsS --retry 10 --retry-all-errors --retry-delay 2 http://127.0.0.1:8030/health && echo
}

# A fault-6 run gives one detector and one pre-trip alarm, each triaged at W 10, 20, 40.
smoke() {
  local plant="k3d-smoke-$(date +%s)" want got
  k run "sim-$(date +%s)" --rm -i -q --restart=Never --image=kingswalk:k3d --image-pull-policy=Never -- \
    python -m kingswalk.sim --seed 3 --samples 200 --fault 6:100 --plant-id "$plant" --kafka kafka:9092 >/dev/null
  want=$(printf '101|detector|%s|101|6\n' 10 20 40; printf '159|pretrip|%s|101|6\n' 10 20 40)
  for _ in $(seq 60); do
    got=$(k exec db-0 -- psql -U kingswalk -tAc "SELECT a.onset_sample, a.source, t.window_samples, t.anchor_sample,
      t.fault_class FROM alarm a JOIN triage t USING (alarm_id) WHERE a.plant_id = '$plant' ORDER BY 1, 3" || true)
    if [ "$got" = "$want" ]; then echo "smoke ok: $plant"; return 0; fi
    sleep 2
  done
  echo "triage rows for $plant: '$got'"; return 1
}

# Volumes live inside the node container: stopping keeps them, deleting the cluster erases them.
down() { k3d cluster stop "$CLUSTER"; }
delete-with-data() { k3d cluster delete "$CLUSTER"; }

"${1:?usage: deploy/k3d.sh up [local|ci] | smoke | down | delete-with-data}" "${@:2}"
