# Edge-AI: puesta en marcha del nodo (facade, RAG, router y auditoría)

[← README principal de SLOcade](../../README.md) · Nodos vecinos: [IoT-Client](../IoT-Client/README.md) · [Gateway-Adm](../Gateway-Adm/README.md)

El Edge-AI es la puerta de entrada de la cascada. Recibe peticiones `chat/completions` del IoT-Client en el puerto 8000 con formato OpenAI, las pasa por la máquina de estados de la tabla δ y devuelve la respuesta final. **Solo habla con el Gateway-Adm**: nunca llama a Fog ni a Cloud directamente.

<p align="center">
  <img src="../../img/edge-ai-estados.svg" alt="Máquina de estados del Edge-AI: Q0, Q2, Q3, Q1 en el Gateway-Adm, Q4, Q5, Qdeg, Q6 y Qacc" width="900">
</p>

<p align="center"><em>Máquina de estados de la cascada. Las líneas discontinuas son el reescalado de Q6 a Q5. Q2 y Q3 usan hoy sustitutos ligeros (§3).</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (18-12-2026): anfitrión Debian 13 con usuario `dsa`, GNS3 con nodos Docker, imagen `rocm/vllm-net:v1.3-tools` (Python 3.14 con `fastapi`, `httpx`, `uvicorn` y `numpy`; `faiss` se puede importar). El facade corre en CPU.

## Índice

