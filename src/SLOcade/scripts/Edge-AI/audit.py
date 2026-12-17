"""Q6 (Auditoria): integridad numerica determinista de la respuesta candidata.

Definicion operativa (PROPUESTA, para que la apruebes):
  1. Todo numero decimal citado debe ser exactamente una de las lecturas de Q0 o uno
     de los umbrales de las reglas. Un decimal que no sea ninguno es una cifra alterada
     o inventada y la auditoria falla. Los enteros se ignoran (p. ej. "2 lines").
  2. Si AUDIT_REQUIRE_CITATION=1, la respuesta debe citar al menos una lectura.
     Por defecto NO se exige: con el prompt actual el Qwen 7B no cito ninguna cifra en
     30/30 respuestas (la fidelidad medida era vacua), asi que exigirlo mandaria todo a
     degradacion. Se registra `cited` para medirlo.
  3. La etiqueta SEVERITY no hace fallar la auditoria: la etiqueta la fija Q0. Si el
     modelo la pone mal o falta, se reescribe con la de Q0 y se anota label_corrected.
"""
import os
import re

import sec

NUM = re.compile(r"(?<![\w.])-?\d+\.\d+(?!\w)")
IDS = re.compile(r"\b(?:CNC|FURN|HYD|PAINT)-\d+\b")
SEV_LINE = re.compile(r"^\s*SEVERITY:\s*([A-Z_]+)\s*$", re.M)
BARE_LABEL = re.compile(r"^\s*(NOMINAL|WARNING|CRITICAL|COMPOUND_CRITICAL_FAULT)\b[:.\-\s]*", re.I)
REQUIRE_CITATION = os.environ.get("AUDIT_REQUIRE_CITATION", "0") == "1"


def allowed_numbers(readings: dict) -> set:
    vals = set(readings.values())
    for r in sec.RULES.values():
        vals.update((r["warn"], r["crit"]))
    vals.update((sec.COMPOUND["temperature_gt"], sec.COMPOUND["vibration_gt"]))
    return vals


def audit(answer: str, readings, label):
    """Devuelve dict(ok, reasons, cited, label_corrected, text). Sin lecturas: no aplica."""
    if readings is None:
        return {"ok": True, "reasons": [], "cited": 0, "label_corrected": False,
                "text": answer, "applies": False}
    nums = [float(x) for x in NUM.findall(IDS.sub(" ", answer))]
    allowed = allowed_numbers(readings)
    reasons = [f"cifra_no_verificada:{n}" for n in nums if not any(abs(n - a) < 1e-9 for a in allowed)]
    cited = sum(any(abs(n - v) < 1e-9 for v in readings.values()) for n in nums)
    if REQUIRE_CITATION and cited == 0:
        reasons.append("no_cita_ninguna_lectura")

    m = SEV_LINE.search(answer)
    given = m.group(1) if m else None
    text = answer
    corrected = given != label
    if corrected:
        body = answer
        if m:
            body = SEV_LINE.sub("", answer, count=1)
        else:
            body = BARE_LABEL.sub("", answer, count=1)
        body = body.strip()
        reason = body.split("REASON:", 1)[1].strip() if "REASON:" in body else body
        text = f"SEVERITY: {label}\nREASON: {reason}"
    return {"ok": not reasons, "reasons": reasons, "cited": cited,
            "label_corrected": corrected, "text": text, "applies": True}
