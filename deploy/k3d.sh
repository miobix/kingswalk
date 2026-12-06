#!/usr/bin/env bash
# KingsWalk on k3d. Usage: deploy/k3d.sh up [local|ci] | llm on|off | smoke [llm] | backup [name] | down |
# delete-with-data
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
    image=$NODE_IMAGE overlay=deploy/k8s/local gpus=(--gpus all)
  fi
  docker build -q -t kingswalk:k3d .
  if ! k3d cluster list "$CLUSTER" >/dev/null 2>&1; then
    mkdir -p backups/k3d
    # Docker Desktop runs cgroup v1, which kubelet 1.35 refuses unless told otherwise.
    k3d cluster create "$CLUSTER" --image "$image" "${gpus[@]}" --servers 1 --agents 0 --no-lb \
      --api-port 127.0.0.1:6560 -p "127.0.0.1:8030:30020@server:0:direct" \
      -p "127.0.0.1:19093:30093@server:0:direct" -p "127.0.0.1:5437:30432@server:0:direct" \
      -v "$(pwd -W 2>/dev/null || pwd)/backups/k3d:/var/lib/kingswalk-backups@server:0" \
      --k3s-arg "--kubelet-arg=fail-cgroupv1=false@server:*" \
      --kubeconfig-update-default --kubeconfig-switch-context=false --wait --timeout 240s
  else
    k3d cluster start "$CLUSTER" --wait --timeout 240s
  fi
  k3d image import kingswalk:k3d -c "$CLUSTER"
  kubectl --context "k3d-$CLUSTER" apply -k "$overlay"
  # Same tag after a rebuild: restart so pods pick up the imported image (vLLM's image is pinned: no reload).
  k rollout restart deployment -l 'app!=vllm'
  # rollout status waits for the new pods; "wait Available" passes on the old ones.
  for r in $(k get statefulset,deployment -o name); do k rollout status "$r" --timeout=300s; done
  # The NodePort can still route to a terminating pod for a moment.
  curl -fsS --retry 10 --retry-all-errors --retry-delay 2 http://127.0.0.1:8030/health && echo
}

# vLLM on the GPU (local overlay only). On waits for the weights Job, then for the model to load (about 2.5 min).
# The manifest says 0 replicas, so `up` turns it off again.
llm() {
  case ${1:?usage: llm on|off} in
    on)
      k wait --for=condition=Complete job/weights --timeout=1800s
      k scale deployment/vllm --replicas=1
      k rollout status deployment/vllm --timeout=1200s ;;
    off)
      k scale deployment/vllm --replicas=0
      k wait --for=delete pod -l app=vllm --timeout=120s ;;
    *) echo "usage: llm on|off"; return 1 ;;
  esac
}

# A fault-6 run gives one detector and one pre-trip alarm, each triaged at W 10, 20, 40. With "llm", each alarm
# also needs an explanation from vLLM (path llm).
smoke() {
  local plant="k3d-smoke-$(date +%s)" want got llm=${1:-}
  k run "sim-$(date +%s)" --rm -i -q --restart=Never --image=kingswalk:k3d --image-pull-policy=Never -- \
    python -m kingswalk.sim --seed 3 --samples 200 --fault 6:100 --plant-id "$plant" --kafka kafka:9092 >/dev/null
  want=$(printf '101|detector|%s|101|6\n' 10 20 40; printf '159|pretrip|%s|101|6\n' 10 20 40)
  for _ in $(seq 60); do
    got=$(k exec db-0 -- psql -U kingswalk -tAc "SELECT a.onset_sample, a.source, t.window_samples, t.anchor_sample,
      t.fault_class FROM alarm a JOIN triage t USING (alarm_id) WHERE a.plant_id = '$plant' AND t.path = 'specialist'
      ORDER BY 1, 3" || true)
    if [ "$got" = "$want" ] && [ -z "$llm" ]; then echo "smoke ok: $plant"; return 0; fi
    if [ "$got" = "$want" ] && [ "$(k exec db-0 -- psql -U kingswalk -tAc "SELECT count(*) FROM alarm a JOIN triage t
      USING (alarm_id) WHERE a.plant_id = '$plant' AND t.path = 'llm'" || true)" = 2 ]; then
      echo "smoke llm ok: $plant"; return 0
    fi
    sleep 2
  done
  echo "specialist triage rows for $plant: '$got'"
  k exec db-0 -- psql -U kingswalk -c "SELECT t.path, left(t.explanation, 120) FROM alarm a JOIN triage t
    USING (alarm_id) WHERE a.plant_id = '$plant' AND t.path <> 'specialist'" || true
  return 1
}

# Runs the nightly backup now: dump to backups/k3d/, restore check in a scratch database. With a name, the dump is
# also kept in backups/k3d/keep/, which rotation never touches (an eval read's rows outlive the 7-day retention).
backup() {
  local job="backup-$(date +%s)" name=${1:-}
  k create job "$job" --from=cronjob/backup >/dev/null
  if ! k wait --for=condition=Complete "job/$job" --timeout=600s >/dev/null; then k logs "job/$job"; return 1; fi
  k logs "job/$job"
  if [ -n "$name" ]; then
    mkdir -p backups/k3d/keep
    [ ! -e "backups/k3d/keep/$name.dump" ] || { echo "backups/k3d/keep/$name.dump exists"; return 1; }
    cp "$(ls -1t backups/k3d/kingswalk-*.dump | head -n1)" "backups/k3d/keep/$name.dump"
    echo "kept: backups/k3d/keep/$name.dump"
  fi
}

# Volumes live inside the node container: stopping keeps them, deleting the cluster erases them.
down() { k3d cluster stop "$CLUSTER"; }
delete-with-data() { k3d cluster delete "$CLUSTER"; }

"${1:?usage: deploy/k3d.sh up [local|ci] | llm on|off | smoke [llm] | backup [name] | down | delete-with-data}" "${@:2}"
