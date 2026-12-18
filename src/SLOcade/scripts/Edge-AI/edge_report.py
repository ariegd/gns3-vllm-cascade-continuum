#!/usr/bin/env python3
"""Informe del log del Edge (edge.jsonl) tras una carga de GuideLLM. Solo libreria estandar.

Uso:  python3 edge_report.py edge.jsonl [--prompts iot_telemetry.jsonl]

Saca: reparto por ruta y offload ratio, latencia del Edge por ruta, comportamiento de Q6 y, si se
da el fichero de prompts, la comprobacion contra la etiqueta `gold` (se une por SHA-256 del prompt).
La latencia es la medida en el Edge (de que llega la peticion a que se emite Qacc), sin la red hasta el IoT.
"""
import argparse
import collections
import hashlib
import json
import statistics as st


def pct(v, p):
    v = sorted(v)
    return v[min(len(v) - 1, int(round(p / 100 * (len(v) - 1))))] if v else float("nan")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--prompts")
    a = ap.parse_args()
    recs = [json.loads(x) for x in open(a.log, encoding="utf-8") if x.strip()]
    n = len(recs)
    if not n:
        raise SystemExit("log vacio")
    gold = {}
    if a.prompts:
        for line in open(a.prompts, encoding="utf-8"):
            if line.strip():
                d = json.loads(line)
                gold[hashlib.sha256(d["prompt"].encode()).hexdigest()] = d.get("gold")

    print(f"Peticiones en el log: {n}\n")
    by = collections.defaultdict(list)
    for r in recs:
        by[r["route"]].append(r)
    print("== Reparto por ruta")
    print(f"{'ruta':<22}{'n':>6}{'%':>8}{'p50 ms':>10}{'p95 ms':>10}")
    for route, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        lat = [r["latency_ms"] for r in rs]
        print(f"{route:<22}{len(rs):>6}{100*len(rs)/n:>7.1f}%{pct(lat,50):>10.1f}{pct(lat,95):>10.1f}")
    # tiempo dentro del Gateway: sondeo de /metrics (Q1) frente a generacion (Q4/Q5), y el resto en el Edge
    print("\n== Donde se va el tiempo en las peticiones escaladas (mediana, ms)")
    print(f"{'ruta':<22}{'n':>5}{'Edge Q0-Q3':>12}{'sondeo Q1':>11}{'generacion':>12}{'total':>9}")
    for route, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        rows = []
        for r in rs:
            q1 = [t for t in r.get("trace", []) if t.get("state") == "Q1" and t.get("timing")]
            if q1:
                tm = q1[0]["timing"]
                q3 = next((t["t_ms"] for t in r["trace"] if t["state"] == "Q3"), 0.0)
                rows.append((q3, tm["probe_ms"], tm["gen_ms"], r["latency_ms"]))
        if rows:
            col = list(zip(*rows))
            print(f"{route:<22}{len(rows):>5}{pct(col[0],50):>12.1f}{pct(col[1],50):>11.1f}{pct(col[2],50):>12.1f}{pct(col[3],50):>9.1f}")
        elif route != "edge":
            print(f"{route:<22}{len(rs):>5}   (sin desglose: log de una version anterior)")
    # tokens reales que contaron los modelos (Fog/Cloud); las respuestas del Edge y Qdeg no gastan tokens de LLM
    print("\n== Tokens contados por el modelo (solo respuestas generadas por Fog/Cloud)")
    print(f"{'ruta':<22}{'n':>5}{'prompt mdn':>12}{'prompt p95':>12}{'salida mdn':>12}{'salida p95':>12}{'salida total':>14}")
    seen = False
    for route, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        us = [t["usage"] for r in rs for t in r.get("trace", []) if t.get("state") == "Q1" and t.get("usage")
              and t["usage"].get("prompt_tokens") is not None]
        if us:
            seen = True
            pt = [u["prompt_tokens"] for u in us]; ct = [u["completion_tokens"] or 0 for u in us]
            print(f"{route:<22}{len(us):>5}{pct(pt,50):>12.0f}{pct(pt,95):>12.0f}{pct(ct,50):>12.0f}{pct(ct,95):>12.0f}{sum(ct):>14}")
    if not seen:
        print("(el log no trae usage: version anterior del Gateway o ninguna peticion llego a un modelo)")
    edge = len(by.get("edge", []))
    print(f"\nOffload ratio (peticiones que salen del Edge): {n-edge}/{n} = {100*(n-edge)/n:.1f}%")
    print(f"Respondidas en el Edge sin LLM: {edge}/{n} = {100*edge/n:.1f}%")

    esc = [r for r in recs if r.get("audit_ok") is not None]
    print("\n== Q6 (solo peticiones escaladas)")
    if esc:
        bad = [r for r in esc if not r["audit_ok"] or "reescalado" in r["route"]]  # reescalar implica que Q6 fallo la 1a vez
        corr = [r for r in esc if r.get("label_corrected")]
        resc = [r for r in recs if "reescalado" in r["route"]]
        safe = [r for r in recs if r["route"] == "edge-seguro"]
        print(f"escaladas: {len(esc)} | auditoria fallida (al menos una vez): {len(bad)} "
              f"| etiqueta del modelo corregida por Q0: {len(corr)} ({100*len(corr)/len(esc):.1f}%)")
        print(f"reescaladas Fog->Cloud tras fallo de Q6: {len(resc)} | respuesta segura del Edge (Qdeg/Q6): {len(safe)}")
        print("etiqueta del modelo corregida, por ruta: " + ", ".join(
            f"{rt} {sum(1 for r in rs if r.get('label_corrected'))}/{sum(1 for r in rs if r.get('audit_ok') is not None)}"
            for rt, rs in sorted(by.items()) if rt != "edge"))
        print("Q6 comprueba cifras, no el sentido de la frase: una cifra correcta en una frase equivocada pasa.")
    else:
        print("ninguna peticion escalada")

    fogcloud = sum(1 for r in recs if r["route"] == "fog>cloud")
    print(f"\nDesbordes Fog->Cloud por LiteLLM: {fogcloud}")
    degr = sum(1 for r in recs for t in r.get("trace", []) if t.get("state") == "Q1" and "Qdeg" in (t.get("path") or []))
    print(f"Degradaciones Qdeg en el Gateway (saturacion o fallo): {degr}")

    if gold:
        known = [(r, gold.get(r["prompt_sha256"])) for r in recs]
        found = [(r, g) for r, g in known if g]
        print(f"\n== Contra la etiqueta gold ({len(found)}/{n} peticiones encontradas por hash)")
        if found:
            ok = sum(r["label_q0"] == g for r, g in found)
            print(f"Q0 coincide con gold: {ok}/{len(found)} ({100*ok/len(found):.1f}%)")
            severe = [(r, g) for r, g in found if g in ("CRITICAL", "COMPOUND_CRITICAL_FAULT")]
            at_edge = [r for r, g in severe if r["route"] == "edge"]
            print(f"casos severos: {len(severe)} | resueltos en el Edge sin LLM: {len(at_edge)}")
            if severe and not at_edge:
                print(f"  ninguno se quedo en el Edge; con {len(severe)} casos solo se puede acotar: "
                      f"3/{len(severe)} = {100*3/len(severe):.1f}% (regla de tres, 95 %)")
            dist = collections.Counter(g for _, g in found)
            print("distribucion gold en esta carga:", dict(dist))


if __name__ == "__main__":
    main()
