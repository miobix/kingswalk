#!/usr/bin/env bash
# KingsWalk on k3d. Usage: deploy/k3d.sh up [local|ci] | llm on|off | load on|off | scale fixed N|hpa|keda | rollout TAG [IMAGE] | smoke [llm] | backup [name] |
# drill ingest|dlq TAG | tools-proof [N] | monitor | down | delete-with-data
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
  local rolled=
  if [ "$mode" != ci ]; then
    argo
    if k get rollout triage >/dev/null 2>&1; then rolled=1; fi
  fi
  # Under the Rollout, triage's code changes only through `rollout TAG`: up leaves its image and pods alone.
  [ -n "$rolled" ] || docker tag kingswalk:k3d kingswalk-triage:k3d
  import_images kingswalk:k3d kingswalk-triage:k3d
  apply_overlay "$overlay"
  # Same tag after a rebuild: restart so pods pick up the imported image (vLLM's image is pinned: no reload).
  # Triage's pods belong to the Rollout locally (the Deployment is its template, at 0): restarting it would roll.
  if [ "$mode" = ci ]; then k rollout restart deployment -l 'app!=vllm'; else k rollout restart deployment -l 'app notin (vllm,triage)'; fi
  # rollout status waits for the new pods; "wait Available" passes on the old ones.
  for r in $(k get statefulset,deployment -o name); do k rollout status "$r" --timeout=300s; done
  # The NodePort can still route to a terminating pod for a moment.
  curl -fsS --retry 10 --retry-all-errors --retry-delay 2 http://127.0.0.1:8030/health && echo
}

# k3d can report an import as done while the node loaded nothing (CI, right after cluster create: the pods then sit in
# ErrImageNeverPull). Import again until the node lists every image by its id.
import_images() {
  local try img id missing
  for try in 1 2 3 4 5; do
    k3d image import "$@" -c "$CLUSTER"
    missing=
    for img in "$@"; do
      id=$(docker image inspect -f '{{.Id}}' "$img"); id=${id#sha256:}
      docker exec "k3d-$CLUSTER-server-0" crictl images 2>/dev/null |
        grep -qE "^docker.io/library/${img%%:*} +${img#*:} +${id:0:13} " || missing="$missing $img(${id:0:13})"
    done
    [ -z "$missing" ] && return 0
    echo "import attempt $try: node lacks$missing"; sleep 5
  done
  docker exec "k3d-$CLUSTER-server-0" crictl images 2>/dev/null | grep kingswalk
  return 1
}

# Applies an overlay, keeping triage on the image its last rollout set (re-applying must not start a rollout).
apply_overlay() {
  local live
  live=$(k get deployment triage -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null || true)
  if [ -n "$live" ] && k get rollout triage >/dev/null 2>&1; then
    kubectl --context "k3d-$CLUSTER" kustomize "$1" | sed "s|image: kingswalk-triage:k3d\$|image: $live|" |
      kubectl --context "k3d-$CLUSTER" apply -f -
  else
    kubectl --context "k3d-$CLUSTER" apply -k "$1"
  fi
}

# Waits for triage: the Deployment (CI), or under the Rollout a settings-only change promoted past its steps.
triage_settle() {
  if ! k get rollout triage >/dev/null 2>&1; then k rollout status deployment/triage --timeout=120s; return; fi
  local i
  for i in $(seq 60); do
    [ "$(k get rollout triage -o jsonpath='{.status.phase}/{.status.stableRS}/{.status.currentPodHash}' |
         awk -F/ '{print ($1 == "Healthy" && $2 == $3)}')" = 1 ] && return
    k patch rollout triage --subresource status --type merge -p '{"status":{"promoteFull":true}}' >/dev/null
    sleep 5
  done
  echo "triage rollout not healthy after 5 min"; return 1
}

# Argo Rollouts from its release manifest, fetched once and checked by hash (image pinned in deploy/k8s/argo).
ARGO_YAML=deploy/k8s/argo/argo-rollouts-1.10.2.yaml
ARGO_SHA256=b8280994791eaee7eb91c8b84450efcc6e0292fca5aafc18c1b0ebc5d18dbefe
argo() {
  [ -e "$ARGO_YAML" ] || curl -fsSL -o "$ARGO_YAML"     https://github.com/argoproj/argo-rollouts/releases/download/v1.10.2/install.yaml
  echo "$ARGO_SHA256  $ARGO_YAML" | sha256sum -c --quiet || { rm -f "$ARGO_YAML"; return 1; }
  kubectl --context "k3d-$CLUSTER" apply --server-side -k deploy/k8s/argo >/dev/null
  kubectl --context "k3d-$CLUSTER" -n argo-rollouts rollout status deployment --timeout=300s
}

# KEDA from its release manifest, fetched once and checked by hash (images pinned in deploy/k8s/keda).
KEDA_YAML=deploy/k8s/keda/keda-2.21.1.yaml
KEDA_SHA256=a84d4e6a53df3ad88f6a69e3288b6cbbd699746f9deaea8c7237cbc345061d58
keda() {
  [ -e "$KEDA_YAML" ] || curl -fsSL -o "$KEDA_YAML" \
    https://github.com/kedacore/keda/releases/download/v2.21.1/keda-2.21.1.yaml
  echo "$KEDA_SHA256  $KEDA_YAML" | sha256sum -c --quiet || { rm -f "$KEDA_YAML"; return 1; }
  # Server-side: the CRDs are too large for client-side apply's annotation.
  kubectl --context "k3d-$CLUSTER" apply --server-side -k deploy/k8s/keda >/dev/null
  kubectl --context "k3d-$CLUSTER" -n keda rollout status deployment --timeout=300s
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

# Load cells: dispatcher at 100x and the LLM off (load on); off re-applies the overlay's defaults.
load() {
  case ${1:?usage: load on|off} in
    on)
      k set env deployment/triage-dispatch KINGSWALK_SPEED=100
      k set env deployment/triage LLM_URL=
      k rollout status deployment/triage-dispatch --timeout=120s
      triage_settle ;;
    off)
      apply_overlay "deploy/k8s/${2:-local}"
      k rollout status deployment/triage-dispatch --timeout=120s
      triage_settle ;;
    *) echo "usage: load on|off [overlay]"; return 1 ;;
  esac
}

