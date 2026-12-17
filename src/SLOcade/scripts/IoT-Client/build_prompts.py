#!/usr/bin/env python3
"""Convierte los datasets descargados en ficheros JSONL de prompts para el IoT-Client.

Ejecutar en el anfitrion:
    ~/venvs/hf/bin/python build_prompts.py [--root /home/dsa/cascade_poc/datasets] [--seed 42]

Salida (en <root>/prompts/), una linea JSON por peticion con estos campos comunes:
  request_id  identificador estable (para cruzar con los logs de Edge/Gateway y el Q6)
  task        gsm8k | techqa | factorybench
  prompt      texto que se envia al facade del Edge-AI
  gold        respuesta de referencia (NO se envia; sirve para puntuar despues)
El orden esta barajado con semilla fija para que las pruebas sean repetibles.
"""
import argparse
import json
import random
from pathlib import Path

import pandas as pd


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"{path.name}: {len(rows)} filas")


def build_gsm8k(root: Path, rng: random.Random) -> list[dict]:
    df = pd.read_parquet(root / "gsm8k/main/test-00000-of-00001.parquet")
    rows = []
    for i, r in df.iterrows():
        # En GSM8K la respuesta final va tras "####" (formato del dataset)
        gold = r["answer"].split("####")[-1].strip().replace(",", "")
        rows.append({"request_id": f"gsm8k-{i:05d}", "task": "gsm8k",
                     "prompt": r["question"], "gold": gold})
    rng.shuffle(rows)
    return rows


def build_techqa(root: Path, rng: random.Random) -> list[dict]:
    df = pd.read_json(root / "techqa/train.json", dtype=False)
    rows = []
    for _, r in df.iterrows():
        rows.append({"request_id": f"techqa-{r['id']}", "task": "techqa",
                     "prompt": r["question"].strip(), "gold": r["answer"],
                     "is_impossible": str(r["is_impossible"]).lower() == "true"})
    rng.shuffle(rows)
    return rows


def build_factorybench(root: Path, rng: random.Random) -> list[dict]:
    # Solo la version "lite" (niveles 1-4). Sirve para evaluar el ENRUTADO (Q3),
    # no la exactitud de la respuesta.
    rows = []
    for lvl in (1, 2, 3, 4):
        p = root / f"factorybench/factorybench_lite/level_{lvl}.jsonl"
        for line in p.open(encoding="utf-8"):
            r = json.loads(line)
            rows.append({"request_id": f"fb-L{lvl}-{r['id']}", "task": "factorybench",
                         "level": lvl, "template_type": r.get("template_type"),
                         "prompt": r["question"], "gold": r.get("answer")})
    rng.shuffle(rows)
    lens = sorted(len(r["prompt"]) for r in rows)
    print(f"  factorybench: longitud del prompt en caracteres: min {lens[0]}, "
          f"mediana {lens[len(lens)//2]}, max {lens[-1]}")
    return rows


def describe_iot(root: Path) -> None:
    # Solo describe: los prompts de IoT dependen de decisiones aun abiertas
    # (umbrales SEC-4.1 y como inyectar el 20 % de anomalias criticas).
    df = pd.read_csv(root / "iot_telemetry/data/telemetry_readings.csv")
    print("\n== iot_telemetry (solo descripcion) ==")
    print("filas:", len(df))
    for col in ("metric_type", "unit", "status", "anomaly_flag", "machine_id", "shift"):
        print(f"{col}:", df[col].value_counts(dropna=False).to_dict())
    print("rango temporal:", df["timestamp"].min(), "->", df["timestamp"].max())
    print(df.groupby("metric_type")["value"].describe().round(2).to_string())
    g = df.groupby(["machine_id", "timestamp"])["metric_type"].nunique()
    print("lecturas (maquina, instante) con >1 tipo de metrica:", int((g > 1).sum()))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="/home/dsa/cascade_poc/datasets")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    root = Path(a.root)
    out = root / "prompts"
    out.mkdir(exist_ok=True)
    for name, fn in (("gsm8k", build_gsm8k), ("techqa", build_techqa),
                     ("factorybench_lite", build_factorybench)):
        write_jsonl(out / f"{name}.jsonl", fn(root, random.Random(a.seed)))
    describe_iot(root)


if __name__ == "__main__":
    main()
