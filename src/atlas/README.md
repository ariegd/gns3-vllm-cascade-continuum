# Guía de Despliegue: GNS3 + Docker (`rocm/vllm`) para Compound AI (Edge / Fog / Cloud)

<p align="center">
  <img src="https://github.com/ariegd/gns3-vllm-cascade-continuum/blob/atlas/src/atlas/img/Captura%20desde%202026-12-04%2023-11-16.png" alt="Diagrama del sistema" width="500">
</p>

Esta guía documenta el flujo reproducible para construir la imagen base con herramientas de red y *Encoders* en GNS3, compartir la caché local de Hugging Face del equipo anfitrión sin duplicar espacio en disco, desplegar una topología **Edge / Fog / Cloud** sobre hardware **AMD Ryzen (ROCm)** siguiendo la arquitectura de **Atlas** (etapas *Encoder* en Edge y motores **vLLM** *Decoder* en Fog y Cloud) y ejecutar el perfilado de red y latencias de **Fase 1**.

---

## 1. Construir o actualizar la imagen base (`rocm/vllm-net:latest`)

Los contenedores minimalistas como `rocm/vllm:latest` carecen de utilidades de red y pierden cualquier paquete instalado si se reinicia el nodo en GNS3.

### Opción A: Construcción directa desde el `Dockerfile` (Recomendado)
Desde el directorio raíz del repositorio donde residen `Dockerfile` y `scripts/`, ejecuta:
```bash
docker build -t rocm/vllm-net:latest .
```

### Opción B: Congelar un contenedor ya configurado en GNS3 (`docker commit`)
Si instalaste los paquetes manualmente dentro de un nodo activo (`GNS3.Edge.<PROJECT_ID>`), guarda su estado en el equipo anfitrión sin detener el nodo:
```bash
docker commit <CONTAINER_ID_O_NOMBRE> rocm/vllm-net:latest
```
> **Nota:** Actualiza la plantilla Docker en GNS3 (*Templates > Edit*) para que apunte a `rocm/vllm-net:latest` y verifica que el campo `ExtraHosts` esté vacío. Todos los nodos nuevos (`Edge`, `Fog`, `Cloud`) heredarán estas herramientas y librerías.

---

## 2. Configurar red estática y DNS en cada nodo de GNS3

En contenedores sin `systemd`, los clientes DHCP (`dhclient`) pueden asignar IP pero dejar `/etc/resolv.conf` vacío. Configura una IP estática única por nodo para evitar colisiones entre `Edge`, `Fog` y `Cloud`.

1. En GNS3, haz clic derecho sobre cada nodo > **Configure** > **Network** y define su dirección IP y DNS:

   * **Nodo `Edge` (conectado a `Switch1` + `NAT1`):**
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

Con el nodo `Edge` encendido y salida a Internet vía `NAT1`, descarga únicamente los pesos PyTorch/Safetensors (`allow_patterns`) mediante `snapshot_download` de `huggingface_hub` (evitando descargar pesos redundantes `.ot`, `.h5` o `.msgpack` que provocan *timeouts*):

```bash
unset HF_HUB_OFFLINE
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_DISABLE_XET=1

python3 << 'EOF'
from huggingface_hub import snapshot_download

models = [
    # 1. Modelos SLM Encoder / Router (ejecución en CPU en Edge)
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

En arquitecturas AMD Ryzen con memoria compartida CPU/iGPU, el tier `Edge` se aísla exclusivamente en **CPU**, mientras que `FOG` y `CLOUD` se reparten la memoria de aceleración ROCm mediante `--gpu-memory-utilization`.

### 5.1. Nivel `Edge` (SLM Encoders en CPU, modo 100 % offline)
Bloquea la visibilidad de la iGPU para dejar el 100 % de la VRAM disponible a `FOG` y `CLOUD`:
```bash
export HIP_VISIBLE_DEVICES=""
export ROCR_VISIBLE_DEVICES=""
export CUDA_VISIBLE_DEVICES=""
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

