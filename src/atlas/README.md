# Guía de Despliegue: GNS3 + Docker (`rocm/vllm`) con Caché de Modelos Compartida

Esta guía documenta el flujo completo para preparar contenedores minimalistas con herramientas de red en GNS3, compartir la caché local de modelos de Hugging Face del equipo anfitrión sin duplicar espacio en disco y desplegar múltiples instancias de **vLLM** en una topología **Edge / Fog / Cloud**.

---

## 1. Preparar la imagen base con herramientas de red

Los contenedores minimalistas como `rocm/vllm:latest` carecen de utilidades básicas de red y pierden cualquier paquete instalado si se reinicia el nodo en GNS3. Para evitarlo, se configura una imagen personalizada persistente.

### 1.1. Configurar red estática en el nodo (GNS3)
1. En GNS3, haz clic derecho sobre el nodo (ej. `Edge`) > **Configure** > **Network** (o edita `/etc/network/interfaces` en su volumen).
2. Descomenta y ajusta la configuración estática dentro de la subred del nodo `NAT1` (por defecto `192.168.122.0/24`):
   ```text
   auto eth0
   iface eth0 inet static
       address 192.168.122.2
       netmask 255.255.255.0
       gateway 192.168.122.1
       up echo nameserver 8.8.8.8 > /etc/resolv.conf
   ```
3. Guarda los cambios y **reinicia el nodo** en GNS3 para aplicar la IP.

### 1.2. Instalar utilidades de diagnóstico de red
Accede a la consola del contenedor desde el host y descarga las herramientas estándar:
```bash
docker exec -it GNS3.Edge.<PROJECT_ID> bash

apt update && apt install -y \
  iproute2 \
  iputils-ping \
  net-tools \
  dnsutils \
  curl \
  traceroute \
  tcpdump \
  iperf3 \
  isc-dhcp-client
```

### 1.3. Guardar la imagen personalizada (`docker commit`)
Sin detener el nodo en GNS3, congela el estado del contenedor desde la terminal del host:
```bash
# Obtener el CONTAINER ID actual
docker ps

# Crear la nueva imagen persistente
docker commit <CONTAINER_ID> rocm/vllm-net:latest
```
> **Nota:** Actualiza la plantilla en GNS3 (*Templates > Edit*) para que apunte a `rocm/vllm-net:latest`. Todos los nodos nuevos (`Edge`, `Fog`, `Cloud`) heredarán estas herramientas.

---

## 2. Declarar el volumen de modelos en GNS3 (`extra_volumes`)

Para evitar descargar o duplicar decenas de gigabytes de modelos en cada contenedor, se declara `/home/dsa/.cache/huggingface` como volumen en el proyecto de GNS3.

> **Importante sobre Hugging Face:** Los modelos almacenan sus pesos reales como hashes dentro de `hub/blobs/` y usan enlaces simbólicos relativos desde `hub/models--.../snapshots/`. Por ello, siempre debe compartirse la carpeta raíz `/home/dsa/.cache/huggingface` completa.

1. **Cierra el proyecto** en la interfaz de GNS3 para evitar que sobrescriba el archivo en disco.
2. Ejecuta este script en el host para añadir el volumen a todos los nodos `vllm` del proyecto (esquivando el error `HTTP 422` de la interfaz web de GNS3 v3) y crear sus carpetas destino:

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

---

## 3. Enlazar la caché del host de forma permanente (`mount --bind`)

GNS3 mapea cada entrada de `extra_volumes` hacia un directorio aislado dentro de `project-files/docker/<NODE_ID>/`. Mediante un montaje enlazado (`bind mount`), vinculamos la caché real del host con cada contenedor de forma simultánea y transparente.

1. Edita el archivo `/etc/fstab` en el equipo anfitrión:
   ```bash
   sudo nano /etc/fstab
   ```
2. Pega al final del archivo las líneas generadas en el paso anterior (la opción `nofail` evita bloqueos en el arranque del sistema si algún proyecto o nodo de GNS3 se elimina en el futuro):
   ```text
   # Nodo: Edge
   /home/dsa/.cache/huggingface /home/dsa/GNS3/projects/d4b3366a-40c6-44d0-9533-e1d0767aceb7/project-files/docker/8711dad3-ade3-4b7a-9e40-6ba376d97ba3/home/dsa/.cache/huggingface none bind,nofail 0 0
   ```
3. Recarga `systemd`, aplica los montajes y verifica que están activos:
   ```bash
   sudo systemctl daemon-reload
   sudo mount -a
   mount | grep huggingface
   ```
4. Abre el proyecto en GNS3 y arranca los nodos.

---

## 4. Levantar distintos modelos vLLM en cada nodo

Con la caché montada en todos los nodos usando la misma imagen `rocm/vllm-net:latest`, cada contenedor puede servir un modelo distinto en modo **100 % offline** exponiendo su API compatible con OpenAI en la red de GNS3.

* **En el nodo `Edge` (modelo ligero):**
  ```bash
  export HF_HOME=/home/dsa/.cache/huggingface
  export HF_HUB_OFFLINE=1
  vllm serve Microsoft/Phi-3.5-mini-instruct --host 0.0.0.0 --port 8000
  ```

* **En el nodo `Fog` o `Cloud` (modelo de mayor capacidad):**
  ```bash
  export HF_HOME=/home/dsa/.cache/huggingface
  export HF_HUB_OFFLINE=1
  vllm serve Qwen/Qwen2.5-Coder-7B-Instruct --host 0.0.0.0 --port 8000
  ```

### Verificación desde cualquier nodo de la topología
Una vez que el servidor muestre `Application startup complete`, comprueba la conectividad y disponibilidad del modelo desde otro contenedor:
```bash
curl -s http://192.168.122 | python3 -m json.tool
```
