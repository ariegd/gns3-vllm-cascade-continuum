# Gateway-Adm: puesta en marcha del nodo (admisión Q1 y proxy hacia Fog y Cloud)

[← README principal de SLOcade](../../README.md) · Nodos vecinos: [Edge-AI](../Edge-AI/README.md) · [Fog-vLLM](../Fog-vLLM/README.md) · [Cloud-vLLM](../Cloud-vLLM/README.md)

El Gateway-Adm es el estado **Q1** (control de admisión) de la cascada. Recibe del Edge una única llamada `POST /v1/cascade`, lee la carga de Fog y Cloud en sus `/metrics`, decide quién genera la respuesta y la pide (**Q4** Fog, **Q5** Cloud o **Qdeg**, una respuesta extractiva). Es un proxy HTTP: Edge-AI solo conoce al Gateway, y el Gateway es el único que habla con los decoders.

<p align="center">
  <img src="../../img/gateway-adm-q1.svg" alt="Decisión de admisión del Gateway-Adm: Q1 decide entre Q4 Fog, Q5 Cloud y Qdeg" width="900">
</p>

<p align="center"><em>Q1 y las tres salidas. Las transiciones «falla» solo se aplican si la ruta no estaba forzada.</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (18-12-2026): anfitrión Debian 13 con usuario `dsa`, GNS3 con nodos Docker, imagen `frr:slocade`, LiteLLM 1.108.32 en el Fog.

## Índice

