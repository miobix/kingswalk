# k3s on a CUDA base with the NVIDIA container toolkit, for k3d on Docker Desktop (WSL2).
FROM rancher/k3s:v1.35.5-k3s1@sha256:2074403abe1bded11ef3dde09d457e13be8e0b64c218b1c4f8269b4565cfbc65 AS k3s

FROM nvidia/cuda:12.8.1-base-ubuntu24.04@sha256:133c78a0575303be34164d0b90137a042172bdf60696af01a3c424ab402d86e2
ARG TOOLKIT_VERSION=1.20.2-1
RUN apt-get update && apt-get install -y --no-install-recommends curl gpg ca-certificates \
 && curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg \
 && curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' > /etc/apt/sources.list.d/nvidia-container-toolkit.list \
 && apt-get update && apt-get install -y --no-install-recommends \
    nvidia-container-toolkit=${TOOLKIT_VERSION} nvidia-container-toolkit-base=${TOOLKIT_VERSION} \
    libnvidia-container-tools=${TOOLKIT_VERSION} libnvidia-container1=${TOOLKIT_VERSION} \
 && rm -rf /var/lib/apt/lists/* \
 && nvidia-ctk config --in-place --set nvidia-container-runtime.mode=cdi

# Ubuntu's /bin is a symlink, so k3s's /bin cannot be copied over it; k3d's entrypoint needs bash as sh.
COPY --from=k3s /bin /opt/k3s/bin
RUN ln -sf bash /usr/bin/sh && ln -s /opt/k3s/bin/k3s /usr/bin/k3s && ln -s /opt/k3s/bin/aux /usr/bin/aux
# k3d runs every /bin/k3d-entrypoint-*.sh before k3s starts.
COPY --chmod=755 k3d-entrypoint-cdi.sh /usr/bin/k3d-entrypoint-cdi.sh

VOLUME /var/lib/kubelet /var/lib/rancher/k3s /var/lib/cni /var/log
ENV PATH="$PATH:/opt/k3s/bin:/opt/k3s/bin/aux"
ENTRYPOINT ["/opt/k3s/bin/k3s"]
CMD ["agent"]
