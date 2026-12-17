#!/usr/bin/env python3
"""Facade del Edge-AI de SLOcade: maquina de estados Q0 -> Q2 -> Q3 -> (Qacc | Q1 -> Q6 -> Qacc).

    Q0   ingesta: valida, lee las cifras y calcula la etiqueta determinista (reglas SEC)
    Q2   RAG: FAISS + MiniLM, reordena y se queda con k=2            (rag.py)
    Q3   router: simple -> responde el Edge; medium/high -> escala   (router.py)
    Q1   (en el Gateway-Adm) admision, Q4 Fog, Q5 Cloud, Qdeg        (gateway_adm.py)
    Q6   auditoria numerica; si falla en Q4 se reescala a Q5         (audit.py)
    Qacc emite la respuesta y registra la traza

El Edge solo habla con el Gateway-Adm (cadena IoT <-> FRR-1 <-> Edge <-> Gateway <-> Fog/Cloud).

Importante para la medida: Q6 necesita la respuesta completa antes de emitirla, asi que con
`stream: true` el facade EMITE en streaming despues de auditar. El TTFT que mide GuideLLM
contra el Edge es, por tanto, la latencia de toda la cascada hasta Qacc.

Cabecera X-Force-Route: edge | fog | cloud  (medida directa de una rama; sin reescalado en Q6).

Entorno: GATEWAY_URL (http://167.155.47.1:8003 por defecto, comprobar), LOG_PATH, SEC_RULES,
EDGE_MODEL_ID, GATEWAY_TIMEOUT, AUDIT_REQUIRE_CITATION, y los de rag.py / router.py.
Arranque:  uvicorn edge_facade:app --host 0.0.0.0 --port 8000
"""
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

import sec
from audit import audit
from rag import Retriever
from router import Router

GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://167.155.47.1:8003").rstrip("/")
GATEWAY_TIMEOUT = float(os.environ.get("GATEWAY_TIMEOUT", "120"))
LOG_PATH = Path(os.environ.get("LOG_PATH", "/var/log/slocade/edge.jsonl"))
MODEL_ID = os.environ.get("EDGE_MODEL_ID", "Qwen/Qwen2.5-Coder-7B-Instruct")

RETRIEVER, ROUTER = Retriever(), Router()
app = FastAPI(title="SLOcade Edge-AI facade")


def log(rec):
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def rag_query(text, readings, label):
    """Para telemetria la consulta es la etiqueta y las magnitudes en alerta (no las cifras)."""
    if readings is None:
        return text
    over = [e.split()[0] for e in sec.evidence(readings, label)] or list(sec.RULES)
    return f"{label} limits thresholds " + " ".join(over)


@app.get("/healthz")
async def healthz():
    return {"ok": True, "gateway": GATEWAY_URL, "rules": sec.RULES_SOURCE,
            "rag": {**RETRIEVER.impl, "corpus": RETRIEVER.corpus, "notes": RETRIEVER.notes},
            "router": {"impl": ROUTER.impl, "notes": ROUTER.notes}}


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/v1/models")
async def models():  # el Edge no ve a Cloud: anuncia el modelo configurado
    return {"object": "list", "data": [{"id": MODEL_ID, "object": "model"}]}


def sse(obj):
    return b"data: " + (obj if isinstance(obj, bytes) else json.dumps(obj).encode()) + b"\n\n"


