#!/usr/bin/env python3
"""Une un resultado de GuideLLM (benchmarks.json) con los prompts (JSONL) y calcula las metricas.

Solo usa la biblioteca estandar: se puede ejecutar en el IoT-Client o en el anfitrion.
    python3 score_run.py /tmp/benchmarks.json \
        --prompts /home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl [--csv salida.csv]

El cruce se hace por el TEXTO del prompt (GuideLLM no envia el request_id al servidor).
Calidad por tarea: iot = etiqueta SEVERITY + fidelidad numerica del REASON; gsm8k = ultimo numero;
resto de tareas = solo latencia (sin juicio de calidad).
La "fidelidad numerica" es una definicion PROPUESTA: todo numero citado en REASON debe coincidir
(+-0.051) con alguna de las 4 lecturas del prompt.
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

LABELS = ["COMPOUND_CRITICAL_FAULT", "CRITICAL", "WARNING", "NOMINAL"]  # el mas largo primero
SEVERE = {"CRITICAL", "COMPOUND_CRITICAL_FAULT"}
SLOS_MS = (1500, 3000, 5000)
NUM = re.compile(r"\d+(?:\.\d+)?")


def prompt_of(req: dict) -> str:
    a = req["request_args"]
    if isinstance(a, str):
        a = json.loads(a)
    user = [m for m in a["body"]["messages"] if m.get("role") == "user"][-1]["content"]
    if isinstance(user, list):
        user = "".join(p.get("text", "") for p in user if isinstance(p, dict))
    return user.strip()


def predicted_label(text: str):
    m = re.search(r"SEVERITY:\s*\**\s*([A-Z_]+)", text, re.I)
    if m and m.group(1).upper() in LABELS:
        return m.group(1).upper()
    for lab in LABELS:
        if lab in text.upper():
            return lab
    return None


def format_ok(text: str) -> bool:
    return bool(re.search(r"^SEVERITY:\s*\S+", text, re.M) and re.search(r"^REASON:", text, re.M))


def numeric_check(text: str, readings: dict):
    m = re.search(r"REASON:(.*)", text, re.S)
    reason = m.group(1) if m else text
    reason = re.sub(r"\b[A-Z]+-\d+\b", "", reason)  # quita ids de maquina (CNC-04...)
    nums = [float(x) for x in NUM.findall(reason)]
    vals = list(readings.values())
    ok = all(any(abs(n - v) <= 0.051 for v in vals) for n in nums)
    return len(nums), ok


def last_number(text: str):
    found = re.findall(r"-?\d[\d,]*\.?\d*", text)
    return float(found[-1].replace(",", "").rstrip(".")) if found else None


def pct(xs, p):
    if not xs:
        return None
    xs = sorted(xs)
    return xs[max(0, min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1)))))]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("run_json")
    ap.add_argument("--prompts", nargs="+", required=True)
    ap.add_argument("--csv", default=None)
    a = ap.parse_args()

    index: dict[str, list[dict]] = {}
    for p in a.prompts:
        for line in Path(p).open(encoding="utf-8"):
            row = json.loads(line)
            index.setdefault(row["prompt"].strip(), []).append(row)
    dups = sum(1 for v in index.values() if len(v) > 1)
    if dups:
        print(f"AVISO: {dups} prompts repetidos en los ficheros; se usa la primera fila.")

    data = json.load(open(a.run_json))
    csv_rows = []
    for bi, b in enumerate(data["benchmarks"]):
        reqs = b["requests"]
        done = reqs.get("successful", [])
        dur = b.get("duration") or (b["end_time"] - b["start_time"])
        rows, unmatched = [], 0
        for r in done:
            src = (index.get(prompt_of(r)) or [None])[0]
            if src is None:
                unmatched += 1
            out = r.get("output") or ""
            lat = r["request_latency"] * 1000
            row = {"benchmark": bi, "guidellm_id": r["request_id"],
                   "request_id": src["request_id"] if src else "", "task": src["task"] if src else "",
                   "lat_ms": round(lat, 1), "ttft_ms": r.get("time_to_first_token_ms"),
                   "itl_ms": r.get("inter_token_latency_ms"), "out_tokens": r.get("output_tokens"),
                   "gold": src["gold"] if src else "", "pred": "", "format_ok": "",
                   "n_numbers": "", "numeric_ok": "", "quality_ok": None}
            if src and src["task"] == "iot":
                pred = predicted_label(out)
                n, nok = numeric_check(out, src["readings"])
                row.update(pred=pred or "", format_ok=format_ok(out), n_numbers=n, numeric_ok=nok,
                           quality_ok=(pred == src["gold"]) and nok)
            elif src and src["task"] == "gsm8k":
                g, v = float(src["gold"]), last_number(out)
                row.update(pred=v if v is not None else "", quality_ok=(v is not None and abs(v - g) < 1e-6))
            for s in SLOS_MS:
                row[f"slo_{s}"] = lat <= s
            rows.append(row)
        csv_rows += rows

        lats = [x["lat_ms"] for x in rows]
        ttfts = [x["ttft_ms"] for x in rows if x["ttft_ms"] is not None]
        print(f"\n=== benchmark {bi} | {dur:.1f} s | completadas {len(done)}, "
              f"sin terminar {len(reqs.get('incomplete', []))}, con error {len(reqs.get('errored', []))} "
              f"| sin cruzar con los prompts: {unmatched}")
        print(f"latencia ms  p50 {pct(lats, 50):.0f}  p95 {pct(lats, 95):.0f}  p99 {pct(lats, 99):.0f}")
        if ttfts:
            print(f"TTFT ms      p50 {pct(ttfts, 50):.0f}  p95 {pct(ttfts, 95):.0f}  p99 {pct(ttfts, 99):.0f}")
        judged = [x for x in rows if x["quality_ok"] is not None]
        print(f"calidad evaluada en {len(judged)} de {len(rows)} peticiones")
        for s in SLOS_MS:
            ok_lat = sum(x[f"slo_{s}"] for x in rows)
            ok_all = sum(x[f"slo_{s}"] and x["quality_ok"] is not False for x in rows)
            print(f"SLO {s:>4} ms: a tiempo {ok_lat}/{len(rows)} ({100 * ok_lat / max(1, len(rows)):.0f} %)"
                  f" | a tiempo y correctas {ok_all} -> goodput {ok_all / dur:.3f} peticiones/s")
        iot = [x for x in rows if x["task"] == "iot"]
        if iot:
            severe = [x for x in iot if x["gold"] in SEVERE]
            fn = [x for x in severe if x["pred"] not in SEVERE]
            print(f"IoT: etiqueta correcta {sum(x['pred'] == x['gold'] for x in iot)}/{len(iot)}, "
                  f"formato correcto {sum(bool(x['format_ok']) for x in iot)}/{len(iot)}, "
                  f"fidelidad numerica {sum(bool(x['numeric_ok']) for x in iot)}/{len(iot)}")
            if severe:
                msg = f"FNR: {len(fn)} falsos negativos de {len(severe)} casos graves ({100 * len(fn) / len(severe):.1f} %)"
                if not fn:
                    msg += f"; cota superior al 95 % ~ {300 / len(severe):.1f} % (regla de tres)"
                print(msg)

    out = a.csv or str(Path(a.run_json).with_suffix(".scored.csv"))
    if csv_rows:
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(csv_rows[0]))
            w.writeheader()
            w.writerows(csv_rows)
        print(f"\nCSV por peticion: {out}")


if __name__ == "__main__":
    sys.exit(main())