# Detector replicas: fixed N, CPU HPA (the overlay's default) or KEDA on lag; re-applying the overlay restores the HPA.
scale() {
  local mode=${1:-} n=${2:-1}
  case $mode in fixed|hpa|keda) ;; *) echo "usage: scale fixed N | hpa | keda"; return 1 ;; esac
  [ "$mode" != fixed ] || [ -n "${2:-}" ] || { echo "usage: scale fixed N"; return 1; }
  k delete scaledobject detector --ignore-not-found 2>/dev/null || true
  k delete hpa detector --ignore-not-found
  k scale deployment/detector --replicas="$n"
  k rollout status deployment/detector --timeout=180s
  [ "$mode" != keda ] || keda
  [ "$mode" = fixed ] || kubectl --context "k3d-$CLUSTER" apply -f "deploy/k8s/local/$mode.yaml"
}

# Points the triage template at an image and build (one change, so one revision); an empty build removes the variable.
set_triage() {
  local env
  if [ -n "$2" ]; then env="{\"name\":\"KINGSWALK_BUILD\",\"value\":\"$2\"}"
  else env='{"name":"KINGSWALK_BUILD","$patch":"delete"}'; fi
  k patch deployment triage -p "{\"spec\":{\"template\":{\"spec\":{\"containers\":[{\"name\":\"triage\",
    \"image\":\"$1\",\"env\":[$env]}]}}}}" >/dev/null
}

