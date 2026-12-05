mkdir -p /app/data/manuals /app/data/sensors /app/logs/map_buckets /app/scripts

cat << 'EOF' > /app/scripts/generate_synthetic_data.py
#!/usr/bin/env python3
import json, random

random.seed(42)

manual_sections = [
    {
        "id": "SEC-1.1",
        "text": "Section 1.1 (Bearing Temperature): Normal operating bearing temperature for Turbine-A is 62.0 C to 74.5 C. Warning range is 74.6 C to 78.0 C. Values strictly above 78.0 C indicate critical overheating requiring immediate load reduction."
    },
    {
        "id": "SEC-2.3",
        "text": "Section 2.3 (Lubrication Oil Pressure): Nominal lubrication oil pressure must remain between 3.10 bar and 4.20 bar. Pressure below 3.10 bar indicates pump cavitation or leak; pressure above 4.20 bar indicates relief valve blockage."
    },
    {
        "id": "SEC-3.4",
        "text": "Section 3.4 (Shaft Vibration RMS): Acceptable radial shaft vibration RMS is 0.50 mm/s to 2.50 mm/s. Readings between 2.51 mm/s and 3.80 mm/s require balance inspection. Readings above 3.80 mm/s require emergency shutdown."
    },
    {
        "id": "SEC-4.1",
        "text": "Section 4.1 (Rotor Speed & Compound Fault Rule): Nominal rotor speed is 2980 RPM to 3020 RPM. If bearing temperature exceeds 78.0 C AND vibration exceeds 2.50 mm/s simultaneously, classify as COMPOUND_CRITICAL_FAULT."
    }
]

cases = []
for i in range(60):
    regime = i % 3  # 0: NOMINAL, 1: SINGLE_WARNING_OR_FAULT, 2: COMPOUND_MULTI_SENSOR
    if regime == 0:
        temp = round(random.uniform(63.0, 74.0), 2)
        press = round(random.uniform(3.20, 4.10), 2)
        vib = round(random.uniform(0.70, 2.30), 2)
        rpm = random.randint(2985, 3015)
        expected_status = "NOMINAL"
    elif regime == 1:
        temp = round(random.uniform(75.0, 77.8), 2)
        press = round(random.uniform(3.15, 4.15), 2)
        vib = round(random.uniform(0.80, 2.40), 2)
        rpm = random.randint(2982, 3018)
        expected_status = "WARNING"
    else:
        temp = round(random.uniform(78.5, 84.9), 2)
        press = round(random.uniform(2.60, 3.05), 2)
        vib = round(random.uniform(2.65, 4.20), 2)
        rpm = random.randint(2940, 3055)
        expected_status = "CRITICAL"

    payload = (
        f"Telemetry [case={i+1:02d}]: device=Turbine-A, bearing_temp={temp:.2f} C, "
        f"oil_pressure={press:.2f} bar, vibration_rms={vib:.2f} mm/s, rotor_speed={rpm} RPM."
    )
    cases.append({
        "case_id": i + 1,
        "regime": expected_status,
        "payload": payload,
        "expected_numbers": [f"{temp:.2f}", f"{press:.2f}", f"{vib:.2f}", f"{rpm}"],
        "expected_status": expected_status
    })

with open("/app/data/manuals/turbine_manual.json", "w") as f:
    json.dump(manual_sections, f, indent=2)

with open("/app/data/sensors/synthetic_60_cases.jsonl", "w") as f:
    for c in cases:
        f.write(json.dumps(c) + "\n")

print("Generadas 4 secciones de manual y 60 casos sinteticos en /app/data/")
EOF

python3 /app/scripts/generate_synthetic_data.py