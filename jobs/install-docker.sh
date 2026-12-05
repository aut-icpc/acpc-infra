#!/usr/bin/env bash
set -euo pipefail

if [[ "${EUID}" -eq 0 ]]; then
    SUDO=()
else
    SUDO=(sudo)
fi

source /etc/os-release
if [[ "${ID:-}" != ubuntu ]]; then
    printf 'This script supports Ubuntu only. Detected: %s\n' "${ID:-unknown}" >&2
    exit 1
fi

ubuntu_codename="${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}"
if [[ -z "${ubuntu_codename}" ]]; then
    printf 'Could not determine the Ubuntu codename.\n' >&2
    exit 1
fi

architecture="$(dpkg --print-architecture)"

"${SUDO[@]}" apt update
"${SUDO[@]}" apt install -y ca-certificates curl
"${SUDO[@]}" install -m 0755 -d /etc/apt/keyrings
"${SUDO[@]}" curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
    -o /etc/apt/keyrings/docker.asc
"${SUDO[@]}" chmod a+r /etc/apt/keyrings/docker.asc

"${SUDO[@]}" tee /etc/apt/sources.list.d/docker.sources >/dev/null <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${ubuntu_codename}
Components: stable
Architectures: ${architecture}
Signed-By: /etc/apt/keyrings/docker.asc
EOF

"${SUDO[@]}" apt update
"${SUDO[@]}" apt install -y \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
