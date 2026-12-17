#!/usr/bin/env python3
"""Construye los prompts de IoT (instantaneas sinteticas de 4 sensores) para el IoT-Client.

Ejecutar en el anfitrion despues de build_prompts.py:
    ~/venvs/hf/bin/python build_iot_prompts.py [--root ...] [--seed 42] [--inject 0.20]

Cada instantanea agrupa 4 lecturas consecutivas (una por maquina). Son maquinas distintas,
asi que la "falla compuesta" es una construccion del PoC, no una medicion de una sola maquina.
Las reglas SEC de abajo son una PROPUESTA pendiente de aprobacion: cambia RULES y vuelve a ejecutar.
"""
import argparse
import json
import random
from pathlib import Path

import pandas as pd

# Una metrica por maquina (verificado con crosstab sobre telemetry_readings.csv)
MACHINE_METRIC = {"CNC-04": "vibration", "FURN-02": "temperature",
                  "HYD-07": "pressure", "PAINT-01": "humidity"}
UNITS = {"vibration": "mm/s", "temperature": "celsius", "pressure": "bar", "humidity": "percent"}

# PROPUESTA (no aprobada). warn/crit = "mayor que".
RULES = {
    "vibration":   {"warn": 2.8,  "crit": 4.5,  "origen": "ISO 20816-3, grupo 2 con soporte rigido (supuesto para CNC-04)"},
    "temperature": {"warn": 77.7, "crit": 82.2, "origen": "media + 2 sigma / + 3 sigma del dataset"},
    "pressure":    {"warn": 9.19, "crit": 9.85, "origen": "media + 2 sigma / + 3 sigma del dataset"},
    "humidity":    {"warn": 54.1, "crit": 59.3, "origen": "media + 2 sigma / + 3 sigma del dataset"},
}
COMPOUND = {"temperature_gt": 78.0, "vibration_gt": 2.5}


def severity(r: dict) -> str:
    """Etiqueta determinista (la misma que calculara Q0 en el Edge)."""
    if r["temperature"] > COMPOUND["temperature_gt"] and r["vibration"] > COMPOUND["vibration_gt"]:
        return "COMPOUND_CRITICAL_FAULT"
    if any(r[m] > RULES[m]["crit"] for m in RULES):
        return "CRITICAL"
    if any(r[m] > RULES[m]["warn"] for m in RULES):
        return "WARNING"
    return "NOMINAL"


def make_prompt(ts: str, r: dict) -> str:
    return (
        f"Industrial plant monitoring. Latest sensor readings ({ts}):\n"
        f"- CNC-04 vibration: {r['vibration']:.2f} mm/s\n"
        f"- FURN-02 temperature: {r['temperature']:.1f} celsius\n"
        f"- HYD-07 pressure: {r['pressure']:.2f} bar\n"
        f"- PAINT-01 humidity: {r['humidity']:.1f} percent\n"
        "Reply in exactly two lines, with no markdown:\n"
        "SEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\n"
        "REASON: <one sentence of at most 20 words quoting the key readings>"
    )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/home/dsa/cascade_poc/datasets")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--inject", type=float, default=0.20)
    a = ap.parse_args()
    root = Path(a.root)
    rng = random.Random(a.seed)

    df = pd.read_csv(root / "iot_telemetry/data/telemetry_readings.csv")
    snaps = []
    for g in range(len(df) // 4):
        chunk = df.iloc[4 * g: 4 * g + 4]
        if set(chunk.machine_id) != set(MACHINE_METRIC):
            continue  # grupo que no cubre las 4 maquinas: se descarta
        r = {MACHINE_METRIC[m]: float(v) for m, v in zip(chunk.machine_id, chunk.value)}
        snaps.append({"ts": chunk.timestamp.iloc[-1], "r": r})
    print(f"instantaneas validas: {len(snaps)}")

    natural = sum(severity(s["r"]) == "COMPOUND_CRITICAL_FAULT" for s in snaps)
    print(f"compuestas naturales (antes de inyectar): {natural}")

    inject_idx = set(rng.sample(range(len(snaps)), round(a.inject * len(snaps))))
    rows = []
    for i, s in enumerate(snaps):
        r = dict(s["r"])
        injected = i in inject_idx
        if injected:  # fuerza una falla compuesta
            r["temperature"] = round(rng.uniform(78.5, 84.0), 1)
            r["vibration"] = round(rng.uniform(2.6, 4.4), 2)
        rows.append({"request_id": f"iot-{i:05d}", "task": "iot",
                     "prompt": make_prompt(s["ts"], r), "gold": severity(r),
                     "readings": r, "injected": injected, "timestamp": s["ts"]})
    rng.shuffle(rows)

    out = root / "prompts"
    out.mkdir(exist_ok=True)
    with (out / "iot_telemetry.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (out / "iot_sec_rules.json").write_text(
        json.dumps({"rules": RULES, "compound": COMPOUND, "seed": a.seed, "inject": a.inject,
                    "estado": "PROPUESTA sin aprobar"}, indent=2, ensure_ascii=False), encoding="utf-8")

    counts: dict[str, int] = {}
    for r in rows:
        counts[r["gold"]] = counts.get(r["gold"], 0) + 1
    print(f"iot_telemetry.jsonl: {len(rows)} filas; etiquetas: {counts}; inyectadas: {len(inject_idx)}")


if __name__ == "__main__":
    main()
