#!/usr/bin/env python3
"""Gateway-Adm de SLOcade: Q1 (admision), Q4 (Fog), Q5 (Cloud) y Qdeg (degradacion).

Recibe del Edge POST /v1/cascade con {request, complexity, context, tape, force}.
Q1 sondea /metrics de vLLM en Fog y Cloud y lee, por nivel:
    vllm:num_requests_waiting
    vllm:kv_cache_usage_perc                    (o vllm:gpu_cache_usage_perc en versiones antiguas)
    delta(sum)/delta(count) de vllm:time_to_first_token_seconds   (media entre dos sondeos)
Un nivel esta "libre" si no hay cola, la KV cache esta por debajo del umbral y el TTFT medio
reciente tambien. Decision (PROPUESTA, umbrales por entorno):
    complexity high         -> Q5 si Cloud libre, si no Qdeg
    complexity medium       -> Q4 si Fog libre; si no Q5 si Cloud libre; si no Qdeg
    force fog|cloud         -> salta la admision (medida directa de una rama)
    Q4 o Q5 fallan/expiran  -> Q5 si procede, si no Qdeg
Qdeg construye una respuesta extractiva solo con la cinta (lecturas, etiqueta, umbrales).

Entorno: FOG_URL (generacion; :8002 si hay LiteLLM delante, :8001 si vLLM directo), FOG_METRICS_URL (vLLM del Fog, :8001),
FOG_API_KEY, CLOUD_URL, FOG_MODEL, CLOUD_MODEL, FOG_MAX_WAITING(0), FOG_MAX_KV(0.85),
FOG_MAX_TTFT(1.0 s), CLOUD_MAX_WAITING(2), CLOUD_MAX_KV(0.90), CLOUD_MAX_TTFT(3.0 s),
CLOUD_TIMEOUT(60), METRICS_TIMEOUT(2), FOG_MAX_TOKENS(96).
Requiere python3 con fastapi, httpx y uvicorn (no esta decidido en que imagen corre).
Arranque:  uvicorn gateway_adm:app --host 0.0.0.0 --port 8003
"""
import asyncio
import os
import re
import time

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse

FOG_URL = os.environ.get("FOG_URL", "http://167.155.27.2:8001").rstrip("/")
CLOUD_URL = os.environ.get("CLOUD_URL", "http://167.155.37.2:8002").rstrip("/")
FOG_METRICS_URL = os.environ.get("FOG_METRICS_URL", "").rstrip("/") or FOG_URL   # vLLM del Fog (:8001)
FOG_API_KEY = os.environ.get("FOG_API_KEY", "")   # clave maestra del LiteLLM del Fog (si hay)
FOG_MODEL = os.environ.get("FOG_MODEL", "Microsoft/Phi-3.5-mini-instruct")  # id servido por el Fog (comprobado en /v1/models)
CLOUD_MODEL = os.environ.get("CLOUD_MODEL", "Qwen/Qwen2.5-Coder-7B-Instruct")
LIM = {
    "fog": {"wait": float(os.environ.get("FOG_MAX_WAITING", "0")), "kv": float(os.environ.get("FOG_MAX_KV", "0.85")),
            "ttft": float(os.environ.get("FOG_MAX_TTFT", "1.0"))},
    "cloud": {"wait": float(os.environ.get("CLOUD_MAX_WAITING", "2")), "kv": float(os.environ.get("CLOUD_MAX_KV", "0.90")),
              "ttft": float(os.environ.get("CLOUD_MAX_TTFT", "3.0"))},
}
CLOUD_TIMEOUT = float(os.environ.get("CLOUD_TIMEOUT", "60"))
FOG_TIMEOUT = float(os.environ.get("FOG_TIMEOUT", "30"))
METRICS_TIMEOUT = float(os.environ.get("METRICS_TIMEOUT", "2"))
FOG_MAX_TOKENS = int(os.environ.get("FOG_MAX_TOKENS", "96"))

METRIC = re.compile(r"^(vllm:[A-Za-z0-9_]+)(?:\{[^}]*\})?\s+(\S+)\s*$", re.M)
_prev, _last_ttft = {}, {}
app = FastAPI(title="SLOcade Gateway-Adm")


def parse_metrics(text):
    out = {}
    for name, val in METRIC.findall(text):
        try:
            out[name] = out.get(name, 0.0) + float(val)
        except ValueError:
            pass
    return out


async def probe(name, url):
    """Q1: sondeo de /metrics. TTFT medio = delta(sum)/delta(count) respecto al sondeo anterior."""
    try:
        async with httpx.AsyncClient(timeout=METRICS_TIMEOUT) as c:
            r = await c.get(f"{url}/metrics")
        r.raise_for_status()
    except httpx.HTTPError as e:
        return {"nivel": name, "alcanzable": False, "libre": False, "error": type(e).__name__}
    m = parse_metrics(r.text)
    wait = m.get("vllm:num_requests_waiting")
    kv = m.get("vllm:kv_cache_usage_perc", m.get("vllm:gpu_cache_usage_perc"))
    s, n = m.get("vllm:time_to_first_token_seconds_sum"), m.get("vllm:time_to_first_token_seconds_count")
    ttft = _last_ttft.get(name)
    if s is not None and n is not None:
        ps, pn = _prev.get(name, (None, None))
        if pn is not None and n > pn:
            ttft = (s - ps) / (n - pn)
            _last_ttft[name] = ttft
        _prev[name] = (s, n)
    lim = LIM[name]
    libre = (wait is None or wait <= lim["wait"]) and (kv is None or kv < lim["kv"]) \
        and (ttft is None or ttft <= lim["ttft"])
    return {"nivel": name, "alcanzable": True, "libre": bool(libre), "waiting": wait, "kv": kv,
            "ttft_medio_s": None if ttft is None else round(ttft, 4)}


