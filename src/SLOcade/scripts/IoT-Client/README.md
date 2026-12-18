# IoT-Client: puesta en marcha del nodo (GuideLLM y datasets)

[← README principal de SLOcade](../../README.md)

El IoT-Client genera la carga del PoC con **GuideLLM** contra un destino compatible con la API de OpenAI y recibe las respuestas finales. No es un estado del autómata de la cascada. El destino de la cascada es el facade del Edge-AI (`http://167.155.17.2:8000`). Contra Cloud-vLLM directo solo se midió la línea base (§10), y con la cadena aplicada (Edge sin reenvío IP) este nodo ya no alcanza el Cloud.

<p align="center">
  <img src="../../img/iot-client-flujo.svg" alt="Flujo del IoT-Client: preparación de datasets y prompts en el anfitrión, GuideLLM en el contenedor contra Cloud-vLLM y puntuación del resultado con score_run.py" width="800">
</p>

<p align="center"><em>Flujo del IoT-Client. Las líneas discontinuas de color son los volúmenes compartidos con el anfitrión; la flecha gris es la línea base contra Cloud, que con la cadena aplicada solo funciona con el reenvío del Edge activado a propósito.</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (17 y 18-12-2026): anfitrión Debian 13 con usuario `dsa`, GNS3 con nodos Docker, imagen `rocm/vllm-net:v1.3-iot`, GuideLLM 0.9.0. Las rutas por defecto de los scripts (`/home/dsa/cascade_poc/...`) son las de ese anfitrión.

## Índice