# A new triage build through the gate (local overlay): TAG names it (IMAGE, default the current kingswalk:k3d, tagged
# kingswalk-triage:TAG). Shadow + the gate replay from the host, then live alarms (a flood pod) for the canary's
# share, then all pods. A hold or abort sets triage back to stable. About 25 min.
rollout() {
  local tag=${1:?usage: rollout TAG [IMAGE]} src=${2:-kingswalk:k3d} speed old_image old_build phase live jobs j ar
  [ "$(k get rollout triage -o jsonpath='{.status.phase}')" = Healthy ] || { echo "triage Rollout missing or not Healthy"; return 1; }
  ! docker image inspect "kingswalk-triage:$tag" >/dev/null 2>&1 || { echo "kingswalk-triage:$tag exists: use a fresh tag"; return 1; }
  docker tag "$src" "kingswalk-triage:$tag"
  import_images "kingswalk-triage:$tag" >/dev/null
  old_image=$(k get deployment triage -o jsonpath='{.spec.template.spec.containers[0].image}')
  old_build=$(k get deployment triage -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="KINGSWALK_BUILD")].value}')
  speed=$(k get deployment triage-dispatch -o jsonpath='{.spec.template.spec.containers[0].env[?(@.name=="KINGSWALK_SPEED")].value}')
  k set env deployment/triage-dispatch KINGSWALK_SPEED=100 KINGSWALK_SHADOW_TARGET=triage-shadow:50051 >/dev/null
  k rollout status deployment/triage-dispatch --timeout=120s >/dev/null
  k annotate rollout triage --overwrite "kingswalk.io/build=$tag" >/dev/null
  echo "rolling out $tag (stable: $old_image)"
  jobs=" $(k get jobs -o name | tr '
' ' ') "
  set_triage "kingswalk-triage:$tag" "$tag"
  for _ in $(seq 60); do
    [ -z "$(k get endpoints triage-shadow -o jsonpath='{.subsets[0].addresses[0].ip}' 2>/dev/null)" ] || break
    sleep 5
  done
  sleep 10  # the dispatcher's shadow channel reconnects within 5 s
  .venv/Scripts/python -m kingswalk.gate replay --build "$tag"
  # Live alarms for the canary step, started now: a fresh flood raises almost none for its first ~4 min.
  live="live-$(echo "$tag" | tr -c 'a-z0-9
' '-')"
  k run "$live" --image=kingswalk:k3d --image-pull-policy=Never --restart=Never --command --     python -m kingswalk.flood run --tag "$tag-live" --bootstrap kafka:9092 --speed 100 >/dev/null
  echo "replay sent; live alarms from pod $live"
  for _ in $(seq 360); do
    phase=$(k get rollout triage -o jsonpath='{.status.phase}')
    # Paused: an analysis came back Inconclusive (too little canary traffic). Not promoted: held like a failure.
    case $phase in Healthy|Degraded|Paused) break ;; esac
    sleep 10
  done
  for j in $(k get jobs -o name --sort-by=.metadata.creationTimestamp | grep -E '\.(gate|share)\.'); do
    case $jobs in *" $j "*) ;; *) echo "$j: $(k logs "$j" --tail 1 2>/dev/null)" ;; esac
  done
  ar=$(k get analysisrun --sort-by=.metadata.creationTimestamp -o name | tail -1)
  [ -z "$ar" ] || k get "$ar" -o jsonpath='{range .status.metricResults[*]}{.name}: {.phase} {.measurements[-1:].value}{"\n"}{end}' |
    grep -E '^canary-' || true
  .venv/Scripts/python -m kingswalk.gate score --build "$tag" >/dev/null && echo "gate read: results/gate-$tag.json"
  k delete pod "$live" --wait=false >/dev/null
  k set env deployment/triage-dispatch KINGSWALK_SPEED="${speed:-1}" KINGSWALK_SHADOW_TARGET- >/dev/null
  if [ "$phase" = Healthy ]; then echo "PROMOTED $tag"; return 0; fi
  echo "HELD $tag ($(k get rollout triage -o jsonpath='{.status.message}')): back to $old_image"
  set_triage "$old_image" "$old_build"
  triage_settle
  return 2
}

# The console's API from inside the cluster: both alarms, their triage, every citation through the tools Service.
console_check() {
  k run "console-$(date +%s)" --rm -i -q --restart=Never --image=kingswalk:k3d --image-pull-policy=Never -- \
    python -m kingswalk.console_check --api http://app:8020 --plant "$1" --alarms 2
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
    if [ "$got" = "$want" ] && [ -z "$llm" ]; then console_check "$plant" && echo "smoke ok: $plant"; return; fi
    if [ "$got" = "$want" ] && [ "$(k exec db-0 -- psql -U kingswalk -tAc "SELECT count(*) FROM alarm a JOIN triage t
      USING (alarm_id) WHERE a.plant_id = '$plant' AND t.path = 'llm'" || true)" = 2 ]; then
      console_check "$plant" && echo "smoke llm ok: $plant"; return
    fi
    sleep 2
  done
  echo "specialist triage rows for $plant: '$got'"
  k exec db-0 -- psql -U kingswalk -c "SELECT t.path, left(t.explanation, 120) FROM alarm a JOIN triage t
    USING (alarm_id) WHERE a.plant_id = '$plant' AND t.path <> 'specialist'" || true
  return 1
}

