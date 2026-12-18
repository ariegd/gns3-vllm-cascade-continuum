# SLOcade: laboratorio GNS3 con vLLM offline y caché de Hugging Face compartida

<p align="center">
  <img src="img/slocade-arquitectura.svg" alt="Topología en cadena de SLOcade: IoT-Client, FRR-1, Edge-AI, Gateway-Adm, y Fog-vLLM y Cloud-vLLM sobre una iGPU compartida" width="800">
</p>

<p align="center"><em>Esquema de la topología en cadena (no es una captura de GNS3). Las subredes de cada enlace están en la tabla del §2.</em></p>

Esta guía documenta el flujo reproducible para crear desde cero un laboratorio **IoT / Edge / Fog / Cloud** en GNS3 sobre hardware **AMD Ryzen (ROCm)**: compartir la caché local de Hugging Face del equipo anfitrión con todos los nodos Docker **sin duplicar espacio en disco**, y servir los *decoders* con **vLLM** en modo offline sobre la iGPU (Fog y Cloud), mientras los *encoders* corren en CPU en el nodo Edge.

[![GNS3](https://img.shields.io/badge/GNS3-Docker%20nodes-blue.svg)](https://www.gns3.com/)
[![Docker](https://img.shields.io/badge/Docker-images-2496ED.svg)](https://www.docker.com/)
[![ROCm](https://img.shields.io/badge/ROCm-gfx1151-red.svg)](https://rocm.docs.amd.com/)
[![vLLM](https://img.shields.io/badge/vLLM-OpenAI--compatible-orange.svg)](https://docs.vllm.ai/)
[![Hugging Face](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-offline%20cache-yellow.svg)](https://huggingface.co/models)
[![Python](https://img.shields.io/badge/Python-venv-3776AB.svg)](https://www.python.org/)

Entorno donde se validó (17-12-2026): anfitrión Debian 13 (kernel 6.12.111), AMD Ryzen AI Max+ 395 (gfx1151), usuario `dsa`, GNS3 con nodos Docker, vLLM 0.29.1.dev0 dentro de la imagen `rocm/vllm-net:v1.3-tools`.

> Lo marcado como **(no verificado)** no se ha comprobado en este laboratorio.

---

## Índice

- [Tecnologías](#tecnologías)
- [Guías por nodo](#guías-por-nodo)
1. [Estado de verificación](#1-estado-de-verificación)
2. [Arquitectura](#2-arquitectura)
3. [Cómo funciona el volumen compartido (leer antes de nada)](#3-cómo-funciona-el-volumen-compartido-leer-antes-de-nada)
4. [Preparar el anfitrión](#4-preparar-el-anfitrión)
5. [Descargar los modelos (en el anfitrión, con red)](#5-descargar-los-modelos-en-el-anfitrión-con-red)
6. [Imagen Docker](#6-imagen-docker)
7. [Crear el proyecto en GNS3](#7-crear-el-proyecto-en-gns3)
8. [Montar los volúmenes en cada nodo](#8-montar-los-volúmenes-en-cada-nodo)
9. [Arrancar y comprobar un nodo](#9-arrancar-y-comprobar-un-nodo)
10. [Lanzar vLLM en modo offline](#10-lanzar-vllm-en-modo-offline)
11. [Lista rápida para un nodo nuevo](#11-lista-rápida-para-un-nodo-nuevo)
12. [Problemas conocidos](#12-problemas-conocidos)
13. [Seguridad y limpieza](#13-seguridad-y-limpieza)

---

## Tecnologías

| Tecnología | Para qué se usa aquí | Notas |
|---|---|---|
| [GNS3](https://www.gns3.com/) con nodos Docker | Topología, consolas telnet y filtros de paquetes por enlace (retardo, jitter, pérdida) | Los nodos se crean con privilegios totales; los filtros no limitan ancho de banda (para eso, `tc`) |
| [Docker](https://www.docker.com/) | Imágenes `rocm/vllm-net` (base `rocm/vllm`) y `frr` | `v1.3-tools` es la base (§6). Derivadas con Dockerfile: `v1.3-iot` (IoT-Client), `v1.3-litellm` (Fog-vLLM) y `frr:slocade` (Gateway-Adm) |
| [ROCm](https://rocm.docs.amd.com/) sobre AMD Ryzen AI Max+ 395 | Acceso a la iGPU (`gfx1151`) desde los contenedores | Verificado: `rocminfo` ve `gfx1151` y `torch.cuda.is_available()` da True |
| [vLLM](https://docs.vllm.ai/) 0.29.1.dev0 | Servidor HTTP compatible con la API de OpenAI para los *decoders* de Fog y Cloud | Versión observada dentro de la imagen, con Python 3.14 |
| [Hugging Face Hub](https://huggingface.co/) (caché offline) | Modelos en el anfitrión, compartidos en solo lectura | `HF_HUB_OFFLINE=1`; `snapshot_download` para descargar |
| `mount --bind` y `/etc/fstab` | Compartir la caché del anfitrión con cada nodo sin copiarla | Requiere un `.gns3_perms` vacío en los orígenes `ro` (§3) |
| [FRRouting](https://frrouting.org/) (`frr:latest`) | FRR-1 (router) y base de la imagen del Gateway-Adm (`frr:slocade`) | El Gateway usa la imagen de FRR solo como base: el control de admisión es una aplicación FastAPI con Python |
| Python (`venv`) | Descarga de modelos en el anfitrión con `huggingface_hub` | El `pip` global de Debian suele estar bloqueado |
| [LiteLLM](https://docs.litellm.ai/) 1.108.32 | Proxy delante del vLLM del Fog; desborda al Cloud con carga o error | Fijada por Python 3.14; ver [Fog-vLLM](scripts/Fog-vLLM/README.md) |
| [GuideLLM](https://github.com/vllm-project/guidellm) 0.9.0 | Generador de carga en el IoT-Client | Ver [IoT-Client](scripts/IoT-Client/README.md) |
| [FastAPI](https://fastapi.tiangolo.com/) y `uvicorn` | Facade del Edge-AI y Gateway-Adm | Ver [Edge-AI](scripts/Edge-AI/README.md) y [Gateway-Adm](scripts/Gateway-Adm/README.md) |
| [FAISS](https://github.com/facebookresearch/faiss) | Índice de Q2 (RAG) en el Edge | Hoy con embedding por hash; MiniLM real sin probar |

Modelos:

| Rol | Modelo | Dónde |
|---|---|---|
| *Decoder* profundo | `Qwen/Qwen2.5-Coder-7B-Instruct` | Cloud-vLLM |
| *Decoder* ligero | `Microsoft/Phi-3.5-mini-instruct` | Fog-vLLM |
| *Encoders* | `BAAI/bge-reranker-base`, `cross-encoder/ms-marco-MiniLM-L-6-v2`, `distilbert/distilbert-base-uncased`, `sentence-transformers/all-MiniLM-L6-v2` | Edge-AI (CPU); están en la caché del laboratorio, su uso en el flujo no se ha verificado |

---

## Guías por nodo

Este README cubre lo común a todos los nodos: caché compartida, imagen, volúmenes y vLLM. La puesta en marcha específica de cada nodo, con su máquina de estados, sus herramientas y sus scripts, va en su propia guía, dentro de `scripts/<nombre del nodo en GNS3>/`.

| Nodo | Guía | Qué explica | Estado |
|---|---|---|---|
| IoT-Client | [scripts/IoT-Client/README.md](scripts/IoT-Client/README.md) | GuideLLM, datasets y prompts, puntuación de resultados, definición de las métricas | Escrita |
| Edge-AI | [scripts/Edge-AI/README.md](scripts/Edge-AI/README.md) | Facade con la máquina de estados Q0 a Qacc, RAG, router y auditoría; cómo medir | Escrita |
| Gateway-Adm | [scripts/Gateway-Adm/README.md](scripts/Gateway-Adm/README.md) | Admisión Q1, generación Q4/Q5 y Qdeg; umbrales y API | Escrita |
| Fog-vLLM | [scripts/Fog-vLLM/README.md](scripts/Fog-vLLM/README.md) | vLLM con Phi-3.5 y LiteLLM con desborde al Cloud | Escrita |
| Cloud-vLLM | [scripts/Cloud-vLLM/README.md](scripts/Cloud-vLLM/README.md) | vLLM con Qwen2.5-Coder-7B y las métricas que lee el Gateway | Escrita |
| FRR-1 | `scripts/FRR-1/` | Router entre IoT-Client y Edge-AI | Pendiente |

**Modelos, métricas y ejemplos de JSON** de cada nodo (cada guía los trae como sus tres últimas secciones antes de «Problemas conocidos»):

| Nodo | Modelos (encoders y decoders) | Métricas | Ejemplos de JSON |
|---|---|---|---|
| IoT-Client | [§11: Ninguno (solo el tokenizador de GuideLLM); resumen de todos los modelos](scripts/IoT-Client/README.md#11-modelos-encoders-y-decoders) | [§12: Cuadro de referencia: latencia, TTFT, ITL, pet/s, accuracy offline por dataset, red](scripts/IoT-Client/README.md#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | [§13](scripts/IoT-Client/README.md#13-ejemplos-de-json) |
| Edge-AI | [§10: MiniLM (embeddings), ms-marco (cross-encoder) y DistilBERT (router); hoy sustitutos](scripts/Edge-AI/README.md#10-modelos-encoders-y-decoders) | [§11: Latencia por estado, ritmo, tokens, accuracy parcial y red](scripts/Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | [§12](scripts/Edge-AI/README.md#12-ejemplos-de-json) |
| Gateway-Adm | [§10: Ninguno; llama a Phi y Qwen](scripts/Gateway-Adm/README.md#10-modelos-encoders-y-decoders) | [§11: Sondeo, generación, `usage`, desbordes y calidad de la decisión Q1](scripts/Gateway-Adm/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | [§12](scripts/Gateway-Adm/README.md#12-ejemplos-de-json) |
| Fog-vLLM | [§10: Decoder Phi-3.5-mini (3,8 B)](scripts/Fog-vLLM/README.md#10-modelos-encoders-y-decoders) | [§11: `/metrics`, tokens, LiteLLM y línea base forzada](scripts/Fog-vLLM/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | [§12](scripts/Fog-vLLM/README.md#12-ejemplos-de-json-y-de-configuración) |
| Cloud-vLLM | [§8: Decoder Qwen2.5-Coder-7B (7,61 B)](scripts/Cloud-vLLM/README.md#8-modelos-encoders-y-decoders) | [§9: Línea base directa: p50 1093 ms, TTFT 122 ms, accuracy 14/30](scripts/Cloud-vLLM/README.md#9-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | [§10](scripts/Cloud-vLLM/README.md#10-ejemplos-de-json) |

**Arrancar y comprobar toda la cascada**, desde el anfitrión, con `scripts/slocade_up.sh`:

| Orden | Qué hace |
|---|---|
| `./slocade_up.sh up` | Arranca lo que falte: vLLM de Cloud y de Fog (en ese orden), LiteLLM, Gateway y Edge. No recarga lo que ya responde |
| `./slocade_up.sh restart` | Recarga Gateway y Edge con el código nuevo |
| `./slocade_up.sh status` | Estado de los cinco servicios y de la admisión |
| `./slocade_up.sh smoke` | Tres peticiones de prueba desde el IoT-Client: deben salir `edge`, `fog` y `cloud` |
| `./slocade_up.sh burst N` | N peticiones simultáneas para ver el desborde Fog → Cloud |

Si GNS3 recrea un contenedor (al reabrir el proyecto, por ejemplo), se pierden los procesos de ese nodo: hay que volver a ejecutar `up`. `scripts/test_cascade.py` prueba la cascada con Fog y Cloud simulados, sin GPU.

Reparto en el repositorio: `scripts/slocade_up.sh` y `scripts/test_cascade.py` son comunes; cada nodo tiene su carpeta con sus ficheros y su guía; los diagramas están en `img/`. El lanzador y el test buscan los `.py` tanto en una carpeta plana como en las subcarpetas de `scripts/`.

---

## 1. Estado de verificación

| Pieza | Estado |
|---|---|
| Cloud-vLLM ve la GPU (`rocminfo` → gfx1151, `torch.cuda.is_available()` → True) | Verificado |
| Caché `hub` en solo lectura y `logs/cloud` en escritura dentro de Cloud | Verificado (`touch`) |
| El nodo arranca con volúmenes `ro` (requiere `.gns3_perms`, ver §3) | Verificado en Cloud |
| vLLM en Cloud | Verificado: `/v1/models` responde 200 con el id `Qwen/Qwen2.5-Coder-7B-Instruct` y GuideLLM completó cargas contra el puerto 8002. Reserva de memoria vista desde Fog (13.37 GiB libres) |
| IoT-Client: GuideLLM lanza carga contra Cloud y contra el facade del Edge-AI | Verificado (guías del IoT-Client y del Edge-AI) |
| vLLM en Fog | Verificado: `/v1/models` da 200 con el id `Microsoft/Phi-3.5-mini-instruct` y atiende la cascada |
| IoT-Client y Edge-AI sin GPU (`torch.cuda.device_count()` = 0) | Pendiente |
| Conectividad entre nodos y servicios en los puertos 8000, 8001, 8002 y 8003 | Verificado (`./slocade_up.sh status`) |
| Filtros de red por enlace (retardo, jitter, pérdida) | Pendiente |
| Cascada de extremo a extremo (Edge → Gateway → Fog o Cloud) con modelos reales | Verificado (`smoke` y cargas de GuideLLM) |
| Desborde Fog → Cloud con LiteLLM | Verificado con una ráfaga de 6 peticiones; los umbrales son un punto de partida sin calibrar |
| Q2 y Q3 con modelos reales (MiniLM, ms-marco, DistilBERT) | Pendiente: hoy corren sustitutos ligeros |
| Topología en cadena y aislamiento sin atajos (§2) | Aplicada. Verificado: con `ip_forward = 0` en el Edge, IoT-Client no llega a Fog ni a Cloud. El Edge sí podría llegar por el Gateway, que reenvía IP para el desborde (no probado) |

## 2. Arquitectura

| Nodo | Imagen | Función | GPU / puerto |
|---|---|---|---|
| Cloud-vLLM | `rocm/vllm-net:v1.3-tools` | Decoder profundo, `Qwen/Qwen2.5-Coder-7B-Instruct` | `--gpu-memory-utilization 0.57`, puerto 8002 |
| Fog-vLLM | `rocm/vllm-net:v1.3-litellm` | Decoder ligero, `Microsoft/Phi-3.5-mini-instruct`, con LiteLLM delante (puerto 8002) | `0.35`, puerto 8001 |
| Edge-AI | `rocm/vllm-net:v1.3-tools` | Facade de la cascada: Q0, Q2 (RAG), Q3 (router), Q6 (auditoría) y Qacc | sin GPU, puerto 8000 |
| IoT-Client | `rocm/vllm-net:v1.3-iot` | Cliente / generador de carga (GuideLLM) | sin GPU |
| Gateway-Adm | `frr:slocade` | Q1: admisión; Q4, Q5 y Qdeg como proxy HTTP entre el Edge y los decoders. Reenvía IP solo para el desborde Fog → Cloud | no aplica, puerto 8003 |
| FRR-1 | `frr:latest` | Único router: une IoT-Client y Edge-AI | no aplica |

Enlaces de la topología en cadena (IoT-Client ⇄ FRR-1 ⇄ Edge-AI ⇄ Gateway-Adm ⇄ Fog-vLLM y Cloud-vLLM; cada enlace es una subred):

| Enlace | Subred | Interfaces |
|---|---|---|
| IoT-Client ⇄ FRR-1 | `167.155.7.0/24` | IoT `eth0` · FRR-1 `eth0` |
| FRR-1 ⇄ Edge-AI | `167.155.17.0/24` | FRR-1 `eth1` · Edge `eth0` |
| Edge-AI ⇄ Gateway-Adm | `167.155.47.0/24` | Edge `eth1` (`.2`) · Gateway `eth0` (`.1`); subred que antes unía FRR-1 y Gateway-Adm |
| Gateway-Adm ⇄ Fog-vLLM | `167.155.27.0/24` | Gateway `eth1` · Fog `eth0` |
| Gateway-Adm ⇄ Cloud-vLLM | `167.155.37.0/24` | Gateway `eth2` · Cloud `eth0` (Cloud = `167.155.37.2`) |

Ese rango `167.155.0.0/16` **no es privado**: se recomienda usar `10.10.x.x` en proyectos nuevos.

Antes la topología era una estrella, con FRR-1 en el centro y IoT-Client, Edge-AI y Gateway-Adm colgando de él. Se cambió a cadena para que el camino físico coincida con el lógico. Reglas de la cadena (aplicadas en GNS3; lo verificado se indica en cada punto):

- **Adaptadores:** Edge-AI 2 (`eth0` hacia FRR-1, `eth1` hacia Gateway-Adm) y Gateway-Adm 3. FRR-1 usa `eth0` y `eth1`; su `eth2` queda sin conectar.
- **Camino lógico = camino físico:** IoT-Client → Edge-AI → Gateway-Adm → Fog-vLLM o Cloud-vLLM. Para que IoT-Client no llegue a Fog ni a Cloud, el Edge-AI no reenvía tráfico IP (`net.ipv4.ip_forward` = 0, hoy solo en caliente: el fichero `interfaces` lo vuelve a poner en 1 al recrear el nodo). **El Gateway-Adm sí reenvía (`ip_forward` = 1)**, porque el desborde del Fog al Cloud (LiteLLM llamando a `167.155.37.2`) atraviesa el Gateway. Consecuencia: el Edge-AI, a nivel de red, podría llegar a Fog y a Cloud saltándose Q1; que no lo haga lo garantiza la aplicación, no la red.
- **Aplicación:** Edge-AI llama al Gateway-Adm, y este a Fog y Cloud, como proxies HTTP y no por enrutado IP. El Gateway usa la imagen `frr:slocade` (`frr:latest` más un venv con Python y FastAPI).
- **Perfiles de red por enlace:** `tc netem` actúa sobre la salida de cada interfaz, así que un enlace simétrico necesita la regla en sus dos extremos.
- **Respuesta local:** una respuesta resuelta en Q3 no pasa por el Gateway, pero sí por Q6 antes de `Qacc`.

Comprobación de la cadena (`ping` solo prueba alcance L3):

| Desde | Debe responder | No debe responder |
|---|---|---|
| IoT-Client | Edge-AI (`167.155.17.x`) | Gateway-Adm, Fog, Cloud (verificado con `curl` a Fog y Cloud y con `traceroute`) |
| Edge-AI | Gateway-Adm (`167.155.47.x`) | Fog, Cloud (hoy podría alcanzarlos por el Gateway, que reenvía IP; no probado) |
| Gateway-Adm | Fog, Cloud | IoT-Client |

Memoria de la GPU: `torch.cuda.mem_get_info()` devuelve ~31.2 GiB totales (33,525,067,776 B). vLLM calcula `--gpu-memory-utilization` sobre esa cifra: Cloud 0.57 ≈ 17.8 GiB, Fog 0.35 ≈ 10.9 GiB. Si no te basta, no se puede dar por hecho que vLLM use el resto de la GTT (no verificado).

## 3. Cómo funciona el volumen compartido (leer antes de nada)

1. `extra_volumes` en GNS3 **solo declara rutas dentro del contenedor**. No monta nada del anfitrión.
2. Para cada ruta declarada, GNS3 usa la carpeta `<proyecto>/project-files/docker/<node_id><ruta>` y la expone en el contenedor como `/gns3volumes<ruta>`.
3. Para compartir la caché hay que hacer `mount --bind` de la carpeta real del anfitrión **encima** de esa carpeta del proyecto, con el nodo **parado** (si el nodo ya estaba en marcha, no ve el montaje nuevo hasta reiniciarlo; no verificado).
4. Al arrancar, `/gns3/init.sh` recorre cada volumen. Si no existe `/gns3volumes<ruta>/.gns3_perms`, copia el contenido original de la imagen y crea ese archivo. En un montaje `ro` el `cp` y el `touch` fallan con `Read-only file system`, y el contenedor sale con código 0 antes de lanzar la consola.
5. **Solución:** crear un `.gns3_perms` vacío en la carpeta de origen del anfitrión antes de montarla en `ro`. Con el archivo presente, `init.sh` se salta la copia.
6. Se monta solo `~/.cache/huggingface/hub`, **no** `~/.cache/huggingface` entero: esa carpeta puede contener el token de Hugging Face.

## 4. Preparar el anfitrión

```bash
mkdir -p /home/dsa/cascade_poc/{datasets,configs,app_gateway,app_edge}
mkdir -p /home/dsa/cascade_poc/logs/{iot,edge,gateway,fog,cloud}
```

Crear el marcador vacío en **cada carpeta de origen que se monte en `ro`**:

```bash
for d in \
  /home/dsa/.cache/huggingface/hub \
  /home/dsa/cascade_poc/datasets \
  /home/dsa/cascade_poc/configs \
  /home/dsa/cascade_poc/app_gateway \
  /home/dsa/cascade_poc/app_edge ; do
  [ -d "$d" ] && touch "$d/.gns3_perms" && echo "ok  $d" || echo "NO  $d"
done
```

Si IoT-Client monta una carpeta de modelo concreta (p. ej. `hub/models--Qwen--Qwen2.5-Coder-7B-Instruct`), también necesita su `.gns3_perms` dentro de esa carpeta. El archivo vacío no afecta a vLLM ni a `from_pretrained`; en un escaneo de la caché de Hugging Face podría aparecer como aviso (no verificado).

## 5. Descargar los modelos (en el anfitrión, con red)

Los nodos no tienen red y la caché va en solo lectura, así que todo se descarga fuera.

```bash
python3 -m venv ~/venvs/hf          # si falla por ensurepip: sudo apt install python3-venv
~/venvs/hf/bin/pip install -U huggingface_hub

HF_HUB_OFFLINE=0 ~/venvs/hf/bin/python - <<'EOF'
from huggingface_hub import snapshot_download
for repo, rev in [
    ("Microsoft/Phi-3.5-mini-instruct", "2fe192450127e6a83f7441aef6e3ca586c338b77"),
    ("Qwen/Qwen2.5-Coder-7B-Instruct", None),
]:
    p = snapshot_download(
        repo, revision=rev,
        cache_dir="/home/dsa/.cache/huggingface/hub",
        allow_patterns=["*.safetensors", "*.json", "tokenizer*", "*.txt", "*.model"],
    )
    print(p)
EOF
```

Reglas aprendidas:

- **Las mayúsculas del repositorio cuentan.** La carpeta de la caché es `models--Microsoft--Phi-3.5-mini-instruct`; offline, `Microsoft/...` resuelve y `microsoft/...` no. Descarga y sirve siempre con el mismo nombre.
- **Comprobar que hay pesos, no solo configuración.** Que un modelo "resuelva" offline no prueba que los `*.safetensors` estén. Con Phi faltaban y vLLM falló con `Cannot find any model weights`.
  ```bash
  S=/home/dsa/.cache/huggingface/hub/models--Microsoft--Phi-3.5-mini-instruct
  ls -lL $S/snapshots/*/ | grep -E 'safetensors|index'     # Phi: dos shards, ~7.64 GB en total
  ```
- Los pesos pueden quedar dentro del snapshot y no en `blobs/`; no uses `du` sobre `blobs` como prueba (usa `du -shL $S/snapshots`).
- `IncompleteSnapshotError` en Qwen es inofensivo si solo faltan README, LICENSE o `.gitattributes` excluidos por `allow_patterns`.
- Dentro de los contenedores, el uid 1000 se muestra como `ubuntu`; en el anfitrión es `dsa`. Son los mismos archivos.

## 6. Imagen Docker

Usa la imagen existente `rocm/vllm-net:v1.3-tools`. Comprueba su configuración:

```bash
docker inspect rocm/vllm-net:v1.3-tools --format 'Entrypoint={{json .Config.Entrypoint}} Cmd={{json .Config.Cmd}}'
# esperado: Entrypoint=["/gns3/init.sh","/gns3/init.sh","/gns3/init.sh"]  Cmd=["/bin/bash"]
```

Requisitos de la imagen para que el nodo no se pare nada más arrancar ni oculte la GPU:

- **Comando de arranque interactivo** (`Cmd=["/bin/bash"]`). Una imagen creada con `docker commit` de un contenedor que ejecutó otro comando hereda ese comando; así, `v1.2-tools` terminaba tras un `sed` con código 0.
- **Sin `*_VISIBLE_DEVICES=""` en `/root/.bashrc`.** Una línea heredada de un nodo IoT (`export HIP_VISIBLE_DEVICES="" ROCR_VISIBLE_DEVICES="" CUDA_VISIBLE_DEVICES=""`) escondía la GPU en las consolas interactivas de GNS3, aunque `docker run ... bash -c` la viera. Comprobación: `grep -c VISIBLE_DEVICES /root/.bashrc` debe dar 0.

Para cambios futuros no uses `docker commit`. Parte de la imagen vigente:

```dockerfile
FROM rocm/vllm-net:v1.3-tools
# RUN ... (los cambios); Entrypoint y Cmd se heredan si solo añades RUN
```

```bash
docker build -t rocm/vllm-net:v1.4-tools .
```

No está documentado aquí cómo se creó la imagen base `v1.1-tools` (herramientas de red incluidas).

Probar una imagen fuera de GNS3: su entrypoint es de GNS3 (`/gns3/init.sh` no existe fuera), usa `docker run --rm -it --entrypoint /bin/bash <imagen>`. Para ver la GPU añade `--device /dev/kfd --device /dev/dri` y el grupo que corresponda (`--group-add 992` en este equipo).

## 7. Crear el proyecto en GNS3

Se recomiendan **dos templates** (Edit → Docker containers):

| Template | Imagen | Environment (una por línea) |
|---|---|---|
| `vllm-gpu` (Cloud, Fog) | `rocm/vllm-net:v1.3-tools` | `HF_HUB_CACHE=/home/dsa/.cache/huggingface/hub`<br>`HF_HUB_OFFLINE=1`<br>`HF_HOME=/tmp/hf` |
| `vllm-nogpu` (IoT, Edge) | `rocm/vllm-net:v1.3-tools` | las tres anteriores más<br>`HIP_VISIBLE_DEVICES=`<br>`ROCR_VISIBLE_DEVICES=`<br>`CUDA_VISIBLE_DEVICES=` |

- El nodo Fog-vLLM usa `rocm/vllm-net:v1.3-litellm` y el IoT-Client `v1.3-iot` (derivadas de `v1.3-tools`); el Gateway-Adm, `frr:slocade`. Se cambian en el `.gns3` como se explica en la guía de cada nodo.
- `HF_HUB_OFFLINE=1` evita que vLLM intente salir a la red; `HF_HOME=/tmp/hf` da una ruta escribible al resto de datos de Hugging Face, ya que la caché de modelos es de solo lectura.
- El template se copia al crear el nodo: editarlo después no cambia los nodos ya creados (según entiendo; no verificado).
- **Adaptadores de red** por nodo: Edge-AI 2, Gateway-Adm 3 y el resto 1. Se cambian con el nodo parado (Configure → Network).
- Fija **memoria y CPUs** por nodo. La suma de límites debe quedar bajo la memoria utilizable de la GPU/GTT del equipo (en el laboratorio, ~62 GiB con `amdgpu.gttsize=65536`); una configuración de 4+8+4+16+32 GB la superaba.

**Extra volumes** por nodo (rutas dentro del contenedor):

| Nodo | Volúmenes |
|---|---|
| Cloud-vLLM | `/home/dsa/.cache/huggingface/hub` (ro), `/home/dsa/cascade_poc/logs/cloud` (rw) |
| Fog-vLLM | `/home/dsa/.cache/huggingface/hub` (ro), `/home/dsa/cascade_poc/logs/fog` (rw) |
| Edge-AI | `hub` (ro), `/home/dsa/cascade_poc/datasets` (ro), `.../configs` (ro), `.../app_edge` (ro), `.../logs/edge` (rw) |
| IoT-Client | `.../datasets` (ro), carpeta del modelo Qwen en `hub` (ro), `.../logs/iot` (rw) |
| Gateway-Adm | `.../configs` (ro), `.../app_gateway` (ro), `.../logs/gateway` (rw) |

Cambiar la imagen en un proyecto ya existente (con el proyecto **cerrado** en GNS3):

```bash
cd /home/dsa/GNS3/projects/<PROJ-UUID>
F=SLOcade.gns3
cp -a "$F" "$F.bak-$(date +%F-%H%M)"
jq '.topology.nodes |= map(if (.name=="Cloud-vLLM" or .name=="Fog-vLLM" or .name=="IoT-Client" or .name=="Edge-AI")
    then .properties.image="rocm/vllm-net:v1.3-tools" else . end)' "$F" > "$F.new" \
  && jq . "$F.new" >/dev/null && mv "$F.new" "$F"
```

Filtra por nombre: un filtro por `node_type=="docker"` cambiaría también los nodos `frr:latest`.

## 8. Montar los volúmenes en cada nodo

Con los nodos creados y **parados**.

Manual, para un nodo y un volumen:

```bash
PROJ_DIR=/home/dsa/GNS3/projects/<PROJ-UUID>
NODE_ID=$(jq -r '.topology.nodes[] | select(.name=="Cloud-vLLM") | .node_id' "$PROJ_DIR"/*.gns3)
DST="$PROJ_DIR/project-files/docker/$NODE_ID/home/dsa/.cache/huggingface/hub"

sudo mkdir -p "$DST"
sudo mount --bind /home/dsa/.cache/huggingface/hub "$DST"
sudo mount -o remount,bind,ro "$DST"
findmnt -o TARGET,SOURCE,OPTIONS "$DST"      # OPTIONS debe incluir ro
```

Para los volúmenes `rw` (logs) basta el `mount --bind` sin el remount.

Automatizado: `bind_gns3.sh` (ajusta `PROJ`, `HF_HUB`, `POC` y la tabla `VOLS` por nombre de nodo). Debe ejecutar el `touch .gns3_perms` del §4 antes de cada montaje `ro`; si tu versión no lo hace, lanza antes el bloque del §4. Añade una entrada a `VOLS` por cada nodo nuevo.

Persistencia tras reiniciar el anfitrión: una línea en `/etc/fstab` por montaje, con `nofail` para que un montaje ausente no bloquee el arranque:

```
/home/dsa/.cache/huggingface/hub  <DST>  none  bind,ro,nofail  0 0
```

Después de editar `fstab`: `sudo systemctl daemon-reload && sudo mount <DST>` y vuelve a comprobar con `findmnt` que sale `ro`.

## 9. Arrancar y comprobar un nodo

Arranca el nodo desde GNS3. El cuadrado verde **solo indica que GNS3 envió `start`**: GNS3 no vuelve a comprobar si el contenedor sigue vivo.

```bash
docker ps --filter name=GNS3 --format '{{.Names}}  {{.Image}}  {{.Status}}'     # debe estar Up
```

Dentro del nodo (consola telnet o `docker exec -it <contenedor> bash`):

```bash
touch /home/dsa/.cache/huggingface/hub/x                  # debe fallar: Read-only file system
touch /home/dsa/cascade_poc/logs/cloud/x && echo logs OK && rm /home/dsa/cascade_poc/logs/cloud/x
rocminfo | grep -m1 gfx                                   # gfx1151 (nodos con GPU)
python3 -c "import torch;print(torch.cuda.is_available(), torch.cuda.mem_get_info())"
```

## 10. Lanzar vLLM en modo offline

Orden: **primero Cloud, después Fog**. Cada instancia ignora la memoria que ya usa la otra y solo comprueba que lo pedido quepa en lo libre al arrancar. Antes de lanzar Fog, confirma desde su nodo que Cloud ya reservó su parte (en el laboratorio quedaron ~13.37 GiB libres):

```bash
python3 -c "import torch;print(torch.cuda.mem_get_info())"
```

Cloud (puerto 8002):

```bash
nohup vllm serve Qwen/Qwen2.5-Coder-7B-Instruct \
  --host 0.0.0.0 --port 8002 \
  --dtype bfloat16 --max-model-len 4096 --max-num-seqs 4 \
  --gpu-memory-utilization 0.57 --enforce-eager \
  > /home/dsa/cascade_poc/logs/cloud/vllm.log 2>&1 &
tail -f /home/dsa/cascade_poc/logs/cloud/vllm.log
```

Fog (puerto 8001):

```bash
nohup vllm serve Microsoft/Phi-3.5-mini-instruct \
  --host 0.0.0.0 --port 8001 \
  --dtype bfloat16 --max-model-len 4096 --max-num-seqs 4 \
  --gpu-memory-utilization 0.35 --enforce-eager \
  > /home/dsa/cascade_poc/logs/fog/vllm.log 2>&1 &
tail -f /home/dsa/cascade_poc/logs/fog/vllm.log
```

- Listo cuando el log dice `Application startup complete`; comprueba con `curl -s localhost:8001/v1/models`.
- El campo `model` de las peticiones debe coincidir con el `id` que devuelve `/v1/models`. En Cloud, lanzado como en el §10, devuelve `Qwen/Qwen2.5-Coder-7B-Instruct` (verificado con `curl`); en Fog no se ha comprobado. Si en otro arranque devolviera una ruta de snapshot, se puede fijar el nombre con `--served-model-name`. GuideLLM lo detecta solo a través de `/v1/models`.
- Los avisos `Failed to open scsi_host root directory…` (ROCm), el de `rope_parameters` y el de `TURBOQUANT` no son errores.
- Si falla por memoria: baja `--max-num-seqs` o añade `--max-num-batched-tokens 2048`.
- Si aparece `Memory critical error by agent node-0`, hay que probar el contenedor con `ipc=host` (no verificado en este laboratorio; GNS3 crea los contenedores con `ipc=private`).

## 11. Lista rápida para un nodo nuevo

1. Crear el nodo desde el template (`vllm-gpu` o `vllm-nogpu`); GNS3 crea el contenedor.
2. Añadir sus volúmenes a `VOLS` de `bind_gns3.sh`.
3. Crear los `.gns3_perms` vacíos en los orígenes `ro` (§4).
4. Con el nodo parado, ejecutar `bind_gns3.sh` y verificar con `findmnt` que sale `ro`.
5. Arrancar el nodo y comprobar con `docker ps` que sigue `Up` (§9).
6. Probar `touch` en `hub` (debe fallar) y en `logs` (debe funcionar), y la GPU según corresponda.

## 12. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| El nodo está verde en GNS3 pero no sale en `docker ps` | El contenedor terminó; GNS3 no lo vuelve a comprobar | `docker ps -a`, `docker inspect <c> --format '{{.State.Status}} exit={{.State.ExitCode}}'` y `docker logs -t --since 15m <c>` |
| `Exited (0)` y el log dice `cp: can't preserve … Read-only file system` y `can't open …/.gns3_perms` | Falta `.gns3_perms` en un volumen `ro` | Crear el archivo vacío en el origen (§4) |
| `Exited (0)` sin ninguna línea nueva en el log | El `Cmd` de la imagen termina enseguida (imagen creada con `docker commit`) | Revisar `Entrypoint`/`Cmd` (§6) y reconstruir con Dockerfile |
| `rocminfo` vacío o `torch.cuda.is_available()` False en una consola de GNS3 | `*_VISIBLE_DEVICES=""` en `/root/.bashrc` o en el `Environment` del nodo | Quitar esas líneas (nodos con GPU); `grep -c VISIBLE_DEVICES /root/.bashrc` debe dar 0 |
| `Cannot find any model weights with …/snapshots/<hash>` | El snapshot tiene configuración pero no los `*.safetensors` | Completar la descarga en el anfitrión (§5) |
| `microsoft/...` no resuelve offline y `Microsoft/...` sí | La caché distingue mayúsculas | Usar el nombre exacto de la carpeta `models--<Org>--<Nombre>` |
| `docker run` de una imagen nacida en GNS3 falla con `/gns3/init.sh: no such file` | El entrypoint es de GNS3 | `--entrypoint /bin/bash` |
| `docker logs` muestra un error "viejo" | `docker logs` acumula las ejecuciones anteriores | `docker logs -t --since 15m` y comparar con la hora de salida (`.State.FinishedAt`) |

## 13. Seguridad y limpieza

- Monta solo `hub`, en `ro`. No montes `~/.cache/huggingface` completo: puede contener el token.
- Un proyecto antiguo (`d4b3366a-…`) montaba `/home/dsa/.cache/huggingface` entero en `rw`. Si sigues teniendo montajes así, revísalos y desmóntalos cuando ningún contenedor los use:
  ```bash
  findmnt -rn -o TARGET,OPTIONS | grep "project-files/docker"
  grep <PROJ-UUID-antiguo> /etc/fstab
  sudo umount <TARGET>     # y borra la línea de /etc/fstab
  ```
- Los contenedores de GNS3 se crean con privilegios totales (`priv=true`, `caps=ALL`). No expongas sus puertos fuera del laboratorio.
- Haz copia del `.gns3` antes de editarlo (`cp -a`) y edítalo siempre con el proyecto cerrado.
