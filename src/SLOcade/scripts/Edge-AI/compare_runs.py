#!/usr/bin/env python3
"""Compara, prompt a prompt, una carga directa (p. ej. solo Cloud) con la misma carga a traves de la cascada.

Uso:  python3 compare_runs.py directo.json cascada.json --edge-log edge.jsonl

Empareja las peticiones por el texto del prompt (mismo orden de fichero + shuffle False => mismos prompts)
y reparte los pares por la ruta que tomo cada uno en el Edge (se une por SHA-256 del prompt).
Compara request_latency de GuideLLM. Solo libreria estandar.
"""
import argparse
import collections
import hashlib
import json
import statistics as st


def prompt_of(req):
    a = req["request_args"]
    if isinstance(a, str):
        a = json.loads(a)
    user = [m for m in a["body"]["messages"] if m.get("role") == "user"][-1]["content"]
    if isinstance(user, list):
        user = "".join(p.get("text", "") for p in user if isinstance(p, dict))
    return user


def load(path):
    out = {}
    for b in json.load(open(path))["benchmarks"]:
        for r in b["requests"].get("successful", []):
            out.setdefault(prompt_of(r), r["request_latency"])   # la primera aparicion de cada prompt
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("directo")
    ap.add_argument("cascada")
    ap.add_argument("--edge-log", required=True)
    a = ap.parse_args()
    A, B = load(a.directo), load(a.cascada)
    route = {}
    for line in open(a.edge_log, encoding="utf-8"):
        if line.strip():
            r = json.loads(line)
            route.setdefault(r["prompt_sha256"], r["route"])
    common = [p for p in B if p in A]
    print(f"prompts en el directo: {len(A)} | en la cascada: {len(B)} | emparejados: {len(common)}")
    if not common:
        raise SystemExit("ningun prompt en comun: no se puede comparar")
    by = collections.defaultdict(list)
    for p in common:
        by[route.get(hashlib.sha256(p.encode()).hexdigest(), "?")].append((A[p], B[p]))
    print(f"\n{'ruta (cascada)':<22}{'n':>4}{'directo mdn s':>15}{'cascada mdn s':>15}{'dif mdn s':>11}{'x':>7}")
    for rt, pairs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        da, db = [x for x, _ in pairs], [y for _, y in pairs]
        diffs = [y - x for x, y in pairs]
        ma, mb = st.median(da), st.median(db)
        print(f"{rt:<22}{len(pairs):>4}{ma:>15.3f}{mb:>15.3f}{st.median(diffs):>11.3f}{(mb/ma if ma else float('nan')):>7.2f}")
    allA = [A[p] for p in common]; allB = [B[p] for p in common]
    print(f"{'TODAS':<22}{len(common):>4}{st.median(allA):>15.3f}{st.median(allB):>15.3f}"
          f"{st.median([b-a_ for a_, b in zip(allA, allB)]):>11.3f}{st.median(allB)/st.median(allA):>7.2f}")
    print("\nLectura: 'dif' <0 = la cascada fue mas rapida en ese grupo. Con pocas peticiones por grupo es orientativo;")
    print("la latencia del directo incluye las mismas respuestas largas o cortas, asi que el emparejamiento por prompt")
    print("reduce el efecto de lo largo que sea el texto generado (no lo elimina: el contexto de Q2 puede cambiar la respuesta).")


if __name__ == "__main__":
    main()
