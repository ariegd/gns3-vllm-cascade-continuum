cat << 'EOF' > /app/scripts/benchmark_network_slo.py
#!/usr/bin/env python3
import os, sys, json, time, requests
import numpy as np
from sentence_transformers import SentenceTransformer, CrossEncoder

profile_name = sys.argv[1] if len(sys.argv) > 1 else "P1_LAN"
limit = int(sys.argv[2]) if len(sys.argv) > 2 else 60
k_rr = 2

ip_fog = os.environ.get("IP_FOG", "192.168.122.187")
ip_cloud = os.environ.get("IP_CLOUD", "192.168.122.165")

# 1. Precarga residente en CPU RAM (fuera del cronometro por consulta)
t_load = time.perf_counter()
retriever = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2", device="cpu")
with open("/app/data/manuals/turbine_manual.json") as f:
    manual = json.load(f)
doc_texts = [m["text"] for m in manual]
doc_embs = retriever.encode(doc_texts, normalize_embeddings=True)
print(f"[INIT] Encoders residentes en RAM en {(time.perf_counter()-t_load)*1000:.1f} ms | Perfil={profile_name} | Casos={limit}")

with open("/app/data/sensors/synthetic_60_cases.jsonl") as f:
    cases = [json.loads(line) for line in f][:limit]

endpoints = [
    ("FOG", f"http://{ip_fog}:8001/v1/chat/completions", "Microsoft/Phi-3.5-mini-instruct"),
    ("CLOUD", f"http://{ip_cloud}:8002/v1/chat/completions", "Qwen/Qwen2.5-Coder-7B-Instruct"),
]

stats = {t: {"latencies": [], "num_ok": 0, "status_ok": 0} for t, _, _ in endpoints}
out_path = f"/app/logs/map_buckets/bench_{profile_name}.jsonl"

with open(out_path, "w") as out_f:
    for case in cases:
        t0 = time.perf_counter()
        q_emb = retriever.encode([case["payload"]], normalize_embeddings=True)[0]
        top_idx = np.argsort(doc_embs @ q_emb)[::-1][:3]
        cand_docs = [doc_texts[i] for i in top_idx]
        scores = reranker.predict([(case["payload"], d) for d in cand_docs])
        best_idx = np.argsort(scores)[::-1][:k_rr]
        context = "\n".join([cand_docs[i] for i in best_idx])
        t_edge_ms = (time.perf_counter() - t0) * 1000

        prompt = (
            f"Manual Rules:\n{context}\n"
            f"Raw Telemetry (repeat exact numbers): {case['payload']}\n"
            f"Task: State final status (NOMINAL, WARNING, or CRITICAL) and cite exact sensor values in 1-2 sentences."
        )

        record = {"case_id": case["case_id"], "profile": profile_name, "t_edge_ms": round(t_edge_ms, 2), "tiers": {}}

        for tier, url, model in endpoints:
            t1 = time.perf_counter()
            resp = requests.post(
                url,
                json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.0, "max_tokens": 90},
                timeout=90,
            )
            resp.raise_for_status()
            t_remote_ms = (time.perf_counter() - t1) * 1000
            t_e2e_ms = t_edge_ms + t_remote_ms
            ans = resp.json()["choices"][0]["message"]["content"].strip()

            # Verificacion de integridad numerica y diagnostico
            nums_preserved = sum(1 for n in case["expected_numbers"] if n in ans) >= 2
            status_match = case["expected_status"] in ans.upper()

            stats[tier]["latencies"].append(t_e2e_ms)
            stats[tier]["num_ok"] += int(nums_preserved)
            stats[tier]["status_ok"] += int(status_match)

            record["tiers"][tier] = {
                "t_remote_ms": round(t_remote_ms, 2),
                "t_e2e_ms": round(t_e2e_ms, 2),
                "nums_preserved": nums_preserved,
                "status_match": status_match,
                "slo_1500": t_e2e_ms <= 1500.0,
                "slo_3000": t_e2e_ms <= 3000.0,
                "slo_5000": t_e2e_ms <= 5000.0,
            }
        out_f.write(json.dumps(record) + "\n")

print(f"\n================ RESUMEN PERFIL {profile_name} (N={limit}) ================")
for tier in ["FOG", "CLOUD"]:
    lats = np.array(stats[tier]["latencies"])
    s15 = np.mean(lats <= 1500.0) * 100
    s30 = np.mean(lats <= 3000.0) * 100
    s50 = np.mean(lats <= 5000.0) * 100
    print(
        f"{tier:5s} | P50={np.percentile(lats,50):7.1f} ms | P95={np.percentile(lats,95):7.1f} ms | "
        f"SLO<=1.5s: {s15:5.1f}% | SLO<=3.0s: {s30:5.1f}% | SLO<=5.0s: {s50:5.1f}% | "
        f"CifrasOK: {stats[tier]['num_ok']}/{limit} | DiagOK: {stats[tier]['status_ok']}/{limit}"
    )
EOF