# Verificación de aislamiento CPU y carga offline
python3 -c "import torch; from transformers import AutoTokenizer; print('GPUs visibles en Edge:', torch.cuda.device_count()); AutoTokenizer.from_pretrained('distilbert/distilbert-base-uncased'); print('Encoders listos en modo offline')"
```

### 5.2. Nivel `FOG` (Primer escalón Decoder: 35 % memoria iGPU)
Si `FOG` fue clonado desde `Edge`, asegúrate primero de eliminar las variables que ocultan la GPU:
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

## 6. Verificación extremo a extremo desde `Edge` (*Smoke Test*)

Con `FOG` (`192.168.122.187:8001`) y `CLOUD` (`192.168.122.165:8002`) activos, ejecuta desde la consola de `Edge` tanto el descubrimiento de modelos como el *workflow* base (`scripts/run_edge_workflow.py`):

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
python3 /app/scripts/run_edge_workflow.py
```

---

## 7. Fase 1: Perfilado de Red (`tc netem`) y Evaluación de SLOs (60 casos)

En esta fase se evalúa el flujo compuesto **RAG ($k_{rr}=2$)** precargando los *Encoders* de forma residente en la RAM de `Edge` y sometiendo los enlaces de `FOG` y `CLOUD` a tres perfiles de latencia controlada frente a tres objetivos de tiempo de respuesta (**SLO**: `1.500 ms`, `3.000 ms` y `5.000 ms`).

### 7.1. Generar el *dataset* sintético estructurado en `Edge`
Dentro de la consola de **`Edge`**, genera las 4 reglas del manual técnico en inglés y los 60 casos de telemetría (20 `NOMINAL`, 20 `WARNING` y 20 `CRITICAL`):
```bash
python3 /app/scripts/generate_synthetic_data.py
```
*(Genera `/app/data/manuals/turbine_manual.json` y `/app/data/sensors/synthetic_60_cases.jsonl`).*

### 7.2. Matriz de perfiles de red en GNS3 (`tc netem`)
> **Importante:** Los comandos `docker exec ... tc qdisc` deben ejecutarse siempre desde una terminal del **equipo anfitrión (`DSAAMD-Ryzen`)**, nunca desde dentro de `Edge`.

| Perfil de red | Retardo en `FOG` (`eth0`) | Retardo en `CLOUD` (`eth0`) | Escenario emulado |
| :--- | :--- | :--- | :--- |
| **`P1_LAN`** | `5 ms ± 1 ms` | `25 ms ± 5 ms` | Planta local industrial con salida a nube regional |
| **`P2_WAN`** | `20 ms ± 4 ms` | `120 ms ± 20 ms` | Subestación remota conectada mediante enlace WAN / 5G |
| **`P3_CONGESTED`** | `45 ms ± 10 ms` | `280 ms ± 40 ms` | Saturación de red troncal o enlace degradado |

### 7.3. Ejecución secuencial de los tres perfiles

1. **Perfil `P1_LAN`:**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 5ms 1ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 25ms 5ms
     ```
   * En **`Edge`**:
     ```bash
     python3 /app/scripts/benchmark_network_slo.py P1_LAN 60
     ```

2. **Perfil `P2_WAN`:**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 20ms 4ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 120ms 20ms
     ```
   * En **`Edge`**:
     ```bash
     python3 /app/scripts/benchmark_network_slo.py P2_WAN 60
     ```

3. **Perfil `P3_CONGESTED`:**
   * En el **anfitrión (`DSAAMD-Ryzen`)**:
     ```bash
     docker exec GNS3.Fog.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 45ms 10ms
     docker exec GNS3.Cloud.d4b3366a-40c6-44d0-9533-e1d0767aceb7 tc qdisc replace dev eth0 root netem delay 280ms 40ms
     ```
   * En **`Edge`**:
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
