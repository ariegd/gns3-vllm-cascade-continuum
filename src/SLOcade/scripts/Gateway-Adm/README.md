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
10. [Problemas conocidos](#10-problemas-conocidos)
11. [Pendiente](#11-pendiente)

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

Forma de la respuesta de `/v1/cascade`; las cifras de `timing` y `usage` son de una petición real al Fog y `latency_ms` es su suma:

```json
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

## 10. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| `up` dice «Gateway ya activo» y el cambio de código no surte efecto | `up` salta lo que ya responde | `./slocade_up.sh restart` |
| Todo sale `deg` con `ConnectError` en `admision` | Fog o Cloud no están en marcha (típico tras recrear los nodos) | `./slocade_up.sh status` y `up` |
| El desborde falla y todo pasa a Cloud o a Qdeg | `ip_forward` del Gateway en 0 | Debe ser 1 (§4) |
| El nodo pierde el servicio y los ficheros copiados | GNS3 recreó el contenedor | `./slocade_up.sh up` |
| `ttft_medio_s` sale `null` | Aún no hay dos sondeos con peticiones atendidas entre medias | Es normal al principio |
| El TTFT medio bajo concurrencia | El estado de los sondeos es global y las ventanas de peticiones simultáneas se solapan | Sin analizar |

## 11. Pendiente

- Calibrar los umbrales de «libre» con un barrido de carga (1, 2, 4 y 8 pet/s con prompts mezclados) y comprobar la degradación por saturación.
- Decidir si el Gateway debe registrar una traza propia, además de lo que guarda el Edge.
- Decidir si se mantiene LiteLLM en la imagen del Gateway o se quita.
- Limitar el reenvío del Gateway a lo que hace falta (Fog → Cloud:8002) con reglas de reenvío, para recuperar el aislamiento del Edge a nivel de red (idea sin probar; no se ha comprobado que la imagen traiga las herramientas).
- Autenticación entre Edge y Gateway: hoy no hay ninguna (red de laboratorio).
- Streaming de las respuestas de Fog y Cloud (hoy el Gateway espera la respuesta completa).
