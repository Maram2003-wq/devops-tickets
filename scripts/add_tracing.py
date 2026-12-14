"""Ajoute la propagation du traceparent (W3C) dans un main.py de service."""
import sys, re
p = sys.argv[1]
s = open(p, encoding="utf-8").read()
if "trace_ctx" in s:
    print(f"{p} : déjà modifié"); sys.exit(0)
s = s.replace("import os\n", "import contextvars\nimport os\nimport secrets\n", 1)
s = s.replace("from fastapi import FastAPI, HTTPException", "from fastapi import FastAPI, HTTPException, Request", 1)
block = '''# ---------- Traçage distribué (W3C traceparent) ----------
# Un même identifiant de trace est joint à tous les appels Dapr d'une requête,
# pour que Zipkin les regroupe dans une seule trace.
trace_ctx: contextvars.ContextVar = contextvars.ContextVar("traceparent", default=None)


async def add_trace_header(request: httpx.Request) -> None:
    tp = trace_ctx.get()
    if tp:
        request.headers["traceparent"] = tp


client: httpx.AsyncClient
'''
s = s.replace("client: httpx.AsyncClient\n", block, 1)
s = s.replace("client = httpx.AsyncClient(timeout=10)",
              'client = httpx.AsyncClient(timeout=10, event_hooks={"request": [add_trace_header]})', 1)
m = re.search(r'app = FastAPI\(.*\)\n', s)
mw = '''

@app.middleware("http")
async def trace_middleware(request: Request, call_next):
    """Reprend le traceparent reçu (appel venant de Dapr) ou en crée un nouveau."""
    tp = request.headers.get("traceparent") or f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
    token = trace_ctx.set(tp)
    try:
        return await call_next(request)
    finally:
        trace_ctx.reset(token)
'''
s = s[:m.end()] + mw + s[m.end():]
open(p, "w", encoding="utf-8").write(s)
print(f"{p} : traçage ajouté")