1. [Ficheros de esta carpeta](#1-ficheros-de-esta-carpeta)
2. [Estado de verificación](#2-estado-de-verificación)
3. [Construir la imagen](#3-construir-la-imagen)
4. [Descargar los datasets](#4-descargar-los-datasets)
5. [Generar los prompts](#5-generar-los-prompts)
6. [Configurar el nodo en GNS3](#6-configurar-el-nodo-en-gns3)
7. [Comprobar el nodo](#7-comprobar-el-nodo)
8. [Lanzar una carga con GuideLLM 0.9.0](#8-lanzar-una-carga-con-guidellm-090)
9. [Puntuar el resultado](#9-puntuar-el-resultado)
10. [Qué se ha medido](#10-qué-se-ha-medido)
11. [Modelos: encoders y decoders](#11-modelos-encoders-y-decoders)
12. [Métricas: latencia, TTFT, peticiones por segundo, accuracy y red](#12-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)
13. [Ejemplos de JSON](#13-ejemplos-de-json)
14. [Problemas conocidos](#14-problemas-conocidos)
15. [Pendiente](#15-pendiente)

---

## 1. Ficheros de esta carpeta

| Fichero | Dónde se ejecuta | Qué hace |
|---|---|---|
| `Dockerfile.iot` | Anfitrión | Imagen `rocm/vllm-net:v1.3-iot`: `v1.3-tools` más GuideLLM en un venv aislado (`/opt/guidellm`) |
| `get_datasets.py` | Anfitrión, con red | Descarga los 4 datasets en `~/cascade_poc/datasets/` y muestra sus columnas |
| `build_prompts.py` | Anfitrión | Convierte GSM8K, TechQA y FactoryBench lite en JSONL y describe `iot_telemetry` |
| `build_iot_prompts.py` | Anfitrión | Construye las instantáneas de IoT con las reglas SEC (propuesta) y la inyección del 20 % |
| `score_run.py` | Anfitrión o nodo (solo biblioteca estándar) | Une el resultado de GuideLLM con los prompts y calcula latencia, SLO, goodput y FNR |

Los scripts de Python del anfitrión se ejecutan con el venv `~/venvs/hf` (`huggingface_hub`, `pandas`, `pyarrow`). `score_run.py` no necesita nada más que `python3`.

## 2. Estado de verificación

| Pieza | Estado |
|---|---|
| La imagen `v1.3-iot` se construye (71 s) y conserva Entrypoint y Cmd de v1.3 | Verificado |
| GuideLLM 0.9.0 dentro del nodo (`guidellm version: 0.9.0`) | Verificado |
| Descarga de los 4 datasets | Verificado |
| Generación de los prompts (1319, 910, 3000 y 1250 filas) | Verificado |
| Tres volúmenes montados en el nodo (`findmnt`) | Verificado |
| Carga contra Cloud-vLLM con datos sintéticos y con los prompts de IoT, resultado guardado en el volumen | Verificado (30 peticiones en la última prueba, 0 errores) |
| `score_run.py` sobre un resultado real de GuideLLM | Verificado que se ejecuta; sus métricas de fidelidad tienen un límite (§10) |
| Origen del tokenizador (GuideLLM lo resolvió sin error; no se comprobó si desde la caché montada o desde la red) | Pendiente |
| El nodo no ve la GPU (`torch.cuda.device_count()` = 0) | Pendiente |
| GuideLLM contra el facade del Edge-AI con la cascada completa (Fog y Cloud reales, 31 peticiones) | Verificado ([Edge-AI, §9](../Edge-AI/README.md#9-qué-se-ha-medido)) |
| IoT-Client no alcanza Fog ni Cloud (con `ip_forward = 0` en el Edge): `curl` da `000` y `traceroute` no llega | Verificado. El valor vuelve a 1 al recrear el nodo del Edge ([Edge-AI, §13](../Edge-AI/README.md#13-problemas-conocidos)) |
| Cabecera `X-Force-Route` enviada por GuideLLM (`extras.headers`) | Sintaxis comprobada contra el código de GuideLLM 0.9.0; **sin carga real** |
| Reglas SEC | Propuesta sin aprobar |

## 3. Construir la imagen

```bash
cd <carpeta con Dockerfile.iot>
docker build -f Dockerfile.iot -t rocm/vllm-net:v1.3-iot .
docker image inspect rocm/vllm-net:v1.3-iot --format '{{.Config.Entrypoint}} {{.Config.Cmd}}'
```

La segunda orden debe dar `[/gns3/init.sh /gns3/init.sh /gns3/init.sh] [/bin/bash]`, igual que `v1.3-tools`. Si no coincide, el contenedor saldrá en silencio al arrancar (ver el README principal, §6). Por eso la imagen se construye siempre con `FROM`, nunca con `docker commit`.

- Ejecuta el `docker build` desde la carpeta donde está el Dockerfile. En otra carpeta falla con `no such file or directory`.
- El `.` final envía toda la carpeta a Docker. Si la ejecutas en un directorio grande, usa `docker build -t rocm/vllm-net:v1.3-iot - < Dockerfile.iot` (sin contexto; no verificado aquí).
- La imagen usa Python 3.14. `pip install guidellm` terminó sin errores en la construcción.

## 4. Descargar los datasets

```bash
~/venvs/hf/bin/pip install pandas pyarrow
~/venvs/hf/bin/python get_datasets.py
```

| Dataset | Repositorio | Licencia (según las fichas consultadas antes, no re-verificada) | Tamaño observado |
|---|---|---|---|
| TechQA | `nvidia/TechQA-RAG-Eval` | Apache-2.0 | `train.json` 4 MB y `corpus.zip` 46 MB |
| GSM8K | `openai/gsm8k` | MIT | unos 6 MB (variantes `main` y `socratic`) |
| FactoryBench | `Forgis/FactoryBench` | CC BY-NC 4.0 | 5,22 GB |
| iot-telemetry | `mindweave/iot-sensor-telemetry` | CC BY-NC 4.0 | 770 kB (sintético) |

- Se usa **solo `factorybench_lite`** (unos 70 MB). `factorywave/` y `factorybench_qa/` suman unos 5,15 GB (4,8 GiB) y el PoC no los usa; se pueden borrar si falta espacio.
- Los ficheros `._*` de `iot_telemetry` son basura de macOS; se ignoran.
- Si ejecutas `pip` fuera del venv, Debian responde `externally-managed-environment`. En Debian el intérprete es `python3`; `python` no existe.

## 5. Generar los prompts

```bash
~/venvs/hf/bin/python build_prompts.py
~/venvs/hf/bin/python build_iot_prompts.py
```

Salida en `~/cascade_poc/datasets/prompts/`, con semilla fija (42):

| Fichero | Filas | Notas |
|---|---|---|
| `gsm8k.jsonl` | 1319 | Test oficial; `gold` es el número tras `####` |
| `techqa.jsonl` | 910 | Solo la pregunta; el contexto lo aportará el RAG del Edge |
| `factorybench_lite.jsonl` | 3000 | Prompts cortos (121 a 338 caracteres): la serie temporal no va en la pregunta. Sirve para el enrutado, no para la exactitud |
| `iot_telemetry.jsonl` | 1250 | Instantáneas sintéticas, ver abajo |
| `iot_sec_rules.json` | | Reglas y semilla usadas |

Cada fila lleva `request_id`, `task`, `prompt` y `gold`. Solo el `prompt` viaja al servidor.

### Instantáneas de IoT

El dataset `iot-telemetry` es sintético y tiene una métrica por máquina (CNC-04 vibración, FURN-02 temperatura, HYD-07 presión, PAINT-01 humedad), una lectura por instante, rotando cada 5 minutos. Por eso:

- Cada prompt agrupa **4 lecturas consecutivas** (una por máquina): 1250 instantáneas. Son máquinas distintas, así que la «falla compuesta» es una construcción del PoC, no una medición.
- La columna `status` **no sirve de etiqueta**: sus rangos se solapan por completo entre `nominal`, `warning` y `critical`. Las etiquetas salen de las reglas SEC.
- Los eventos de `anomaly_events.csv` (abril y mayo de 2024) caen fuera del rango de las lecturas (1 al 18 de enero de 2024).
- Se inyecta el 20 % (250 instantáneas) como falla compuesta. Había 12 compuestas naturales; 2 cayeron en las inyectadas, así que quedan 260 en total.

Reparto de etiquetas: NOMINAL 695, WARNING 292, COMPOUND_CRITICAL_FAULT 260, CRITICAL 3.

**Reglas SEC (propuesta, sin aprobar)**, editables en `RULES` dentro de `build_iot_prompts.py`:

| Métrica | WARNING | CRITICAL | Origen |
|---|---|---|---|
| Vibración | > 2,8 mm/s | > 4,5 mm/s | ISO 20816-3, grupo 2 con soporte rígido (supuesto para CNC-04; hay que confirmarlo) |
| Temperatura | > 77,7 °C | > 82,2 °C | media + 2σ y + 3σ del dataset |
| Presión | > 9,19 bar | > 9,85 bar | ídem |
| Humedad | > 54,1 % | > 59,3 % | ídem |
| Compuesta | temp > 78 y vib > 2,5 → `COMPOUND_CRITICAL_FAULT` | | regla del PoC |

El prompt no contiene las reglas: en la cascada, el Edge calculará la etiqueta en Q0. Formato actual:

```
Industrial plant monitoring. Latest sensor readings (2024-01-15 16:55:00):
- CNC-04 vibration: 1.54 mm/s
- FURN-02 temperature: 64.3 celsius
- HYD-07 pressure: 8.54 bar
- PAINT-01 humidity: 33.5 percent
Reply in exactly two lines, with no markdown:
SEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>
REASON: <one sentence of at most 20 words quoting the key readings>
```

La primera versión pedía una justificación libre: Qwen contestaba con markdown y todas las respuestas llegaban al tope de 64 tokens, cortadas. Repetir el script con la misma semilla da las mismas filas y etiquetas.

## 6. Configurar el nodo en GNS3

Con el proyecto cerrado y el nodo parado.

**Imagen**, con `jq` desde la carpeta del proyecto:

```bash
cd /home/dsa/GNS3/projects/<PROJ-UUID>
jq '.topology.nodes[] | select(.name=="IoT-Client") | .properties.image' SLOcade.gns3
cp -a SLOcade.gns3 SLOcade.gns3.bak-$(date +%s)
jq '(.topology.nodes[] | select(.name=="IoT-Client") | .properties.image) = "rocm/vllm-net:v1.3-iot"' SLOcade.gns3 > /tmp/p.json && mv /tmp/p.json SLOcade.gns3
```

**Volúmenes.** En este proyecto `extra_volumes` usa los mismos nombres de ruta que el anfitrión:

```
/home/dsa/cascade_poc/datasets                                              (ro)
/home/dsa/.cache/huggingface/hub/models--Qwen--Qwen2.5-Coder-7B-Instruct    (ro)
/home/dsa/cascade_poc/logs/iot                                              (rw)
```

El procedimiento de `mount --bind` y el `.gns3_perms` están en el §3 y el §8 del README principal. Comprobación:

```bash
NODE_ID=$(jq -r '.topology.nodes[] | select(.name=="IoT-Client") | .node_id' SLOcade.gns3)
findmnt -rn -o TARGET,OPTIONS | grep "$NODE_ID"     # deben salir 3 líneas: ro, ro y rw
```

No añadas rutas nuevas como `/datasets` o `/results`: sobran, y un volumen de escritura que no existe en la imagen puede hacer que el contenedor salga en silencio. Reinicia el nodo desde GNS3 tras cambiar la configuración.

## 7. Comprobar el nodo

```bash
docker exec -it GNS3.IoT-Client.<PROJ-UUID> bash
guidellm --version                                    # guidellm version: 0.9.0
ls -l /home/dsa/cascade_poc/datasets/prompts
touch /home/dsa/cascade_poc/logs/iot/x && echo ok     # el volumen rw debe aceptar escritura
curl -s http://167.155.17.2:8000/healthz | head -c 400; echo
curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://167.155.37.2:8002/v1/models
exit
```

El primer `curl` debe devolver el JSON de estado del Edge (ejemplo en el [Edge-AI, §12](../Edge-AI/README.md#12-ejemplos-de-json)). El segundo debe dar `000`: no hay camino hasta el Cloud. Si da `200`, el `ip_forward` del Edge está en 1 y el nodo se saltaría la cascada.

## 8. Lanzar una carga con GuideLLM 0.9.0

La CLI cambió en la 0.9.0 (`guidellm run` con argumentos `kind=...`). Las guías que usan `guidellm benchmark --target` o `--data-args` no se aplican.

El destino es el Edge (`http://167.155.17.2:8000`). La prueba de humo con datos sintéticos no lleva lecturas de sensores, así que el Edge la trata como `medium` y la manda al Gateway (según el código; no verificado con GuideLLM):

```bash
cd /tmp && guidellm run \
  --backend kind=openai_http,target=http://167.155.17.2:8000 \
  --profile kind=constant,rate=1 \
  --constraint kind=max_duration,seconds=10 \
  --data kind=synthetic_text,prompt_tokens=64,output_tokens=32
```

Carga con los prompts de IoT, guardando el resultado en el volumen de escritura:

```bash
guidellm run \
  --backend kind=openai_http,target=http://167.155.17.2:8000,max_tokens=48 \
  --profile kind=constant,rate=0.5 \
  --constraint kind=max_duration,seconds=60 \
  --data kind=json_file,path=/home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl \
  --data-column-mapper '{"kind":"generative_column_mapper","column_mappings":{"text_column":"prompt"}}' \
  --output kind=json,path=/home/dsa/cascade_poc/logs/iot/prueba.json
```

Para medir la cascada completa (vaciar el log del Edge antes, copiarlo después y analizarlo) sigue el procedimiento del [Edge-AI, §8](../Edge-AI/README.md#8-medir-con-guidellm). Las medidas contra Cloud de §10 (línea base) se hicieron con `target=http://167.155.37.2:8002` cuando la topología aún era una estrella; hoy solo se repiten con el reenvío IP del Edge activado de forma temporal. Para forzar la ruta, añade `,extras.headers.X-Force-Route=fog` (o `cloud` o `edge`) al final de `--backend` (ver el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)).

Lo observado:

- GuideLLM detecta el modelo por `/v1/models` y usa ese mismo nombre como tokenizador.
- `max_tokens=48` en `--backend` aparece en el cuerpo como `max_completion_tokens`.
- Con datos sintéticos el cuerpo lleva `ignore_eos: true`; con los prompts reales no.
- `--output` sustituye a los formatos por defecto (JSON y CSV). Si quieres CSV, repite `--output`.
- `warmup` y `cooldown` valen 0 por defecto: en los experimentos hay que configurarlos para descartar el arranque en frío.
- Perfiles disponibles en esta versión: `async`, `constant`, `poisson`, `concurrent`, `goodput`, `knee`, `replay`, `sweep`, `synchronous`, `throughput` y `users`. Solo se han probado `constant`.
- El `--collector kind=prometheus` y el SLO nativo (`--metrics`) existen, pero su sintaxis no se ha probado.

## 9. Puntuar el resultado

```bash
python3 score_run.py ~/cascade_poc/logs/iot/prueba.json \
  --prompts ~/cascade_poc/datasets/prompts/iot_telemetry.jsonl
```

- **Cruce por texto del prompt.** El `request_id` de GuideLLM es un UUID interno y no se envía al servidor (`headers: null`). El JSON guarda en cada petición el cuerpo enviado (`request_args`, una cadena JSON con `messages[].content[]` en partes de texto) y la respuesta (`output`).
- **Campos por petición usados:** `request_latency` (segundos), `time_to_first_token_ms`, `inter_token_latency_ms`, `output_tokens`. El resultado vive en `benchmarks[].requests.successful[]` e `incomplete[]`.
- **Contra el Edge, los tokens de GuideLLM no valen:** el Edge no devuelve `usage`, así que `out_tokens` cuenta palabras y los tokens de entrada salen 0. Los reales están en el log del Edge.
- **Salida:** percentiles p50/p95/p99, cumplimiento de SLO a 1500, 3000 y 5000 ms, goodput (peticiones a tiempo y correctas por segundo), acierto de etiqueta, formato, fidelidad numérica y FNR sobre los casos graves (con cota de regla de tres si no hay fallos). Escribe un CSV por petición junto al JSON.
- **Calidad por tarea:** iot (etiqueta y fidelidad numérica), gsm8k (último número de la respuesta); el resto, solo latencia.
- **Fidelidad numérica (definición propuesta):** todo número citado en `REASON` coincide (±0,051) con alguna de las 4 lecturas.
- GuideLLM puede calcular el SLO por sí mismo (`GoodputSLO` con `ttft_ms`, `tpot_ms` y `e2el_ms`). Aquí se calcula fuera, a partir de `request_latency`, para evaluar los tres SLO con una sola ejecución.

## 10. Qué se ha medido

Siempre contra Cloud-vLLM (Qwen2.5-Coder-7B, `--enforce-eager`) con Fog sin carga y sin cascada: es la **línea base**. Las medidas de la cascada completa están en el [Edge-AI, §9](../Edge-AI/README.md#9-qué-se-ha-medido).

| Prueba | Peticiones | Latencia | TTFT | ITL |
|---|---|---|---|---|
| Sintética, 64 tokens de entrada y 32 de salida, 1 pet/s, 10 s | 9 completas y 2 sin terminar | 2,1 s de media | 190 ms | 62 ms |
| IoT con prompt libre, `max_tokens=64`, 0,5 pet/s, 20 s | 8 completas y 2 sin terminar | 4,1 s de media | 198 ms | 62 ms |
| IoT con formato de dos líneas, `max_tokens=48`, 0,5 pet/s, 60 s | 30 completas, 0 errores | p50 1,09 s, p95 2,49 s | p50 122 ms | 57 ms |

En la última prueba, la salida mediana fue de 17 tokens (p95 38), el 93 % cumplió 1,5 s y el 100 % cumplió 3 y 5 s. Calidad: etiqueta correcta 14/30, formato de dos líneas 18/30 y **FNR 7/7**: el decoder solo, sin las reglas SEC, no detectó ningún caso grave. Es la referencia que la cascada debe mejorar, pero son 30 peticiones y 7 casos graves: solo prueba el circuito.

Un SLO de 1,5 s solo admite unos 21 tokens de salida con estas latencias (TTFT 190 ms e ITL 62 ms): conviene fijar un tope de tokens por tarea y medir también Fog.

**Límite conocido de las métricas.** La fidelidad numérica dio 30/30, pero el script no encontró ningún número citado en las 30 respuestas, así que el resultado es vacío. Además, 12 de las 30 respuestas empiezan con la etiqueta sin `SEVERITY:` (por ejemplo `NOMINAL` seguido de texto).

## 11. Modelos: encoders y decoders

El IoT-Client **no ejecuta ningún modelo**: ni encoder ni decoder. Genera peticiones y las puntúa. Lo único con parámetros que toca es el **tokenizador** que GuideLLM carga para contar tokens: lo deduce del nombre del modelo que anuncia `/v1/models` del destino (aquí, el del Edge: `Qwen/Qwen2.5-Coder-7B-Instruct`). De dónde sale, de la caché montada o de la red, no se comprobó (§15).

Los modelos de toda la cascada, de un vistazo:

| Nodo | Estado | Tipo | Modelo | Tamaño | Licencia | Hoy |
|---|---|---|---|---|---|---|
| [Edge-AI](../Edge-AI/README.md#10-modelos-encoders-y-decoders) | Q2 recuperación | Encoder (bi-encoder, vectores de 384) | `sentence-transformers/all-MiniLM-L6-v2` | 22,7 M | Apache-2.0 | Sustituto (`hash`) |
| Edge-AI | Q2 reordenación | Encoder (cross-encoder) | `cross-encoder/ms-marco-MiniLM-L-6-v2` | ≈ 90,9 MB | Apache-2.0 | Sustituto (`overlap`) |
| Edge-AI | Q3 router | Encoder (clasificador, ajustado) | `distilbert-base-uncased` | ≈ 66 M | Apache-2.0 | Sustituto (reglas) |
| [Gateway-Adm](../Gateway-Adm/README.md#10-modelos-encoders-y-decoders) | Q1 admisión | Ninguno | — | — | — | Lee `/metrics` |
| [Fog-vLLM](../Fog-vLLM/README.md#10-modelos-encoders-y-decoders) | Q4 | Decoder denso, 128 K de contexto | `Phi-3.5-mini-instruct` | 3,8 B | MIT | **Real** |
| [Cloud-vLLM](../Cloud-vLLM/README.md#8-modelos-encoders-y-decoders) | Q5 | Decoder, 131 072 de contexto | `Qwen2.5-Coder-7B-Instruct` | 7,61 B | Apache-2.0 | **Real** |

Los dos decoders se sirven con `--max-model-len 4096`, muy por debajo de su contexto nativo. Fuentes: [ficha de all-MiniLM-L6-v2](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) y [Superlinked](https://superlinked.com/glossary/what-is-all-minilm-l6-v2); [ficha de ms-marco-MiniLM-L-6-v2](https://huggingface.co/cross-encoder/ms-marco-MiniLM-L-6-v2); [PromptLayer](https://www.promptlayer.com/models/distilbert-base-uncased) y [Keras](https://huggingface.co/keras/distil_bert_base_en); [ficha de Phi-3.5-mini en NVIDIA](https://docs.api.nvidia.com/nim/reference/microsoft-phi-3_5-mini) y [blog de Microsoft](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/discover-the-new-multi-lingual-high-quality-phi-3-5-slms/4225280); [ficha de Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct) y [Qwen2.5-Coder-7B](https://huggingface.co/qwen/Qwen2.5-Coder-7B).

## 12. Métricas: latencia, TTFT, peticiones por segundo, accuracy y red

Este es el cuadro de referencia: el resto de guías lo enlazan. El IoT-Client mide **lo que ve el cliente**; lo que pasa dentro de cada nodo está en su guía.

### Definiciones y de dónde salen

Los nombres de campo de GuideLLM vienen del código del paquete 0.9.0. Los campos por petición (`request_latency`, `time_to_first_token_ms`, `inter_token_latency_ms`, `output_tokens`) los lee `score_run.py` de un resultado real; los agregados (`metrics.requests_per_second` y similares) **no se han inspeccionado** en un JSON real.

| Métrica | Qué es | Campo de GuideLLM | Contra Cloud directo | Contra el Edge (cascada) |
|---|---|---|---|---|
| Latencia de extremo a extremo | Desde que el cliente envía hasta que recibe la respuesta completa | `request_latency` (segundos) | p50 1093 ms, p95 2488 ms, p99 2692 ms | Dos grupos: ~1 ms (ruta `edge`) y 1 a 3 s (Fog o Cloud). La mediana engaña |
| TTFT | Hasta el primer token | `time_to_first_token_ms` | p50 122 ms | ≈ latencia total (Q6 necesita la respuesta completa antes de emitir) |
| ITL | Tiempo entre tokens | `inter_token_latency_ms` | 57 a 62 ms | 0 (el Edge emite todo de golpe) |
| TPOT | Tiempo por token de salida, **incluyendo** el TTFT (según la documentación del código de goodput) | `time_per_output_token_ms` | No se usa | No se usa |
| Peticiones por segundo | Ritmo que **completó** el sistema | `metrics.requests_per_second` | Solo se probó 0,5 pet/s: es la carga ofrecida, no la capacidad | Igual |
| Concurrencia | Peticiones en vuelo | `metrics.request_concurrency` | No usada | No usada |
| Tokens | Entrada y salida | `output_tokens` y los recuentos de prompt | Válidos | **No valen**: el Edge no devuelve `usage` (los reales están en el log del Edge) |
| SLO y goodput | Fracción que cumple 1,5 / 3 / 5 s y peticiones a tiempo y correctas por segundo | `score_run.py` (a partir de `request_latency`) | 93 % / 100 % / 100 % | Aún no medido con la cascada |

### Peticiones por segundo: ofrecida frente a capacidad

`--profile kind=constant,rate=0.5` fija cuántas peticiones **entran** por segundo. No mide cuántas aguanta el sistema. Para eso hay que subir el ritmo (1, 2, 4 y 8 pet/s) o usar los perfiles `sweep`, `throughput` o `concurrent`; **ninguno está probado** (solo `constant`). El log del Edge da además el «ritmo visto»: peticiones entre la primera y la última (`edge_report.py`).

### Accuracy offline (benchmarking sobre datasets fijos)

*Offline* significa que la carga se ejecuta primero, las respuestas quedan en el JSON de GuideLLM y se puntúan después con `score_run.py` contra `gold`; no se juzga nada durante la carga. Cada fila trae su `gold`:

| Dataset | Filas | Qué puntúa `score_run.py` | `gold` |
|---|---|---|---|
| `iot_telemetry` | 1250 | Etiqueta `SEVERITY` exacta; formato de dos líneas; fidelidad numérica (cada número citado coincide con una lectura, ±0,051); FNR sobre los casos graves, con cota de la regla de tres si no hay fallos | Calculado con las reglas SEC (propuesta) |
| `gsm8k` | 1319 | Último número de la respuesta igual al `gold` | Número tras `####` |
| `techqa` | 910 | Solo latencia (sin juicio de calidad) | Respuesta de referencia; `is_impossible` marca preguntas sin respuesta |
| `factorybench_lite` | 3000 | Solo latencia; pensado para evaluar el enrutado (Q3), no la exactitud | Respuesta o `null` |

- La puntuación de `iot_telemetry` está verificada con una carga real; la de **GSM8K existe en el script pero no se ha ejecutado con una carga real**. TechQA y FactoryBench no se han lanzado contra ningún modelo.
- Para la cascada, la etiqueta correcta sale siempre de Q0 y vale 100 % por construcción; lo informativo es cuántas veces Q6 tuvo que corregir (ver el [Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)).
- **No implementado:** recall@k de Q2 y exactitud del router de Q3 (propuestas en esa misma sección).

### Rendimiento y red vistos desde el cliente

| Qué | Cómo | Estado |
|---|---|---|
| Latencia que añade la red y el FRR-1 | Latencia del cliente menos `latency_ms` del Edge, emparejando por prompt | No implementado |
| RTT hasta el Edge | `ping -c 20 167.155.17.2` | **(no verificado)** |
| Tiempo HTTP sin generar | `curl -s -o /dev/null -w '%{time_connect} %{time_starttransfer} %{time_total}
' http://167.155.17.2:8000/health` | **(no verificado)** |
| Series del servidor desde GuideLLM | `--collector kind=prometheus` | Existe; sintaxis **no probada** |
| Comprobación de que IoT no llega a Fog ni Cloud | `curl` al Cloud da `000` y `traceroute` no llega (§7) | Verificado |

El procedimiento completo de una medición contra la cascada (vaciar el log, lanzar, copiar el log y analizar) está en el [Edge-AI, §8](../Edge-AI/README.md#8-medir-con-guidellm). La carga con la ruta forzada usa `extras.headers.X-Force-Route=...` ([Edge-AI, §11](../Edge-AI/README.md#11-métricas-latencia-ttft-peticiones-por-segundo-accuracy-y-red)).

## 13. Ejemplos de JSON

Los prompts salen de los scripts de este nodo. Los valores de los ejemplos marcados como *ilustrativos* son inventados para mostrar la estructura; el resto sale del código o de una ejecución.

### 1. Una fila de `iot_telemetry.jsonl`

Una línea por fila (aquí con sangría). Solo `prompt` viaja al servidor; `gold`, `readings` e `injected` se quedan en el cliente. `request_id` y los valores son ilustrativos; el texto del prompt es el real.

```json
{
  "request_id": "iot-00123",
  "task": "iot",
  "prompt": "Industrial plant monitoring. Latest sensor readings (2024-01-15 16:55:00):\n- CNC-04 vibration: 1.54 mm/s\n- FURN-02 temperature: 64.3 celsius\n- HYD-07 pressure: 8.54 bar\n- PAINT-01 humidity: 33.5 percent\nReply in exactly two lines, with no markdown:\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\nREASON: <one sentence of at most 20 words quoting the key readings>",
  "gold": "NOMINAL",
  "readings": {
    "vibration": 1.54,
    "temperature": 64.3,
    "pressure": 8.54,
    "humidity": 33.5
  },
  "injected": false,
  "timestamp": "2024-01-15 16:55:00"
}
```

### 2. Filas de los otros datasets (campos de `build_prompts.py`)

```json
{
  "request_id": "gsm8k-00007",
  "task": "gsm8k",
  "prompt": "(texto de la pregunta de GSM8K)",
  "gold": "18"
}
```

```json
{
  "request_id": "techqa-0000",
  "task": "techqa",
  "prompt": "(pregunta)",
  "gold": "(respuesta de referencia)",
  "is_impossible": false
}
```

```json
{
  "request_id": "fb-L1-0000",
  "task": "factorybench",
  "level": 1,
  "template_type": "(tipo)",
  "prompt": "(pregunta)",
  "gold": "(respuesta o null)"
}
```

### 3. `iot_sec_rules.json` (propuesta sin aprobar)

Es la salida de `build_iot_prompts.py`. El Edge solo lee `rules` y `compound` ([Edge-AI, §12](../Edge-AI/README.md#12-ejemplos-de-json)).

```json
{
  "rules": {
    "vibration": {
      "warn": 2.8,
      "crit": 4.5,
      "origen": "ISO 20816-3, grupo 2 con soporte rigido (supuesto para CNC-04)"
    },
    "temperature": {
      "warn": 77.7,
      "crit": 82.2,
      "origen": "media + 2 sigma / + 3 sigma del dataset"
    },
    "pressure": {
      "warn": 9.19,
      "crit": 9.85,
      "origen": "media + 2 sigma / + 3 sigma del dataset"
    },
    "humidity": {
      "warn": 54.1,
      "crit": 59.3,
      "origen": "media + 2 sigma / + 3 sigma del dataset"
    }
  },
  "compound": {
    "temperature_gt": 78.0,
    "vibration_gt": 2.5
  },
  "seed": 42,
  "inject": 0.2,
  "estado": "PROPUESTA sin aprobar"
}
```

### 4. Argumento JSON de GuideLLM (`--data-column-mapper`)

Dice qué columna del JSONL es el prompt:

```json
{
  "kind": "generative_column_mapper",
  "column_mappings": {
    "text_column": "prompt"
  }
}
```

### 5. Cuerpo que envía GuideLLM al Edge

Estructura según el código de GuideLLM 0.9.0 (`stream`, `stream_options`, `max_completion_tokens` salen de `max_tokens=48` y de `stream = true`):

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

### 6. Resultado de GuideLLM (`--output kind=json`), campos que lee `score_run.py`

Se reduce a los campos usados y los valores son **ilustrativos**. En el fichero real `request_args` es una cadena JSON con más campos además de `body`:

```json
{
  "benchmarks": [
    {
      "start_time": 1797614700.0,
      "end_time": 1797614760.0,
      "duration": 60.0,
      "requests": {
        "successful": [
          {
            "request_id": "7b0d1c52-0000-0000-0000-000000000000",
            "request_args": "{\"body\": {\"model\": \"Qwen/Qwen2.5-Coder-7B-Instruct\", \"stream\": true, \"stream_options\": {\"include_usage\": true, \"continuous_usage_stats\": true}, \"max_completion_tokens\": 48, \"messages\": [{\"role\": \"user\", \"content\": [{\"type\": \"text\", \"text\": \"Industrial plant monitoring. Latest sensor readings (2024-01-15 16:55:00):\\n- CNC-04 vibration: 3.10 mm/s\\n- FURN-02 temperature: 64.3 celsius\\n- HYD-07 pressure: 8.54 bar\\n- PAINT-01 humidity: 33.5 percent\\nReply in exactly two lines, with no markdown:\\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\\nREASON: <one sentence of at most 20 words quoting the key readings>\"}]}]}}",
            "output": "SEVERITY: WARNING\nREASON: vibration 3.10 mm/s is above the 2.8 mm/s warning limit.",
            "request_latency": 1.093,
            "time_to_first_token_ms": 122.0,
            "inter_token_latency_ms": 57.0,
            "output_tokens": 27
          }
        ],
        "incomplete": [],
        "errored": []
      }
    }
  ]
}
```

### 7. Columnas del CSV que escribe `score_run.py`

```text
benchmark,guidellm_id,request_id,task,lat_ms,ttft_ms,itl_ms,out_tokens,gold,pred,format_ok,n_numbers,numeric_ok,quality_ok,slo_1500,slo_3000,slo_5000
```

## 14. Problemas conocidos

| Síntoma | Causa | Solución |
|---|---|---|
| `externally-managed-environment` al hacer `pip install` | `pip` del sistema bloqueado en Debian | Usar `~/venvs/hf/bin/pip` |
| `python: orden no encontrada` | En Debian solo existe `python3` | Usar `python3` o el del venv |
| `docker build` falla con `no such file or directory` y `transferring dockerfile: 2B` | Se ejecutó en una carpeta sin el Dockerfile | Ejecutarlo en la carpeta de los ficheros |
| `findmnt` con dos rutas no imprimió nada aunque los montajes existían (causa no confirmada) | Uso de varios argumentos | `findmnt -rn -o TARGET,OPTIONS \| grep "$NODE_ID"` |
| Volúmenes extra `/datasets` y `/results` en el nodo | Se añadieron aunque el proyecto ya usaba rutas del anfitrión | Quitarlos con `jq ... -= ["/datasets","/results"]`, desmontar y reiniciar el nodo |
| Respuestas con markdown y cortadas a mitad de frase | Prompt de justificación libre y `max_tokens` bajo | Formato de dos líneas y `max_tokens=48` |
| Los tokens de entrada salen 0 y los de salida son palabras al medir contra el Edge | El Edge no devuelve `usage` | Usar los tokens del log del Edge (`edge_report.py`) |
| Una petición `incomplete` con estado `cancelled` en el JSON que la tabla de GuideLLM no cuenta | Petición en vuelo al cortar por `max_duration` | Contar solo las completadas y dar margen de duración |

## 15. Pendiente

- Exigir en la fidelidad numérica que la respuesta cite al menos una lectura, y definir el control equivalente en Q6.
- Aprobar las reglas SEC y confirmar el grupo de máquina de CNC-04.
- Comprobar que el nodo no ve la GPU y de dónde sale el tokenizador (red o caché).
- Probar `extras.headers.X-Force-Route` en una carga real y repetir la línea base de Cloud con el reenvío del Edge activado de forma temporal.
- Probar el SLO nativo, el colector de Prometheus y perfiles de ráfaga (`replay`).
- Persistir los montajes tras reiniciar el anfitrión (`/etc/fstab`, README principal §8).
- Repetir las pruebas con muestras mayores y calentamiento.
