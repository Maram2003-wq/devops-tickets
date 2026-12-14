# devops-tickets

[![CI](https://github.com/Maram2003-wq/devops-tickets/actions/workflows/ci.yml/badge.svg)](https://github.com/Maram2003-wq/devops-tickets/actions/workflows/ci.yml)

Plateforme de gestion de tickets DevOps en microservices, avec **Kubernetes** et **Dapr**.

- `project-service` : projets et équipes
- `ticket-service` : tickets, workflow de statuts, SLA, assignation
- `notification-service` : notifications sur les événements (logs + Slack optionnel)

Architecture détaillée et modèle de données : [docs/architecture.md](docs/architecture.md)

## Structure

```
devops-tickets/
├── services/
│   ├── ticket-service/        main.py, Dockerfile, requirements.txt
│   ├── project-service/
│   └── notification-service/
├── components/                composants Dapr pour le dev local (Redis)
├── dapr.yaml                  lancement local des 3 services (dapr run -f .)
├── k8s/
│   ├── namespace.yaml
│   ├── infra/                 PostgreSQL, RabbitMQ
│   ├── dapr/                  secrets, state stores, pub/sub, résilience
│   ├── *-service.yaml         Deployments + Services annotés Dapr
│   └── ingress.yaml
├── scripts/
│   ├── deploy-minikube.sh     déploiement complet
│   └── demo.sh                scénario de test de bout en bout
├── docs/architecture.md
└── .github/workflows/ci.yml   lint, validation des manifestes, build + push GHCR
```

## Prérequis

- Docker, Python 3.12
- [Dapr CLI](https://docs.dapr.io/getting-started/install-dapr-cli/)
- Pour Kubernetes : [Minikube](https://minikube.sigs.k8s.io/) et kubectl

Sur Ubuntu, tout s'installe en une commande :

```bash
./scripts/install-ubuntu.sh
newgrp docker        # ou déconnexion / reconnexion
```

## 1. Lancer en local (sans Kubernetes)

```bash
dapr init                                   # installe Redis, Zipkin et le runtime Dapr en local
source .venv/bin/activate                   # créé par install-ubuntu.sh (sinon : python3 -m venv .venv)
dapr run -f .                               # démarre les 3 services + leurs sidecars

# dans un autre terminal
./scripts/demo.sh http://localhost:8002 http://localhost:8001 http://localhost:8003
```

Documentation interactive des API : http://localhost:8001/docs, http://localhost:8002/docs

## 2. Déployer sur Kubernetes (Minikube)

```bash
./scripts/deploy-minikube.sh
echo "$(minikube ip) tickets.local" | sudo tee -a /etc/hosts
./scripts/demo.sh
```

Vérifications utiles :

```bash
kubectl get pods -n devops-tickets                    # 2/2 = application + sidecar daprd
kubectl logs -n devops-tickets deploy/notification-service -c notification-service -f
kubectl logs -n devops-tickets deploy/ticket-service -c daprd    # logs du sidecar
dapr dashboard -k                                     # composants, apps, configuration
kubectl port-forward -n devops-tickets svc/rabbitmq 15672  # UI RabbitMQ (app / app)
```

Notifications Slack (optionnel) :

```bash
kubectl create secret generic slack-webhook -n devops-tickets --from-literal=url=https://hooks.slack.com/services/XXX
kubectl rollout restart deploy/notification-service -n devops-tickets
```

## API

| Méthode | Route | Corps |
|---|---|---|
| POST | `/projects` | `{"key":"OPS","name":"Plateforme DevOps","members":["amira"]}` |
| GET | `/projects`, `/projects/{id}` | |
| POST | `/tickets` | `{"title":"...","project_id":"...","priority":"high","assignee":"..."}` |
| GET | `/tickets?status=open&project_id=...&assignee=...` | |
| GET | `/tickets/{id}` | |
| PATCH | `/tickets/{id}/status` | `{"status":"in_progress"}` (transitions contrôlées, 409 sinon) |
| PATCH | `/tickets/{id}/assign` | `{"assignee":"youssef"}` |
| GET | `/notifications` | dernières notifications reçues |

## Aller plus loin

- auth-service avec **Keycloak** + validation JWT à l'ingress (oauth2-proxy)
- comment-service et search-service (abonné à `ticket.*`, index Elasticsearch)
- Observabilité : Prometheus + Grafana (métriques Dapr), Jaeger/Zipkin (traces)
- GitOps avec **ArgoCD** et packaging **Helm**
- Production : secrets via External Secrets/Vault, PostgreSQL managé, HPA sur les services
