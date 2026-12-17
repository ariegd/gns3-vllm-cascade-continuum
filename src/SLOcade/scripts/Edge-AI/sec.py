"""Reglas SEC, Q0 y utilidades comunes del Edge.

Las reglas son una PROPUESTA pendiente de aprobacion. Se cargan de SEC_RULES
(el iot_sec_rules.json que genera build_iot_prompts.py); si no existe, se usan las
mismas por defecto, de modo que Q0 y la etiqueta `gold` de los prompts coinciden.
"""
import json
import os
import re
from pathlib import Path

DEFAULT_RULES = {
    "vibration": {"warn": 2.8, "crit": 4.5},
    "temperature": {"warn": 77.7, "crit": 82.2},
    "pressure": {"warn": 9.19, "crit": 9.85},
    "humidity": {"warn": 54.1, "crit": 59.3},
}
DEFAULT_COMPOUND = {"temperature_gt": 78.0, "vibration_gt": 2.5}
UNITS = {"vibration": "mm/s", "temperature": "celsius", "pressure": "bar", "humidity": "percent"}
FMT = {"vibration": "{:.2f}", "temperature": "{:.1f}", "pressure": "{:.2f}", "humidity": "{:.1f}"}


def load_rules():
    p = os.environ.get("SEC_RULES", "/etc/slocade/iot_sec_rules.json")
    if Path(p).is_file():
        d = json.loads(Path(p).read_text(encoding="utf-8"))
        return d["rules"], d["compound"], p
    return DEFAULT_RULES, DEFAULT_COMPOUND, "defaults-propuesta"


RULES, COMPOUND, RULES_SOURCE = load_rules()
READING = re.compile(r"-\s*[A-Z]+-\d+\s+(vibration|temperature|pressure|humidity):\s*(-?\d+(?:\.\d+)?)")


def severity(r: dict) -> str:
    """Q0: etiqueta determinista (misma logica que build_iot_prompts.severity)."""
    if r["temperature"] > COMPOUND["temperature_gt"] and r["vibration"] > COMPOUND["vibration_gt"]:
        return "COMPOUND_CRITICAL_FAULT"
    if any(r[m] > RULES[m]["crit"] for m in RULES):
        return "CRITICAL"
    if any(r[m] > RULES[m]["warn"] for m in RULES):
        return "WARNING"
    return "NOMINAL"


def user_text(body: dict) -> str:
    """Texto del ultimo mensaje de usuario; `content` puede ser str o lista de partes."""
    for m in reversed(body.get("messages", [])):
        if m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "".join(p.get("text", "") for p in c
                           if isinstance(p, dict) and p.get("type", "text") == "text")
    return ""


def parse_readings(text: str):
    found = {k: float(v) for k, v in READING.findall(text)}
    return found if set(found) == set(RULES) else None


def evidence(r: dict, label: str) -> list:
    """Las cifras y umbrales que justifican la etiqueta (la 'cinta' que viaja al Gateway)."""
    def val(m):
        return FMT[m].format(r[m]) + " " + UNITS[m]
    if label == "COMPOUND_CRITICAL_FAULT":
        return [f"temperature {val('temperature')} above {COMPOUND['temperature_gt']}",
                f"vibration {val('vibration')} above {COMPOUND['vibration_gt']}"]
    if label == "CRITICAL":
        return [f"{m} {val(m)} above {RULES[m]['crit']}" for m in RULES if r[m] > RULES[m]["crit"]]
    if label == "WARNING":
        return [f"{m} {val(m)} above {RULES[m]['warn']}" for m in RULES if r[m] > RULES[m]["warn"]]
    return []


def extractive_answer(r: dict, label: str) -> str:
    """Respuesta segura construida solo con las cifras y umbrales (formato de dos lineas)."""
    ev = evidence(r, label)
    if ev:
        reason = "; ".join(ev) + "."
    else:
        reason = "all readings within limits: " + ", ".join(
            f"{m} {FMT[m].format(r[m])} {UNITS[m]}" for m in RULES) + "."
    return f"SEVERITY: {label}\nREASON: {reason}"
