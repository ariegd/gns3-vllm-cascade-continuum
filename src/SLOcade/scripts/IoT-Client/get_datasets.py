#!/usr/bin/env python3
"""Descarga los datasets del PoC en /home/dsa/cascade_poc/datasets y muestra su estructura.

Ejecutar en el anfitrion (con red), dentro del venv que ya tiene huggingface_hub:
    python get_datasets.py
No transforma nada: primero hay que ver las columnas reales.
"""
import sys
from pathlib import Path
from huggingface_hub import snapshot_download

DEST = Path("/home/dsa/cascade_poc/datasets")
REPOS = {
    "techqa": "nvidia/TechQA-RAG-Eval",          # Apache-2.0
    "gsm8k": "openai/gsm8k",                      # MIT
    "factorybench": "Forgis/FactoryBench",        # CC BY-NC 4.0
    "iot_telemetry": "mindweave/iot-sensor-telemetry",  # sintetico, CC BY-NC 4.0
}

DEST.mkdir(parents=True, exist_ok=True)
for name, repo in REPOS.items():
    out = DEST / name
    print(f"\n=== {name} ({repo}) ===")
    try:
        snapshot_download(repo_id=repo, repo_type="dataset", local_dir=out)
    except Exception as e:  # noqa: BLE001
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        continue
    for f in sorted(out.rglob("*")):
        if f.is_file() and ".cache" not in f.parts:
            print(f"{f.stat().st_size:>12,}  {f.relative_to(DEST)}")
    # Muestra la primera fila de cada fichero legible (solo para ver las columnas)
    try:
        import pandas as pd
    except ImportError:
        print("(instala pandas para ver las columnas: pip install pandas pyarrow)")
        continue
    for f in sorted(out.rglob("*")):
        if ".cache" in f.parts:
            continue
        try:
            if f.suffix == ".parquet":
                df = pd.read_parquet(f)
            elif f.suffix == ".csv":
                df = pd.read_csv(f, nrows=5)
            elif f.suffix in (".jsonl", ".json"):
                df = pd.read_json(f, lines=f.suffix == ".jsonl").head(5)
            else:
                continue
        except Exception as e:  # noqa: BLE001
            print(f"  [{f.name}] no se pudo leer: {e}")
            continue
        print(f"  [{f.name}] columnas: {list(df.columns)}")
        print("  primera fila:", {k: str(v)[:80] for k, v in df.iloc[0].items()})

print("\nListo. Pega esta salida y preparo los ficheros finales para GuideLLM.")
