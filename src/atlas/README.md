# Guía de Despliegue: GNS3 + Docker (`rocm/vllm`) para Compound AI (IoT / Fog / Cloud)

<p align="center">
  <img src="https://github.com/ariegd/gns3-vllm-cascade-continuum/blob/atlas/src/atlas/img/Captura%20desde%202026-12-04%2023-11-16.png" alt="Diagrama del sistema" width="500">
</p>

Esta guía documenta el flujo reproducible para construir la imagen base con herramientas de red y *Encoders* en GNS3, compartir la caché local de Hugging Face del equipo anfitrión sin duplicar espacio en disco, desplegar una topología **IoT / Fog / Cloud** sobre hardware **AMD Ryzen (ROCm)** siguiendo la arquitectura de **Atlas** (etapas *Encoder* en IoT y motores **vLLM** *Decoder* en Fog y Cloud) y ejecutar el perfilado de red y latencias de **Fase 1**.

[![Paper](https://img.shields.io/badge/Paper-arXiv%3A2609.04513-red.svg)](https://arxiv.org/abs/2609.04513)
[![Conference](https://img.shields.io/badge/Venue-IEEE%2FACM%20SEC%202026-orange.svg)](https://arxiv.org/abs/2609.04513)
[![Hugging Face](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Models-yellow.svg)](https://huggingface.co/models)
[![Dataset](https://img.shields.io/badge/Dataset-Synthetic%20IoT%20Telemetry-lightgrey.svg)](#88-dataset-de-evaluación-appdatasensorssynthetic_60_casesjsonl)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)

---

## Índice

1. [Construir o actualizar la imagen base (`rocm/vllm-net:latest`)](#1-construir-o-actualizar-la-imagen-base-rocmvllm-netlatest)
2. [Configurar red estática y DNS en cada nodo de GNS3](#2-configurar-red-estática-y-dns-en-cada-nodo-de-gns3)
3. [Declarar y enlazar la caché compartida de modelos (`extra_volumes` + `mount --bind`)](#3-declarar-y-enlazar-la-caché-compartida-de-modelos-extra_volumes--mount---bind)
4. [Descargar los modelos de *Atlas* en la caché compartida](#4-descargar-los-modelos-de-atlas-en-la-caché-compartida)
5. [Despliegue por niveles (Particionado de memoria unificada AMD Ryzen)](#5-despliegue-por-niveles-particionado-de-memoria-unificada-amd-ryzen)
6. [Verificación extremo a extremo desde `IoT` (*Smoke Test*)](#6-verificación-extremo-a-extremo-desde-iot-smoke-test)
7. [Fase 1: Perfilado de Red (`tc netem`) y Evaluación de SLOs (60 casos)](#7-fase-1-perfilado-de-red-tc-netem-y-evaluación-de-slos-60-casos)
8. [Especificación Técnica de la Arquitectura (`gns3-vllm-cascade-continuum`, rama `atlas`)](#8-especificación-técnica-de-la-arquitectura-gns3-vllm-cascade-continuum-rama-atlas)
   - [8.1. Enfoque Arquitectónico, Gateways de IA y Paralelismo](#81-enfoque-arquitectónico-gateways-de-ia-y-paralelismo)
   - [8.2. Inventario de Modelos: Encoders (CPU) vs. Decoders (iGPU ROCm)](#82-inventario-de-modelos-encoders-cpu-vs-decoders-igpu-rocm)
   - [8.3. Comunicación entre Nodos (`IoT -> Fog -> Cloud`)](#83-comunicación-entre-nodos-iot---fog---cloud)
   - [8.4. Workflow Utilizado (Pipeline de IA + ML Cascade)](#84-workflow-utilizado-pipeline-de-ia--ml-cascade)
   - [8.5. Planificador Dinámico (*Dynamic Scheduler / Query Planner*)](#85-planificador-dinámico-dynamic-scheduler--query-planner)
   - [8.6. Sistema de Métricas y Método de Extracción](#86-sistema-de-métricas-y-método-de-extracción)
   - [8.7. Base de Conocimiento RAG (`/app/data/manuals/turbine_manual.json`)](#87-base-de-conocimiento-rag-appdatamanualsturbine_manualjson)
   - [8.8. Dataset de Evaluación (`/app/data/sensors/synthetic_60_cases.jsonl`)](#88-dataset-de-evaluación-appdatasensorssynthetic_60_casesjsonl)

---

## 1. Construir o actualizar la imagen base (`rocm/vllm-net:latest`)

Los contenedores minimalistas como `rocm/vllm:latest` carecen de utilidades de red y pierden cualquier paquete instalado si se reinicia el nodo en GNS3.

### Opción A: Construcción directa desde el `Dockerfile` (Recomendado)
Desde el directorio raíz del repositorio donde residen `Dockerfile` y `scripts/`, ejecuta:
```bash
docker build -t rocm/vllm-net:latest .
```

### Opción B: Congelar un contenedor ya configurado en GNS3 (`docker commit`)
Si instalaste los paquetes manualmente dentro de un nodo activo (`GNS3.IoT.<PROJECT_ID>`), guarda su estado en el equipo anfitrión sin detener el nodo:
```bash
docker commit <CONTAINER_ID_O_NOMBRE> rocm/vllm-net:latest
```
> **Nota:** Actualiza la plantilla Docker en GNS3 (*Templates > Edit*) para que apunte a `rocm/vllm-net:latest` y verifica que el campo `ExtraHosts` esté vacío. Todos los nodos nuevos (`IoT`, `Fog`, `Cloud`) heredarán estas herramientas y librerías.

---

## 2. Configurar red estática y DNS en cada nodo de GNS3

En contenedores sin `systemd`, los clientes DHCP (`dhclient`) pueden asignar IP pero dejar `/etc/resolv.conf` vacío. Configura una IP estática única por nodo para evitar colisiones entre `IoT`, `Fog` y `Cloud`.

1. En GNS3, haz clic derecho sobre cada nodo > **Configure** > **Network** y define su dirección IP y DNS:

   * **Nodo `IoT` (conectado a `Switch1` + `NAT1`):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.220
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   * **Nodo `FOG` (plano Fog):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.187
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   * **Nodo `CLOUD` (plano Cloud):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.165
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   *(Si utilizas DHCP dinámico en `NAT1`, anota la IP asignada a cada nodo mediante `ip -4 addr show eth0` antes de lanzar las pruebas).*

2. Guarda los cambios y **reinicia los nodos** en GNS3 para aplicar la red.

---

## 3. Declarar y enlazar la caché compartida de modelos (`extra_volumes` + `mount --bind`)

Para evitar duplicar decenas de gigabytes de modelos en cada contenedor, se comparte la carpeta raíz `/home/dsa/.cache/huggingface` del anfitrión con todos los nodos.

> **Importante:** Siempre debe compartirse `/home/dsa/.cache/huggingface` completa para preservar los enlaces simbólicos relativos entre `hub/models--.../snapshots/` y `hub/blobs/`.

### 3.1. Inyectar `extra_volumes` en el proyecto `.gns3`
1. **Cierra el proyecto** en la interfaz de GNS3.
2. Ejecuta en el anfitrión (ajustando `proj_dir` a la ruta de tu proyecto):
```bash
python3 -c '
import glob, json, os

proj_dir = "/home/dsa/GNS3/projects/d4b3366a-40c6-44d0-9533-e1d0767aceb7"
f = glob.glob(f"{proj_dir}/*.gns3")[0]

with open(f, "r") as fp:
    data = json.load(fp)

print("--- LÍNEAS PARA /etc/fstab ---")
for node in data["topology"]["nodes"]:
    props = node.get("properties", {})
    if "vllm" in props.get("image", ""):
        props["extra_volumes"] = ["/home/dsa/.cache/huggingface"]
        target = f"{proj_dir}/project-files/docker/{node[\"node_id\"]}/home/dsa/.cache/huggingface"
        os.makedirs(target, exist_ok=True)
        print(f"# Nodo: {node[\"name\"]}")
        print(f"/home/dsa/.cache/huggingface {target} none bind,nofail 0 0")

with open(f, "w") as fp:
    json.dump(data, fp, indent=4)
'
```

### 3.2. Activar el montaje permanente en `/etc/fstab`
1. Añade las líneas generadas al final de `/etc/fstab` (`sudo nano /etc/fstab`) y aplica el montaje:
```bash
sudo systemctl daemon-reload
sudo mount -a
mount | grep huggingface
```
2. Abre el proyecto en GNS3 y arranca los nodos.

---

## 4. Descargar los modelos de *Atlas* en la caché compartida

Con el nodo `IoT` encendido y salida a Internet vía `NAT1`, descarga únicamente los pesos PyTorch/Safetensors (`allow_patterns`) mediante `snapshot_download` de `huggingface_hub` (evitando descargar pesos redundantes `.ot`, `.h5` o `.msgpack` que provocan *timeouts*):

```bash
unset HF_HUB_OFFLINE
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_DISABLE_XET=1

python3 << 'EOF'
from huggingface_hub import snapshot_download

models = [
    # 1. Modelos SLM Encoder / Router (ejecución en CPU en IoT)
    "sentence-transformers/all-MiniLM-L6-v2",
    "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "BAAI/bge-reranker-base",
    "distilbert/distilbert-base-uncased",
    # 2. Modelos LLM Decoder (ejecución en iGPU AMD en FOG y CLOUD)
    "Microsoft/Phi-3.5-mini-instruct",
    "Qwen/Qwen2.5-Coder-7B-Instruct",
]

for repo_id in models:
    print(f"Descargando {repo_id}...")
    path = snapshot_download(
        repo_id=repo_id,
        allow_patterns=["*.safetensors", "*.json", "*.model", "*.txt"],
    )
    print(f"  -> OK en: {path}")
EOF
```

---

## 5. Despliegue por niveles (Particionado de memoria unificada AMD Ryzen)

En arquitecturas AMD Ryzen con memoria compartida CPU/iGPU, el tier `IoT` se aísla exclusivamente en **CPU**, mientras que `FOG` y `CLOUD` se reparten la memoria de aceleración ROCm mediante `--gpu-memory-utilization`.

### 5.1. Nivel `IoT` (SLM Encoders en CPU, modo 100 % offline)
Bloquea la visibilidad de la iGPU para dejar el 100 % de la VRAM disponible a `FOG` y `CLOUD`:
```bash
export HIP_VISIBLE_DEVICES=""
export ROCR_VISIBLE_DEVICES=""
export CUDA_VISIBLE_DEVICES=""
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

# Verificación de aislamiento CPU y carga offline
python3 -c "import torch; from transformers import AutoTokenizer; print('GPUs visibles en IoT:', torch.cuda.device_count()); AutoTokenizer.from_pretrained('distilbert/distilbert-base-uncased'); print('Encoders listos en modo offline')"
```

### 5.2. Nivel `FOG` (Primer escalón Decoder: 35 % memoria iGPU)
Si `FOG` fue clonado desde `IoT`, asegúrate primero de eliminar las variables que ocultan la GPU:
```bash
unset HIP_VISIBLE_DEVICES ROCR_VISIBLE_DEVICES CUDA_VISIBLE_DEVICES
sed -i '/HIP_VISIBLE_DEVICES/d;/ROCR_VISIBLE_DEVICES/d;/CUDA_VISIBLE_DEVICES/d' ~/.bashrc
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

vllm serve Microsoft/Phi-3.5-mini-instruct \
  --host 0.0.0.0 \
  --port 8001 \
  --gpu-memory-utilization 0.35 \
  --max-model-len 2048 \
  --enforce-eager
```

### 5.3. Nivel `CLOUD` (Segundo escalón Decoder: 55 % memoria iGPU)
Una vez que `FOG` muestre `Application startup complete`, levanta `CLOUD` en su consola:
```bash
unset HIP_VISIBLE_DEVICES ROCR_VISIBLE_DEVICES CUDA_VISIBLE_DEVICES
sed -i '/HIP_VISIBLE_DEVICES/d;/ROCR_VISIBLE_DEVICES/d;/CUDA_VISIBLE_DEVICES/d' ~/.bashrc

# 1. Asegurar que no queda ningún proceso vllm previo en memoria
pkill -9 -f vllm 2>/dev/null || true

# 2. Configurar entorno offline
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

# 3. Arrancar vLLM en Cloud con 0.55 de utilización de memoria GPU
vllm serve Qwen/Qwen2.5-Coder-7B-Instruct \
  --host 0.0.0.0 \
  --port 8002 \
  --gpu-memory-utilization 0.55 \
  --max-model-len 2048 \
  --max-num-seqs 4 \
  --enforce-eager
```

---

## 6. Verificación extremo a extremo desde `IoT` (*Smoke Test*)

Con `FOG` (`192.168.122.187:8001`) y `CLOUD` (`192.168.122.165:8002`) activos, ejecuta desde la consola de `IoT` tanto el descubrimiento de modelos como el *workflow* base (`scripts/run_iot_workflow.py`):

```bash
export HIP_VISIBLE_DEVICES="" ROCR_VISIBLE_DEVICES="" CUDA_VISIBLE_DEVICES=""
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1
export IP_FOG="192.168.122.187"
export IP_CLOUD="192.168.122.165"

# 1. Comprobación de endpoints OpenAI-compatible
curl -s http://${IP_FOG}:8001/v1/models | python3 -m json.tool
curl -s http://${IP_CLOUD}:8002/v1/models | python3 -m json.tool

# 2. Ejecución del workflow compuesto (Encoders CPU -> Decoders Fog y Cloud)
python3 /app/scripts/run_iot_workflow.py
```

---

## 7. Fase 1: Perfilado de Red (`tc netem`) y Evaluación de SLOs (60 casos)

En esta fase se evalúa el flujo compuesto **RAG ($k_{rr}=2$)** precargando los *Encoders* de forma residente en la RAM de `IoT` y sometiendo los enlaces de `FOG` y `CLOUD` a tres perfiles de latencia controlada frente a tres objetivos de tiempo de respuesta (**SLO**: `1.500 ms`, `3.000 ms` y `5.000 ms`).

> **Nota sobre persistencia en `IoT`:** Si el contenedor de `IoT` se detiene y reinicia en GNS3 sin haber consolidado la imagen con `docker commit` ni tener `/app` montado como volumen persistente, los archivos en `/app` se reinician. Asegúrate de contar con ambos *scripts* en `/app/scripts/` antes de lanzar las pruebas.

### 7.1. Ejecutar los *scripts* base en `IoT`

#### 7.1.1. Script 1: Generar el *dataset* sintético (`/app/scripts/generate_synthetic_data.py`)
Ejecuta el generador dentro de **`IoT`** para crear las 4 reglas del manual técnico en inglés (`/app/data/manuals/turbine_manual.json`) y los 60 casos de telemetría (`/app/data/sensors/synthetic_60_cases.jsonl` — 20 `NOMINAL`, 20 `WARNING` y 20 `CRITICAL`):

```bash
python3 /app/scripts/generate_synthetic_data.py
```

#### 7.1.2. Script 2: Ejecutar el evaluador de red y SLOs (`/app/scripts/benchmark_network_slo.py`)
Con los datos generados, prepara las variables de entorno en **`IoT`** (aislamiento CPU, modo *offline* e IPs de `FOG` y `CLOUD`) y ejecuta el *script* encargado de precargar los *Encoders* en RAM, consultar secuencialmente ambos niveles y registrar latencias E2E, cumplimiento de SLOs, integridad numérica (`CifrasOK`) y precisión diagnóstica (`DiagOK`).

### 7.2. Matriz de perfiles de red en GNS3 (`tc netem`)

> **Importante:** Los comandos `docker exec ... tc qdisc` deben ejecutarse siempre desde una terminal del **equipo anfitrión (`DSAAMD-Ryzen`)**, nunca desde dentro de `IoT`.

| Perfil de red | Retardo en `FOG` (`eth0`) | Retardo en `CLOUD` (`eth0`) | Escenario emulado |
| :--- | :--- | :--- | :--- |
| **`P1_LAN`** | `5 ms ± 1 ms` | `25 ms ± 5 ms` | Planta local industrial con salida a nube regional |
| **`P2_WAN`** | `20 ms ± 4 ms` | `120 ms ± 20 ms` | Subestación remota conectada mediante enlace WAN / 5G |
| **`P3_CONGESTED`** | `45 ms ± 10 ms` | `280 ms ± 40 ms` | Saturación de red troncal o enlace degradado |

### 7.3. Ejecución secuencial de los tres perfiles

1. **Perfil `P1_LAN` (*Smoke test* de 10 casos + campaña completa de 60 casos):**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 5ms 1ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 25ms 5ms
     ```
   * En **`IoT`**:
     ```bash
     export HIP_VISIBLE_DEVICES="" ROCR_VISIBLE_DEVICES="" CUDA_VISIBLE_DEVICES=""
     export HF_HOME=/home/dsa/.cache/huggingface
     export HF_HUB_OFFLINE=1
     export IP_FOG="192.168.122.187"
     export IP_CLOUD="192.168.122.165"

     # Smoke test rapido (10 casos)
     python3 /app/scripts/benchmark_network_slo.py P1_LAN 10

     # Campana completa (60 casos)
     python3 /app/scripts/benchmark_network_slo.py P1_LAN 60
     ```

2. **Perfil `P2_WAN`:**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 20ms 4ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 120ms 20ms
     ```
   * En **`IoT`**:
     ```bash
     python3 /app/scripts/benchmark_network_slo.py P2_WAN 60
     ```

3. **Perfil `P3_CONGESTED`:**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 45ms 10ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 280ms 40ms
     ```
   * En **`IoT`**:
     ```bash
     python3 /app/scripts/benchmark_network_slo.py P3_CONGESTED 60
     ```

4. **Restaurar enlaces sin retardo artificial (opcional al finalizar):**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc del dev eth0 root 2>/dev/null || true
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc del dev eth0 root 2>/dev/null || true
     ```

*(Las trazas detalladas caso a caso se almacenan automáticamente en `/app/logs/map_buckets/bench_<PERFIL>.jsonl` para alimentar las Fases 2 y 3).*

---

## 8. Especificación Técnica de la Arquitectura (`gns3-vllm-cascade-continuum`, rama `atlas`)

### 8.1. Enfoque Arquitectónico, Gateways de IA y Paralelismo

El sistema implementa el paradigma de **Cascade Routing unificado** adaptado a redes industriales heterogéneas (*IoT–Fog–Cloud*) sobre hardware compartido AMD Ryzen AI MAX+ 395 (`gfx1151`, 31,22 GiB de memoria unificada):

* **Gateway y Enrutamiento en `IoT` (`192.168.122.220`):** Actúa como punto de entrada de la telemetría IoT y orquestador ligero en Python, combinando recuperación semántica local con un **verificador simbólico determinista (`< 1 ms`)** que gobierna el escalado hacia la nube sin depender de *gateways* externos pesados.
* **Aislamiento de Paralelismo (`DP=1, TP=1, PP=1`):** Cada instancia `vLLM` opera sin particionado multi-GPU (`tensor_parallel_size=1`, `pipeline_parallel_size=1`, `data_parallel_size=1`), evitando la penalización de sincronización *All-Reduce* sobre enlaces Ethernet emulados con retardo WAN (`tc netem`) y sustituyendo el *model sharding* por una cascada jerárquica de modelos completos.

### 8.2. Inventario de Modelos: Encoders (CPU) vs. Decoders (iGPU ROCm)

La arquitectura desacopla estrictamente los modelos de comprensión (**Encoders**, ejecutados en CPU/RAM en `IoT`) de los modelos de generación autoregresiva (**Decoders**, ejecutados en la iGPU Radeon 8060S mediante `vLLM` en `FOG` y `CLOUD`) para evitar contención de VRAM:

| Tipo de Modelo | Identificador Hugging Face | Nodo y Dispositivo | Función en la Arquitectura |
| :--- | :--- | :--- | :--- |
| **Encoder (Bi-Encoder)** | `sentence-transformers/all-MiniLM-L6-v2` | **`IoT`** (`CPU / RAM`) | Genera *embeddings* densos de la telemetría y de las secciones del manual técnico para la búsqueda vectorial inicial. |
| **Encoder (Cross-Encoder)** | `cross-encoder/ms-marco-MiniLM-L-6-v2` | **`IoT`** (`CPU / RAM`) | Reordena (*Reranker*, $k_{rr}=2$) los fragmentos candidatos evaluando conjuntamente la lectura de sensores y cada regla normativa. |
| **Encoder (Reranker alt.)** | `BAAI/bge-reranker-base` | **`IoT`** (`CPU / RAM`) | Modelo reordenador alternativo precargado en la caché compartida para ablaciones de precisión de recuperación. |
| **Encoder (Classifier)** | `distilbert/distilbert-base-uncased` | **`IoT`** (`CPU / RAM`) | Clasificador ligero base para el pre-enrutador predictivo (*Learning to Defer*) entrenado con las trazas históricas `P1–P3`. |
| **Decoder (SLM Nivel 1)** | `Microsoft/Phi-3.5-mini-instruct` | **`FOG`** (`iGPU ROCm`, cuota `0.35`, puerto `8001`) | Primer escalón de inferencia (`bfloat16`); ofrece baja latencia de red (`5–45 ms`) y 100 % de acierto diagnóstico, aunque presenta degradación numérica en casos complejos. |
| **Decoder (LLM Nivel 2)** | `Qwen/Qwen2.5-Coder-7B-Instruct` | **`CLOUD`** (`iGPU ROCm`, cuota `0.55`, puerto `8002`) | Segundo escalón garante (`bfloat16`, `14,25 GiB`); resuelve consultas escaladas asegurando 100 % de fidelidad en magnitudes físicas a mayor coste de red (`25–280 ms`). |

### 8.3. Comunicación entre Nodos (`IoT -> Fog -> Cloud`)

* **Plano de Red GNS3 (`eth0`):** Los tres contenedores se interconectan en la subred `192.168.122.0/24` (`IoT: .220`, `FOG: .187`, `CLOUD: .165`) atravesando interfaces virtuales controladas mediante `tc qdisc netem` desde el anfitrión.
* **Protocolo de Transporte Activo:** Comunicación síncrona mediante **API REST (HTTP/1.1 + JSON)** contra el *endpoint* compatible con OpenAI de `vLLM` (`POST /v1/chat/completions`), con `temperature=0.0` y `max_tokens=90`.
* **Transporte Interno y Evolución:** Internamente, `vLLM V1` comunica su `APIServer` con el `EngineCoreProc` mediante **ZeroMQ (ZMQ)** y memoria compartida. Sobre la red virtual, la capa cliente de `IoT` está preparada para migrar de peticiones HTTP/1.1 sin sesión a conexiones persistentes **HTTP Keep-Alive + Streaming SSE (`"stream": true`)**, permitiendo medir **TTFT real** e interrumpir tempranamente la generación de `FOG` (*Early-Abort Cascade*) en cuanto se detecta un error numérico.

### 8.4. Workflow Utilizado (Pipeline de IA + ML Cascade)

El flujo de extremo a extremo combina un **Pipeline de IA secuencial** en `IoT` con una **ML Cascade condicional** entre `FOG` y `CLOUD`:

```text
[Telemetría IoT] ──► (Embeddings) ──► (Vector Search) ──► (Reranker k=2)   ◀── 1. Pipeline de IA (Lineal en IoT)
                                                                │
                                                                ▼
                                                     [FOG: Phi-3.5-mini]
                                                                │
                                                        ¿CifrasOK == True?
                                                        ├── SÍ ──► [FIN: Salida rápida]      ◀── 2. ML Cascade
                                                        └── NO ──► [CLOUD: Qwen2.5-7B] ──► [FIN]
```

1. **Tramo 1 — Pipeline de IA (*Static RAG Chain* en `IoT`):** Ejecuta etapas funcionales distintas y obligatorias en CPU (`all-MiniLM-L6-v2` $\rightarrow$ similitud coseno $\rightarrow$ `ms-marco-MiniLM-L-6-v2`) para ensamblar un *prompt* acotado (`< 300 tokens`) fundamentado en el manual técnico.
2. **Tramo 2 — ML Cascade (*Conditional Escalation* `FOG -> CLOUD`):** Ambos LLMs compiten por resolver la misma tarea de diagnóstico. Si la respuesta de `FOG` supera la auditoría numérica (`CifrasOK`) y de estado (`DiagOK`), el flujo termina inmediatamente; en caso contrario, escala a `CLOUD`. Adicionalmente, el esquema soporta variantes multi-workflow (**W1**: triaje rápido sin RAG; **W2**: RAG + cascada con verificador; **W3**: encadenamiento secuencial donde la salida de `FOG` alimenta la entrada de `CLOUD`).

### 8.5. Planificador Dinámico (*Dynamic Scheduler / Query Planner*)

La planificación en tiempo real opera de forma descentralizada en tres niveles coordinados:

1. **Nivel Lógico (`Query Planner` en `IoT`):** Evalúa en `< 1 ms` el cumplimiento de restricciones simbólicas (`CifrasOK`) sobre la salida de `FOG` y el perfil de retardo activo (`P1_LAN`, `P2_WAN`, `P3_CONGESTED`) frente a los presupuestos temporales (**SLO** `1.5 s`, `3.0 s`, `5.0 s`) para decidir el escalado a `CLOUD`.
2. **Nivel Físico Inter-Nodo (Particionado de Memoria Unificada):** Reparte estáticamente la VRAM de la iGPU AMD Radeon 8060S (`0.35` para `FOG` y `0.55` para `CLOUD`, con `--max-num-seqs 4` y `--enforce-eager`), mientras bloquea la visibilidad GPU en `IoT` (`HIP_VISIBLE_DEVICES=""`) para garantizar cero colisiones *Out-Of-Memory*.
3. **Nivel Físico Intra-Nodo (`vLLM V1 EngineCore`):** Gestiona en vivo el *Continuous Batching* (agrupación dinámica de peticiones sin colas de espera) y la reutilización de bloques KV mediante *PagedAttention* y *Prefix Caching* sobre el *system prompt* y reglas del manual.

### 8.6. Sistema de Métricas y Método de Extracción

Las métricas se registran caso a caso en `/app/logs/map_buckets/bench_<PERFIL>.jsonl` y se consolidan en consola al finalizar cada tanda:

| Métrica | Fórmula / Definición Técnica | Fuente y Método de Extracción |
| :--- | :--- | :--- |
| **Latencia E2E (`P50` / `P95`)** | $T_{\text{E2E}} = T_{\text{iot}} + T_{\text{remote}}$ (incluye *Encoders* en `IoT`, transporte `netem` e inferencia completa). | Cronometrada con `time.perf_counter()` en `benchmark_network_slo.py` (`np.percentile(lats, 50/95)`). |
| **Cumplimiento de SLO (`SLO Attainment`)** | Porcentaje de peticiones con $T_{\text{E2E}} \le \tau$, para $\tau \in \{1500, 3000, 5000\}\text{ ms}$. | Calculado en `benchmark_network_slo.py` (`np.mean(lats <= umbral) * 100`). |
| **Fidelidad Numérica (`CifrasOK`)** | Verifica si al menos 2 de las 4 magnitudes exactas de entrada (`expected_numbers`) aparecen literales en la respuesta. | Auditoría determinista por coincidencia de subcadenas en `benchmark_network_slo.py`. |
| **Precisión Diagnóstica (`DiagOK`)** | Verifica si la etiqueta *ground truth* (`NOMINAL`, `WARNING` o `CRITICAL`) aparece en la salida del modelo. | Comparación exacta sobre `ans.upper()` en `benchmark_network_slo.py`. |
| **Tasa de Escalado (`Deferral Rate`)** | Porcentaje de consultas en las que `FOG` falla `CifrasOK` o `DiagOK` y requiere invocación a `CLOUD`. | Derivado de los registros JSONL en `/app/logs/map_buckets/bench_<PERFIL>.jsonl`. |
| **TTFT y TPOT** | **TTFT:** tiempo hasta el primer *token* (*prefill* + red).<br>**TPOT:** tiempo medio entre *tokens* consecutivos de salida. | 1. **Servidor:** Endpoint Prometheus `http://<IP>:<PUERTO>/metrics` de `vLLM` (`vllm:time_to_first_token_seconds` y `vllm:inter_token_latency_seconds`).<br>2. **Cliente E2E:** Activando `"stream": true` (SSE) en `IoT` para medir $t_{1\text{er\_token}} - t_0$ y $(t_{\text{fin}} - t_{1\text{er\_token}})/(N_{\text{tokens}}-1)$. |

### 8.7. Base de Conocimiento RAG (`/app/data/manuals/turbine_manual.json`)

Archivo JSON estructurado generado por `/app/scripts/generate_synthetic_data.py` que contiene **4 secciones normativas** de operación para `Turbine-A`. Cada entrada sigue el esquema `{"id": "<CÓDIGO>", "text": "<REGLA_EN_INGLÉS>"}`:

```json
[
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
```

* **`SEC-1.1` (Bearing Temperature):** Rango normal `62.0 °C – 74.5 °C`; advertencia (`WARNING`) `74.6 °C – 78.0 °C`; sobrecalentamiento crítico (`> 78.0 °C`).
* **`SEC-2.3` (Lubrication Oil Pressure):** Rango nominal `3.10 bar – 4.20 bar`; cavitación/fuga por debajo de `3.10 bar` o bloqueo de válvula por encima de `4.20 bar`.
* **`SEC-3.4` (Shaft Vibration RMS):** Rango aceptable `0.50 mm/s – 2.50 mm/s`; inspección de equilibrado `2.51 – 3.80 mm/s`; parada de emergencia `> 3.80 mm/s`.
* **`SEC-4.1` (Rotor Speed & Compound Fault Rule):** Velocidad nominal `2980 – 3020 RPM`. Define la **regla de fallo compuesto (`COMPOUND_CRITICAL_FAULT`)** cuando `bearing_temp > 78.0 °C` **Y** `vibration_rms > 2.50 mm/s` simultáneamente.

### 8.8. Dataset de Evaluación (`/app/data/sensors/synthetic_60_cases.jsonl`)

Archivo en formato **JSON Lines** (una instancia JSON por línea, semilla fija `random.seed(42)`) con **60 casos balanceados** (20 `NOMINAL`, 20 `WARNING` y 20 `CRITICAL` alternados mediante `i % 3`):

```json
{"case_id": 1, "regime": "NOMINAL", "payload": "Telemetry [case=01]: device=Turbine-A, bearing_temp=70.03 C, oil_pressure=3.22 bar, vibration_rms=1.14 mm/s, rotor_speed=2993 RPM.", "expected_numbers": ["70.03", "3.22", "1.14", "2993"], "expected_status": "NOMINAL"}
{"case_id": 2, "regime": "WARNING", "payload": "Telemetry [case=02]: device=Turbine-A, bearing_temp=77.06 C, oil_pressure=3.83 bar, vibration_rms=2.23 mm/s, rotor_speed=2984 RPM.", "expected_numbers": ["77.06", "3.83", "2.23", "2984"], "expected_status": "WARNING"}
{"case_id": 3, "regime": "CRITICAL", "payload": "Telemetry [case=03]: device=Turbine-A, bearing_temp=81.28 C, oil_pressure=2.61 bar, vibration_rms=3.01 mm/s, rotor_speed=2943 RPM.", "expected_numbers": ["81.28", "2.61", "3.01", "2943"], "expected_status": "CRITICAL"}
```

* **`case_id` (`int`):** Identificador secuencial del caso (`1` a `60`).
* **`regime` / `expected_status` (`str`):** Etiqueta *ground truth* de severidad (`"NOMINAL"`, `"WARNING"` o `"CRITICAL"`).
* **`payload` (`str`):** Trama de telemetría IoT en inglés con 4 variables físicas que alimenta a los *Encoders* en `IoT` y al *prompt* de inferencia.
* **`expected_numbers` (`list[str]`):** Lista con las 4 magnitudes formateadas (`2 decimales` en temperatura, presión y vibración; `entero` en RPM) empleada como referencia exacta por el verificador simbólico `CifrasOK`.