def reply(body, text, headers):
    rid, created, model = f"chatcmpl-edge-{uuid.uuid4().hex[:12]}", int(time.time()), body.get("model", MODEL_ID)
    n = len(text.split())
    if body.get("stream"):
        def gen():
            b = {"id": rid, "object": "chat.completion.chunk", "created": created, "model": model}
            yield sse({**b, "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": None}]})
            for w in re.findall(r"\S+\s*", text):
                yield sse({**b, "choices": [{"index": 0, "delta": {"content": w}, "finish_reason": None}]})
            yield sse({**b, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
            if (body.get("stream_options") or {}).get("include_usage"):
                yield sse({**b, "choices": [], "usage": {"prompt_tokens": 0, "completion_tokens": n, "total_tokens": n}})
            yield b"data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream", headers=headers)
    return JSONResponse({"id": rid, "object": "chat.completion", "created": created, "model": model,
                         "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 0, "completion_tokens": n, "total_tokens": n}}, headers=headers)


async def call_gateway(payload):
    try:
        async with httpx.AsyncClient(timeout=GATEWAY_TIMEOUT) as c:
            r = await c.post(f"{GATEWAY_URL}/v1/cascade", json=payload)
        if r.status_code == 200:
            return r.json()
    except httpx.HTTPError:
        pass
    return None


@app.post("/v1/chat/completions")
async def chat(request: Request):
    t0 = time.perf_counter()
    trace = []

    def step(state, **kw):
        trace.append({"state": state, "t_ms": round((time.perf_counter() - t0) * 1000, 2), **kw})

    body = await request.json()
    forced = (request.headers.get("x-force-route") or "").lower() or None

    # ---- Q0 ----
    text = sec.user_text(body)
    if not text:
        return JSONResponse({"error": "sin mensaje de usuario"}, status_code=400)
    readings = sec.parse_readings(text)
    label = sec.severity(readings) if readings else None
    step("Q0", label=label, lecturas=readings is not None)

    # ---- Q2 ----
    ctx = await run_in_threadpool(RETRIEVER.retrieve, rag_query(text, readings, label))
    step("Q2", ids=[c["id"] for c in ctx], scores=[c["score"] for c in ctx])

    # ---- Q3 ----
    cls = await run_in_threadpool(ROUTER.classify, text, label)
    if forced == "edge":
        cls = "simple"
    elif forced in ("fog", "cloud"):
        cls = "medium" if cls == "simple" else cls
    if cls == "simple" and readings is None:
        cls = "medium"  # el Edge solo sabe responder telemetria con lecturas
    step("Q3", cls=cls, impl=ROUTER.impl)

    final, route, aud = None, None, None
    if cls == "simple":
        final, route = sec.extractive_answer(readings, label), "edge"
    else:
        # ---- Q1 (Gateway) ----
        tape = {"readings": readings, "label": label,
                "evidence": sec.evidence(readings, label) if readings else []}
        payload = {"request": body, "complexity": cls, "context": [c["text"] for c in ctx],
                   "tape": tape, "force": forced if forced in ("fog", "cloud") else None}
        res = await call_gateway(payload)
        if res is None:
            step("Q1", error="gateway_inalcanzable")
            final = sec.extractive_answer(readings, label) if readings else None
            route = "edge-seguro"
            if final is None:
                return JSONResponse({"error": "gateway inalcanzable"}, status_code=502)
        else:
            step("Q1", path=res["path"], upstream=res["upstream"], admision=res.get("admission"))
            # ---- Q6 ----
            aud = audit(res["answer"], readings, label)
            step("Q6", ok=aud["ok"], razones=aud["reasons"], citadas=aud["cited"],
                 etiqueta_corregida=aud["label_corrected"], aplica=aud["applies"])
            route = res["upstream"]
            if not aud["ok"] and res["upstream"] == "fog" and not forced:
                step("Q5", motivo="reescalado_desde_Q4")
                res = await call_gateway({**payload, "force": "cloud"})
                if res is not None:
                    step("Q1", path=res["path"], upstream=res["upstream"], admision=res.get("admission"))
                    aud = audit(res["answer"], readings, label)
                    step("Q6", ok=aud["ok"], razones=aud["reasons"], citadas=aud["cited"],
                         etiqueta_corregida=aud["label_corrected"], aplica=aud["applies"])
                    route = res["upstream"] + "(reescalado)"
            if not aud["ok"]:
                final, route = sec.extractive_answer(readings, label), "edge-seguro"
            else:
                final = aud["text"]

    step("Qacc", ruta=route)
    log({"ts": time.time(), "prompt_sha256": hashlib.sha256(text.encode()).hexdigest(),
         "label_q0": label, "complexity": cls, "route": route, "stream": bool(body.get("stream")),
         "latency_ms": trace[-1]["t_ms"], "router_impl": ROUTER.impl, "rag_impl": RETRIEVER.impl,
         "audit_ok": None if aud is None else aud["ok"],
         "label_corrected": None if aud is None else aud["label_corrected"], "trace": trace})
    return reply(body, final, {"x-slocade-route": route, "x-slocade-label": str(label)})
