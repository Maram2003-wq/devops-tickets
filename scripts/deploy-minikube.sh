#!/usr/bin/env bash
# Déploie toute la plateforme sur Minikube : infra, Dapr, composants, microservices, ingress.
set -euo pipefail
cd "$(dirname "$0")/.."
NS=devops-tickets
SERVICES=(project-service ticket-service notification-service)

echo "==> Démarrage de Minikube"
minikube status >/dev/null 2>&1 || minikube start --cpus=4 --memory=6144
minikube addons enable ingress

echo "==> Installation de Dapr dans le cluster"
if ! kubectl get ns dapr-system >/dev/null 2>&1; then
  dapr init -k --wait
fi

echo "==> Namespace + infrastructure (PostgreSQL, RabbitMQ)"
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/infra/
kubectl -n $NS rollout status deploy/postgres --timeout=180s
kubectl -n $NS rollout status deploy/rabbitmq --timeout=240s

echo "==> Build des images dans le Docker de Minikube"
eval "$(minikube docker-env)"
for s in "${SERVICES[@]}"; do
  docker build -t devops-tickets/$s:dev services/$s
done

echo "==> Composants Dapr (secrets, state stores, pub/sub, résilience)"
kubectl apply -f k8s/dapr/

echo "==> Microservices + ingress"
for s in "${SERVICES[@]}"; do
  kubectl apply -f k8s/$s.yaml
done
kubectl apply -f k8s/ingress.yaml
for s in "${SERVICES[@]}"; do
  kubectl -n $NS rollout restart deploy/$s >/dev/null   # prend les images :dev reconstruites
  kubectl -n $NS rollout status deploy/$s --timeout=180s
done

IP=$(minikube ip)
cat <<MSG

✅ Plateforme déployée.
  kubectl get pods -n $NS          # chaque service doit afficher 2/2 (app + daprd)
  Ajoute à /etc/hosts :  $IP tickets.local
  (sur Mac/Windows avec le driver Docker : lance 'minikube tunnel' et utilise 127.0.0.1)
  Test :  curl http://tickets.local/projects
  Dashboard Dapr :  dapr dashboard -k
MSG
