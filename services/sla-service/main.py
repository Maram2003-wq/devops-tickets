"""sla-service : détecte les tickets en retard sur leur SLA.

Déclenché chaque minute par un *cron binding* Dapr (composant « sla-check »).
Pour chaque ticket actif dont l'échéance (due_at) est dépassée, publie une seule fois
l'événement « ticket.sla_breached ».
"""
import contextvars
import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

import httpx
from fastapi import FastAPI, Request

DAPR = f"http://localhost:{os.getenv('DAPR_HTTP_PORT', '3500')}/v1.0"
STORE = os.getenv("STATE_STORE", "sla-store")
PUBSUB = os.getenv("PUBSUB", "ticket-pubsub")
TICKET_APP = os.getenv("TICKET_APP_ID", "ticket-service")
ACTIVE_STATUSES = {"open", "in_progress"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("sla-service")

# ---------- Traçage distribué (W3C traceparent) ----------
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


app = FastAPI(title="sla-service", version="1.0.0", lifespan=lifespan)
last_run: dict = {}


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    tp = request.headers.get("traceparent") or f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
    token = trace_ctx.set(tp)
    try:
        return await call_next(request)
    finally:
        trace_ctx.reset(token)


# ---------- Accès Dapr ----------

async def already_alerted(ticket_id: str) -> bool:
    r = await client.get(f"{DAPR}/state/{STORE}/alerted-{ticket_id}")
    return r.status_code == 200 and bool(r.content)


async def mark_alerted(ticket_id: str, at: datetime) -> None:
    r = await client.post(f"{DAPR}/state/{STORE}",
                          json=[{"key": f"alerted-{ticket_id}", "value": {"at": at.isoformat()}}])
    r.raise_for_status()


async def publish(topic: str, data: dict) -> None:
    r = await client.post(f"{DAPR}/publish/{PUBSUB}/{topic}", json=data)
    r.raise_for_status()


# ---------- Cron binding ----------

@app.options("/sla-check")
def sla_check_options():
    """Au démarrage, Dapr vérifie avec OPTIONS que l'application écoute ce binding."""
    return {}


@app.post("/sla-check")
async def sla_check(at: Optional[datetime] = None):
    """Appelé par Dapr chaque minute. Le paramètre `at` (facultatif) permet de
    simuler une autre heure pour les tests : POST /sla-check?at=2026-12-14T20:00:00Z"""
    now = at or datetime.now(timezone.utc)

    # Service invocation : la liste des tickets vient de ticket-service
    r = await client.get(f"{DAPR}/invoke/{TICKET_APP}/method/tickets")
    r.raise_for_status()
    tickets = r.json()

    overdue = [t for t in tickets
               if t["status"] in ACTIVE_STATUSES and datetime.fromisoformat(t["due_at"]) < now]

    new_alerts = []
    for t in overdue:
        if await already_alerted(t["id"]):
            continue                      # une seule alerte par ticket
        late = now - datetime.fromisoformat(t["due_at"])
        event = {**t, "late_minutes": int(late.total_seconds() // 60), "checked_at": now.isoformat()}
        await publish("ticket.sla_breached", event)
        await mark_alerted(t["id"], now)
        new_alerts.append(t["id"])
        log.warning("SLA dépassé : %s (%s), en retard de %s min", t["title"], t["id"][:8], event["late_minutes"])

    last_run.update({"at": now.isoformat(), "checked": len(tickets),
                     "overdue": len(overdue), "new_alerts": new_alerts})
    log.info("Vérification SLA : %s tickets, %s en retard, %s nouvelle(s) alerte(s)",
             len(tickets), len(overdue), len(new_alerts))
    return last_run


@app.get("/sla/status")
def sla_status():
    """Résultat de la dernière vérification."""
    return last_run or {"message": "aucune vérification pour l'instant"}


@app.get("/health")
def health():
    return {"status": "ok"}
