#!/usr/bin/env python3
"""
Workflow compuesto Edge -> Fog / Cloud (arquitectura Atlas) en modo 100 % offline.
Ejecuta Retrieval + Reranking en CPU (Edge) y envía telemetría cruda + contexto
a los servidores vLLM activos en Fog (puerto 8001) y Cloud (puerto 8002).
"""

import os
import time
import requests
from sentence_transformers import SentenceTransformer, CrossEncoder


def main() -> None:
    ip_fog = os.environ.get("IP_FOG", "192.168.122.187")
    ip_cloud = os.environ.get("IP_CLOUD", "192.168.122.165")

    # 1. Etapas Encoder/Reranker en CPU (Edge)
    t0 = time.perf_counter()
    retriever = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
    reranker = CrossEncoder("cross-encoder/ms-marco-MiniLM-L-6-v2", device="cpu")

    manual_chunks = [
        (
            "Section 4.2: Normal operating bearing temperature for Turbine-A is "
            "62.0 C to 74.5 C. Values above 78.0 C require immediate load reduction."
        ),
        (
            "Section 1.1: Lubrication oil pressure must remain between "
            "3.10 bar and 4.20 bar during nominal rotation."
        ),
    ]
    sensor_payload = (
        "Sensor Telemetry [2026-12-04T22:50:00Z]: device=Turbine-A, "
        "bearing_temp=79.42 C, oil_pressure=3.85 bar, vibration_rms=2.14 mm/s."
    )

    scores = reranker.predict([(sensor_payload, doc) for doc in manual_chunks])
    best_context = manual_chunks[int(scores.argmax())]
    t_edge_ms = (time.perf_counter() - t0) * 1000

    prompt = (
        f"Manual Context: {best_context}\n"
        f"Raw Telemetry (preserve exact numbers and units): {sensor_payload}\n"
        f"Task: Diagnose equipment status concisely in 2 sentences."
    )

    print(f"[EDGE] Retrieval + Reranking CPU completado en {t_edge_ms:.2f} ms")

    # 2. Saltos de red hacia FOG (8001) y CLOUD (8002)
    endpoints = [
        ("FOG", f"http://{ip_fog}:8001/v1/chat/completions", "Microsoft/Phi-3.5-mini-instruct"),
        ("CLOUD", f"http://{ip_cloud}:8002/v1/chat/completions", "Qwen/Qwen2.5-Coder-7B-Instruct"),
    ]

    for tier, url, model in endpoints:
        t1 = time.perf_counter()
        resp = requests.post(
            url,
            json={
                "model": model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.0,
                "max_tokens": 120,
            },
            timeout=60,
        )
        resp.raise_for_status()
        t_net_inf_ms = (time.perf_counter() - t1) * 1000
        content = resp.json()["choices"][0]["message"]["content"]
        print(f"\n=== RESPUESTA {tier} ({model}) | Latencia salto+inferencia: {t_net_inf_ms:.2f} ms ===")
        print(content.strip())


if __name__ == "__main__":
    main()
