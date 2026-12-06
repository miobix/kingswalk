#!/bin/bash
# CDI specs need the GPU, so they are written at start; a node without one starts CPU-only.
set -eu
if ! nvidia-smi -L >/dev/null 2>&1; then
  echo "cdi: no GPU visible, skipped"
  exit 0
fi
# Docker Desktop puts libdxcore here; nvidia-ctk looks for it in WSL's driver store.
mkdir -p /usr/lib/wsl/lib
ln -sf /usr/lib/x86_64-linux-gnu/libdxcore.so /usr/lib/wsl/lib/libdxcore.so
nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
# The device plugin asks for the GPU by UUID; the WSL spec only names "all".
uuid=$(nvidia-smi --query-gpu=uuid --format=csv,noheader | head -n1)
sed "s/- name: all/- name: ${uuid}/" /etc/cdi/nvidia.yaml > /etc/cdi/nvidia-uuid.yaml
echo "cdi: specs written for ${uuid}"
