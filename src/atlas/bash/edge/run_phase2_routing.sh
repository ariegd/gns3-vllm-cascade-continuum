cat << 'EOF' > /app/scripts/run_phase2_routing.py
#!/usr/bin/env python3
import os, sys, json, time, requests
import numpy as np
from sentence_transformers import SentenceTransformer, CrossEncoder
from router_quality_gate import EdgeRouterAndGate

profile_name = sys.argv[1] if len(sys.argv) > 1 else "P2_WAN"
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 60
k_rr = 2
SLOS = [1500.0, 3000.0, 5000.0]

ip_fog = os.environ.get("IP_FOG", "192.168.122.187")
ip_cloud = os.environ.get("IP_CLOUD", "192.168.122.165")

# 1. Precarga residente en CPU RAM (0% iGPU)
t_init = time.perf_counter()
retriever = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2", device="cpu")
router_gate = EdgeRouterAndGate("distilbert/distilbert-base-uncased")

with open("/app/data/manuals/turbine_manual.json") as f:
    manual = json.load(f)
doc_ids = [m["id"] for m in manual]
doc_texts = [m["text"] for m in manual]
doc_embs = retriever.encode(doc_texts, normalize_embeddings=True)

with open("/app/data/sensors/synthetic_60_cases.jsonl") as f:
    cases = [json.loads(line) for line in f][:limit]

print(f"[INIT-FASE2] Modelos CPU listos en {(time.perf_counter()-t_init)*1000:.1f} ms | Perfil={profile_name} | Casos={limit}")

