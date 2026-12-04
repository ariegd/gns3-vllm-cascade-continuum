# Guía de Despliegue: GNS3 + Docker (`rocm/vllm`) para Compound AI (Edge / Fog / Cloud)

Esta guía documenta el flujo reproducible para construir la imagen base con herramientas de red y *Encoders* en GNS3, compartir la caché local de Hugging Face del equipo anfitrión sin duplicar espacio en disco y desplegar una topología **Edge / Fog / Cloud** sobre hardware **AMD Ryzen (ROCm)** siguiendo la arquitectura de **Atlas** (etapas *Encoder* en Edge y motores **vLLM** *Decoder* en Fog y Cloud).

---

## 1. Construir o actualizar la imagen base (`rocm/vllm-net:latest`)

Los contenedores minimalistas como `rocm/vllm:latest` carecen de utilidades de red y pierden cualquier paquete instalado si se reinicia el nodo en GNS3.

### Opción A: Construcción directa desde el `Dockerfile` (Recomendado)
Desde el directorio del repositorio donde reside el `Dockerfile`, ejecuta:
```bash
docker build -t rocm/vllm-net:latest .
```

### Opción B: Congelar un contenedor ya configurado en GNS3 (`docker commit`)
Si instalaste los paquetes manualmente dentro de un nodo activo (`GNS3.Edge.<PROJECT_ID>`), guarda su estado en el equipo anfitrión sin detener el nodo:
```bash
docker commit <CONTAINER_ID_O_NOMBRE> rocm/vllm-net:latest
```
> **Nota:** Actualiza la plantilla Docker en GNS3 (*Templates > Edit*) para que apunte a `rocm/vllm-net:latest`. Todos los nodos nuevos (`Edge`, `Fog`, `Cloud`) heredarán estas herramientas y librerías.

---

## 2. Configurar red estática y DNS en cada nodo de GNS3

En contenedores sin `systemd`, los clientes DHCP (`dhclient`) pueden asignar IP pero dejar `/etc/resolv.conf` vacío. Configura una subred o IP estática única por nodo para evitar colisiones entre `Edge`, `Fog` y `Cloud`.

1. En GNS3, haz clic derecho sobre cada nodo > **Configure** > **Network** y define su dirección IP y DNS:

   * **Nodo `Edge` (conectado a `Switch1` + `NAT1`):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.2
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   * **Nodo `FOG` (subred Fog / puente):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.3
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   * **Nodo `CLOUD` (subred Cloud / puente):**
     ```text
     auto eth0
     iface eth0 inet static
         address 192.168.122.4
         netmask 255.255.255.0
         gateway 192.168.122.1
         up printf "nameserver 8.8.8.8\nnameserver 1.1.1.1\n" > /etc/resolv.conf
     ```
   *(Si separas `Switch1`, `Switch2` y `Switch3` mediante un enrutador central, asigna las subredes `10.10.1.0/24`, `10.10.2.0/24` y `10.10.3.0/24` respectivamente).*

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

Con el nodo `Edge` encendido y salida a Internet vía `NAT1`, descarga los modelos usando la CLI `hf` (desactivando el transporte experimental Xet y excluyendo pesos redundantes de Rust/TensorFlow/Flax para acelerar la descarga):

```bash
unset HF_HUB_OFFLINE
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_DISABLE_XET=1

# 1. Modelos SLM Encoder / Router (ejecución en CPU en Edge)
hf download sentence-transformers/all-MiniLM-L6-v2 --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"
hf download cross-encoder/ms-marco-MiniLM-L-6-v2 --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"
hf download BAAI/bge-reranker-base --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"
hf download distilbert/distilbert-base-uncased --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"

# 2. Modelos LLM Decoder (ejecución en iGPU AMD en FOG y CLOUD)
hf download Qwen/Qwen2.5-1.5B-Instruct --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"
hf download Qwen/Qwen2.5-7B-Instruct --exclude "*.ot" "*.h5" "*.msgpack" "*.mlmodel"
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
```bash
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

vllm serve Qwen/Qwen2.5-1.5B-Instruct \
  --host 0.0.0.0 \
  --port 8001 \
  --gpu-memory-utilization 0.35 \
  --max-model-len 2048 \
  --enforce-eager
```

### 5.3. Nivel `CLOUD` (Segundo escalón Decoder: 45 % memoria iGPU)
```bash
export HF_HOME=/home/dsa/.cache/huggingface
export HF_HUB_OFFLINE=1

vllm serve Qwen/Qwen2.5-7B-Instruct \
  --host 0.0.0.0 \
  --port 8002 \
  --gpu-memory-utilization 0.45 \
  --max-model-len 4096 \
  --enforce-eager
```

---

## 6. Verificación extremo a extremo desde `Edge`

Una vez que `FOG` y `CLOUD` muestren `Application startup complete`, comprueba ambos endpoints desde `Edge`:
```bash
curl -s [http://192.168.122.3:8001/v1/models](http://192.168.122.3:8001/v1/models) | python3 -m json.tool
curl -s [http://192.168.122.4:8002/v1/models](http://192.168.122.4:8002/v1/models) | python3 -m json.tool
```
