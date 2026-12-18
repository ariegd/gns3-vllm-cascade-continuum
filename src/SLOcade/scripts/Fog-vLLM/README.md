# Fog-vLLM: puesta en marcha del nodo (Phi-3.5 en vLLM y LiteLLM con desborde al Cloud)

[← README principal de SLOcade](../../README.md) · Nodos vecinos: [Gateway-Adm](../Gateway-Adm/README.md) · [Cloud-vLLM](../Cloud-vLLM/README.md)

El Fog-vLLM aloja el decoder ligero de la cascada (**Q4**): `Microsoft/Phi-3.5-mini-instruct` servido por vLLM en el puerto 8001, con respuestas de como mucho 96 tokens. Delante de vLLM corre **LiteLLM** (puerto 8002). El Gateway-Adm llama a LiteLLM, y este reenvía la petición al vLLM local; si el Fog está cargado o falla, LiteLLM **desborda la petición al Cloud-vLLM**.

<p align="center">
  <img src="../../img/fog-vllm-flujo.svg" alt="Flujo del Fog-vLLM: el Gateway llama a LiteLLM, que usa el vLLM local o desborda al Cloud" width="900">
</p>

<p align="center"><em>El Gateway lee las métricas directamente del vLLM (:8001) y genera a través de LiteLLM (:8002). La línea discontinua es el desborde al Cloud.</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (18-12-2026): anfitrión Debian 13 (AMD Ryzen AI Max+ 395, `gfx1151`) con usuario `dsa`, GNS3 con nodos Docker, imagen `rocm/vllm-net:v1.3-litellm`, vLLM 0.29.1.dev0, LiteLLM 1.108.32, Python 3.14.

## Índice

