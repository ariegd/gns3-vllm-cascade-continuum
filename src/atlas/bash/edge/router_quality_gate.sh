cat << 'EOF' > /app/scripts/router_quality_gate.py
#!/usr/bin/env python3
import re
import torch
import numpy as np
from transformers import AutoTokenizer, AutoModel

RTT_PRIORS_MS = {
    "P1_LAN": (5.0, 25.0),
    "P2_WAN": (20.0, 120.0),
    "P3_CONGESTED": (45.0, 280.0),
}

class EdgeRouterAndGate:
    def __init__(self, model_name="distilbert/distilbert-base-uncased"):
        self.tokenizer = AutoTokenizer.from_pretrained(model_name, local_files_only=True)
        self.model = AutoModel.from_pretrained(model_name, local_files_only=True).to("cpu")
        self.model.eval()
        # Vector prototipo determinista calibrado sobre terminos de anomalia tecnica
        proto_text = (
            "CRITICAL compound fault overheating emergency shutdown cavitation blockage "
            "exceeds limit simultaneous bearing temperature vibration pressure"
        )
        self.fault_proto = self._embed(proto_text)

    @torch.no_grad()
    def _embed(self, text: str) -> np.ndarray:
        inputs = self.tokenizer(text, return_tensors="pt", truncation=True, max_length=160)
        out = self.model(**inputs).last_hidden_state[:, 0, :].squeeze(0).numpy()
        norm = np.linalg.norm(out) + 1e-9
        return out / norm

    def extract_telemetry_features(self, payload: str) -> dict:
        t_m = re.search(r"bearing_temp=([0-9.]+)", payload)
        p_m = re.search(r"oil_pressure=([0-9.]+)", payload)
        v_m = re.search(r"vibration_rms=([0-9.]+)", payload)
        r_m = re.search(r"rotor_speed=([0-9]+)", payload)
        temp = float(t_m.group(1)) if t_m else 70.0
        press = float(p_m.group(1)) if p_m else 3.6
        vib = float(v_m.group(1)) if v_m else 1.2
        rpm = int(r_m.group(1)) if r_m else 3000

        # Severidad fisica normalizada respecto a umbrales del manual
        sev = 0.0
        if temp > 78.0:
            sev += 0.45
        elif temp >= 74.6:
            sev += 0.25
        if press < 3.10 or press > 4.20:
            sev += 0.30
        if vib > 2.50:
            sev += 0.35
        if rpm < 2980 or rpm > 3020:
            sev += 0.20

        return {
            "temp": temp,
            "press": press,
            "vib": vib,
            "rpm": rpm,
            "physical_severity": min(1.0, sev),
        }

    def score_complexity(self, payload: str, context: str, rerank_scores: np.ndarray) -> tuple[float, dict]:
        feats = self.extract_telemetry_features(payload)
        emb = self._embed(f"{payload} | {context[:220]}")
        sem_sim = float(np.clip((np.dot(emb, self.fault_proto) - 0.55) / 0.35, 0.0, 1.0))
        margin = float(rerank_scores[0] - rerank_scores[-1]) if len(rerank_scores) > 1 else 0.0
        uncertainty = float(np.clip(1.0 / (1.0 + np.exp(margin)), 0.0, 1.0))

        # Fusion de senal semantica DistilBERT + severidad fisica + incertidumbre Reranker
        p_complex = float(np.clip(0.55 * feats["physical_severity"] + 0.30 * sem_sim + 0.15 * uncertainty, 0.0, 1.0))
        return p_complex, feats

    def decide_route(self, p_complex: float, profile: str, slo_ms: float) -> str:
        _, rtt_cloud = RTT_PRIORS_MS.get(profile, (20.0, 120.0))

        # Regimen R1: Nominal estable (p_complex < 0.30)
        if p_complex < 0.30:
            if slo_ms <= 1500.0:
                return "EDGE"
            return "FOG"

        # Regimen R2: Advertencia monovariable (0.30 <= p_complex < 0.70)
        if p_complex < 0.70:
            if slo_ms <= 1500.0 and profile == "P3_CONGESTED":
                return "EDGE"
            return "FOG"

        # Regimen R3: Anomalia critica o compuesta (p_complex >= 0.70)
        if slo_ms <= 1500.0:
            return "FOG"
        if slo_ms <= 3000.0 and (profile == "P3_CONGESTED" or rtt_cloud > 200.0):
            return "FOG"
        return "CLOUD"

    def edge_verified_template(self, feats: dict, top_section_id: str) -> str:
        temp, press, vib, rpm = feats["temp"], feats["press"], feats["vib"], feats["rpm"]
        if temp > 78.0 or vib > 3.80 or (temp > 78.0 and vib > 2.50):
            status = "CRITICAL"
        elif temp >= 74.6 or vib > 2.50 or press < 3.10 or press > 4.20 or rpm < 2980 or rpm > 3020:
            status = "WARNING"
        else:
            status = "NOMINAL"
        return (
            f"STATUS: {status} | VALUES: {temp:.2f} C, {press:.2f} bar, {vib:.2f} mm/s, {rpm} RPM | "
            f"REF: {top_section_id}"
        )

    @staticmethod
    def quality_gate(output_text: str, expected_numbers: list[str], expected_status: str) -> dict:
        up = output_text.upper()
        has_valid_tag = any(tag in up for tag in ("NOMINAL", "WARNING", "CRITICAL"))
        nums_preserved = sum(1 for n in expected_numbers if n in output_text) >= 3
        status_match = expected_status in up
        is_crit = expected_status == "CRITICAL"
        crit_fn = is_crit and ("CRITICAL" not in up)
        passed = has_valid_tag and nums_preserved and (not crit_fn)
        return {
            "passed": passed,
            "nums_preserved": nums_preserved,
            "status_match": status_match,
            "crit_fn": crit_fn,
        }
EOF