def with_context(body, ctx):
    b = dict(body)
    b.pop("stream_options", None)
    b["stream"] = False
    if ctx:
        sysmsg = {"role": "system", "content": "Reference context:\n" + "\n".join(f"- {c}" for c in ctx)}
        b["messages"] = [sysmsg] + list(b.get("messages", []))
    return b


async def generate(level, body, ctx):
    b = with_context(body, ctx)
    if level == "fog":
        url, timeout, model = FOG_URL, FOG_TIMEOUT, FOG_MODEL
        for k in ("max_tokens", "max_completion_tokens"):   # Q4: respuesta acotada
            if k in b:
                b[k] = min(int(b[k]), FOG_MAX_TOKENS)
        if "max_tokens" not in b and "max_completion_tokens" not in b:
            b["max_tokens"] = FOG_MAX_TOKENS
    else:
        url, timeout, model = CLOUD_URL, CLOUD_TIMEOUT, CLOUD_MODEL
    if model:
        b["model"] = model
    headers = {"Authorization": f"Bearer {FOG_API_KEY}"} if (level == "fog" and FOG_API_KEY) else {}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"{url}/v1/chat/completions", json=b, headers=headers)
        r.raise_for_status()
        # Si el Fog va detras de LiteLLM y desbordo al Cloud, lo dice esta cabecera
        fb = int(r.headers.get("x-litellm-attempted-fallbacks", "0") or 0)
        j = r.json()
        u = j.get("usage") or {}
        meta = {"model": j.get("model"), "prompt_tokens": u.get("prompt_tokens"),
                "completion_tokens": u.get("completion_tokens")}   # lo que contó el modelo, no una estimación
        return j["choices"][0]["message"]["content"], fb, meta
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        return None, 0, None


def degraded(tape, ctx):
    """Qdeg: respuesta extractiva segura, solo con la cinta (cifras y umbrales) o el contexto."""
    if tape.get("readings") and tape.get("label"):
        ev = tape.get("evidence") or []
        r = tape["readings"]
        reason = "; ".join(ev) + "." if ev else "all readings within limits: " + ", ".join(
            f"{k} {v}" for k, v in r.items()) + "."
        return f"SEVERITY: {tape['label']}\nREASON: {reason}"
    return ctx[0] if ctx else "No safe answer available."


@app.get("/healthz")
async def healthz():
    return {"ok": True, "fog": FOG_URL, "cloud": CLOUD_URL, "limites": LIM}


@app.get("/admission")
async def admission():
    fog, cloud = await asyncio.gather(probe("fog", FOG_METRICS_URL), probe("cloud", CLOUD_URL))
    return {"fog": fog, "cloud": cloud}


@app.post("/v1/cascade")
async def cascade(req: dict):
    t0 = time.perf_counter()
    body, ctx, tape = req["request"], req.get("context") or [], req.get("tape") or {}
    complexity, force = req.get("complexity", "medium"), req.get("force")
    path = ["Q1"]
    fog, cloud = await asyncio.gather(probe("fog", FOG_METRICS_URL), probe("cloud", CLOUD_URL))
    t_probe = time.perf_counter()
    adm = {"fog": fog, "cloud": cloud, "complexity": complexity, "force": force}

    if force == "fog":
        target = "fog"
    elif force == "cloud":
        target = "cloud"
    elif complexity == "high":
        target = "cloud" if cloud["libre"] else "deg"
    else:
        target = "fog" if fog["libre"] else ("cloud" if cloud["libre"] else "deg")
    adm["decision"] = target

    answer, upstream, usage = None, "deg", None
    if target == "fog":
        path.append("Q4")
        answer, fb, usage = await generate("fog", body, ctx)
        upstream = "fog"
        if answer is not None and fb > 0:      # el LiteLLM del Fog desbordo al Cloud
            path.append("Q5")
            upstream = "fog>cloud"
        if answer is None and not force and cloud["libre"]:
            target = "cloud"
    if target == "cloud" and answer is None:
        path.append("Q5")
        answer, _, usage = await generate("cloud", body, ctx)
        upstream = "cloud"
    if answer is None:
        path.append("Qdeg")
        answer, upstream, usage = degraded(tape, ctx), "deg", None
    t_end = time.perf_counter()
    timing = {"probe_ms": round((t_probe - t0) * 1000, 2), "gen_ms": round((t_end - t_probe) * 1000, 2)}
    return JSONResponse({"answer": answer, "upstream": upstream, "path": path, "admission": adm, "timing": timing, "usage": usage,
                         "latency_ms": round((t_end - t0) * 1000, 2)})