1. [Ficheros de esta carpeta](#1-ficheros-de-esta-carpeta)
2. [Estado de verificación](#2-estado-de-verificación)
3. [Construir la imagen](#3-construir-la-imagen)
4. [Red del nodo](#4-red-del-nodo)
5. [Cómo decide Q1](#5-cómo-decide-q1)
6. [API](#6-api)
7. [Arrancar el servicio](#7-arrancar-el-servicio)
8. [Herramientas](#8-herramientas)
9. [Qué se ha medido](#9-qué-se-ha-medido)
10. [Modelos: encoders y decoders](#10-modelos-encoders-y-decoders)
11. [Métricas: latencia, TTFT, peticiones por segundo, accuracy y red](#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)
12. [Ejemplos de JSON](#12-ejemplos-de-json)
13. [Problemas conocidos](#13-problemas-conocidos)
14. [Pendiente](#14-pendiente)

---

## 1. Ficheros de esta carpeta

| Fichero | Dónde se ejecuta | Qué hace |
|---|---|---|
| `gateway_adm.py` | Nodo Gateway-Adm (`/opt/slocade/gateway_adm.py`) | FastAPI: sondeo de métricas (Q1), generación (Q4, Q5), Qdeg y el endpoint `/v1/cascade` |
| `Dockerfile.gateway` | Anfitrión, con red | Imagen `frr:slocade`: `frr:latest` más un venv con FastAPI, `httpx`, `uvicorn`, LiteLLM y `a2a-sdk`, y el script copiado |

Comunes a todos los nodos, en `scripts/`: `slocade_up.sh` y `test_cascade.py`.

## 2. Estado de verificación

| Pieza | Estado |
|---|---|
| La imagen `frr:slocade` se construye y el nodo arranca con ella (`gateway ok`, `litellm==1.108.32`) | Verificado (769 s de construcción) |
| `/healthz` y `/admission` responden; Fog y Cloud salen alcanzables y libres | Verificado |
| Q1 decide con modelos reales: NOMINAL no llega, WARNING → Fog, CRITICAL → Cloud | Verificado (`slocade_up.sh smoke`) |
| Desborde: 6 peticiones simultáneas → 2 en Fog y 4 `fog>cloud` | Verificado |
| Qdeg con Fog y Cloud caídos (`ConnectError`): 19 respuestas 200 | Verificado |
| `timing` y `usage` en la respuesta y en el log del Edge | Verificado |
| Fallo de Q4 → Q5 y reglas `force`, con Fog y Cloud simulados | Verificado en `test_cascade.py`; con modelos reales, no |
| Degradación por saturación (cola o KV altos), no por caída | Pendiente |
| Umbrales de «libre» | **Propuesta mía, sin medir** |
| Streaming a través del Gateway | No aplica hoy: el Gateway llama a los modelos sin streaming |

## 3. Construir la imagen

La imagen `frr:latest` trae `python3` 3.13 pero no `pip` ni FastAPI. `Dockerfile.gateway` instala `python3-venv`, crea `/opt/slocade` con `fastapi`, `httpx`, `uvicorn`, `litellm[proxy]==1.108.32` y `a2a-sdk`, y copia `gateway_adm.py`. Se construye con red, en el anfitrión, **antes** de aplicar la cadena (en la cadena el Gateway no tiene Internet):

```bash
cd <carpeta con Dockerfile.gateway y gateway_adm.py>
docker build -f Dockerfile.gateway -t frr:slocade .
docker run --rm --entrypoint /opt/slocade/bin/python frr:slocade -c "import fastapi, httpx, uvicorn; print('gateway ok')"
```

- Se parte de `FROM frr:latest`, nunca de `docker commit`, para conservar el `ENTRYPOINT` y el `CMD` de la imagen de FRR.
- La construcción tardó 769 s, con pasos `COPY` de 150 a 177 s, algo anormal en este equipo (causa sin investigar).
- Para usar la imagen en GNS3 hay que cambiar la del nodo en el `.gns3` (con el proyecto **cerrado** y copia de seguridad). Ver §7 del README principal:

```bash
cd /home/dsa/GNS3/projects/<PROJ-UUID>
cp -a SLOcade.gns3 SLOcade.gns3.bak-$(date +%F-%H%M)
jq '(.topology.nodes[] | select(.name=="Gateway-Adm") | .properties.image) = "frr:slocade"' SLOcade.gns3 > /tmp/p.json && mv /tmp/p.json SLOcade.gns3
```

- LiteLLM está instalado en la imagen, pero **hoy el Gateway no lo usa**: el LiteLLM que provoca el desborde corre en el Fog.
- Si GNS3 responde `409 Conflict` al crear el contenedor tras cambiar la imagen, hay un contenedor antiguo en estado `Created`. Con el proyecto cerrado: `docker ps -a --filter name=Gateway-Adm` y `docker rm <id>`. Es lo que pasó en el laboratorio; la causa de que GNS3 lo creara dos veces no se conoce.

## 4. Red del nodo

| Interfaz | Dirección | Enlace | Rutas |
|---|---|---|---|
| `eth0` | `167.155.47.1/24` | Edge-AI (`167.155.47.2`) | `167.155.17.0/24` y `167.155.7.0/24` por `167.155.47.2` |
| `eth1` | `167.155.27.1/24` | Fog-vLLM (`167.155.27.2`) | |
| `eth2` | `167.155.37.1/24` | Cloud-vLLM (`167.155.37.2`) | |

Sin ruta por defecto, sin servidor DNS y sin Internet.

**Reenvío IP = 1, a propósito.** El desborde del Fog al Cloud es el LiteLLM del Fog llamando a `167.155.37.2`, y ese tráfico atraviesa el Gateway (`eth1` → `eth2`). Con `ip_forward = 0` el desborde fallaría. Esto sustituye a la regla anterior del README principal («solo FRR-1 reenvía») y tiene una consecuencia:

- **IoT-Client** sigue aislado de Fog y Cloud, gracias al `ip_forward = 0` del Edge (verificado).
- **Edge-AI** deja de estarlo a nivel de red: su ruta por defecto pasa por el Gateway, que ahora reenvía, así que en principio podría llegar a Fog y a Cloud saltándose Q1. Que no lo haga lo garantiza la aplicación (el facade solo llama al Gateway), no la red. No se ha probado un `ping` o `curl` desde el Edge a Fog o Cloud.

## 5. Cómo decide Q1

**Sondeo.** Para cada nivel lee `GET /metrics` del vLLM (Fog en `:8001`, directamente y sin pasar por LiteLLM; Cloud en `:8002`), en paralelo y con un tiempo máximo de 2 s:

| Métrica de vLLM | Se usa como |
|---|---|
| `vllm:num_requests_waiting` | Peticiones en cola |
| `vllm:kv_cache_usage_perc` | Uso de la caché KV |
| `vllm:time_to_first_token_seconds_sum` y `_count` | TTFT medio = Δsuma/Δcuenta entre dos sondeos (son acumulados; el primer sondeo no tiene media y da `null`) |

Un nivel está **libre** si no hay cola por encima del umbral, la KV está por debajo del suyo y el TTFT medio reciente también. Umbrales por defecto, **propuestos por mí y sin medir**:

| Nivel | En cola | KV | TTFT medio | Variables |
|---|---|---|---|---|
| Fog | ≤ 0 | < 0,85 | ≤ 1,0 s | `FOG_MAX_WAITING`, `FOG_MAX_KV`, `FOG_MAX_TTFT` |
| Cloud | ≤ 2 | < 0,90 | ≤ 3,0 s | `CLOUD_MAX_WAITING`, `CLOUD_MAX_KV`, `CLOUD_MAX_TTFT` |

**Decisión** (el campo `complexity` lo fija el router del Edge):

| Condición | Destino |
|---|---|
| `force: fog` o `force: cloud` | El indicado; el sondeo se hace igualmente, pero no condiciona la decisión (para medir una rama) |
| `high` y Cloud libre | Q5 Cloud |
| `high` y Cloud no libre | Qdeg |
| `medium` y Fog libre | Q4 Fog |
| `medium`, Fog no libre y Cloud libre | Q5 Cloud |
| `medium` y ninguno libre | Qdeg |
| Q4 o Q5 fallan o expiran | Q5 si procede y no hay `force`; si no, Qdeg |

**Q4.** El Gateway recorta `max_tokens` a `FOG_MAX_TOKENS` (96), inyecta el contexto de Q2 como mensaje de sistema y llama al Fog con `Authorization: Bearer <clave maestra de LiteLLM>`. Si el LiteLLM del Fog desbordó al Cloud, lo dice la cabecera de respuesta `x-litellm-attempted-fallbacks`: el Gateway marca entonces el `upstream` como `fog>cloud`. Si Q1 hubiera mandado la petición al Cloud, el `upstream` sería `cloud`; esa diferencia prueba que el desborde lo provoca LiteLLM y no la admisión.

**Qdeg.** Construye `SEVERITY` y `REASON` solo con la cinta (lecturas, etiqueta y umbrales) que envió el Edge. Sin cinta, devuelve el primer pasaje del contexto o «No safe answer available.».

## 6. API

| Ruta | Para qué |
|---|---|
| `POST /v1/cascade` | Entrada del Edge: `{request, complexity, context, tape, force}`. Siempre responde 200 |
| `GET /admission` | Lo que ve Q1 ahora mismo: por nivel, `alcanzable`, `libre`, `waiting`, `kv` y `ttft_medio_s` |
| `GET /healthz` | Direcciones configuradas y límites |

Forma de la respuesta de `/v1/cascade`; las cifras de `timing` y `usage` son de una petición real al Fog y `latency_ms` es su suma. Va abreviada (`…` omite campos, por eso no es JSON válido); la respuesta completa está en el [§12](#12-ejemplos-de-json):

```text
{"answer": "SEVERITY: WARNING\nREASON: …", "upstream": "fog|cloud|fog>cloud|deg",
 "path": ["Q1", "Q4"], "admission": {…},
 "timing": {"probe_ms": 13.42, "gen_ms": 1243.9},
 "usage": {"model": "Microsoft/Phi-3.5-mini-instruct", "prompt_tokens": 203, "completion_tokens": 33},
 "latency_ms": 1257.3}
```

`usage` lo cuenta el propio modelo que respondió; es `null` en Qdeg. `/admission` con todo en marcha:

```json
{"fog":{"nivel":"fog","alcanzable":true,"libre":true,"waiting":0.0,"kv":0.0,"ttft_medio_s":null},
 "cloud":{"nivel":"cloud","alcanzable":true,"libre":true,"waiting":0.0,"kv":0.0,"ttft_medio_s":null}}
```

## 7. Arrancar el servicio

```bash
./slocade_up.sh up        # incluye el Gateway; copia gateway_adm.py al nodo y lo lanza
./slocade_up.sh restart   # tras cambiar gateway_adm.py: recarga Gateway y Edge
```

`up` no recarga un servicio que ya responde. A mano, dentro del nodo, es:

```bash
cd /opt/slocade && FOG_URL=http://167.155.27.2:8002 FOG_METRICS_URL=http://167.155.27.2:8001 \
  FOG_API_KEY=<clave> CLOUD_URL=http://167.155.37.2:8002 \
  nohup /opt/slocade/bin/uvicorn gateway_adm:app --host 0.0.0.0 --port 8003 > /tmp/gateway.log 2>&1 &
```

| Variable | Defecto del código | Lo que pone `slocade_up.sh` |
|---|---|---|
| `FOG_URL` | `http://167.155.27.2:8001` | `http://167.155.27.2:8002` (LiteLLM) |
| `FOG_METRICS_URL` | el de `FOG_URL` | `http://167.155.27.2:8001` (vLLM) |
| `FOG_API_KEY` | vacío | Contenido de `~/cascade_poc/litellm.key` |
| `CLOUD_URL` | `http://167.155.37.2:8002` | igual |
| `FOG_MODEL` / `CLOUD_MODEL` | `Microsoft/Phi-3.5-mini-instruct` / `Qwen/Qwen2.5-Coder-7B-Instruct` | |
| `FOG_TIMEOUT` / `CLOUD_TIMEOUT` / `METRICS_TIMEOUT` | 30 / 60 / 2 s | |
| `FOG_MAX_TOKENS` | 96 | |

La clave maestra de LiteLLM se genera una vez (`openssl rand -hex 16`, modo 600) y **no debe subirse al repositorio**. Los registros del Gateway están en `/tmp/gateway.log` dentro del nodo.

## 8. Herramientas

| Herramienta | Uso aquí |
|---|---|
| FastAPI, `uvicorn` (un solo worker), `httpx` | Servicio HTTP y llamadas asíncronas a `/metrics` y a los modelos |
| [LiteLLM](../Fog-vLLM/README.md) | No se ejecuta en el Gateway, pero el Gateway depende de su comportamiento: la clave maestra, el modelo con prefijo y la cabecera `x-litellm-attempted-fallbacks` |
| [GuideLLM](../IoT-Client/README.md) | No llega al Gateway; mide el Edge. Para probar solo el Gateway, `./slocade_up.sh burst N` |
| Métricas de vLLM | Fuente de Q1 (arriba) |

## 9. Qué se ha medido

Del log del Edge, con modelos reales (cada petición incluye sondeo y generación):

| Situación | `probe_ms` | `gen_ms` |
|---|---|---|
| Una petición, Fog | 13 | 1.244 |
| Una petición, Cloud | 11 | 1.655 |
| 6 simultáneas (2 Fog, 4 `fog>cloud`) | 31 a 61 | 1.551 a 3.191 |
| Qdeg con Fog y Cloud caídos | 6 (mediana, `ConnectError`) | 0,01 |

- El sondeo cuesta unos 11 a 13 ms con una petición y sube con la concurrencia (cada petición hace dos `GET /metrics`).
- En la ráfaga de 6, la admisión vio los dos niveles libres (las 6 sondeaban antes de que ninguna generara); fue el LiteLLM del Fog quien desbordó al Cloud.
- A 0,5 pet/s (cargas de GuideLLM por el Edge) no hubo desbordes ni Qdeg.

## 10. Modelos: encoders y decoders

El Gateway-Adm **no ejecuta ningún modelo**: ni encoder ni decoder. Decide con tres números que lee de `/metrics` de cada vLLM (cola, caché KV y TTFT medio) y reenvía la petición. Los tokens que registra no los cuenta él: son los del campo `usage` que devuelve el modelo.

| Qué | Estado |
|---|---|
| Encoders | Ninguno (los del [Edge-AI](../Edge-AI/README.md#10-modelos-encoders-y-decoders) corren antes de llegar aquí) |
| Decoders | Ninguno propio. Llama a Phi-3.5-mini (Q4, vía LiteLLM del Fog) y a Qwen2.5-Coder-7B (Q5) |
| Tokenizador | Ninguno: usa `usage.prompt_tokens` y `usage.completion_tokens` de la respuesta del modelo |
| LiteLLM | Está instalado en la imagen `frr:slocade` (1.108.32) pero **no se usa aquí**; el desborde lo hace el LiteLLM del Fog |

| Nivel | Modelo que se llama | Parámetros | Contexto del modelo / servido | Guía |
|---|---|---|---|---|
| Fog (Q4) | `Microsoft/Phi-3.5-mini-instruct` | 3,8 B | 128 K / 4096 | [Fog-vLLM, §10](../Fog-vLLM/README.md#10-modelos-encoders-y-decoders) |
| Cloud (Q5) | `Qwen/Qwen2.5-Coder-7B-Instruct` | 7,61 B | 131 072 / 4096 | [Cloud-vLLM, §8](../Cloud-vLLM/README.md#8-modelos-encoders-y-decoders) |

El Gateway siempre pide la respuesta **sin streaming** (`stream = false`) y limita la salida del Fog a `FOG_MAX_TOKENS` (96). El streaming hacia el cliente lo simula el Edge.

## 11. Métricas: latencia, TTFT, peticiones por segundo, accuracy y red

Las definiciones comunes están en el [IoT-Client, §12](../IoT-Client/README.md#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red). Esto es lo que mide el Gateway.

### Qué se mide y dónde

| Métrica | De dónde sale | Valores observados | Estado |
|---|---|---|---|
| `timing.probe_ms`: tiempo de los sondeos de admisión | Respuesta de `/v1/cascade` y `Q1` del log del Edge | 11 a 13 ms en reposo; 31 a 61 ms bajo ráfaga de 6 | Verificado |
| `timing.gen_ms`: tiempo de generación (en Fog incluye el salto por LiteLLM) | Ídem | Fog, una sola: 1244 ms; Fog en ráfaga: 3055 a 3191 ms; Cloud, una sola: 1655 ms; `fog>cloud`: 1551 a 2270 ms | Verificado |
| `latency_ms`: total dentro del Gateway | Respuesta (≈ `probe_ms` + `gen_ms`) | — | Verificado en la lectura del código y en las pruebas con simulados |
| `usage`: tokens que contó el modelo | Respuesta y log | Fog (Phi): 203 de prompt y 33 a 39 de salida. Cloud (Qwen): 178 y 17 a 27 | Verificado en una ráfaga |
| Señales de carga de cada vLLM (`waiting`, `kv`, TTFT medio entre dos sondeos) | `GET /admission` | Ver §5 | Verificado |
| Cuántas peticiones se desbordan o degradan | `upstream` en el log del Edge (`fog`, `cloud`, `fog>cloud`, `deg`) | A 0,5 pet/s: ninguna. Con `burst 6`: 2 `fog` y 4 `fog>cloud` | Verificado |
| Tokens por segundo del modelo | `completion_tokens / (gen_ms / 1000)` | No calculado | — |

El Gateway no tiene un endpoint de métricas propio ni lleva contadores acumulados: todo se reconstruye con el log del Edge (`edge_report.py`).

### TTFT y peticiones por segundo

- El Gateway **no mide TTFT de cliente**; usa el TTFT medio *del servidor* como señal de admisión (aumento de `vllm:time_to_first_token_seconds_sum` entre `vllm:time_to_first_token_seconds_count`). Umbral «libre»: Fog ≤ 1,0 s y Cloud ≤ 3,0 s. Son una propuesta sin medir.
- **Capacidad no medida.** Qué carga aguanta el Gateway no se ha probado: solo se hizo `./slocade_up.sh burst 6`. Para saberlo hace falta un barrido de carga (1, 2, 4 y 8 pet/s) con GuideLLM contra el Edge y mirar cuándo aparecen `fog>cloud` y `deg`.

### Accuracy offline

Q1 no genera ni juzga texto, así que no tiene *accuracy* de respuesta: la de la cascada se mide en el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red). Lo que sí se puede evaluar offline es **la calidad de la decisión de admisión**, repitiendo sobre el log (cada línea guarda las señales y la decisión en `admision`):

- *Falso libre*: se admitió en Fog y la generación fue más lenta que el umbral o que el SLO.
- *Falso ocupado*: se subió al Cloud o a Qdeg con el Fog libre.

**No implementado (propuesta).** Los umbrales de «libre» y `max_parallel_requests: 2` del LiteLLM son valores de partida que habría que calibrar con ese análisis.

### Rendimiento y red

| Qué | Cómo | Estado |
|---|---|---|
| Cuánto cuesta decidir | `probe_ms`: 11 a 13 ms (un 1 % de una respuesta de Fog) | Verificado |
| Coste de la llamada Edge → Gateway | Columna «red + Gateway» de `edge_report.py` | Probado con log sintético (ver Edge §11) |
| RTT Gateway → Fog y Gateway → Cloud | `docker exec GNS3.Gateway-Adm.<PROJ-UUID> ping -c 20 167.155.27.2` y lo mismo con `167.155.37.2` | **(no verificado)**; la imagen puede no traer `ping` |
| Salto extra del desborde | El LiteLLM del Fog llama al Cloud pasando por el Gateway (`ip_forward = 1`): `gen_ms` de `fog>cloud` (1551 a 2270 ms) frente al Cloud directo (1655 ms) | Verificado, con pocas muestras |
| Tamaño del Gateway | Un proceso `uvicorn` de FastAPI con `httpx` asíncrono | CPU y memoria no medidas |

## 12. Ejemplos de JSON

Los ejemplos de `/v1/cascade` salen de ejecutar la cascada con **modelos simulados**: la estructura es la real; los tiempos y el texto del modelo no son medidas. El texto del contexto y del prompt se abrevia con `...` **dentro de una cadena** (el JSON sigue siendo válido).

### 1. `POST /v1/cascade`: petición que manda el Edge

`complexity` viene de Q3 (`medium` o `high`), `context` de Q2 y `tape` de Q0. `force` es `null`, `"fog"` o `"cloud"` (viene de la cabecera `X-Force-Route`, o `"cloud"` en el reescalado de Q6).

```json
{
  "request": {
    "model": "Qwen/Qwen2.5-Coder-7B-Instruct",
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "text",
            "text": "Industrial plant monitoring. ..."
          }
        ]
      }
    ],
    "max_completion_tokens": 48
  },
  "complexity": "medium",
  "context": [
    "vibration limits: warning above 2.8 mm/s, critical above 4.5 mm/s."
  ],
  "tape": {
    "readings": {
      "vibration": 3.1,
      "temperature": 64.3,
      "pressure": 8.54,
      "humidity": 33.5
    },
    "label": "WARNING",
    "evidence": [
      "vibration 3.10 mm/s > warning 2.8"
    ]
  },
  "force": null
}
```

### 2. Respuesta del Gateway

Ruta normal (Fog). `admission` recoge lo que vio Q1 en cada sondeo y la decisión:

```json
{
  "answer": "SEVERITY: NOMINAL\nREASON: fog saw vibration 3.00 mm/s.",
  "upstream": "fog",
  "path": [
    "Q1",
    "Q4"
  ],
  "admission": {
    "fog": {
      "nivel": "fog",
      "alcanzable": true,
      "libre": true,
      "waiting": 0.0,
      "kv": 0.1,
      "ttft_medio_s": null
    },
    "cloud": {
      "nivel": "cloud",
      "alcanzable": true,
      "libre": true,
      "waiting": 0.0,
      "kv": 0.1,
      "ttft_medio_s": null
    },
    "complexity": "medium",
    "force": null,
    "decision": "fog"
  },
  "timing": {
    "probe_ms": 32.05,
    "gen_ms": 14.67
  },
  "usage": {
    "model": "mock-model",
    "prompt_tokens": 120,
    "completion_tokens": 17
  },
  "latency_ms": 46.73
}
```

Desborde por LiteLLM (cambian `upstream` y `path`; el resto de la estructura es igual):

```json
{
  "answer": "SEVERITY: NOMINAL\nREASON: fog saw vibration 3.00 mm/s.",
  "upstream": "fog>cloud",
  "path": [
    "Q1",
    "Q4",
    "Q5"
  ],
  "timing": {
    "probe_ms": 35.94,
    "gen_ms": 16.02
  },
  "usage": {
    "model": "mock-model",
    "prompt_tokens": 120,
    "completion_tokens": 17
  },
  "latency_ms": 51.96
}
```

Forzado a Cloud (`force: "cloud"`, `complexity: "high"`). Se omiten `answer`, `timing`, `usage` y las sondas de `admission`:

```json
{
  "upstream": "cloud",
  "path": [
    "Q1",
    "Q5"
  ],
  "admission": {
    "complexity": "high",
    "force": "cloud",
    "decision": "cloud"
  }
}
```

Degradación (Fog y Cloud caídos). `usage` es `null`:

```json
{
  "answer": "SEVERITY: WARNING\nREASON: vibration 3.0 mm/s > warning 2.8.",
  "upstream": "deg",
  "path": [
    "Q1",
    "Q4",
    "Q5",
    "Qdeg"
  ],
  "admission": {
    "fog": {
      "nivel": "fog",
      "alcanzable": true,
      "libre": true,
      "waiting": 0.0,
      "kv": 0.1,
      "ttft_medio_s": null
    },
    "cloud": {
      "nivel": "cloud",
      "alcanzable": true,
      "libre": true,
      "waiting": 0.0,
      "kv": 0.1,
      "ttft_medio_s": null
    },
    "complexity": "medium",
    "force": null,
    "decision": "fog"
  },
  "timing": {
    "probe_ms": 27.62,
    "gen_ms": 29.57
  },
  "usage": null,
  "latency_ms": 57.19
}
```

### 3. `GET /admission` y `GET /healthz`

`/admission` sondea Fog y Cloud en el momento y no genera nada. `waiting` y `kv` salen de `/metrics`; `ttft_medio_s` es `null` hasta que hay dos sondeos con peticiones entre medias.

```json
{
  "fog": {
    "nivel": "fog",
    "alcanzable": true,
    "libre": true,
    "waiting": 0.0,
    "kv": 0.1,
    "ttft_medio_s": null
  },
  "cloud": {
    "nivel": "cloud",
    "alcanzable": true,
    "libre": true,
    "waiting": 0.0,
    "kv": 0.1,
    "ttft_medio_s": null
  }
}
```

```json
{
  "ok": true,
  "fog": "http://127.0.0.1:9102",
  "cloud": "http://127.0.0.1:9101",
  "limites": {
    "fog": {
      "wait": 0.0,
      "kv": 0.85,
      "ttft": 1.0
    },
    "cloud": {
      "wait": 2.0,
      "kv": 0.9,
      "ttft": 3.0
    }
  }
}
```

### 4. Lo que el Gateway manda al Fog y al Cloud

Es la petición del cliente con un mensaje `system` delante (el contexto de Q2), `stream = false`, el `model` del nivel y, en el Fog, la salida recortada a `FOG_MAX_TOKENS`. Al Fog va con `Authorization: Bearer <clave>` solo si se definió `FOG_API_KEY`:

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

Respuesta del modelo (estructura estándar de OpenAI/vLLM; **ilustrativa**, salvo las cifras de `usage`, que son las de una ráfaga real con Phi):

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

Cabecera con la que se detecta el desborde: `x-litellm-attempted-fallbacks: 1`.

## 13. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| `up` dice «Gateway ya activo» y el cambio de código no surte efecto | `up` salta lo que ya responde | `./slocade_up.sh restart` |
| Todo sale `deg` con `ConnectError` en `admision` | Fog o Cloud no están en marcha (típico tras recrear los nodos) | `./slocade_up.sh status` y `up` |
| El desborde falla y todo pasa a Cloud o a Qdeg | `ip_forward` del Gateway en 0 | Debe ser 1 (§4) |
| El nodo pierde el servicio y los ficheros copiados | GNS3 recreó el contenedor | `./slocade_up.sh up` |
| `ttft_medio_s` sale `null` | Aún no hay dos sondeos con peticiones atendidas entre medias | Es normal al principio |
| El TTFT medio bajo concurrencia | El estado de los sondeos es global y las ventanas de peticiones simultáneas se solapan | Sin analizar |

## 14. Pendiente

- Calibrar los umbrales de «libre» con un barrido de carga (1, 2, 4 y 8 pet/s con prompts mezclados) y comprobar la degradación por saturación.
- Decidir si el Gateway debe registrar una traza propia, además de lo que guarda el Edge.
- Decidir si se mantiene LiteLLM en la imagen del Gateway o se quita.
- Limitar el reenvío del Gateway a lo que hace falta (Fog → Cloud:8002) con reglas de reenvío, para recuperar el aislamiento del Edge a nivel de red (idea sin probar; no se ha comprobado que la imagen traiga las herramientas).
- Autenticación entre Edge y Gateway: hoy no hay ninguna (red de laboratorio).
- Streaming de las respuestas de Fog y Cloud (hoy el Gateway espera la respuesta completa).
