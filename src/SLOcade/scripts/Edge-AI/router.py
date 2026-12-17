"""Q3 (Router): clasifica la complejidad en simple | medium | high.

    simple -> se responde en el Edge (Qacc)     medium/high -> se escala al Gateway (Q1)

Modelo real: un distilbert-base-uncased AJUSTADO (fine-tuned) como clasificador, en ROUTER_MODEL
(ruta local o id HF) con etiquetas simple/medium/high. El distilbert-base-uncased sin ajustar
no clasifica nada: hay que entrenarlo y todavia no hay datos de entrenamiento definidos.
Sin ROUTER_MODEL (o si no carga) se usa un sustituto por reglas y `impl` lo dice.

Entrada del clasificador: "<etiqueta Q0> | <consulta>".
Restriccion: el Edge solo sabe responder localmente telemetria con lecturas; sin lecturas,
'simple' se sube a 'medium' (lo hace el facade).
"""
import os

CLASSES = ("simple", "medium", "high")
LABEL_CLASS = {"NOMINAL": "simple", "WARNING": "medium",
               "CRITICAL": "high", "COMPOUND_CRITICAL_FAULT": "high"}
HARD = ("prove", "derive", "step by step", "why ", "explain", "root cause", "diagnos")


class Router:
    def __init__(self):
        self.pipe, self.notes = None, []
        path = os.environ.get("ROUTER_MODEL")
        if path:
            try:
                from transformers import pipeline
                self.pipe = pipeline("text-classification", model=path, top_k=1, truncation=True, max_length=256)
            except Exception as e:
                self.notes.append(f"router->reglas: {type(e).__name__}")
        self.impl = "distilbert-finetuned" if self.pipe else "reglas-sustituto"

    def classify(self, text: str, label):
        if self.pipe:
            out = self.pipe(f"{label or 'NONE'} | {text[:1500]}")
            out = out[0][0] if isinstance(out[0], list) else out[0]
            if out["label"] in CLASSES:
                return out["label"]
        if label:
            return LABEL_CLASS[label]
        n = len(text.split())
        if n > 150 or any(h in text.lower() for h in HARD):
            return "high"
        return "medium"
