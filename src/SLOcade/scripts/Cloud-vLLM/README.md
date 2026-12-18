# Cloud-vLLM: puesta en marcha del nodo (Qwen2.5-Coder-7B en vLLM)

[← README principal de SLOcade](../../README.md) · Nodos vecinos: [Gateway-Adm](../Gateway-Adm/README.md) · [Fog-vLLM](../Fog-vLLM/README.md)

El Cloud-vLLM aloja el decoder profundo de la cascada (**Q5**): `Qwen/Qwen2.5-Coder-7B-Instruct` servido por vLLM en el puerto 8002, con API compatible con OpenAI. Lo llama el Gateway-Adm, tanto para generar (Q5) como para leer sus `/metrics` (Q1), y también el LiteLLM del Fog cuando desborda una petición (a través del Gateway). No lleva nada más: es el nodo más simple de la cadena.

<p align="center">
  <img src="../../img/cloud-vllm-flujo.svg" alt="Ciclo de vida de Cloud-vLLM y llamadas que recibe del Gateway y del LiteLLM del Fog" width="900">
</p>

<p align="center"><em>Arriba, el ciclo de vida del servicio; abajo, quién lo llama durante la cascada.</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (18-12-2026): anfitrión Debian 13 (AMD Ryzen AI Max+ 395, `gfx1151`) con usuario `dsa`, GNS3 con nodos Docker, imagen `rocm/vllm-net:v1.3-tools`, vLLM 0.29.1.dev0.

## Índice

