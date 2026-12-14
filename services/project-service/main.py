"""project-service : projets et équipes, stockés via le state store Dapr."""
import contextvars
import os
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

DAPR = f"http://localhost:{os.getenv('DAPR_HTTP_PORT', '3500')}/v1.0"
STORE = os.getenv("STATE_STORE", "project-store")
INDEX_KEY = "projects-index"


class ProjectIn(BaseModel):
    key: str = Field(min_length=2, max_length=10, pattern=r"^[A-Z0-9]+$", examples=["OPS"])
    name: str = Field(min_length=2, max_length=100)
    description: str = ""
    members: list[str] = []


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


app = FastAPI(title="project-service", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    """Reprend le traceparent reçu (appel venant de Dapr) ou en crée un nouveau."""
    tp = request.headers.get("traceparent") or f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
    token = trace_ctx.set(tp)
    try:
        return await call_next(request)
    finally:
        trace_ctx.reset(token)


async def get_index() -> tuple[list, str | None]:
    r = await client.get(f"{DAPR}/state/{STORE}/{INDEX_KEY}")
    ids = r.json() if r.status_code == 200 and r.content else []
    return ids, r.headers.get("ETag")


@app.post("/projects", status_code=201)
async def create_project(p: ProjectIn):
    project = {"id": str(uuid.uuid4()), "created_at": datetime.now(timezone.utc).isoformat(),
               **p.model_dump()}
    for _ in range(5):
        ids, etag = await get_index()
        index_item = {"key": INDEX_KEY, "value": ids + [project["id"]]}
        if etag:
            index_item["etag"] = etag
            index_item["options"] = {"concurrency": "first-write"}
        # Projet + index enregistrés ensemble dans une transaction Dapr
        r = await client.post(f"{DAPR}/state/{STORE}/transaction", json={"operations": [
            {"operation": "upsert", "request": {"key": project["id"], "value": project}},
            {"operation": "upsert", "request": index_item},
        ]})
        if r.status_code in (200, 201, 204):
            return project
        if r.status_code != 409:
            r.raise_for_status()
    raise HTTPException(503, "Conflit sur l'index des projets, réessayez")


@app.get("/projects")
async def list_projects():
    ids, _ = await get_index()
    if not ids:
        return []
    r = await client.post(f"{DAPR}/state/{STORE}/bulk", json={"keys": ids, "parallelism": 10})
    r.raise_for_status()
    return [item["data"] for item in r.json() if item.get("data")]


@app.get("/projects/{pid}")
async def get_project(pid: str):
    r = await client.get(f"{DAPR}/state/{STORE}/{pid}")
    if r.status_code == 204 or not r.content:
        raise HTTPException(404, "Projet introuvable")
    r.raise_for_status()
    return r.json()


@app.get("/health")
def health():
    return {"status": "ok"}
