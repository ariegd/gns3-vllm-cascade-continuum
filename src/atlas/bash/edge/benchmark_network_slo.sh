cat << 'EOF' > /app/scripts/benchmark_network_slo.py
#!/usr/bin/env python3
import os, sys, json, time, requests
import numpy as np
from sentence_transformers import SentenceTransformer, CrossEncoder

profile_name = sys.argv[1] if len(sys.argv) > 1 else "P2_WAN"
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
print(f"[INIT] Encoders en RAM en {(time.perf_counter()-t_load)*1000:.1f} ms | Perfil={profile_name} | Casos={limit}")

with open("/app/data/sensors/synthetic_60_cases.jsonl") as f:
    cases = [json.loads(line) for line in f][:limit]

endpoints = [
    ("FOG", f"http://{ip_fog}:8001/v1/chat/completions", "Microsoft/Phi-3.5-mini-instruct"),
    ("CLOUD", f"http://{ip_cloud}:8002/v1/chat/completions", "Qwen/Qwen2.5-Coder-7B-Instruct"),
]

stats = {
    t: {"e2e": [], "ttft": [], "tpot": [], "tps": [], "num_ok": 0, "status_ok": 0, "crit_fn": 0, "crit_tot": 0}
    for t, _, _ in endpoints
}
out_path = f"/app/logs/map_buckets/bench_{profile_name}_stream.jsonl"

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
            f"Rules:\n{context}\n"
            f"Telemetry: {case['payload']}\n"
            f"Reply ONLY in this exact compact format:\n"
            f"STATUS: <NOMINAL|WARNING|CRITICAL> | VALUES: <temp, press, vib, rpm> | REF: <SEC-X.Y>"
        )

        record = {
            "case_id": case["case_id"],
            "expected_status": case["expected_status"],
            "profile": profile_name,
            "t_edge_ms": round(t_edge_ms, 2),
            "tiers": {},
        }

        for tier, url, model in endpoints:
            t_req_start = time.perf_counter()
            t_first_tok = None
            chunks_text = []
            chunk_count = 0
            usage_tokens = None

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
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if not raw_line or not raw_line.startswith("data: "):
                        continue
                    data_str = raw_line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    data = json.loads(data_str)
                    if data.get("usage") and data["usage"].get("completion_tokens"):
                        usage_tokens = data["usage"]["completion_tokens"]
                    choices = data.get("choices") or []
                    if choices:
                        delta = choices[0].get("delta", {}).get("content", "")
                        if delta:
                            if t_first_tok is None:
                                t_first_tok = time.perf_counter()
                            chunks_text.append(delta)
                            chunk_count += 1

            t_end = time.perf_counter()
            if t_first_tok is None:
                t_first_tok = t_end

            n_tokens = usage_tokens if usage_tokens is not None else max(1, chunk_count)
            ttft_ms = (t_first_tok - t0) * 1000
            decode_ms = max(0.1, (t_end - t_first_tok) * 1000)
            tpot_ms = decode_ms / max(1, n_tokens - 1) if n_tokens > 1 else decode_ms
            tps = (n_tokens / (decode_ms / 1000.0)) if decode_ms > 0 else 0.0
            t_e2e_ms = (t_end - t0) * 1000

            ans = "".join(chunks_text).strip()
            nums_preserved = sum(1 for n in case["expected_numbers"] if n in ans) >= 3
            status_match = case["expected_status"] in ans.upper()
            is_crit = case["expected_status"] == "CRITICAL"
            crit_fn = is_crit and ("CRITICAL" not in ans.upper())

            stats[tier]["e2e"].append(t_e2e_ms)
            stats[tier]["ttft"].append(ttft_ms)
            stats[tier]["tpot"].append(tpot_ms)
            stats[tier]["tps"].append(tps)
            stats[tier]["num_ok"] += int(nums_preserved)
            stats[tier]["status_ok"] += int(status_match)
            stats[tier]["crit_tot"] += int(is_crit)
            stats[tier]["crit_fn"] += int(crit_fn)

            record["tiers"][tier] = {
                "ttft_ms": round(ttft_ms, 2),
                "tpot_ms": round(tpot_ms, 2),
                "tps": round(tps, 2),
                "tokens": n_tokens,
                "t_e2e_ms": round(t_e2e_ms, 2),
                "nums_preserved": nums_preserved,
                "status_match": status_match,
                "crit_fn": crit_fn,
                "slo_1500": t_e2e_ms <= 1500.0,
                "slo_3000": t_e2e_ms <= 3000.0,
                "slo_5000": t_e2e_ms <= 5000.0,
                "output": ans,
            }
        out_f.write(json.dumps(record) + "\n")

print(f"\n================ RESUMEN STREAMING {profile_name} (N={limit}) ================")
for tier in ["FOG", "CLOUD"]:
    e2e = np.array(stats[tier]["e2e"])
    ttft = np.array(stats[tier]["ttft"])
    tpot = np.array(stats[tier]["tpot"])
    tps = np.array(stats[tier]["tps"])
    s15 = np.mean(e2e <= 1500.0) * 100
    s30 = np.mean(e2e <= 3000.0) * 100
    s50 = np.mean(e2e <= 5000.0) * 100
    print(
        f"{tier:5s} | E2E P50={np.percentile(e2e,50):6.1f} ms (P95={np.percentile(e2e,95):6.1f}) | "
        f"TTFT P50={np.percentile(ttft,50):6.1f} ms | TPOT P50={np.percentile(tpot,50):5.1f} ms ({np.mean(tps):4.1f} tok/s) | "
        f"SLO[1.5/3/5s]: {s15:4.1f}% / {s30:4.1f}% / {s50:4.1f}% | "
        f"CifrasOK: {stats[tier]['num_ok']}/{limit} | DiagOK: {stats[tier]['status_ok']}/{limit} | "
        f"CritFN: {stats[tier]['crit_fn']}/{stats[tier]['crit_tot']}"
    )
EOF