1. [Ficheros de esta carpeta](#1-ficheros-de-esta-carpeta)
2. [Estado de verificación](#2-estado-de-verificación)
3. [Los estados y qué los implementa](#3-los-estados-y-qué-los-implementa)
4. [Red del nodo](#4-red-del-nodo)
5. [Arrancar el facade](#5-arrancar-el-facade)
6. [API, cabeceras y log](#6-api-cabeceras-y-log)
7. [Herramientas](#7-herramientas)
8. [Medir con GuideLLM](#8-medir-con-guidellm)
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
| `edge_facade.py` | Nodo Edge-AI (`/opt/slocade-edge/`) | FastAPI con la máquina de estados Q0 → Q2 → Q3 → (Qacc \| Q1 → Q6 → Qacc), la API y el log |
| `sec.py` | Nodo Edge-AI | Reglas SEC, Q0 (etiqueta determinista), lectura de cifras y respuesta extractiva |
| `rag.py` | Nodo Edge-AI | Q2: FAISS, embedder, reranker y `k=2` |
| `router.py` | Nodo Edge-AI | Q3: DistilBERT ajustado o, si no está, reglas |
| `audit.py` | Nodo Edge-AI | Q6: auditoría numérica y reescritura de la etiqueta |
| `edge_report.py` | Anfitrión (solo biblioteca estándar) | Informe del log: rutas, tiempos, tokens, Q6, Qdeg y contraste con `gold` |
| `compare_runs.py` | Anfitrión (solo biblioteca estándar) | Empareja una carga directa (p. ej. solo Cloud) con la misma carga por la cascada, prompt a prompt |

Comunes a todos los nodos, en `scripts/`: `slocade_up.sh` (arranca y comprueba la cascada desde el anfitrión) y `test_cascade.py` (prueba con Fog y Cloud simulados). Los ficheros `.py` del nodo pueden estar en una carpeta plana o en `scripts/<Nodo>/`: el lanzador y el test los buscan en ambos sitios.

## 2. Estado de verificación

| Pieza | Estado |
|---|---|
| Los 19 casos de `test_cascade.py` con Fog, Cloud y métricas simulados (rutas, Q6, reescalado, traza, `timing`, `usage`) | Verificado en un entorno de desarrollo con Python 3.13; dentro del nodo no se ha ejecutado |
| El facade arranca en el nodo y responde 200 desde el IoT-Client (`/health`) | Verificado |
| NOMINAL se responde en el Edge, WARNING va al Fog y CRITICAL al Cloud, con modelos reales | Verificado (`slocade_up.sh smoke`) |
| Desborde Fog → Cloud: 6 peticiones simultáneas dieron 2 en Fog y 4 `fog>cloud` | Verificado |
| Qdeg con Fog y Cloud caídos: 19 degradaciones con respuesta 200 y Q6 correcta | Verificado |
| GuideLLM contra el Edge en streaming (30 peticiones, 0 errores) | Verificado |
| El log guarda el `usage` real de cada modelo y los tiempos del Gateway | Verificado |
| `edge_report.py`: columnas «red + Gateway» y Q6 y el ritmo visto | Probado con un log sintético; falta una carga real |
| GuideLLM enviando `X-Force-Route` con `extras.headers` | Sintaxis comprobada contra el código de GuideLLM 0.9.0; falta una carga real |
| Q2 con MiniLM y reranker ms-marco reales | Pendiente: hoy corre el sustituto (hash y solapamiento) |
| Q3 con DistilBERT ajustado | Pendiente: hoy corre el sustituto por reglas; no hay datos de entrenamiento definidos |
| Reescalado de Q4 a Q5 por fallo de Q6 con modelos reales | Pendiente: solo con simuladores (0 fallos de Q6 en las cargas reales) |
| Degradación por saturación (no por caída) | Pendiente |
| Reglas SEC | Propuesta sin aprobar |

## 3. Los estados y qué los implementa

| Estado | Qué hace | Implementación | Hoy |
|---|---|---|---|
| **Q0** Ingesta | Valida la petición, lee las cifras `- ID métrica: valor` del último mensaje de usuario y calcula la etiqueta con las reglas SEC | `sec.py` | Real, con reglas propuestas |
| **Q2** RAG | Recupera pasajes de reglas (FAISS + `all-MiniLM-L6-v2`), reordena (`cross-encoder/ms-marco-MiniLM-L-6-v2`) y se queda con `k=2` | `rag.py` | Sustituto: embedding por hash y reranker por solapamiento; el índice sí es FAISS |
| **Q3** Router | Clasifica `simple`, `medium` o `high`: `simple` se responde en el Edge, el resto se escala | `router.py` | Sustituto por reglas: NOMINAL → simple, WARNING → medium, CRITICAL y COMPOUND → high |
| **Q1** Admisión | Decide Fog, Cloud o Qdeg según la carga | Gateway-Adm | Real |
| **Q4 / Q5 / Qdeg** | Generan la respuesta candidata | Gateway-Adm, Fog-vLLM y Cloud-vLLM | Real |
| **Q6** Auditoría | Comprueba las cifras de la respuesta y reescribe la etiqueta | `audit.py` | Real, con el límite de §13 |
| **Qacc** | Emite la respuesta (en streaming si se pidió) y escribe la traza | `edge_facade.py` | Real |

Detalles que conviene tener presentes:

- **Q0.** Si el mensaje no trae lecturas, no hay etiqueta ni auditoría, y un `simple` se sube a `medium` porque el Edge solo sabe responder telemetría con lecturas.
- **Q3 y la etiqueta.** Con el sustituto, la ruta es una función de la etiqueta de Q0. El offload ratio medido refleja por tanto la mezcla de etiquetas del dataset, no una decisión aprendida.
- **Q6.** Todo número decimal citado debe ser exactamente una lectura de Q0 o un umbral de las reglas. Los enteros se ignoran. La etiqueta `SEVERITY` no hace fallar la auditoría: se reescribe con la de Q0 y se anota `label_corrected`. Exigir que cite al menos una lectura está desactivado por defecto (`AUDIT_REQUIRE_CITATION=0`), porque con el prompt actual Qwen no citó ninguna cifra en la medida contra Cloud directo (0 de 30 respuestas) y exigirlo mandaría todo a Qdeg.
- **Reescalado.** Si Q6 falla sobre una respuesta de Q4 y la ruta no estaba forzada, el Edge llama otra vez al Gateway con `force: cloud` y vuelve a auditar. Si falla de nuevo, o el Gateway no responde, emite una respuesta extractiva local (ruta `edge-seguro`).
- **Streaming.** Q6 necesita la respuesta completa, así que con `stream: true` el Edge audita primero y emite en streaming después. Por eso el TTFT que mide GuideLLM contra el Edge es la latencia de toda la cascada.

## 4. Red del nodo

| Interfaz | Dirección | Enlace |
|---|---|---|
| `eth0` | `167.155.17.2/24` | FRR-1 (`167.155.17.1`) |
| `eth1` | `167.155.47.2/24` | Gateway-Adm (`167.155.47.1`) |

Ruta por defecto por `167.155.47.1` y ruta a `167.155.7.0/24` por `167.155.17.1`.

**Reenvío IP.** En el diseño de la cadena, el Edge no debe reenviar tráfico (`net.ipv4.ip_forward = 0`), para que IoT-Client no llegue a Fog ni a Cloud saltándose la admisión. (El propio Edge sí podría llegar a Fog y Cloud por el Gateway, que reenvía IP para el desborde; ver el [Gateway-Adm](../Gateway-Adm/README.md), §4.) Hoy el valor `0` se aplica solo en caliente:

```bash
docker exec GNS3.Edge-AI.<PROJ-UUID> sysctl -w net.ipv4.ip_forward=0
docker exec GNS3.Edge-AI.<PROJ-UUID> cat /proc/sys/net/ipv4/ip_forward      # 0
```

El fichero `interfaces` del nodo todavía contiene `up sysctl -w net.ipv4.ip_forward=1`, así que **al recrear el nodo vuelve a 1** y hay que repetir la orden. Dejarlo persistente está pendiente. Con el valor en `0` se comprobó que, desde el IoT-Client, el `traceroute` se detiene en el primer salto y `curl` a Fog (`:8001`) y Cloud (`:8002`) devuelve `000` con los vLLM activos.

Los nodos de la cadena no tienen Internet: modelos y dependencias deben venir ya en la imagen o en los volúmenes.

## 5. Arrancar el facade

Desde el anfitrión, con los seis nodos arrancados en GNS3:

```bash
cd <carpeta con slocade_up.sh y los .py>
./slocade_up.sh up        # arranca lo que falte: vLLM de Cloud y Fog, LiteLLM, Gateway y Edge
./slocade_up.sh status    # debe dar 200 en los cinco servicios y alcanzables y libres en /admission
./slocade_up.sh smoke     # NOMINAL → edge, WARNING → fog, CRITICAL → cloud
```

`up` es idempotente y **no recarga** lo que ya responde. Tras cambiar código, usa:

```bash
./slocade_up.sh restart   # reinicia solo Gateway y Edge; los vLLM y LiteLLM siguen cargados
```

Lo que hace `up` con el Edge, por si necesitas arrancarlo a mano: copia `edge_facade.py`, `sec.py`, `audit.py`, `rag.py` y `router.py` a `/opt/slocade-edge/` y lanza

```bash
cd /opt/slocade-edge && GATEWAY_URL=http://167.155.47.1:8003 LOG_PATH=/tmp/edge.jsonl \
  RAG_EMBEDDER=hash RAG_RERANKER=overlap HF_HUB_OFFLINE=1 \
  nohup python3 -m uvicorn edge_facade:app --host 0.0.0.0 --port 8000 > /tmp/edge.log 2>&1 &
```

Variables de entorno:

| Variable | Defecto | Para qué |
|---|---|---|
| `GATEWAY_URL` | `http://167.155.47.1:8003` | Dirección del Gateway-Adm |
| `GATEWAY_TIMEOUT` | `120` s | Tiempo máximo de una llamada al Gateway |
| `LOG_PATH` | `/var/log/slocade/edge.jsonl` | Log por petición; `slocade_up.sh` lo fija en `/tmp/edge.jsonl` |
| `SEC_RULES` | `/etc/slocade/iot_sec_rules.json` | Reglas SEC; si no existe, las de la propuesta |
| `EDGE_MODEL_ID` | `Qwen/Qwen2.5-Coder-7B-Instruct` | Id que devuelve `/v1/models`, para que GuideLLM lo detecte |
| `AUDIT_REQUIRE_CITATION` | `0` | `1` exige citar al menos una lectura |
| `RAG_EMBEDDER` / `RAG_RERANKER` | `minilm` / `ce` | `hash` y `overlap` activan los sustitutos |
| `EMBED_MODEL` / `RERANK_MODEL` | MiniLM y ms-marco | Id de Hugging Face o ruta local |
| `CORPUS_PATH` | pasajes de las reglas SEC | JSONL con `{"id", "text"}` |
| `ROUTER_MODEL` | sin definir | Ruta de un DistilBERT ajustado; sin él, reglas |

Comprobación del arranque: `curl -s http://167.155.17.2:8000/healthz` desde el IoT-Client indica qué implementación de embedder, reranker, índice y router está activa y de dónde vienen las reglas. En el laboratorio daba `hash`, `overlap`, `faiss`, `reglas-sustituto` y `defaults-propuesta`.

## 6. API, cabeceras y log

| Ruta | Para qué |
|---|---|
| `POST /v1/chat/completions` | Entrada de la cascada; admite `stream: true` |
| `GET /v1/models` | Devuelve `EDGE_MODEL_ID` |
| `GET /health`, `GET /healthz` | Estado; `/healthz` añade las implementaciones activas |

- **Respuesta.** Lleva las cabeceras `x-slocade-route` (`edge`, `fog`, `cloud`, `fog>cloud`, `deg` o `edge-seguro`) y `x-slocade-label` (la etiqueta de Q0). **No lleva campo `usage`**: el Edge no sabe cuántos tokens consumió el modelo.
- **`X-Force-Route: edge | fog | cloud`.** Cabecera de petición para medir una rama aislada: salta la decisión y desactiva el reescalado de Q6. GuideLLM la envía con `extras.headers.X-Force-Route=fog` dentro de `--backend` (§11).
- **Log.** Una línea JSON por petición en `LOG_PATH`. Abajo va abreviada (`…` omite campos, por eso no es JSON válido); la línea completa está en el [§12, ejemplo 5](#12-ejemplos-de-json):

```text
{"ts": 1797611064.07, "prompt_sha256": "4834…", "label_q0": "CRITICAL", "complexity": "high",
 "route": "deg", "stream": false, "latency_ms": 12.47, "router_impl": "reglas-sustituto",
 "rag_impl": {"embedder": "hash", "reranker": "overlap", "index": "faiss"},
 "audit_ok": true, "label_corrected": false,
 "trace": [{"state": "Q0", …}, {"state": "Q2", …}, {"state": "Q3", …},
           {"state": "Q1", "path": ["Q1", "Qdeg"], "upstream": "deg", "admision": {…},
            "timing": {"probe_ms": 6.04, "gen_ms": 0.01}, "usage": null},
           {"state": "Q6", …}, {"state": "Qacc", …}]}
```

Ese ejemplo es una petición real con Fog y Cloud caídos. El cruce con GuideLLM se hace por `prompt_sha256` (hash del texto del prompt), porque GuideLLM no envía un identificador de petición. En Q1, `usage` trae `model`, `prompt_tokens` y `completion_tokens` tal como los contó el modelo que respondió.

El log queda dentro del contenedor (`/tmp/edge.jsonl`) y **se pierde si GNS3 recrea el nodo**. Cópialo tras cada carga:

```bash
docker cp GNS3.Edge-AI.<PROJ-UUID>:/tmp/edge.jsonl /home/dsa/cascade_poc/logs/edge4.jsonl
```

## 7. Herramientas

| Herramienta | Dónde | Para qué | Estado |
|---|---|---|---|
| FAISS (`IndexFlatIP`) | Edge, Q2 | Índice de pasajes | Verificado, con embedding por hash |
| `all-MiniLM-L6-v2`, `ms-marco-MiniLM-L-6-v2` | Edge, Q2 | Embedding y reranker reales | Sin probar: faltan `sentence-transformers` en el nodo y el modelo en la caché montada |
| `distilbert-base-uncased` | Edge, Q3 | Router ajustado | Sin probar: el modelo sin ajustar no clasifica nada y no hay datos de entrenamiento |
| FastAPI, `httpx`, `uvicorn` | Edge | Facade y cliente HTTP hacia el Gateway | Verificado |
| [GuideLLM](../IoT-Client/README.md) 0.9.0 | IoT-Client | Genera la carga contra el Edge | Verificado (§8) |
| [LiteLLM](../Fog-vLLM/README.md) 1.108.32 | **No corre en el Edge** | El desborde Fog → Cloud va en el Fog; el Edge solo conoce al Gateway | Verificado |

## 8. Medir con GuideLLM

1. Vacía el log del Edge y comprueba que la cascada está completa:

```bash
docker exec GNS3.Edge-AI.<PROJ-UUID> sh -c ': > /tmp/edge.jsonl'
./slocade_up.sh status
```

2. Lanza la carga desde el IoT-Client (cambia el nombre del JSON de salida en cada medida):

```bash
docker exec -it GNS3.IoT-Client.<PROJ-UUID> bash
guidellm run \
  --backend kind=openai_http,target=http://167.155.17.2:8000,max_tokens=48 \
  --profile kind=constant,rate=0.5 \
  --constraint kind=max_duration,seconds=60 \
  --data kind=json_file,path=/home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl \
  --data-column-mapper '{"kind":"generative_column_mapper","column_mappings":{"text_column":"prompt"}}' \
  --output kind=json,path=/home/dsa/cascade_poc/logs/iot/edge4.json
exit
```

3. En el anfitrión, copia el log y analiza:

```bash
docker cp GNS3.Edge-AI.<PROJ-UUID>:/tmp/edge.jsonl /home/dsa/cascade_poc/logs/edge4.jsonl
python3 edge_report.py /home/dsa/cascade_poc/logs/edge4.jsonl \
  --prompts /home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl
python3 compare_runs.py /home/dsa/cascade_poc/logs/iot/prueba2.json /home/dsa/cascade_poc/logs/iot/edge4.json \
  --edge-log /home/dsa/cascade_poc/logs/edge4.jsonl
python3 ../IoT-Client/score_run.py /home/dsa/cascade_poc/logs/iot/edge4.json \
  --prompts /home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl
```

`prueba2.json` es la carga contra Cloud-vLLM directamente (ver el [IoT-Client](../IoT-Client/README.md), §10). Para una prueba de estrés del desborde, sin GuideLLM: `./slocade_up.sh burst 6`.

Cómo leer los resultados de GuideLLM contra la cascada:

- **TTFT y latencia son casi lo mismo** (1,03 s y 1,0 s de media), y la latencia entre tokens vale 0: el Edge emite todo tras auditar. No se pueden interpretar como en un vLLM directo.
- **La mediana engaña.** La distribución tiene dos grupos: unas respuestas casi instantáneas (Edge) y otras de 1 a 3 s (Fog y Cloud). Mira la latencia por ruta (`edge_report.py` y `compare_runs.py`).
- **Las tablas de tokens de GuideLLM no valen.** Como el Edge no devuelve `usage`, *Input Tokens* sale 0 y los tokens de salida coinciden con las palabras. Los tokens reales están en el log (`edge_report.py` los resume).
- **Una petición de más en el log.** El Edge registró 31 y GuideLLM contó 30: la petición del segundo 60 se corta en el cliente y el Edge la procesa igualmente. `compare_runs.py` solo empareja las que GuideLLM completó.

## 9. Qué se ha medido

Carga de 60 s a 0,5 pet/s con los prompts de IoT (31 peticiones en el Edge), dos tandas con el mismo resultado de reparto.

| Ruta | Peticiones | Mediana (Edge) | Notas |
|---|---|---|---|
| `edge` | 14 (45,2 %) | 0,7 ms | NOMINAL, sin LLM |
| `fog` | 9 (29,0 %) | 1,53 y 1,61 s | WARNING |
| `cloud` | 8 (25,8 %) | 2,36 y 2,49 s | COMPOUND |

- **Offload ratio** 54,8 %. Refleja la mezcla de etiquetas del dataset, porque el router es el sustituto por reglas.
- **Q6:** 17 peticiones auditadas, 0 fallos. La etiqueta del modelo se corrigió en 7 de 17 (primera tanda) y en 6 de 17 (segunda): en la segunda, 6 de 8 en Cloud y 0 de 9 en Fog. El log solo guarda un sí/no, así que no distingue «etiqueta distinta» de «sin línea `SEVERITY`». La respuesta final lleva siempre la etiqueta de Q0, de modo que «etiqueta correcta» sale 100 % por construcción.
- **Q0 coincide con `gold` en 31/31**, pero las reglas son las mismas en ambos lados: no es evidencia de nada.
- **Casos graves:** 8, ninguno resuelto en el Edge. Con ese tamaño solo se puede afirmar que la tasa de fallo es, como mucho, el 37,5 % (regla de tres).
- **Sin desbordes ni Qdeg** a 0,5 pet/s: la carga es demasiado baja. El desborde sí se vio con `burst 6` (2 en Fog, 4 `fog>cloud`).
- **Qdeg real**, con Fog y Cloud apagados: 19 degradaciones, mediana de 12,5 ms (0,8 ms en el Edge y 6,1 ms de sondeo), con Q6 aprobada en todas.
- **Tokens reales** de una ráfaga: Fog (Phi) 203 de prompt y 33 a 39 de salida; Cloud (Qwen) 178 de prompt y 17 a 27 de salida.
- **Sin concluir:** el Cloud dentro de la cascada (mediana 2,4 s) frente al Cloud directo (1,09 s) no se puede comparar así, porque las cargas difieren (los COMPOUND generan respuestas más largas, hay contexto inyectado, comparten iGPU con el Fog y hay dos sondeos). Para eso está `compare_runs.py`; su resultado aún no se ha obtenido.

## 10. Modelos: encoders y decoders

El Edge **no tiene decoder**: no genera texto con un LLM. Sus tres modelos son *encoders* pequeños que corren en CPU: uno para recuperar pasajes (Q2), otro para reordenarlos (Q2) y otro para clasificar la complejidad (Q3). Los decoders (Phi-3.5 y Qwen2.5-Coder) están en el [Fog-vLLM](../Fog-vLLM/README.md) y el [Cloud-vLLM](../Cloud-vLLM/README.md); el Edge nunca los llama directamente.

| Estado | Rol | Modelo | Tipo | Tamaño | Licencia | Hoy en el laboratorio |
|---|---|---|---|---|---|---|
| Q2 recuperación | Convierte la consulta y los pasajes en vectores; la búsqueda la hace FAISS | `sentence-transformers/all-MiniLM-L6-v2` | Encoder (bi-encoder): una frase entra y sale un vector de 384 dimensiones; trunca a 256 tokens | 22,7 M de parámetros (≈ 90,9 MB) | Apache-2.0 | **No corre.** `RAG_EMBEDDER=hash`: sustituto por palabras, sin modelo. El índice FAISS sí es real |
| Q2 reordenación | Puntúa cada par (consulta, pasaje) y se queda con los `k = 2` mejores | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Encoder (cross-encoder): MiniLM de 6 capas, 384 ocultas, 12 cabezas y una sola salida (la puntuación); entrenado con MS MARCO | ≈ 90,9 MB | Apache-2.0 | **No corre.** `RAG_RERANKER=overlap`: solapamiento de palabras |
| Q3 router | Clasifica la petición en `simple`, `medium` o `high` | `distilbert-base-uncased`, **ajustado** (fine-tuning) para esas tres etiquetas | Encoder (clasificador): 6 capas, de 66 a 67 M de parámetros | ≈ 66 M | Apache-2.0 | **No corre.** No hay datos de entrenamiento ni modelo ajustado; `ROUTER_MODEL` vacío → reglas (`NOMINAL`→simple, `WARNING`→medium, `CRITICAL` y compuesta→high) |
| Q0, Q6 | Etiqueta por reglas y auditoría de cifras | Ninguno | Código determinista (`sec.py`, `audit.py`) | — | — | Real |

- **Sin ajustar, DistilBERT no sirve como router**: su cabeza de clasificación partiría con pesos aleatorios. Por eso el código exige un modelo ya ajustado en `ROUTER_MODEL` y, si no lo hay, usa las reglas.
- **Cómo se encadenan Q2 y Q3.** La consulta de Q2 no es el prompt entero, sino la etiqueta de Q0 y los nombres de las magnitudes en alerta (por ejemplo `WARNING limits thresholds vibration`): las cifras no entran. FAISS devuelve candidatos, el cross-encoder los reordena y los 2 mejores viajan al Gateway como contexto.
- **El estado real se ve en `/healthz`** (§12): `rag.embedder`, `rag.reranker` y `router.impl` dicen qué corre de verdad. Si ves `hash`, `overlap` o `reglas-sustituto`, no estás midiendo los modelos.
- **Para activarlos** hay que instalar `sentence-transformers` y `transformers` en el nodo (hoy la imagen no los trae) y tener los modelos en la caché de solo lectura. Ninguno de los tres se ha descargado ni cargado en este laboratorio: **(no verificado)**. `BAAI/bge-reranker-base` está en la caché pero este flujo no lo usa.
- **Respuesta de la ruta `edge`**: una plantilla de dos líneas (`SEVERITY` y `REASON`) con las cifras y los umbrales de Q0. No pasa por ningún modelo de lenguaje, por eso tarda menos de 1 ms.

Fuentes de las fichas: [ficha de all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) y [Superlinked](https://superlinked.com/glossary/what-is-all-minilm-l6-v2); [ficha de ms-marco-MiniLM-L-6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2); [PromptLayer](https://www.promptlayer.com/models/distilbert-base-uncased) y [Keras](https://huggingface.co/keras/distil_bert_base_en).

### Los decoders a los que llega la cascada

| Ruta | Decoder | Parámetros | Contexto del modelo / servido | Guía |
|---|---|---|---|---|
| Q4 (Fog) | `Phi-3.5-mini-instruct` | 3,8 B, decoder denso | 128 K / 4096 | [Fog-vLLM, §10](../Fog-vLLM/README.md#10-modelos-encoders-y-decoders) |
| Q5 (Cloud) | `Qwen2.5-Coder-7B-Instruct` | 7,61 B | 131 072 / 4096 | [Cloud-vLLM, §8](../Cloud-vLLM/README.md#8-modelos-encoders-y-decoders) |

## 11. Métricas: latencia, TTFT, peticiones por segundo, accuracy y red

Las definiciones comunes (TTFT, latencia, ITL, goodput, accuracy offline) están en el [IoT-Client, §12](../IoT-Client/README.md#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red). Aquí está lo que mide el Edge y cómo leerlo.

### Qué se mide y dónde

| Métrica | De dónde sale | Estado |
|---|---|---|
| Latencia por petición, vista por el Edge (`latency_ms`) | Log del Edge; es el último `t_ms` de la traza | Verificado |
| Tiempo por estado (Q0, Q2, Q3) | `trace[].t_ms`. **Es acumulado desde la entrada de la petición**: el tiempo de un estado es su `t_ms` menos el del estado anterior | Verificado (se comprobó en el código y en una línea real) |
| Reparto por ruta y *offload ratio* | `edge_report.py` | Verificado |
| Desglose de Q1: sondeo, generación y «red + Gateway» | `edge_report.py`. «Red + Gateway» es lo que queda de la llamada Edge → Gateway al restar `probe_ms` y `gen_ms`: red local, JSON y trabajo propio del Gateway | Implementado y probado con un log sintético; en un caso real aislado salió ≈ 5,5 ms. **Falta una carga real** |
| Duración de Q6 (auditoría) | `edge_report.py` (diferencia entre Q6 y el Q1 anterior) | Igual: probado solo con un log sintético |
| Ritmo visto (peticiones por segundo) | `edge_report.py`: peticiones entre la primera y la última del log. Es la carga ofrecida, **no la capacidad** | Igual: probado solo con un log sintético |
| Tokens reales de Fog y Cloud (`usage`) | Q1 del log; `edge_report.py` da mediana, p95 y total por ruta | Verificado en una ráfaga |
| Tokens por segundo del modelo | Se calcularía como `completion_tokens / (gen_ms / 1000)` con el log | No calculado |
| TTFT, latencia e ITL vistos por el cliente | GuideLLM en el IoT-Client | Verificado. TTFT ≈ latencia e ITL = 0 (ver abajo) |
| Accuracy | Ver «Accuracy offline» | Parcial |

### TTFT, latencia y peticiones por segundo contra la cascada

- **TTFT ≈ latencia.** Q6 necesita la respuesta completa para auditarla, así que el Edge empieza a emitir cuando ya tiene todo. Medido: TTFT medio ≈ 1028 ms frente a latencia media 1,0 s, e ITL = 0. Para un TTFT «de verdad» hay que medir el vLLM directamente (Fog o Cloud).
- **La mediana engaña** (dos grupos de latencia: ruta `edge` de ~1 ms y Fog o Cloud de 1 a 3 s). Mira siempre la latencia por ruta.
- **Carga ofrecida frente a capacidad.** `--profile kind=constant,rate=0.5` fija las peticiones por segundo que *entran*; no mide cuántas aguanta el sistema. Para eso hacen falta barridos (1, 2, 4 y 8 pet/s) o los perfiles `sweep` y `throughput` de GuideLLM, que **no se han probado**. Con `./slocade_up.sh burst 6` se vio el desborde (2 en Fog y 4 `fog>cloud`), pero es una ráfaga, no un barrido.

### Accuracy offline (benchmarking sobre datasets fijos)

«Offline» aquí significa que la carga se ejecuta primero, las respuestas se guardan, y después se puntúan contra `gold`. Para la cascada hay una trampa: **la etiqueta final siempre es la de Q0**, así que «etiqueta correcta» da 100 % por construcción. Lo que sí informa:

| Qué | Cómo se obtiene | Resultado hasta ahora |
|---|---|---|
| El LLM acertó la etiqueta | `label_corrected` por ruta en el log: `true` si Q6 tuvo que reescribirla o faltaba | 6 de 8 corregidas en Cloud y 0 de 9 en Fog (segunda tanda). No distingue «etiqueta distinta» de «sin línea `SEVERITY`» |
| Cifras inventadas | `audit_ok` y razones de Q6 | 17 auditadas, 0 fallos |
| Casos graves que llegan al Edge | Etiqueta de Q0 frente a la ruta | 8 graves, ninguno en el Edge (cota 37,5 % por regla de tres) |
| Formato y fidelidad numérica de la respuesta final | `score_run.py` sobre el JSON de GuideLLM | La etiqueta sale siempre de Q0, así que no es una prueba del LLM |
| Línea base | Cloud directo (`prueba2.json`): etiqueta 14/30, formato 18/30, FNR 7/7 | Referencia que la cascada debe mejorar |

**No implementado (propuestas):**

- **Recall@k de Q2.** El pasaje correcto de una lectura en alerta se conoce por construcción (`sec-<magnitud>`), así que se puede calcular con el `Q2.ids` del log y las lecturas del dataset. Ojo: con más de 2 magnitudes en alerta, el recall máximo con `k = 2` es menor que 1.
- **Exactitud del router (Q3).** Con el sustituto por reglas sería circular. Hace falta una etiqueta de complejidad independiente, que los datasets no traen.
- **Falsos aceptados de Q6:** respuestas con cifras correctas y sentido equivocado (ya ocurrió una vez, ver §13).

### Rendimiento y red

| Qué | Cómo | Estado |
|---|---|---|
| Coste de la llamada Edge → Gateway | Columna «red + Gateway» de `edge_report.py` | Ver arriba |
| Coste del sondeo `/metrics` | `timing.probe_ms` del log: 11 a 13 ms en reposo y 31 a 61 ms bajo ráfaga | Verificado |
| Red entre IoT-Client y Edge | Latencia del cliente (GuideLLM) menos `latency_ms` del Edge, emparejando por prompt. `compare_runs.py` ya cruza por hash del prompt para agrupar por ruta, pero **no calcula esa resta** | No implementado |
| RTT del enlace | Desde el IoT: `ping -c 20 167.155.17.2` | **(no verificado)** |
| Tiempo HTTP de una petición vacía | Desde el IoT: `curl -s -o /dev/null -w '%{time_connect} %{time_starttransfer} %{time_total}\n' http://167.155.17.2:8000/health` | **(no verificado)** |
| Efecto de un enlace lento | `tc qdisc add dev eth1 root netem delay 20ms` en el Edge (necesita `tc` y permisos de red) | **(no verificado)** |
| CPU y memoria del Edge | `docker stats GNS3.Edge-AI.<PROJ-UUID>` en el anfitrión | **(no verificado)** |

### Línea base de solo Fog o solo Cloud a través del Edge

El IoT-Client no llega a Fog ni a Cloud, pero la cabecera `X-Force-Route` fuerza la ruta en el Edge. GuideLLM 0.9.0 la envía con `extras.headers` dentro de `--backend`:

```bash
docker exec -it GNS3.IoT-Client.<PROJ-UUID> bash
guidellm run \
  --backend kind=openai_http,target=http://167.155.17.2:8000,max_tokens=48,extras.headers.X-Force-Route=fog \
  --profile kind=constant,rate=0.5 \
  --constraint kind=max_duration,seconds=60 \
  --data kind=json_file,path=/home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl \
  --data-column-mapper '{"kind":"generative_column_mapper","column_mappings":{"text_column":"prompt"}}' \
  --output kind=json,path=/home/dsa/cascade_poc/logs/iot/solo-fog.json
exit
```

Cambia `fog` por `cloud` o `edge` y el nombre del JSON de salida para las otras líneas base. Se comprobó que el analizador de argumentos de GuideLLM convierte esa cadena en `extras: {headers: {X-Force-Route: fog}}` y que el código de la 0.9.0 mezcla `extras` en cada petición; **no se ha ejecutado todavía una carga real con esta opción**. Ten en cuenta que esa línea base incluye el coste del Edge, de Q6 y del Gateway, y que con `fog` forzado no hay reescalado a Cloud.

Procedimiento completo de una medición (vaciar el log, lanzar la carga, copiar el log y analizar): §8.

## 12. Ejemplos de JSON

Qué recibe y qué escribe el Edge. Los ejemplos de respuesta, Gateway y log salen de ejecutar la cascada completa con **modelos simulados** (`test_cascade.py`): la estructura es la real, pero los tiempos, el texto del modelo (`mock-model`) y los tokens no son medidas del laboratorio. Los ejemplos del IoT-Client (prompts, reglas y resultado de GuideLLM) están en su [§13](../IoT-Client/README.md#13-ejemplos-de-json).

### 1. Petición que llega al Edge (la envía GuideLLM)

`POST http://167.155.17.2:8000/v1/chat/completions`. Estructura según el código de GuideLLM 0.9.0; el texto es el prompt real de IoT (vibración en WARNING). `content` va en partes de texto. Con `stream: true`, el Edge responde en SSE.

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

Cabeceras opcionales: `X-Force-Route: edge | fog | cloud`. Solo se probó con los modelos simulados (y falta una carga real con GuideLLM, ver §11).

### 2. Respuesta del Edge (sin streaming)

```json
{
  "id": "chatcmpl-edge-a82815b40726",
  "object": "chat.completion",
  "created": 1797614909,
  "model": "m",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "SEVERITY: WARNING\nREASON: fog saw vibration 3.00 mm/s."
      },
      "finish_reason": "stop"
    }
  ]
}
```

Cabeceras de la respuesta: `x-slocade-route: fog` y `x-slocade-label: WARNING`. **No lleva `usage`**: el Edge no genera tokens y no los inventa. Con `stream: true` la respuesta son líneas SSE, una por palabra, que acaban en `data: [DONE]`:

```text
data: {"id": "chatcmpl-edge-a82815b40726", "object": "chat.completion.chunk", "created": 1797614774, "model": "Qwen/Qwen2.5-Coder-7B-Instruct", "choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}, "finish_reason": null}]}
data: {"id": "chatcmpl-edge-a82815b40726", "object": "chat.completion.chunk", "created": 1797614774, "model": "Qwen/Qwen2.5-Coder-7B-Instruct", "choices": [{"index": 0, "delta": {"content": "SEVERITY: "}, "finish_reason": null}]}
data: [DONE]
```

### 3. Llamada del Edge al Gateway (`POST /v1/cascade`)

`context` son los 2 pasajes que dejó Q2 (aquí, los del corpus por defecto), y `tape` es la «cinta» de Q0: lecturas, etiqueta y la evidencia de la regla que se incumple.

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
            "text": "Industrial plant monitoring. Latest sensor readings (2024-01-15 16:55:00):\n- CNC-04 vibration: 3.10 mm/s\n- FURN-02 temperature: 64.3 celsius\n- HYD-07 pressure: 8.54 bar\n- PAINT-01 humidity: 33.5 percent\nReply in exactly two lines, with no markdown:\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\nREASON: <one sentence of at most 20 words quoting the key readings>"
          }
        ]
      }
    ],
    "max_completion_tokens": 48
  },
  "complexity": "medium",
  "context": [
    "vibration limits: warning above 2.8 mm/s, critical above 4.5 mm/s.",
    "Severity levels are NOMINAL, WARNING, CRITICAL and COMPOUND_CRITICAL_FAULT."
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

### 4. Respuesta del Gateway

Ruta normal (`fog`), desborde por LiteLLM (`fog>cloud`) y degradación (`deg`):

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

Con el desborde cambian `upstream` (`"fog>cloud"`) y `path` (`["Q1", "Q4", "Q5"]`). Con Fog y Cloud caídos:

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

`usage` es `null` en `deg` porque no hubo ningún modelo. Para el formato de `admission` ver el [Gateway-Adm, §12](../Gateway-Adm/README.md#12-ejemplos-de-json).

### 5. Una línea del log del Edge (`edge.jsonl`)

Una línea por petición. `t_ms` es acumulado. Aquí, la ruta `fog` con Q6 aprobada. En una línea de `edge` solo hay Q0, Q2, Q3 y Qacc, y en una `deg` el Q1 trae `"upstream": "deg"`.

```json
{
  "ts": 1797614909.629008,
  "prompt_sha256": "6f90d961024acc1d8bd69e12ac1897d3341aee0cd6fc99855cf208ae73fdba6d",
  "label_q0": "WARNING",
  "complexity": "medium",
  "route": "fog",
  "stream": false,
  "latency_ms": 140.94,
  "router_impl": "reglas-sustituto",
  "rag_impl": {
    "embedder": "hash",
    "reranker": "overlap",
    "index": "faiss"
  },
  "audit_ok": true,
  "label_corrected": true,
  "trace": [
    {"state": "Q0", "t_ms": 0.09, "label": "WARNING", "lecturas": true},
    {"state": "Q2", "t_ms": 0.71, "ids": ["sec-vibration", "sec-pressure"], "scores": [0.25, 0.1818]},
    {"state": "Q3", "t_ms": 0.91, "cls": "medium", "impl": "reglas-sustituto"},
    {
      "state": "Q1",
      "t_ms": 138.48,
      "path": [
        "Q1",
        "Q4"
      ],
      "upstream": "fog",
      "admision": {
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
        "probe_ms": 68.04,
        "gen_ms": 27.05
      },
      "usage": {
        "model": "mock-model",
        "prompt_tokens": 120,
        "completion_tokens": 17
      }
    },
    {"state": "Q6", "t_ms": 140.93, "ok": true, "razones": [], "citadas": 1, "etiqueta_corregida": true, "aplica": true},
    {"state": "Qacc", "t_ms": 140.94, "ruta": "fog"}
  ]
}
```

### 6. `GET /healthz`

```json
{
  "ok": true,
  "gateway": "http://127.0.0.1:9300",
  "rules": "defaults-propuesta",
  "rag": {
    "embedder": "hash",
    "reranker": "overlap",
    "index": "faiss",
    "corpus": "reglas-SEC-por-defecto",
    "notes": []
  },
  "router": {
    "impl": "reglas-sustituto",
    "notes": []
  }
}
```

### 7. Reglas SEC (`SEC_RULES`) y corpus de Q2 (`CORPUS_PATH`)

El Edge lee de `SEC_RULES` solo las claves `rules` y `compound`. El fichero que genera `build_iot_prompts.py` (`iot_sec_rules.json`) es una **propuesta sin aprobar** y trae además `seed`, `inject` y `estado`:

```json
{
  "rules": {
    "vibration": {
      "warn": 2.8,
      "crit": 4.5
    },
    "temperature": {
      "warn": 77.7,
      "crit": 82.2
    },
    "pressure": {
      "warn": 9.19,
      "crit": 9.85
    },
    "humidity": {
      "warn": 54.1,
      "crit": 59.3
    }
  },
  "compound": {
    "temperature_gt": 78.0,
    "vibration_gt": 2.5
  }
}
```

(Se omite el campo `origen` de cada regla, que solo documenta de dónde sale el umbral.) El corpus de Q2, si se define `CORPUS_PATH`, es un JSONL con una línea `{"id": ..., "text": ...}` por pasaje. El corpus por defecto (`default_passages()`) son estos 6:

```jsonl
{"id": "sec-vibration", "text": "vibration limits: warning above 2.8 mm/s, critical above 4.5 mm/s."}
{"id": "sec-temperature", "text": "temperature limits: warning above 77.7 celsius, critical above 82.2 celsius."}
{"id": "sec-pressure", "text": "pressure limits: warning above 9.19 bar, critical above 9.85 bar."}
{"id": "sec-humidity", "text": "humidity limits: warning above 54.1 percent, critical above 59.3 percent."}
{"id": "sec-compound", "text": "Compound critical fault: temperature above 78.0 celsius together with vibration above 2.5 mm/s."}
{"id": "sec-format", "text": "Severity levels are NOMINAL, WARNING, CRITICAL and COMPOUND_CRITICAL_FAULT."}
```

## 13. Problemas conocidos

| Síntoma | Causa | Qué hacer |
|---|---|---|
| Todas las rutas salen `deg` y la latencia es de ~12 ms | Los vLLM no están en marcha (el nodo se recreó y se perdieron los procesos) | `./slocade_up.sh status` y después `up`; no midas hasta que `smoke` dé `fog` y `cloud` |
| `up` dice «Edge ya activo» y el código nuevo no se nota | `up` salta lo que ya responde | `./slocade_up.sh restart` |
| Tras recrear el nodo, IoT-Client vuelve a alcanzar Fog y Cloud | `ip_forward` vuelve a 1 desde el fichero `interfaces` | Repetir `sysctl -w net.ipv4.ip_forward=0` |
| Se pierde el log del Edge | Está en `/tmp` del contenedor | `docker cp` tras cada carga |
| Q6 aprueba una frase equivocada con cifras correctas | Q6 comprueba cifras, no el sentido: «at the warning threshold of 3.0 mm/s» pasó porque 3,0 era la lectura | Pendiente (§14) |
| Respuestas con espacio inicial o final | El texto del modelo no se normaliza | Cosmético; pendiente |
| La misma entrada da redacciones distintas | El muestreo de los modelos no es determinista | No concluir con una sola muestra |
| GuideLLM avisa de «cuello de botella en la generación de datos» | Las peticiones duran ~10 ms (todo en el Edge o en Qdeg) | Desaparece con la cascada completa |

## 14. Pendiente

- Probar MiniLM, ms-marco y DistilBERT reales en el Edge (instalar `sentence-transformers` y `transformers`, montar la caché en solo lectura) y definir los datos de entrenamiento del router.
- Aprobar las reglas SEC y decidir si Q6 debe exigir cita de lecturas y comprobar el sentido de la frase.
- Dejar `ip_forward = 0` persistente en el Edge y mover el log a un volumen de escritura.
- Carga con prompts mezclados (`shuffle`) y barrido de 1, 2, 4 y 8 pet/s para ejercitar el desborde y Qdeg por saturación.
- Obtener el resultado de `compare_runs.py` frente a `prueba2.json`.
- Registrar en el log la etiqueta que dijo el modelo, y no solo si se corrigió.
- Probar el reescalado de Q4 a Q5 con modelos reales y el streaming entre Edge y Gateway (hoy la llamada al Gateway no es en streaming).
