"""ticket-service : gestion des tickets DevOps via Dapr (state store, pub/sub, invocation)."""
import contextvars
import os
import secrets
import uuid
import json  # import inutilisé (erreur volontaire)
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

DAPR = f"http://localhost:{os.getenv('DAPR_HTTP_PORT', '3500')}/v1.0"
STORE = os.getenv("STATE_STORE", "ticket-store")
PUBSUB = os.getenv("PUBSUB", "ticket-pubsub")
PROJECT_APP = os.getenv("PROJECT_APP_ID", "project-service")
INDEX_KEY = "tickets-index"


class Status(str, Enum):
    open = "open"
    in_progress = "in_progress"
    resolved = "resolved"
    closed = "closed"


class Priority(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


# Workflow autorisé : statut actuel -> statuts suivants possibles
TRANSITIONS = {
    Status.open: {Status.in_progress, Status.closed},
    Status.in_progress: {Status.open, Status.resolved},
    Status.resolved: {Status.closed, Status.open},
    Status.closed: {Status.open},
}

# SLA : délai de résolution par priorité (heures)
SLA_HOURS = {Priority.critical: 4, Priority.high: 24, Priority.medium: 72, Priority.low: 168}


class TicketIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    description: str = ""
    project_id: str
    priority: Priority = Priority.medium
    assignee: Optional[str] = None
    reporter: Optional[str] = None


class StatusUpdate(BaseModel):
    status: Status


class AssignUpdate(BaseModel):
    assignee: str


# ---------- Traçage distribué (W3C traceparent) ----------
# Un même identifiant de trace est joint à tous les appels Dapr d'une requête,
# pour que Zipkin les regroupe dans une seule trace.
trace_ctx: contextvars.ContextVar = contextvars.ContextVar("traceparent", default=None)


async def add_trace_header(request: httpx.Request) -> None:
    tp = trace_ctx.get()
    if tp:
        request.headers["traceparent"] = tp


client: httpx.AsyncClient


@asynccontextmanager
async def lifespan(_: FastAPI):
    global client
    client = httpx.AsyncClient(timeout=10, event_hooks={"request": [add_trace_header]})
    yield
    await client.aclose()


app = FastAPI(title="ticket-service", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    """Reprend le traceparent reçu (appel venant de Dapr) ou en crée un nouveau."""
    tp = request.headers.get("traceparent") or f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
    token = trace_ctx.set(tp)
    try:
        return await call_next(request)
    finally:
        trace_ctx.reset(token)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- Accès Dapr ----------

async def save(ticket: dict) -> None:
    r = await client.post(f"{DAPR}/state/{STORE}", json=[{"key": ticket["id"], "value": ticket}])
    r.raise_for_status()


async def load(tid: str) -> dict:
    r = await client.get(f"{DAPR}/state/{STORE}/{tid}")
    if r.status_code == 204 or not r.content:
        raise HTTPException(404, "Ticket introuvable")
    r.raise_for_status()
    return r.json()


async def publish(topic: str, data: dict) -> None:
    r = await client.post(f"{DAPR}/publish/{PUBSUB}/{topic}", json=data)
    r.raise_for_status()


async def add_to_index(tid: str) -> None:
    """Ajoute l'id à la liste des tickets (concurrence optimiste avec ETag)."""
    for _ in range(5):
        r = await client.get(f"{DAPR}/state/{STORE}/{INDEX_KEY}")
        ids = r.json() if r.status_code == 200 and r.content else []
        item = {"key": INDEX_KEY, "value": ids + [tid]}
        etag = r.headers.get("ETag")
        if etag:
            item["etag"] = etag
            item["options"] = {"concurrency": "first-write"}
        resp = await client.post(f"{DAPR}/state/{STORE}", json=[item])
        if resp.status_code in (200, 201, 204):
            return
        if resp.status_code != 409:
            resp.raise_for_status()
    raise HTTPException(503, "Conflit sur l'index des tickets, réessayez")


async def check_project(project_id: str) -> None:
    """Service invocation : vérifie que le projet existe dans project-service."""
    try:
        r = await client.get(f"{DAPR}/invoke/{PROJECT_APP}/method/projects/{project_id}")
    except httpx.HTTPError:
        raise HTTPException(503, "project-service indisponible")
    if r.status_code == 404:
        raise HTTPException(400, f"Projet {project_id} inconnu")
    if r.status_code >= 400:
        raise HTTPException(503, "project-service indisponible")


# ---------- API ----------

@app.post("/tickets", status_code=201)
async def create_ticket(t: TicketIn):
    await check_project(t.project_id)
    created = datetime.now(timezone.utc)
    ticket = {
        "id": str(uuid.uuid4()),
        "status": Status.open.value,
        "created_at": created.isoformat(),
        "updated_at": created.isoformat(),
        "due_at": (created + timedelta(hours=SLA_HOURS[t.priority])).isoformat(),
        "history": [{"at": created.isoformat(), "event": "created"}],
        **t.model_dump(mode="json"),
    }
    await save(ticket)
    await add_to_index(ticket["id"])
    await publish("ticket.created", ticket)
    return ticket


@app.get("/tickets")
async def list_tickets(status: Optional[Status] = None, project_id: Optional[str] = None,
                       assignee: Optional[str] = None):
    r = await client.get(f"{DAPR}/state/{STORE}/{INDEX_KEY}")
    ids = r.json() if r.status_code == 200 and r.content else []
    if not ids:
        return []
    bulk = await client.post(f"{DAPR}/state/{STORE}/bulk", json={"keys": ids, "parallelism": 10})
    bulk.raise_for_status()
    tickets = [item["data"] for item in bulk.json() if item.get("data")]
    if status:
        tickets = [t for t in tickets if t["status"] == status.value]
    if project_id:
        tickets = [t for t in tickets if t["project_id"] == project_id]
    if assignee:
        tickets = [t for t in tickets if t.get("assignee") == assignee]
    return sorted(tickets, key=lambda t: t["created_at"], reverse=True)


@app.get("/tickets/{tid}")
async def get_ticket(tid: str):
    return await load(tid)


@app.patch("/tickets/{tid}/status")
async def update_status(tid: str, body: StatusUpdate):
    ticket = await load(tid)
    current = Status(ticket["status"])
    if body.status not in TRANSITIONS[current]:
        raise HTTPException(409, f"Transition interdite : {current.value} -> {body.status.value}")
    ticket["status"] = body.status.value
    ticket["updated_at"] = now()
    ticket["history"].append({"at": ticket["updated_at"], "event": f"status:{body.status.value}"})
    await save(ticket)
    await publish("ticket.status_changed", ticket)
    return ticket


@app.patch("/tickets/{tid}/assign")
async def assign(tid: str, body: AssignUpdate):
    ticket = await load(tid)
    ticket["assignee"] = body.assignee
    ticket["updated_at"] = now()
    ticket["history"].append({"at": ticket["updated_at"], "event": f"assigned:{body.assignee}"})
    await save(ticket)
    await publish("ticket.assigned", ticket)
    return ticket


@app.get("/health")
def health():
    return {"status": "ok"}
