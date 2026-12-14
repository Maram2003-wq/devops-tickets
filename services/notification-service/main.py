"""notification-service : abonné aux événements tickets via Dapr pub/sub."""
import logging
import os
from collections import deque
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Request

PUBSUB = os.getenv("PUBSUB", "ticket-pubsub")
SLACK_WEBHOOK_URL = os.getenv("SLACK_WEBHOOK_URL", "")

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("notification-service")

app = FastAPI(title="notification-service", version="1.0.0")
recent: deque = deque(maxlen=50)  # dernières notifications, pour la démo


@app.get("/dapr/subscribe")
def subscribe():
    """Dapr appelle cette route au démarrage pour connaître les abonnements."""
    return [
        {"pubsubname": PUBSUB, "topic": "ticket.created", "route": "/events/created"},
        {"pubsubname": PUBSUB, "topic": "ticket.status_changed", "route": "/events/status"},
        {"pubsubname": PUBSUB, "topic": "ticket.assigned", "route": "/events/assigned"},
        {"pubsubname": PUBSUB, "topic": "ticket.sla_breached", "route": "/events/sla"},
    ]


async def notify(text: str) -> dict:
    recent.appendleft({"at": datetime.now(timezone.utc).isoformat(), "text": text})
    log.info(text)
    if SLACK_WEBHOOK_URL:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                (await c.post(SLACK_WEBHOOK_URL, json={"text": text})).raise_for_status()
        except httpx.HTTPError as e:
            log.warning("Envoi Slack échoué : %s", e)
            return {"status": "RETRY"}  # Dapr renverra l'événement
    return {"status": "SUCCESS"}


@app.post("/events/created")
async def on_created(req: Request):
    t = (await req.json())["data"]
    return await notify(f"🆕 [{t['priority'].upper()}] Nouveau ticket « {t['title']} » ({t['id'][:8]}), "
                        f"échéance SLA {t['due_at'][:16]}")


@app.post("/events/status")
async def on_status(req: Request):
    t = (await req.json())["data"]
    return await notify(f"🔄 Ticket « {t['title']} » ({t['id'][:8]}) -> {t['status']}")


@app.post("/events/assigned")
async def on_assigned(req: Request):
    t = (await req.json())["data"]
    return await notify(f"👤 Ticket « {t['title']} » ({t['id'][:8]}) assigné à {t['assignee']}")


@app.post("/events/sla")
async def on_sla_breached(req: Request):
    t = (await req.json())["data"]
    return await notify(f"🚨 SLA DÉPASSÉ [{t['priority'].upper()}] « {t['title']} » ({t['id'][:8]}), "
                        f"en retard de {t['late_minutes']} min, assigné à {t.get('assignee') or 'personne'}")


@app.get("/notifications")
def list_notifications():
    return list(recent)


@app.get("/health")
def health():
    return {"status": "ok"}