def call_vllm_stream(url: str, model: str, prompt: str) -> dict:
    t_start = time.perf_counter()
    t_first = None
    chunks = []
    chunk_n = 0
    usage_tok = None

    with requests.post(
        url,
        json={
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.0,
            "max_tokens": 36,
            "stream": True,
            "stream_options": {"include_usage": True},
        },
        stream=True,
        timeout=90,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data: "):
                continue
            raw = line[6:].strip()
            if raw == "[DONE]":
                break
            obj = json.loads(raw)
            if obj.get("usage") and obj["usage"].get("completion_tokens"):
                usage_tok = obj["usage"]["completion_tokens"]
            choices = obj.get("choices") or []
            if choices:
                delta = choices[0].get("delta", {}).get("content", "")
                if delta:
                    if t_first is None:
                        t_first = time.perf_counter()
                    chunks.append(delta)
                    chunk_n += 1

    t_end = time.perf_counter()
    if t_first is None:
        t_first = t_end

    n_tok = usage_tok if usage_tok is not None else max(1, chunk_n)
    net_prefill_ms = (t_first - t_start) * 1000.0
    decode_ms = max(0.1, (t_end - t_first) * 1000.0)
    tpot_ms = decode_ms / max(1, n_tok - 1) if n_tok > 1 else decode_ms
    tps = n_tok / (decode_ms / 1000.0)
    total_ms = (t_end - t_start) * 1000.0

    return {
        "net_prefill_ms": net_prefill_ms,
        "decode_ms": decode_ms,
        "tpot_ms": tpot_ms,
        "tps": tps,
        "total_ms": total_ms,
        "tokens": n_tok,
        "text": "".join(chunks).strip(),
    }

url_fog = f"http://{ip_fog}:8001/v1/chat/completions"
model_fog = "Microsoft/Phi-3.5-mini-instruct"
url_cloud = f"http://{ip_cloud}:8002/v1/chat/completions"
model_cloud = "Qwen/Qwen2.5-Coder-7B-Instruct"

policies = ["P-A_AlwaysFog", "P-B_AlwaysCloud", "P-C_FixedCascade", "P-D_WorkflowB_Router"]
agg = {
    slo: {
        p: {"e2e": [], "ttft": [], "tpot": [], "tps": [], "num_ok": 0, "diag_ok": 0, "crit_fn": 0, "crit_tot": 0, "routes": {"EDGE": 0, "FOG": 0, "CLOUD": 0, "CASCADE": 0}}
        for p in policies
    }
    for slo in SLOS
}

out_file = f"/app/logs/map_buckets/phase2_{profile_name}.jsonl"
with open(out_file, "w") as out_f:
    for case in cases:
        # Etapa 1: Retrieval + Rerank en Edge CPU
        t0 = time.perf_counter()
        q_emb = retriever.encode([case["payload"]], normalize_embeddings=True)[0]
        top_idx = np.argsort(doc_embs @ q_emb)[::-1][:3]
        cand_docs = [doc_texts[i] for i in top_idx]
        cand_ids = [doc_ids[i] for i in top_idx]
        scores = reranker.predict([(case["payload"], d) for d in cand_docs])
        best_idx = np.argsort(scores)[::-1][:k_rr]
        context = "\n".join([cand_docs[i] for i in best_idx])
        top_sec = cand_ids[best_idx[0]]
        t_rag_ms = (time.perf_counter() - t0) * 1000.0

        # Etapa 2: Clasificacion DistilBERT en Edge CPU
        t_r0 = time.perf_counter()
        p_complex, feats = router_gate.score_complexity(case["payload"], context, scores[best_idx])
        edge_ans = router_gate.edge_verified_template(feats, top_sec)
        t_router_ms = (time.perf_counter() - t_r0) * 1000.0

        prompt = (
            f"Rules:\n{context}\n"
            f"Telemetry: {case['payload']}\n"
            f"Reply ONLY in this exact compact format:\n"
            f"STATUS: <NOMINAL|WARNING|CRITICAL> | VALUES: <temp, press, vib, rpm> | REF: <SEC-X.Y>"
        )

        # Ejecucion real contra Fog y Cloud para medir con exactitud cada rama
        res_fog = call_vllm_stream(url_fog, model_fog, prompt)
        res_cloud = call_vllm_stream(url_cloud, model_cloud, prompt)

        gate_edge = router_gate.quality_gate(edge_ans, case["expected_numbers"], case["expected_status"])
        gate_fog = router_gate.quality_gate(res_fog["text"], case["expected_numbers"], case["expected_status"])
        gate_cloud = router_gate.quality_gate(res_cloud["text"], case["expected_numbers"], case["expected_status"])

        is_crit = case["expected_status"] == "CRITICAL"
        rec = {
            "case_id": case["case_id"],
            "profile": profile_name,
            "expected_status": case["expected_status"],
            "p_complex": round(p_complex, 4),
            "t_rag_ms": round(t_rag_ms, 2),
            "t_router_ms": round(t_router_ms, 2),
            "slo_results": {},
        }

        for slo in SLOS:
            rec["slo_results"][str(int(slo))] = {}

            # P-A: Always-Fog
            pa_e2e = t_rag_ms + res_fog["total_ms"]
            pa_ttft = t_rag_ms + res_fog["net_prefill_ms"]
            pa_data = ("FOG", pa_e2e, pa_ttft, res_fog["tpot_ms"], res_fog["tps"], gate_fog)

            # P-B: Always-Cloud
            pb_e2e = t_rag_ms + res_cloud["total_ms"]
            pb_ttft = t_rag_ms + res_cloud["net_prefill_ms"]
            pb_data = ("CLOUD", pb_e2e, pb_ttft, res_cloud["tpot_ms"], res_cloud["tps"], gate_cloud)

            # P-C: Cascada Fija (Fog -> QualityGate -> Cloud si falla)
            if gate_fog["passed"]:
                pc_data = ("FOG", pa_e2e, pa_ttft, res_fog["tpot_ms"], res_fog["tps"], gate_fog)
            else:
                pc_e2e = t_rag_ms + res_fog["total_ms"] + res_cloud["total_ms"]
                pc_ttft = t_rag_ms + res_fog["net_prefill_ms"]
                pc_tpot = (res_fog["tpot_ms"] + res_cloud["tpot_ms"]) / 2.0
                pc_tps = (res_fog["tokens"] + res_cloud["tokens"]) / ((res_fog["decode_ms"] + res_cloud["decode_ms"]) / 1000.0)
                pc_data = ("CASCADE", pc_e2e, pc_ttft, pc_tpot, pc_tps, gate_cloud)

            # P-D: Workflow b (Router DistilBERT + SLO + QualityGate)
            route = router_gate.decide_route(p_complex, profile_name, slo)
            t_edge_total = t_rag_ms + t_router_ms
            if route == "EDGE":
                pd_data = ("EDGE", t_edge_total, t_edge_total, 0.0, 0.0, gate_edge)
            elif route == "FOG":
                pd_e2e = t_edge_total + res_fog["total_ms"]
                pd_ttft = t_edge_total + res_fog["net_prefill_ms"]
                # Rescate selectivo si hay margen de SLO y Fog fallo cifras criticas
                if (not gate_fog["passed"]) and (pd_e2e + res_cloud["total_ms"] <= slo):
                    pd_e2e_c = pd_e2e + res_cloud["total_ms"]
                    pd_data = ("CASCADE", pd_e2e_c, pd_ttft, res_cloud["tpot_ms"], res_cloud["tps"], gate_cloud)
                else:
                    pd_data = ("FOG", pd_e2e, pd_ttft, res_fog["tpot_ms"], res_fog["tps"], gate_fog)
            else:  # CLOUD directo
                pd_e2e = t_edge_total + res_cloud["total_ms"]
                pd_ttft = t_edge_total + res_cloud["net_prefill_ms"]
                pd_data = ("CLOUD", pd_e2e, pd_ttft, res_cloud["tpot_ms"], res_cloud["tps"], gate_cloud)

            for pol, (r_used, e2e, ttft, tpot, tps, g) in zip(policies, [pa_data, pb_data, pc_data, pd_data]):
                m = agg[slo][pol]
                m["e2e"].append(e2e)
                m["ttft"].append(ttft)
                if tpot > 0:
                    m["tpot"].append(tpot)
                    m["tps"].append(tps)
                m["num_ok"] += int(g["nums_preserved"])
                m["diag_ok"] += int(g["status_match"])
                m["crit_tot"] += int(is_crit)
                m["crit_fn"] += int(g["crit_fn"])
                m["routes"][r_used] += 1
                rec["slo_results"][str(int(slo))][pol] = {
                    "route": r_used,
                    "e2e_ms": round(e2e, 2),
                    "slo_met": e2e <= slo,
                    "passed_gate": g["passed"],
                }

        out_f.write(json.dumps(rec) + "\n")

for slo in SLOS:
    print(f"\n================ FASE 2 | PERFIL {profile_name} | SLO <= {int(slo)} ms (N={limit}) ================")
    for pol in policies:
        m = agg[slo][pol]
        e2e = np.array(m["e2e"])
        ttft = np.array(m["ttft"])
        tpot_p50 = np.percentile(m["tpot"], 50) if m["tpot"] else 0.0
        tps_avg = np.mean(m["tps"]) if m["tps"] else 0.0
        slo_pct = np.mean(e2e <= slo) * 100.0
        r = m["routes"]
        r_str = f"E:{r['EDGE']}/F:{r['FOG']}/C:{r['CLOUD']}/Casc:{r['CASCADE']}"
        print(
            f"{pol:20s} | E2E P50={np.percentile(e2e,50):6.1f} (P95={np.percentile(e2e,95):6.1f}) | "
            f"TTFT={np.percentile(ttft,50):6.1f} | TPOT={tpot_p50:5.1f} ({tps_avg:4.1f} tok/s) | "
            f"SLO_OK={slo_pct:5.1f}% | Cifras={m['num_ok']}/{limit} | Diag={m['diag_ok']}/{limit} | "
            f"CritFN={m['crit_fn']}/{m['crit_tot']} | Rutas[{r_str}]"
        )
EOF