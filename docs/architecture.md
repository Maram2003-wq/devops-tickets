# Architecture technique

## Vue d'ensemble

```mermaid
flowchart TB
    FE[Frontend / curl] --> ING[Ingress NGINX<br/>tickets.local]
    subgraph K8S[Cluster Kubernetes - namespace devops-tickets]
        ING --> TS[ticket-service + daprd]
        ING --> PS[project-service + daprd]
        ING --> NS[notification-service + daprd]
        TS -- "invocation (mTLS)" --> PS
        TS -- "state: ticket-store" --> PG[(PostgreSQL)]
        PS -- "state: project-store" --> PG
        TS -- "publish ticket.*" --> RMQ[[RabbitMQ]]
        RMQ -- "subscribe" --> NS
    end
    NS --> SLACK[Slack webhook]
    DAPR[Dapr control plane<br/>dapr-system] -. injecte sidecars .-> K8S
```

| Service | Responsabilité | Briques Dapr | Endpoints |
|---|---|---|---|
| project-service | Projets et équipes | State (`project-store`), transactions | `POST/GET /projects`, `GET /projects/{id}` |
| ticket-service | Cycle de vie des tickets, workflow, SLA | State (`ticket-store`), invocation, publish | `POST/GET /tickets`, `GET /tickets/{id}`, `PATCH /tickets/{id}/status`, `PATCH /tickets/{id}/assign` |
| notification-service | Alertes (logs + Slack) | Subscribe (`ticket-pubsub`) | `GET /notifications` |

## Événements (topic → payload = ticket complet)

| Topic | Émis quand | Consommateurs |
|---|---|---|
| `ticket.created` | création | notification-service (futur : search-service) |
| `ticket.status_changed` | changement de statut | notification-service |
| `ticket.assigned` | assignation | notification-service |

## Workflow des tickets

```mermaid
stateDiagram-v2
    [*] --> open
    open --> in_progress
    open --> closed
    in_progress --> open
    in_progress --> resolved
    resolved --> closed
    resolved --> open
    closed --> open
```

SLA (champ `due_at`) : critical 4 h, high 24 h, medium 72 h, low 168 h.

## Modèle de données

Modèle logique (documents JSON) :

```mermaid
erDiagram
    PROJECT ||--o{ TICKET : contient
    PROJECT {
        uuid id PK
        string key "ex: OPS"
        string name
        string description
        string[] members
        timestamp created_at
    }
    TICKET {
        uuid id PK
        uuid project_id FK
        string title
        string description
        enum priority "low|medium|high|critical"
        enum status "open|in_progress|resolved|closed"
        string assignee
        string reporter
        timestamp created_at
        timestamp updated_at
        timestamp due_at "SLA"
        json history "journal des changements"
    }
```

Stockage physique : le composant Dapr `state.postgresql` crée une table clé/valeur par
state store (`tickets_state`, `projects_state`) avec une colonne `value` en JSONB.
Chaque ticket est une ligne ; la clé `tickets-index` contient la liste des ids.

Requêtes de reporting directement en SQL :

```sql
-- Nombre de tickets ouverts par priorité
SELECT value->>'priority' AS priorite, count(*)
FROM tickets_state
WHERE key LIKE 'ticket-service||%' AND value->>'status' IN ('open','in_progress')
GROUP BY 1;

-- Tickets hors SLA
SELECT value->>'title', value->>'due_at'
FROM tickets_state
WHERE value ? 'due_at'
  AND (value->>'due_at')::timestamptz < now()
  AND value->>'status' NOT IN ('resolved','closed');
```

> L'index par clé convient pour quelques milliers de tickets. Au-delà, ajouter un
> search-service abonné à `ticket.*` qui indexe dans Elasticsearch/OpenSearch.

## Choix techniques

- **Base par service** : chaque state store est restreint (`scopes`) à un seul service.
- **Asynchrone par défaut** : seule la vérification du projet est synchrone ; les
  notifications passent par RabbitMQ, donc une panne de notification-service ne bloque
  pas la création de tickets.
- **Résilience** : `k8s/dapr/resiliency.yaml` (timeouts, retries exponentiels, circuit breaker).
- **Sécurité** : mTLS automatique entre sidecars Dapr ; secrets lus via `secretKeyRef`.
- **Portabilité** : Redis en local, PostgreSQL/RabbitMQ sur Kubernetes, sans changer le code.