1. [Ficheros de esta carpeta](#1-ficheros-de-esta-carpeta)
2. [Estado de verificación](#2-estado-de-verificación)
3. [Red y volúmenes del nodo](#3-red-y-volúmenes-del-nodo)
4. [Arrancar vLLM](#4-arrancar-vllm)
5. [Las métricas que lee el Gateway](#5-las-métricas-que-lee-el-gateway)
6. [Herramientas](#6-herramientas)
7. [Qué se ha medido](#7-qué-se-ha-medido)
8. [Modelos: encoders y decoders](#8-modelos-encoders-y-decoders)
9. [Métricas: latencia, TTFT, peticiones por segundo, accuracy y red](#9-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)
10. [Ejemplos de JSON](#10-ejemplos-de-json)
11. [Problemas conocidos](#11-problemas-conocidos)
12. [Pendiente](#12-pendiente)

---

## 1. Ficheros de esta carpeta

Este nodo no tiene scripts propios: usa la imagen `rocm/vllm-net:v1.3-tools` tal cual y se arranca con `scripts/slocade_up.sh` (común a todos los nodos). El resto de lo necesario (imagen, caché de modelos y volúmenes) está en el [README principal](../../README.md), §3 a §10.

## 2. Estado de verificación

| Pieza | Estado |
|---|---|
| El nodo ve la GPU (`rocminfo` → `gfx1151`, `torch.cuda.is_available()` → True) | Verificado |
| Caché `hub` en solo lectura y `logs/cloud` en escritura | Verificado |
| vLLM en `:8002`; `/v1/models` da 200 con el id `Qwen/Qwen2.5-Coder-7B-Instruct` | Verificado (arranca en unos 50 s) |
| GuideLLM contra el Cloud directamente (cargas de 30 peticiones) | Verificado (ver el [IoT-Client](../IoT-Client/README.md), §10) |
| Q5 dentro de la cascada, con respuestas reales | Verificado |
| Recibe el desborde del LiteLLM del Fog (`fog>cloud`) | Verificado (ráfaga de 6 peticiones) |
| `/metrics` con las métricas que lee Q1 | Verificado |
| Cloud saturado de verdad (cola mayor que 2 o KV ≥ 0,90) | Pendiente: nunca se ha llegado ahí |
| Convivencia con el Fog en la misma iGPU bajo carga sostenida | Pendiente |

## 3. Red y volúmenes del nodo

| Interfaz | Dirección | Enlace |
|---|---|---|
| `eth0` | `167.155.37.2/24` | Gateway-Adm (`167.155.37.1`, que es la puerta de enlace) |

Sin Internet. Volúmenes: la caché de modelos `hub` en solo lectura y `/home/dsa/cascade_poc/logs/cloud` en escritura (README principal, §3 y §8). El modelo `Qwen/Qwen2.5-Coder-7B-Instruct` se descarga en el anfitrión (README principal, §5), y conviene comprobar que los `*.safetensors` están antes de arrancar.

## 4. Arrancar vLLM

Desde el anfitrión, con el nodo arrancado:

```bash
./slocade_up.sh up       # arranca el Cloud primero y el Fog después; salta lo que ya responde
./slocade_up.sh status   # «Cloud vLLM :8002 200»
```

**El Cloud va siempre primero.** Cada vLLM calcula la memoria que puede reservar sobre lo que queda libre al arrancar, así que se lanzan en secuencia. Lo que ejecuta el script, por si lo necesitas a mano (dentro del nodo):

```bash
export HF_HOME=/home/dsa/.cache/huggingface HF_HUB_OFFLINE=1
nohup vllm serve Qwen/Qwen2.5-Coder-7B-Instruct \
  --host 0.0.0.0 --port 8002 \
  --dtype bfloat16 --max-model-len 4096 --max-num-seqs 4 \
  --gpu-memory-utilization 0.57 --enforce-eager \
  > /home/dsa/cascade_poc/logs/cloud/vllm.log 2>&1 &
tail -f /home/dsa/cascade_poc/logs/cloud/vllm.log
```

| Opción | Valor | Por qué |
|---|---|---|
| `--gpu-memory-utilization` | `0.57` | Unos 17,8 GiB de los 31,2 GiB totales; al Fog le quedan 0,35 (README principal, §2) |
| `--max-model-len` | `4096` | Un prompt de la cascada, con el contexto de Q2 inyectado, ocupó unos 178 tokens |
| `--max-num-seqs` | `4` | Peticiones que vLLM atiende a la vez |
| `--dtype bfloat16`, `--enforce-eager` | | Valores con los que se verificó el arranque |

- Listo cuando el log dice `Application startup complete` o `curl -s localhost:8002/v1/models` da el id del modelo.
- Los avisos `Failed to open scsi_host root directory…` (ROCm), el de `rope_parameters` y el de `TURBOQUANT` no son errores.
- Si falla por memoria: baja `--max-num-seqs` o añade `--max-num-batched-tokens 2048`.
- Si el proceso se pierde, es porque GNS3 recreó el contenedor: repite `./slocade_up.sh up`.

## 5. Las métricas que lee el Gateway

El Gateway-Adm consulta `GET :8002/metrics` en cada petición y considera al Cloud **libre** si:

| Métrica de vLLM | Condición por defecto |
|---|---|
| `vllm:num_requests_waiting` | ≤ 2 |
| `vllm:kv_cache_usage_perc` | < 0,90 |
| `vllm:time_to_first_token_seconds` (Δsuma/Δcuenta) | ≤ 3,0 s |

Los umbrales son una propuesta sin medir (detalle en el [Gateway-Adm](../Gateway-Adm/README.md), §5). Las tres métricas existen con esos nombres en esta versión de vLLM (verificado); también aparece `vllm:num_requests_waiting_by_reason`. El TTFT es acumulado: hace falta la diferencia entre dos lecturas.

## 6. Herramientas

| Herramienta | Uso aquí |
|---|---|
| vLLM 0.29.1.dev0 | Sirve Qwen2.5-Coder-7B con API compatible con OpenAI y `/metrics` |
| [GuideLLM](../IoT-Client/README.md) 0.9.0 | Mide el Cloud directamente desde el IoT-Client (la referencia de la cascada). Para aislar la rama Cloud a través del Edge existe la cabecera `X-Force-Route: cloud`; solo se ha probado con simuladores. GuideLLM 0.9.0 la envía con `extras.headers.X-Force-Route=cloud` dentro de `--backend` (comprobado contra su código, no con una carga real; ver el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)) |
| [LiteLLM](../Fog-vLLM/README.md) | No corre aquí; el del Fog es quien le manda el desborde |

## 7. Qué se ha medido

**Directamente, sin cascada** (IoT-Client contra Cloud, 30 peticiones, 0,5 pet/s, `max_tokens=48`): latencia mediana 1,09 s, p95 2,49 s y TTFT mediano 122 ms. Es la referencia que `compare_runs.py` usa para comparar con la cascada (ver el [Edge-AI](../Edge-AI/README.md), §8).

**Dentro de la cascada** (medido en el Edge, 8 peticiones COMPOUND a 0,5 pet/s): latencia mediana de 2,36 s y de 2,49 s en dos tandas. No es comparable con la medida directa: las peticiones COMPOUND generan respuestas más largas, llevan contexto inyectado, hay dos sondeos de métricas y el Fog comparte la iGPU. La comparación emparejada por prompt queda pendiente.

**Ráfaga de 6 peticiones** (4 desbordadas desde el Fog): generación de 1.551 a 2.270 ms y de 17 a 26 tokens de salida, con 178 tokens de prompt.

**Calidad.** En las medidas directas contra Cloud, Qwen no citó ninguna cifra en 30 respuestas y 12 de 30 empezaban por la etiqueta sin `SEVERITY:`. Dentro de la cascada, en 6 de 8 peticiones COMPOUND la etiqueta se corrigió en Q6; el log solo guarda un sí/no, así que no distingue «etiqueta distinta» de «sin línea `SEVERITY`».

## 8. Modelos: encoders y decoders

El Cloud tiene **un decoder y ningún encoder**.

| Rol | Modelo | Tipo | Parámetros | Contexto | Licencia | Estado |
|---|---|---|---|---|---|---|
| Q5: respuesta de nivel alto y reescalado | `Qwen/Qwen2.5-Coder-7B-Instruct` | Decoder: Transformer causal con 28 capas y atención de consulta agrupada (28 cabezas de consulta y 4 de clave/valor) | 7,61 B (6,53 B sin embeddings) | 131 072 tokens nativo; **servido a 4096** con `--max-model-len` | Apache-2.0 | **Real** |

- **Precisión y memoria.** `--dtype bfloat16`; vLLM reserva `--gpu-memory-utilization 0.57` (unos 17,8 GiB de los 31,2 GiB de la iGPU).
- **Es un modelo especializado en código.** Se usa como decoder de Q5 por decisión del proyecto; este laboratorio no lo ha comparado con modelos generalistas. Con el prompt de dos líneas tendió a responder sin la etiqueta `SEVERITY:` (12 de 30 respuestas).
- **Tokenizador.** Lo carga vLLM desde el mismo directorio; el IoT-Client usa este mismo id (el que anuncia `/v1/models`) para el suyo.
- **Encoders:** ninguno aquí ([Edge-AI, §10](../Edge-AI/README.md#10-modelos-encoders-y-decoders)).

Fuentes: [ficha de Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct) y [Qwen2.5-Coder-7B](https://huggingface.co/qwen/Qwen2.5-Coder-7B).

## 9. Métricas: latencia, TTFT, peticiones por segundo, accuracy y red

Las definiciones comunes están en el [IoT-Client, §12](../IoT-Client/README.md#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red). El Cloud es el único nodo medido **directamente** con GuideLLM (línea base).

### Qué se mide y dónde

| Métrica | Valor observado (Cloud directo) | De dónde sale | Estado |
|---|---|---|---|
| Latencia p50 / p95 / p99 | 1093 / 2488 / 2692 ms (30 peticiones, 0,5 pet/s, `max_tokens=48`) | GuideLLM + `score_run.py` | Verificado |
| TTFT p50 | 122 ms (190 ms con datos sintéticos de 64 tokens de entrada) | GuideLLM | Verificado |
| ITL | 57 a 62 ms | GuideLLM | Verificado |
| Tokens por segundo por flujo | ≈ 16 a 18 (es 1/ITL; cálculo, no medida directa) | Derivado | — |
| Salida mediana | 17 tokens (p95 38) | GuideLLM | Verificado |
| SLO 1,5 s / 3 s / 5 s | 93 % / 100 % / 100 % | `score_run.py` | Verificado |
| Cola, caché KV y TTFT medio del servidor | `GET :8002/metrics` | vLLM | Verificado (tres series) |
| Otras series de vLLM | Ver la lista del [Fog-vLLM, §11](../Fog-vLLM/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red) | vLLM | **(no verificado en esta versión)** |
| `gen_ms` dentro de la cascada | 1655 ms una sola petición (178 de prompt y 17 a 27 de salida) | Gateway | Verificado |

### TTFT, latencia y peticiones por segundo

- **Peticiones por segundo.** Solo se probó una carga constante de 0,5 pet/s. Eso es la carga ofrecida, no la capacidad. Con `--max-num-seqs 4` el servidor atiende hasta 4 secuencias a la vez; qué rendimiento da no se ha medido (`throughput`, `sweep` y `concurrent` de GuideLLM no están probados).
- **Con 1 flujo la ITL es de ~60 ms**; con el Fog generando a la vez en la misma iGPU puede subir. **No medido.**
- Para repetir la línea base hay que dar a IoT-Client un camino hasta el Cloud (`ip_forward = 1` en el Edge, a propósito y de forma temporal) o lanzar GuideLLM desde un nodo que lo alcance: ver el [IoT-Client, §8](../IoT-Client/README.md#8-lanzar-una-carga-con-guidellm-090).

### Accuracy offline (línea base)

Prompts de IoT, Qwen sin reglas ni auditoría, 30 peticiones: etiqueta correcta **14/30**, formato de dos líneas **18/30**, citas numéricas **0/30** (la «fidelidad» de 30/30 es vacía), **FNR 7/7** en casos graves. Es la referencia contra la que se compara la cascada. Con tan pocas peticiones solo prueba el circuito, no es un resultado estadístico. Los datasets GSM8K, TechQA y FactoryBench lite no se han lanzado todavía contra ningún modelo.

### Rendimiento y red

| Qué | Cómo | Estado |
|---|---|---|
| Uso de la iGPU y memoria | `rocm-smi` o `docker stats` | **(no verificado)** |
| RTT Gateway → Cloud (`167.155.37.2`) | `ping` desde el Gateway | **(no verificado)** |
| Coste del sondeo `/metrics` de este nodo | `probe_ms` del Gateway | 11 a 13 ms en reposo, verificado |

## 10. Ejemplos de JSON

El vLLM se arranca con argumentos (§4), no con un fichero JSON. Lo que entra y sale es el formato de la API de OpenAI.

### 1. Petición directa al Cloud (línea base de GuideLLM)

`POST http://167.155.37.2:8002/v1/chat/completions`. Estructura según el código de GuideLLM 0.9.0; el prompt es el real de IoT.

```json
{
  "model": "Qwen/Qwen2.5-Coder-7B-Instruct",
  "stream": true,
  "stream_options": {
    "include_usage": true,
    "continuous_usage_stats": true
  },
  "max_completion_tokens": 48,
  "messages": [
    {
      "role": "user",
      "content": [
        {
          "type": "text",
          "text": "Industrial plant monitoring. Latest sensor readings (2024-01-15 16:55:00):\n- CNC-04 vibration: 3.10 mm/s\n- FURN-02 temperature: 64.3 celsius\n- HYD-07 pressure: 8.54 bar\n- PAINT-01 humidity: 33.5 percent\nReply in exactly two lines, with no markdown:\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\nREASON: <one sentence of at most 20 words quoting the key readings>"
        }
      ]
    }
  ]
}
```

### 2. Petición desde el Gateway (cascada)

Es la del cliente con el contexto de Q2 como mensaje `system`, `stream = false` y el `model` del Cloud; sin recorte de tokens (el ejemplo 4 del [Gateway-Adm, §12](../Gateway-Adm/README.md#12-ejemplos-de-json) muestra el cuerpo, con el `model` del Fog).

### 3. Respuesta (estructura OpenAI/vLLM; ilustrativa salvo `usage`)

Las cifras de `usage` son las de una ráfaga real (178 de prompt y 27 de salida):

```json
{
  "id": "chatcmpl-0000000000000000",
  "object": "chat.completion",
  "created": 1797614774,
  "model": "Qwen/Qwen2.5-Coder-7B-Instruct",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "SEVERITY: COMPOUND_CRITICAL_FAULT\nREASON: temperature 80.0 celsius and vibration 3.00 mm/s exceed the compound limits."
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 178,
    "completion_tokens": 27,
    "total_tokens": 205
  }
}
```

### 4. `GET :8002/v1/models`

El `id` es el que debe usarse en el campo `model`. `max_model_len` es el valor esperable con `--max-model-len 4096`, no una captura.

```json
{
  "object": "list",
  "data": [
    {
      "id": "Qwen/Qwen2.5-Coder-7B-Instruct",
      "object": "model",
      "owned_by": "vllm",
      "max_model_len": 4096
    }
  ]
}
```

### 5. `GET :8002/metrics`

```text
# Formato de texto de Prometheus. Los NOMBRES son los que lee el Gateway; las etiquetas y los valores son ilustrativos.
vllm:num_requests_waiting{model_name="Qwen/Qwen2.5-Coder-7B-Instruct"} 0.0
vllm:kv_cache_usage_perc{model_name="Qwen/Qwen2.5-Coder-7B-Instruct"} 0.02
vllm:time_to_first_token_seconds_sum{model_name="Qwen/Qwen2.5-Coder-7B-Instruct"} 12.4
vllm:time_to_first_token_seconds_count{model_name="Qwen/Qwen2.5-Coder-7B-Instruct"} 95.0
```

## 11. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| El nodo está verde y no hay servicio en `:8002` | El contenedor es nuevo y los procesos se perdieron | `./slocade_up.sh up` |
| `Cannot find any model weights` | Faltan los `*.safetensors` | Completar la descarga (README principal, §5) |
| vLLM falla por memoria al lanzar el segundo modelo | Cada vLLM calcula sobre la memoria libre | Cloud primero y Fog después; bajar `--max-num-seqs` |
| `rocminfo` vacío o `torch.cuda.is_available()` en False en la consola | `*_VISIBLE_DEVICES=""` en `/root/.bashrc` o en el entorno del nodo | Quitarlas en nodos con GPU (README principal, §6) |
| `Memory critical error by agent node-0` | Posible falta de `ipc=host` | No verificado en este laboratorio |
| El Gateway ve `alcanzable: false` y todo se degrada a Qdeg | Cloud caído | `./slocade_up.sh status` y `up` |

## 12. Pendiente

- Llevar el Cloud a saturación real (barrido de 1, 2, 4 y 8 pet/s) para calibrar los umbrales de «libre».
- Medir la convivencia con el Fog sobre la misma iGPU con carga sostenida en ambos.
- Comparar Cloud directo y Cloud dentro de la cascada, prompt a prompt (`compare_runs.py`).
- Probar `--served-model-name` si algún arranque devolviera una ruta de snapshot como id (no ha hecho falta).
