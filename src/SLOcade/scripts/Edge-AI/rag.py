"""Q2 (RAG): FAISS + all-MiniLM-L6-v2 para candidatos, ms-marco-MiniLM-L-6-v2 para reordenar, k=2.

Modelos reales (variables de entorno):
    RAG_EMBEDDER=minilm|hash   (defecto minilm)   EMBED_MODEL  (ruta o id HF)
    RAG_RERANKER=ce|overlap    (defecto ce)       RERANK_MODEL (ruta o id HF)
    CORPUS_PATH=fichero.jsonl con lineas {"id":..., "text":...}  (opcional)
Si un modelo no se puede cargar (sin red, sin cache, sin sentence-transformers), se usa un
sustituto ligero (embedding por hashing / solapamiento de terminos) y queda registrado en
`impl`; el resultado de una medida con sustituto NO es el del PoC final.
Para no depender de la red en el laboratorio: montar la cache de Hugging Face en solo
lectura y arrancar con HF_HUB_OFFLINE=1.
"""
import hashlib
import json
import os
import re
from pathlib import Path

import numpy as np

import sec

try:
    import faiss
except Exception:  # pragma: no cover
    faiss = None

TOKEN = re.compile(r"[a-z0-9_]+")


def default_passages():
    out = []
    for m, r in sec.RULES.items():
        out.append({"id": f"sec-{m}", "text":
                    f"{m} limits: warning above {r['warn']} {sec.UNITS[m]}, critical above {r['crit']} {sec.UNITS[m]}."})
    c = sec.COMPOUND
    out.append({"id": "sec-compound", "text":
                f"Compound critical fault: temperature above {c['temperature_gt']} celsius together with "
                f"vibration above {c['vibration_gt']} mm/s."})
    out.append({"id": "sec-format", "text":
                "Severity levels are NOMINAL, WARNING, CRITICAL and COMPOUND_CRITICAL_FAULT."})
    return out


def hash_embed(texts, dim=512):
    v = np.zeros((len(texts), dim), dtype="float32")
    for i, t in enumerate(texts):
        for tok in TOKEN.findall(t.lower()):
            h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
            v[i, h % dim] += 1.0 if (h >> 64) & 1 else -1.0
    n = np.linalg.norm(v, axis=1, keepdims=True)
    return v / np.maximum(n, 1e-9)


def overlap(q, p):
    a, b = set(TOKEN.findall(q.lower())), set(TOKEN.findall(p.lower()))
    return len(a & b) / max(len(a | b), 1)


class Retriever:
    def __init__(self, corpus_path=None, n_candidates=8, k=2):
        self.k, self.n_candidates = k, n_candidates
        path = corpus_path or os.environ.get("CORPUS_PATH")
        if path and Path(path).is_file():
            self.passages = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]
            self.corpus = path
        else:
            self.passages, self.corpus = default_passages(), "reglas-SEC-por-defecto"
        self.notes = []
        self._st = self._ce = None
        if os.environ.get("RAG_EMBEDDER", "minilm") == "minilm":
            try:
                from sentence_transformers import SentenceTransformer
                self._st = SentenceTransformer(os.environ.get("EMBED_MODEL", "sentence-transformers/all-MiniLM-L6-v2"))
            except Exception as e:
                self.notes.append(f"embedder->hash: {type(e).__name__}")
        if os.environ.get("RAG_RERANKER", "ce") == "ce":
            try:
                from sentence_transformers import CrossEncoder
                self._ce = CrossEncoder(os.environ.get("RERANK_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2"))
            except Exception as e:
                self.notes.append(f"reranker->overlap: {type(e).__name__}")
        self.impl = {"embedder": "all-MiniLM-L6-v2" if self._st else "hash",
                     "reranker": "ms-marco-MiniLM-L-6-v2" if self._ce else "overlap",
                     "index": "faiss" if faiss else "numpy"}
        self.vecs = self._embed([p["text"] for p in self.passages])
        if faiss:
            self.index = faiss.IndexFlatIP(self.vecs.shape[1])
            self.index.add(self.vecs)

    def _embed(self, texts):
        if self._st:
            return np.asarray(self._st.encode(texts, normalize_embeddings=True), dtype="float32")
        return hash_embed(texts)

    def retrieve(self, query: str):
        q = self._embed([query])
        n = min(self.n_candidates, len(self.passages))
        if faiss:
            _, idx = self.index.search(q, n)
            cand = [int(i) for i in idx[0] if i >= 0]
        else:
            cand = list(np.argsort(-(self.vecs @ q[0]))[:n])
        if self._ce:
            scores = self._ce.predict([(query, self.passages[i]["text"]) for i in cand])
        else:
            scores = [overlap(query, self.passages[i]["text"]) for i in cand]
        top = sorted(zip(cand, scores), key=lambda t: -float(t[1]))[: self.k]
        return [{"id": self.passages[i]["id"], "text": self.passages[i]["text"], "score": round(float(s), 4)}
                for i, s in top]
