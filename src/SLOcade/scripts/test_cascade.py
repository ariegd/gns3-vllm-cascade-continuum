#!/usr/bin/env python3
"""Prueba de la cascada Edge -> Gateway -> Fog/Cloud con upstreams simulados (sin GPU ni red).
Uso:  python3 test_cascade.py      (necesita fastapi, httpx, uvicorn, numpy; faiss opcional)
Los modelos reales (MiniLM, reranker, DistilBERT) NO se prueban aqui: se usa el sustituto."""
import json
import os
import subprocess
import sys
import tempfile
import time

import httpx

HERE = os.path.dirname(os.path.abspath(__file__))


def where(name):
    """Carpeta que contiene `name`: la de este script o una subcarpeta (scripts/<Nodo>/)."""
    for d in [HERE] + sorted(os.path.join(HERE, x) for x in os.listdir(HERE)):
        if os.path.isfile(os.path.join(d, name)):
            return d
    raise SystemExit(f"no encuentro {name} en {HERE} ni en sus subcarpetas")
tmp = tempfile.mkdtemp()
LOG = f"{tmp}/edge.jsonl"
PY = sys.executable

MOCK = r'''
import json, os, re
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, JSONResponse
NAME = os.environ["NAME"]
S = {"waiting": 0, "kv": 0.1, "mode": "ok", "gen": 0, "last_max": None}
app = FastAPI()
@app.post("/_mode")
async def mode(r: Request):
    S.update(await r.json()); S["gen"] = 0; return S
@app.get("/_state")
async def state(): return S
@app.get("/metrics")
async def metrics():
    return PlainTextResponse(
        f'vllm:num_requests_waiting{{model_name="m"}} {S["waiting"]}\n'
        f'vllm:kv_cache_usage_perc{{model_name="m"}} {S["kv"]}\n'
        'vllm:time_to_first_token_seconds_sum{model_name="m"} 5.0\n'
        'vllm:time_to_first_token_seconds_count{model_name="m"} 10.0\n')
@app.post("/v1/chat/completions")
async def c(r: Request):
    b = await r.json(); S["gen"] += 1
    S["last_max"] = b.get("max_tokens") or b.get("max_completion_tokens")
    if S["mode"] == "fail":
        return JSONResponse({"error": "boom"}, status_code=500)
    hdr = {"x-litellm-attempted-fallbacks": "1"} if S["mode"] == "overflow" else {}
    text = " ".join(m["content"] if isinstance(m["content"], str) else "".join(p.get("text", "") for p in m["content"])
                    for m in b["messages"])
    v = float(re.search(r"vibration: ([\d.]+)", text).group(1)) if "vibration:" in text else 0.0
    if S["mode"] == "bad": v += 0.7
    msg = f"SEVERITY: NOMINAL\nREASON: {NAME} saw vibration {v:.2f} mm/s." if "vibration:" in text else f"{NAME} answer"
    return JSONResponse({"model": "mock-model", "usage": {"prompt_tokens": 120, "completion_tokens": 17, "total_tokens": 137},
                         "choices": [{"message": {"role": "assistant", "content": msg}}]}, headers=hdr)
'''
open(f"{tmp}/mock.py", "w").write(MOCK)


def prompt(vib, temp, pres, hum):
    return (f"Industrial plant monitoring. Latest sensor readings (x):\n- CNC-04 vibration: {vib:.2f} mm/s\n"
            f"- FURN-02 temperature: {temp:.1f} celsius\n- HYD-07 pressure: {pres:.2f} bar\n"
            f"- PAINT-01 humidity: {hum:.1f} percent\nReply in exactly two lines...")


def body(text, stream=False):
    return {"model": "m", "messages": [{"role": "user", "content": [{"type": "text", "text": text}]}],
            "stream": stream, "max_completion_tokens": 200}


NOMINAL, WARNING = prompt(1.0, 60, 8, 40), prompt(3.0, 60, 8, 40)
CRITICAL, COMPOUND = prompt(5.0, 60, 8, 40), prompt(3.0, 80, 8, 40)
E = "http://127.0.0.1:9200/v1/chat/completions"
procs, ok = [], True


def mode(port, **kw):
    httpx.post(f"http://127.0.0.1:{port}/_mode", json={"waiting": 0, "kv": 0.1, "mode": "ok", **kw}, timeout=5)


def state(port):
    return httpx.get(f"http://127.0.0.1:{port}/_state", timeout=5).json()


def ask(text, **kw):
    r = httpx.post(E, json=body(text), timeout=30, **kw)
    return r.headers.get("x-slocade-route"), r.json()["choices"][0]["message"]["content"]


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("OK    " if cond else "FALLA "), name, extra)


def spawn(app, port, env):
    procs.append(subprocess.Popen([PY, "-m", "uvicorn", "--app-dir", app[0], app[1], "--port", str(port),
                                   "--log-level", "error"], env={**os.environ, **env}))


def wait(port, path):
    for _ in range(80):
        try:
            if httpx.get(f"http://127.0.0.1:{port}{path}", timeout=1).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.25)
    raise SystemExit(f"no arranca el puerto {port}")


