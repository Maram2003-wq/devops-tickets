#!/usr/bin/env bash
# Installe tous les outils nécessaires sur Ubuntu 22.04 / 24.04 :
# Docker, kubectl, Minikube, Dapr CLI, Python (venv) + dépendances du projet.
set -euo pipefail
cd "$(dirname "$0")/.."
ARCH=$(dpkg --print-architecture)   # amd64 ou arm64

echo "==> Paquets de base"
sudo apt-get update
sudo apt-get install -y curl wget git unzip ca-certificates python3 python3-venv python3-pip conntrack

echo "==> Docker"
if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sudo sh
fi
sudo usermod -aG docker "$USER"

echo "==> kubectl"
if ! command -v kubectl >/dev/null; then
  V=$(curl -Ls https://dl.k8s.io/release/stable.txt)
  curl -fsSLo /tmp/kubectl "https://dl.k8s.io/release/$V/bin/linux/$ARCH/kubectl"
  sudo install -m 0755 /tmp/kubectl /usr/local/bin/kubectl
fi

echo "==> Minikube"
if ! command -v minikube >/dev/null; then
  curl -fsSLo /tmp/minikube "https://storage.googleapis.com/minikube/releases/latest/minikube-linux-$ARCH"
  sudo install -m 0755 /tmp/minikube /usr/local/bin/minikube
fi

echo "==> Dapr CLI"
if ! command -v dapr >/dev/null; then
  wget -q https://raw.githubusercontent.com/dapr/cli/master/install/install.sh -O - | /bin/bash
fi

echo "==> Environnement Python du projet (.venv)"
python3 -m venv .venv
.venv/bin/pip install -q -r services/ticket-service/requirements.txt

cat <<MSG

✅ Outils installés :
  $(docker --version 2>/dev/null)
  kubectl $(kubectl version --client -o yaml 2>/dev/null | grep gitVersion | awk '{print $2}')
  $(minikube version --short 2>/dev/null)
  $(dapr --version 2>/dev/null | head -1)

⚠️  Pour utiliser docker sans sudo : déconnecte-toi puis reconnecte-toi
    (ou lance 'newgrp docker' dans ce terminal).
MSG