# Tools server survives losing a replica: a fixed call series from a pod, through the Service, while one tools pod is
# deleted; every call must answer, byte-identical to its first answer. Session mode (the agent's) and fresh (the API's).
tools-proof() {
  local n=${1:-400} mode pod victim rc=0 out
  for mode in session fresh; do
    pod="tools-series-$mode-$(date +%s)"
    k run "$pod" --image=kingswalk:k3d --image-pull-policy=Never --restart=Never --command -- \
      python -m kingswalk.tools_series --n "$n" $([ "$mode" = fresh ] && echo --fresh) >/dev/null
    k wait --for=condition=Ready "pod/$pod" --timeout=120s >/dev/null
    until k logs "pod/$pod" 2>/dev/null | grep -q "^$((n / 10))/"; do sleep 1; done
    victim=$(k get pod -l app=tools -o jsonpath='{.items[0].metadata.name}')
    echo "$mode: deleting $victim after $((n / 10)) of $n calls"
    k delete pod "$victim" --wait=false >/dev/null
    until [[ "$(k get pod "$pod" -o jsonpath='{.status.phase}')" =~ Succeeded|Failed ]]; do sleep 2; done
    [ "$(k get pod "$pod" -o jsonpath='{.status.phase}')" = Succeeded ] || rc=1
    out=$(k logs "pod/$pod" | tail -n 1)
    echo "$mode: $out"
    k delete pod "$pod" --wait=false >/dev/null
  done
  k rollout status deployment/tools --timeout=120s >/dev/null
  return $rc
}

# Runs the nightly backup now: dump to backups/k3d/, restore check in a scratch database. With a name, the dump is
# also kept in backups/k3d/keep/ (an eval read's rows outlive the 7-day retention); nothing there is deleted automatically.
backup() {
  local job="backup-$(date +%s)" name=${1:-}
  k create job "$job" --from=cronjob/backup >/dev/null
  if ! k wait --for=condition=Complete "job/$job" --timeout=1800s >/dev/null; then k logs "job/$job"; return 1; fi
  k logs "job/$job"
  if [ -n "$name" ]; then
    mkdir -p backups/k3d/keep
    [ ! -e "backups/k3d/keep/$name.dump" ] || { echo "backups/k3d/keep/$name.dump exists"; return 1; }
    cp "$(ls -1t backups/k3d/kingswalk-*.dump | head -n1)" "backups/k3d/keep/$name.dump"
    echo "kept: backups/k3d/keep/$name.dump"
  fi
}

# Alert drill: break one thing, wait for its alerts, apply the runbook fix, wait until they clear (kingswalk/drill.py).
drill() { .venv/Scripts/python -m kingswalk.drill "${1:?usage: drill ingest|dlq TAG}" --tag "${2:?usage: drill ingest|dlq TAG}"; }

# Monitoring UIs on 127.0.0.1 until Ctrl+C (local overlay). A forward dies with its pod: run it again.
monitor() {
  trap 'kill $(jobs -p) 2>/dev/null' EXIT
  k port-forward svc/grafana 3006:3000 >/dev/null &
  k port-forward svc/prometheus 9091:9090 >/dev/null &
  k port-forward svc/alertmanager 9094:9093 >/dev/null &
  echo "Grafana http://127.0.0.1:3006 | Prometheus http://127.0.0.1:9091 | Alertmanager http://127.0.0.1:9094 (Ctrl+C stops)"
  wait
}

# Volumes live inside the node container: stopping keeps them, deleting the cluster erases them.
down() { k3d cluster stop "$CLUSTER"; }
delete-with-data() { k3d cluster delete "$CLUSTER"; }

"${1:?usage: deploy/k3d.sh up [local|ci] | llm on|off | load on|off | scale fixed N|hpa|keda | rollout TAG [IMAGE] | smoke [llm] | backup [name] | drill ingest|dlq TAG | tools-proof [N] | monitor | down | delete-with-data}" "${@:2}"