1. [Ficheros de esta carpeta](#1-ficheros-de-esta-carpeta)
2. [Estado de verificación](#2-estado-de-verificación)
3. [Construir la imagen](#3-construir-la-imagen)
4. [Red y volúmenes del nodo](#4-red-y-volúmenes-del-nodo)
5. [Arrancar vLLM y LiteLLM](#5-arrancar-vllm-y-litellm)
6. [La configuración de LiteLLM](#6-la-configuración-de-litellm)
7. [Qué se sabe de LiteLLM](#7-qué-se-sabe-de-litellm)
8. [Herramientas](#8-herramientas)
9. [Qué se ha medido](#9-qué-se-ha-medido)
10. [Modelos: encoders y decoders](#10-modelos-encoders-y-decoders)
11. [Métricas: latencia, TTFT, peticiones por segundo, accuracy y red](#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)
12. [Ejemplos de JSON y de configuración](#12-ejemplos-de-json-y-de-configuración)
13. [Problemas conocidos](#13-problemas-conocidos)
14. [Pendiente](#14-pendiente)

---

## 1. Ficheros de esta carpeta

| Fichero | Dónde se ejecuta | Qué hace |
|---|---|---|
| `Dockerfile.fog` | Anfitrión, con red | Imagen `rocm/vllm-net:v1.3-litellm`: `v1.3-tools` más LiteLLM en un venv aislado (`/opt/litellm`) y la configuración copiada |
| `litellm_fog.yaml` | Se copia dentro de la imagen (`/opt/litellm/litellm_fog.yaml`) | Modelos, límite de peticiones en vuelo y desborde al Cloud |

El arranque de vLLM y LiteLLM lo hace `scripts/slocade_up.sh` (común a todos los nodos).

## 2. Estado de verificación

| Pieza | Estado |
|---|---|
| La imagen `v1.3-litellm` se construye y conserva el `Entrypoint` y `Cmd` de `v1.3` (`litellm==1.108.32`) | Verificado (862 s de construcción) |
| vLLM con Phi-3.5 en `:8001`; `/v1/models` da 200 con el id `Microsoft/Phi-3.5-mini-instruct` | Verificado (arranca en unos 40 s) |
| LiteLLM en `:8002` con la clave maestra; arranca en unos 10 s | Verificado |
| Q4 a través de LiteLLM con respuesta real de Phi | Verificado |
| Desborde por carga: 6 peticiones simultáneas → 2 en el Fog y 4 desbordadas al Cloud | Verificado |
| Desborde por error del Fog | Verificado solo con un simulador |
| Streaming a través de LiteLLM | Pendiente |
| Qué tanto frena LiteLLM la respuesta (sobrecarga) | Pendiente |
| Valor de `max_parallel_requests` | **Punto de partida mío, sin calibrar** |

## 3. Construir la imagen

LiteLLM va en su propio entorno virtual, separado del Python de vLLM, para no alterar sus dependencias. Se construye con red, en el anfitrión, **antes** de aplicar la cadena (en la cadena el Fog no tiene Internet):

```bash
cd <carpeta con Dockerfile.fog y litellm_fog.yaml>
docker build -f Dockerfile.fog -t rocm/vllm-net:v1.3-litellm .
docker image inspect rocm/vllm-net:v1.3-litellm --format '{{.Config.Entrypoint}} {{.Config.Cmd}}'
docker run --rm --entrypoint /opt/litellm/bin/pip rocm/vllm-net:v1.3-litellm freeze | grep -i '^litellm=='
```

La segunda orden debe dar `[/gns3/init.sh /gns3/init.sh /gns3/init.sh] [/bin/bash]`, igual que `v1.3-tools`, y la tercera `litellm==1.108.32`.

- **Se fija `litellm[proxy]==1.108.32`** porque con Python 3.14 el resolutor elige esa versión: la 1.114.0 no tiene ruedas `cp314` de alguna de sus dependencias.
- **`a2a-sdk` es obligatorio**: sin él el proxy de LiteLLM no arranca.
- Se parte de `FROM`, nunca de `docker commit`.
- La construcción tardó 862 s, con pasos `COPY` de 150 a 177 s (anormal; causa sin investigar).
- Para usar la imagen en GNS3, cambia la del nodo en el `.gns3` con el proyecto **cerrado** (ver el README principal, §7):

```bash
jq '(.topology.nodes[] | select(.name=="Fog-vLLM") | .properties.image) = "rocm/vllm-net:v1.3-litellm"' SLOcade.gns3 > /tmp/p.json && mv /tmp/p.json SLOcade.gns3
```

## 4. Red y volúmenes del nodo

| Interfaz | Dirección | Enlace |
|---|---|---|
| `eth0` | `167.155.27.2/24` | Gateway-Adm (`167.155.27.1`, que es la puerta de enlace) |

El desborde al Cloud (`167.155.37.2`) viaja por el Gateway, que por eso reenvía IP. Sin Internet.

Volúmenes: la caché de modelos `hub` en solo lectura y `/home/dsa/cascade_poc/logs/fog` en escritura (README principal, §3 y §8). El modelo se descarga en el anfitrión **con el nombre exacto `Microsoft/Phi-3.5-mini-instruct`** (la `M` mayúscula importa en la caché) y hay que comprobar que los `*.safetensors` están (README principal, §5).

## 5. Arrancar vLLM y LiteLLM

Desde el anfitrión, con el nodo arrancado:

```bash
./slocade_up.sh up       # arranca Cloud, después Fog, después LiteLLM, Gateway y Edge
./slocade_up.sh status
```

El orden importa: **primero el vLLM del Cloud y después el del Fog**, de forma secuencial. Cada vLLM calcula la memoria que puede reservar sobre lo que queda libre al arrancar. El script lo hace así y salta lo que ya responde.

Lo que ejecuta para el Fog, por si lo necesitas a mano (dentro del nodo):

```bash
export HF_HOME=/home/dsa/.cache/huggingface HF_HUB_OFFLINE=1
nohup vllm serve Microsoft/Phi-3.5-mini-instruct \
  --host 0.0.0.0 --port 8001 \
  --dtype bfloat16 --max-model-len 4096 --max-num-seqs 4 \
  --gpu-memory-utilization 0.35 --enforce-eager \
  > /home/dsa/cascade_poc/logs/fog/vllm.log 2>&1 &

LITELLM_MASTER_KEY=<clave> nohup litellm --config /opt/litellm/litellm_fog.yaml \
  --host 0.0.0.0 --port 8002 > /home/dsa/cascade_poc/logs/fog/litellm.log 2>&1 &
```

- **La clave maestra es obligatoria**: LiteLLM se niega a arrancar sin `LITELLM_MASTER_KEY`. `slocade_up.sh` la genera una vez (`openssl rand -hex 16`) en `~/cascade_poc/litellm.key` con modo 600; ese fichero **no debe subirse al repositorio**. El Gateway la envía como `Authorization: Bearer <clave>`.
- Comprobaciones: `curl -s localhost:8001/v1/models` (vLLM) y `curl -s localhost:8002/health/liveliness` (LiteLLM, es lo que usa el script).
- Memoria de la GPU: `--gpu-memory-utilization 0.35` equivale a unos 10,9 GiB de los 31,2 GiB totales, y el Cloud reserva 0,57. Ver el README principal, §2 y §10.

## 6. La configuración de LiteLLM

`litellm_fog.yaml`:

```yaml
model_list:
  - model_name: Microsoft/Phi-3.5-mini-instruct
    litellm_params:
      model: hosted_vllm/Microsoft/Phi-3.5-mini-instruct
      api_base: http://127.0.0.1:8001/v1
      api_key: none
      timeout: 30
      max_parallel_requests: 2        # «cargado» = más de 2 peticiones en vuelo por LiteLLM
  - model_name: Qwen/Qwen2.5-Coder-7B-Instruct
    litellm_params:
      model: hosted_vllm/Qwen/Qwen2.5-Coder-7B-Instruct
      api_base: http://167.155.37.2:8002/v1
      api_key: none
      timeout: 60
router_settings:
  num_retries: 0
  fallbacks: [{"Microsoft/Phi-3.5-mini-instruct": ["Qwen/Qwen2.5-Coder-7B-Instruct"]}]
```

- Los `model_name` son los ids que sirven los vLLM (comprobados en `/v1/models`), así el Gateway manda siempre el mismo nombre.
- **«Cargado» aquí es una cuenta de peticiones en vuelo a través de LiteLLM, no la cola interna de vLLM.** El `2` es un punto de partida mío, sin medir. Con él, de 6 peticiones simultáneas, 2 las atendió el Fog y 4 se desbordaron.
- Con `num_retries: 0`, un error o un exceso de carga activa el desborde a la primera, sin reintentos.
- **El script no copia el YAML.** El que cuenta es el de la imagen: si lo cambias, o reconstruyes la imagen, o lo copias con `docker cp` y reinicias LiteLLM:

```bash
docker cp litellm_fog.yaml GNS3.Fog-vLLM.<PROJ-UUID>:/opt/litellm/litellm_fog.yaml
```

## 7. Qué se sabe de LiteLLM

Verificado con simuladores (Python 3.13) y, para el desborde por carga, con los modelos reales:

- Hace falta el proveedor `hosted_vllm/`, y los ids con `/` funcionan: el id exacto llega al backend.
- Acepta `content` como lista de partes (`[{"type": "text", …}]`), que es lo que envía GuideLLM.
- Las cabeceras de respuesta `x-litellm-attempted-fallbacks` y `x-litellm-model-api-base` identifican el desborde: el Gateway las usa para marcar `fog>cloud`.
- `fallbacks` actúa tanto por error (HTTP 500) como por carga (`max_parallel_requests`).
- LiteLLM tarda unos 3 s en importarse (medido en el entorno de desarrollo); en el Fog, el proxy respondió a los 10 s de lanzarlo.

**No verificado:** streaming a través de LiteLLM, su sobrecarga (el tiempo que añade a cada petición), el desborde por carga basado en la cola real de vLLM y el comportamiento si el Gateway no reenvía tráfico.

## 8. Herramientas

| Herramienta | Uso aquí |
|---|---|
| vLLM 0.29.1.dev0 | Sirve Phi-3.5 con API compatible con OpenAI y `/metrics` |
| LiteLLM 1.108.32 | Proxy delante de vLLM: unifica el id del modelo, limita las peticiones en vuelo y desborda al Cloud |
| `/metrics` de vLLM | `vllm:num_requests_waiting`, `vllm:kv_cache_usage_perc` y `vllm:time_to_first_token_seconds` (suma y cuenta): los lee el Gateway en el `:8001`, sin pasar por LiteLLM (verificado en Fog y Cloud) |
| [GuideLLM](../IoT-Client/README.md) | Mide el Edge, que a su vez llega al Fog. Para aislar la rama Fog existe la cabecera `X-Force-Route: fog` (ver el [Edge-AI](../Edge-AI/README.md)); solo se ha probado con simuladores. GuideLLM 0.9.0 la envía con `extras.headers.X-Force-Route=fog` dentro de `--backend` (comprobado contra su código, no con una carga real; ver el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)) |

## 9. Qué se ha medido

Dentro de la cascada, medido en el Edge (sondeo y generación incluidos):

| Medida | Resultado |
|---|---|
| Latencia mediana de las 9 peticiones WARNING (dos tandas) | 1,53 s y 1,61 s |
| Generación de una petición suelta | 1.244 ms |
| Generación de las 2 peticiones que atendió el Fog en la ráfaga de 6 | 3.055 y 3.191 ms |
| Tokens de una petición | 203 de prompt y de 33 a 39 de salida |

- **Calidad.** Phi-3.5 acepta el mensaje de sistema con el contexto, pero ha dado frases con el sentido equivocado: «at the warning threshold of 3.0 mm/s» (3,0 era la lectura; el umbral es 2,8). Q6 comprueba cifras, no sentido, y la dejó pasar. Otra vez dijo bien «exceeds the warning threshold of 2.8 mm/s»: la misma entrada da redacciones distintas.
- **Con la ráfaga**, la generación en el Fog subió de 1,2 s a unos 3 s mientras había peticiones simultáneas en el Fog y en el Cloud, que comparten iGPU. Con solo 2 muestras no se puede atribuir a una causa.

## 10. Modelos: encoders y decoders

El Fog tiene **un decoder y ningún encoder**. LiteLLM es un proxy: no ejecuta ningún modelo.

| Rol | Modelo | Tipo | Parámetros | Contexto | Licencia | Estado |
|---|---|---|---|---|---|---|
| Q4: respuesta de nivel medio | `Phi-3.5-mini-instruct` (en el laboratorio, `Microsoft/Phi-3.5-mini-instruct`, con M mayúscula igual que el directorio de la caché) | Decoder: Transformer solo decodificador y denso | 3,8 B | 128 K nativo; **servido a 4096** con `--max-model-len` | MIT | **Real**: sirve las respuestas del Fog |

- **Precisión y memoria.** `--dtype bfloat16`; los pesos ocupan unos 7,64 GB en el disco (medido) y vLLM reserva `--gpu-memory-utilization 0.35` (unos 10,9 GiB de la iGPU compartida con el Cloud).
- **Salida acotada.** El Gateway recorta `max_tokens` a 96 en este nivel (Q4 da respuestas cortas).
- **Vocabulario.** 32 064 tokens. El tokenizador lo carga vLLM desde el mismo directorio del modelo.
- **Encoders:** ninguno aquí. Los del Edge ([Edge-AI, §10](../Edge-AI/README.md#10-modelos-encoders-y-decoders)) preparan el contexto antes de llegar.
- **Qué no se ha comparado.** Phi se usa como modelo del nivel medio; este laboratorio no lo ha comparado con otros modelos de tamaño parecido.

Fuentes: [ficha de Phi-3.5-mini en NVIDIA](https://docs.api.nvidia.com/nim/reference/microsoft-phi-3_5-mini) y [blog de Microsoft](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/discover-the-new-multi-lingual-high-quality-phi-3-5-slms/4225280).

## 11. Métricas: latencia, TTFT, peticiones por segundo, accuracy y red

Las definiciones comunes están en el [IoT-Client, §12](../IoT-Client/README.md#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red).

### Qué se mide y dónde

| Métrica | De dónde sale | Observado | Estado |
|---|---|---|---|
| Tiempo de generación (Q4) | `timing.gen_ms` del Gateway (incluye el salto por LiteLLM) | 1244 ms una sola petición; 3055 a 3191 ms en ráfaga de 6 | Verificado |
| Tokens reales | `usage` | 203 de prompt y 33 a 39 de salida | Verificado |
| Tokens por segundo | `completion_tokens / (gen_ms / 1000)` | No calculado | — |
| Cola, caché KV y TTFT medio del servidor | `GET :8001/metrics` (vLLM) | `vllm:num_requests_waiting`, `vllm:kv_cache_usage_perc` y `vllm:time_to_first_token_seconds` (`_sum` y `_count`) | Verificado |
| Otras series de vLLM (`vllm:e2e_request_latency_seconds`, `vllm:request_queue_time_seconds`, `vllm:request_prefill_time_seconds`, `vllm:request_decode_time_seconds`, `vllm:inter_token_latency_seconds`) | `GET :8001/metrics` | Son las que usa por defecto el colector de Prometheus de GuideLLM 0.9.0 | **(no verificado en esta versión de vLLM)** |
| Desbordes Fog → Cloud | Cabecera `x-litellm-attempted-fallbacks` y `upstream = fog>cloud` en el log | 4 de 6 en una ráfaga; ninguno a 0,5 pet/s | Verificado |
| Sobrecoste de LiteLLM | `gen_ms` del Fog con LiteLLM frente a vLLM directo | **No medido** | — |

### TTFT, latencia y peticiones por segundo

- **No se puede medir el Fog desde el IoT-Client** (aislado a propósito). Opciones: forzar la ruta con `X-Force-Route: fog` a través del Edge (comando en el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red); incluye el coste del Edge y del Gateway; **no probado con carga real**) o mirar el `/metrics` del vLLM.
- **Concurrencia.** `max_parallel_requests: 2` en LiteLLM (valor de partida, sin medir) decide cuándo hay desborde: con 6 peticiones simultáneas, 2 se quedaron en Fog y 4 pasaron al Cloud. `--max-num-seqs 4` limita lo que vLLM atiende a la vez.
- **Streaming a través de LiteLLM:** no verificado; el Gateway pide siempre respuestas sin streaming.

### Accuracy offline

- Con el reparto actual, el Fog atiende los `WARNING`. En la segunda tanda, **0 de 9** respuestas del Fog necesitaron que Q6 reescribiera la etiqueta. Es una señal, no un *accuracy* oficial: son 9 casos de una sola clase.
- Q6 solo comprueba cifras: Phi llegó a decir «warning threshold of 3.0 mm/s» (era la lectura) y pasó la auditoría; otra vez dio 2,8 correctamente.
- No hay medidas de calidad con datasets como GSM8K o TechQA para el Fog. **Propuesta:** `score_run.py` ya puntúa GSM8K (último número); falta una carga con ese dataset hacia el Edge con `X-Force-Route: fog`.

### Rendimiento y red

| Qué | Cómo | Estado |
|---|---|---|
| Uso de la iGPU y memoria | `rocm-smi` o `docker stats` en el anfitrión | **(no verificado)** |
| RTT Gateway → Fog (`167.155.27.2`) | `ping` desde el Gateway | **(no verificado)** |
| Salto Fog → Cloud en el desborde | `gen_ms` de `fog>cloud` frente al Cloud directo: 1551 a 2270 ms frente a 1655 ms | Verificado, pocas muestras |
| El Fog y el Cloud comparten GPU | Latencia de uno mientras el otro genera | No medido |

## 12. Ejemplos de JSON y de configuración

### 1. Petición que recibe LiteLLM (`POST :8002/v1/chat/completions`)

La manda el Gateway. Lleva `Authorization: Bearer <LITELLM_MASTER_KEY>`; la clave está en `~/cascade_poc/litellm.key` y no va al repositorio. `max_completion_tokens` ya viene recortado a 96 como máximo.

```json
{
  "model": "Microsoft/Phi-3.5-mini-instruct",
  "stream": false,
  "max_completion_tokens": 48,
  "messages": [
    {
      "role": "system",
      "content": "Reference context:\n- vibration limits: warning above 2.8 mm/s, critical above 4.5 mm/s."
    },
    {
      "role": "user",
      "content": [
        {
          "type": "text",
          "text": "Industrial plant monitoring. ..."
        }
      ]
    }
  ]
}
```

### 2. Respuesta (estructura OpenAI; ilustrativa salvo `usage`)

```json
{
  "id": "chatcmpl-0000000000000000",
  "object": "chat.completion",
  "created": 1797614774,
  "model": "Microsoft/Phi-3.5-mini-instruct",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "SEVERITY: WARNING\nREASON: vibration 3.10 mm/s is above the 2.8 mm/s warning limit."
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 203,
    "completion_tokens": 33,
    "total_tokens": 236
  }
}
```

Cabeceras de LiteLLM que usa el Gateway: `x-litellm-attempted-fallbacks` (`0` = Fog; `1` = desbordó al Cloud) y `x-litellm-model-api-base` (a qué servidor llegó).

### 3. `GET :8001/v1/models` (vLLM del Fog)

Estructura estándar; `max_model_len` y `owned_by` son los valores esperables con `--max-model-len 4096`, no una captura.

```json
{
  "object": "list",
  "data": [
    {
      "id": "Microsoft/Phi-3.5-mini-instruct",
      "object": "model",
      "owned_by": "vllm",
      "max_model_len": 4096
    }
  ]
}
```

### 4. `GET :8001/metrics`

```text
# Formato de texto de Prometheus. Los NOMBRES son los que lee el Gateway; las etiquetas y los valores son ilustrativos.
vllm:num_requests_waiting{model_name="Microsoft/Phi-3.5-mini-instruct"} 0.0
vllm:kv_cache_usage_perc{model_name="Microsoft/Phi-3.5-mini-instruct"} 0.02
vllm:time_to_first_token_seconds_sum{model_name="Microsoft/Phi-3.5-mini-instruct"} 12.4
vllm:time_to_first_token_seconds_count{model_name="Microsoft/Phi-3.5-mini-instruct"} 95.0
```

### 5. Configuración de LiteLLM (`litellm_fog.yaml`, YAML)

El nodo no usa un JSON de configuración: es este YAML, el mismo que está en la imagen (`/opt/litellm/litellm_fog.yaml`).

```yaml
# LiteLLM delante del vLLM del Fog. Si el Fog esta cargado o falla, desborda AL CLOUD.
#   LITELLM_MASTER_KEY=<clave> litellm --config /opt/litellm/litellm_fog.yaml --host 0.0.0.0 --port 8002
# Los model_name son los ids que sirven vLLM (comprobado en /v1/models), asi el Gateway manda siempre
# el mismo nombre. Verificado con mocks (LiteLLM 1.108.32): fallback por error y desborde por carga.
# NO verificado: contra los vLLM reales, streaming, y que el Fog llegue al Cloud por el Gateway.
model_list:
  - model_name: Microsoft/Phi-3.5-mini-instruct
    litellm_params:
      model: hosted_vllm/Microsoft/Phi-3.5-mini-instruct
      api_base: http://127.0.0.1:8001/v1
      api_key: none
      timeout: 30
      # "Cargado" = mas de N peticiones en vuelo a traves de este LiteLLM. N=2 es un valor de partida
      # MIO, sin medir: hay que ajustarlo con la carga real. No mira la cola interna de vLLM.
      max_parallel_requests: 2
  - model_name: Qwen/Qwen2.5-Coder-7B-Instruct
    litellm_params:
      model: hosted_vllm/Qwen/Qwen2.5-Coder-7B-Instruct
      api_base: http://167.155.37.2:8002/v1
      api_key: none
      timeout: 60
router_settings:
  num_retries: 0
  fallbacks: [{"Microsoft/Phi-3.5-mini-instruct": ["Qwen/Qwen2.5-Coder-7B-Instruct"]}]
```

## 13. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| El proxy de LiteLLM no arranca y se queja de un módulo | Falta `a2a-sdk` | Instalarlo en el venv (ya va en la imagen) |
| LiteLLM no arranca y habla de la clave | Falta `LITELLM_MASTER_KEY` | Lo pone `slocade_up.sh`; si arrancas a mano, exportarla |
| El `pip install` de LiteLLM elige una versión distinta y falla | La 1.114.0 no tiene ruedas `cp314` completas | Mantener `==1.108.32` |
| `microsoft/...` no resuelve offline y `Microsoft/...` sí | La caché distingue mayúsculas | Usar siempre `Microsoft/Phi-3.5-mini-instruct` |
| vLLM falla con `Cannot find any model weights` | El snapshot no tiene los `*.safetensors` | Completar la descarga (README principal, §5) |
| El desborde no funciona | `ip_forward` del Gateway en 0, o Cloud caído | Gateway en 1; `./slocade_up.sh status` |
| Tras recrear el nodo desaparecen vLLM y LiteLLM | Los procesos viven en el contenedor | `./slocade_up.sh up` |
| Cambié `litellm_fog.yaml` y no se nota | El script usa el de la imagen | `docker cp` y reiniciar LiteLLM, o reconstruir |
| `Memory critical error by agent node-0` | Posible falta de `ipc=host` | No verificado en este laboratorio (README principal, §10) |

## 14. Pendiente

- Calibrar `max_parallel_requests` con un barrido de carga, y decidir si debe mirar la cola real de vLLM en lugar de las peticiones en vuelo.
- Probar el streaming a través de LiteLLM y medir su sobrecarga frente al vLLM directo.
- Comprobar el desborde por error con los modelos reales (parando el vLLM del Fog).
- Decidir si se actualiza LiteLLM cuando haya ruedas `cp314` completas.
- Dejar la configuración de LiteLLM en un volumen para no reconstruir la imagen al cambiarla.