try:
    spawn((tmp, "mock:app"), 9101, {"NAME": "cloud"})
    spawn((tmp, "mock:app"), 9102, {"NAME": "fog"})
    spawn((where("gateway_adm.py"), "gateway_adm:app"), 9300, {"CLOUD_URL": "http://127.0.0.1:9101", "FOG_URL": "http://127.0.0.1:9102"})
    spawn((where("edge_facade.py"), "edge_facade:app"), 9200, {"GATEWAY_URL": "http://127.0.0.1:9300", "LOG_PATH": LOG,
                                            "SEC_RULES": "/no/existe", "RAG_EMBEDDER": "hash", "RAG_RERANKER": "overlap",
                                            "HF_HUB_OFFLINE": "1"})
    for p, path in ((9101, "/_state"), (9102, "/_state"), (9300, "/healthz"), (9200, "/healthz")):
        wait(p, path)
    print("healthz edge:", json.dumps(httpx.get("http://127.0.0.1:9200/healthz").json())[:230])

    mode(9101); mode(9102)
    route, txt = ask(NOMINAL)
    check("A  NOMINAL se responde en el Edge sin tocar Fog ni Cloud",
          route == "edge" and txt.startswith("SEVERITY: NOMINAL") and state(9101)["gen"] == 0 and state(9102)["gen"] == 0)

    mode(9101); mode(9102)
    route, txt = ask(CRITICAL)
    check("B  CRITICAL -> Cloud (Q5) y etiqueta corregida por Q6", route == "cloud" and txt.startswith("SEVERITY: CRITICAL")
          and "cloud saw vibration 5.00" in txt, repr(txt))

    mode(9101); mode(9102)
    route, txt = ask(WARNING)
    check("C  WARNING con Fog libre -> Fog (Q4) con max_tokens <= 96",
          route == "fog" and state(9102)["last_max"] <= 96, f"max={state(9102)['last_max']}")

    mode(9101); mode(9102, waiting=5)
    route, txt = ask(WARNING)
    check("D  Fog saturado (cola 5) -> Cloud", route == "cloud")

    mode(9101, waiting=9); mode(9102, waiting=5)
    route, txt = ask(WARNING)
    check("E  Fog y Cloud saturados -> Qdeg extractivo, sin generar",
          route == "edge-seguro" or ("above 2.8" in txt and state(9101)["gen"] == 0 and state(9102)["gen"] == 0), f"{route} {txt!r}")

    mode(9101); mode(9102, mode="bad")
    route, txt = ask(WARNING)
    check("F  Fog altera una cifra -> Q6 falla -> reescala a Cloud",
          route == "cloud(reescalado)" and "cloud saw vibration 3.00" in txt, f"{route} {txt!r}")

    mode(9101, mode="fail"); mode(9102)
    route, txt = ask(CRITICAL)
    check("G  Cloud cae (500) -> Qdeg extractivo", "above 4.5" in txt, f"{route} {txt!r}")

    mode(9101); mode(9102)
    route, txt = ask(NOMINAL, headers={"x-force-route": "cloud"})
    check("H  X-Force-Route=cloud sobre un NOMINAL", route == "cloud" and state(9101)["gen"] == 1)

    mode(9101); mode(9102)
    route, txt = ask("Why does the vibration spectrum show harmonics? Explain step by step.")
    check("I  Prompt sin lecturas se escala (no es respondible en el Edge)", route in ("fog", "cloud"), route)

    mode(9101); mode(9102)
    with httpx.stream("POST", E, json=body(COMPOUND, stream=True), timeout=30) as s:
        raw = b"".join(s.iter_raw()).decode()
    check("J  Streaming emitido tras auditar, con [DONE]", "COMPOUND" in raw and raw.rstrip().endswith("[DONE]"))

    mode(9101); mode(9102, mode="overflow")
    route, txt = ask(WARNING)
    check("L  El Fog (con LiteLLM) desborda al Cloud: ruta fog>cloud", route == "fog>cloud", route)

    time.sleep(0.5)
    lines = [json.loads(x) for x in open(LOG)]
    check("K  Log: una linea por peticion con hash y traza de estados", len(lines) == 11 and all(len(l["prompt_sha256"]) == 64 for l in lines))
    seq = lambda l: [t["state"] for t in l["trace"]]
    check("K1 traza NOMINAL = Q0,Q2,Q3,Qacc", seq(lines[0]) == ["Q0", "Q2", "Q3", "Qacc"], str(seq(lines[0])))
    check("K2 traza CRITICAL = Q0,Q2,Q3,Q1,Q6,Qacc", seq(lines[1]) == ["Q0", "Q2", "Q3", "Q1", "Q6", "Qacc"], str(seq(lines[1])))
    check("K3 traza con reescalado incluye Q5", "Q5" in seq(lines[5]), str(seq(lines[5])))
    check("K4 el log dice qué implementación de RAG y router se usó",
          lines[0]["rag_impl"]["embedder"] == "hash" and lines[0]["router_impl"] == "reglas-sustituto")
    q1 = [x for x in lines[1]["trace"] if x["state"] == "Q1"][0]
    check("K5 el Gateway devuelve tiempos y el Edge los registra", q1.get("timing") and q1["timing"]["gen_ms"] >= 0 and "probe_ms" in q1["timing"], str(q1.get("timing")))
    check("K7 el log del Edge guarda el usage real del modelo en Q1",
          (q1.get("usage") or {}).get("prompt_tokens") == 120 and q1["usage"].get("completion_tokens") == 17, str(q1.get("usage")))
    raw = httpx.post(E, json=body(NOMINAL), timeout=10).json()
    check("K6 la respuesta del Edge no lleva un campo usage inventado", "usage" not in raw)
    print("\nRESULTADO:", "TODO OK" if ok else "HAY FALLOS")
    sys.exit(0 if ok else 1)
finally:
    for p in procs:
        p.terminate()
