# IoT-Client: puesta en marcha del nodo (GuideLLM y datasets)

[← README principal de SLOcade](../../README.md)

El IoT-Client genera la carga del PoC con **GuideLLM** contra un destino compatible con la API de OpenAI y recibe las respuestas finales. No es un estado del autómata de la cascada. Hoy el destino es Cloud-vLLM directamente; en la cadena final será el facade del Edge-AI (aún no existe).

<p align="center">
  <img src="../../img/iot-client-flujo.svg" alt="Flujo del IoT-Client: preparación de datasets y prompts en el anfitrión, GuideLLM en el contenedor contra Cloud-vLLM y puntuación del resultado con score_run.py" width="800">
</p>

<p align="center"><em>Flujo del IoT-Client. Las líneas discontinuas de color son los volúmenes compartidos con el anfitrión; el facade del Edge-AI aún no existe.</em></p>

Esta guía recoge lo que se hizo y se comprobó en el laboratorio. Lo marcado como **(no verificado)** no se ha comprobado.

Entorno donde se validó (17-12-2026): anfitrión Debian 13 con usuario `dsa`, GNS3 con nodos Docker, imagen `rocm/vllm-net:v1.3-iot`, GuideLLM 0.9.0. Las rutas por defecto de los scripts (`/home/dsa/cascade_poc/...`) son las de ese anfitrión.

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
11. [Problemas conocidos](#11-problemas-conocidos)
12. [Pendiente](#12-pendiente)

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
| Destino = facade del Edge-AI, y que IoT no alcance Fog ni Cloud en la cadena | Pendiente |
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
curl -s http://167.155.37.2:8002/v1/models | head -c 300; echo
```

El `curl` debe devolver el id del modelo (`Qwen/Qwen2.5-Coder-7B-Instruct`). Mientras la topología sea una estrella, IoT alcanza Cloud; **en la cadena final ese `ping` y ese `curl` deben fallar**.

## 8. Lanzar una carga con GuideLLM 0.9.0

La CLI cambió en la 0.9.0 (`guidellm run` con argumentos `kind=...`). Las guías que usan `guidellm benchmark --target` o `--data-args` no se aplican.

Prueba de humo con datos sintéticos:

```bash
cd /tmp && guidellm run \
  --backend kind=openai_http,target=http://167.155.37.2:8002 \
  --profile kind=constant,rate=1 \
  --constraint kind=max_duration,seconds=10 \
  --data kind=synthetic_text,prompt_tokens=64,output_tokens=32
```

Carga con los prompts de IoT, guardando el resultado en el volumen de escritura:

```bash
guidellm run \
  --backend kind=openai_http,target=http://167.155.37.2:8002,max_tokens=48 \
  --profile kind=constant,rate=0.5 \
  --constraint kind=max_duration,seconds=60 \
  --data kind=json_file,path=/home/dsa/cascade_poc/datasets/prompts/iot_telemetry.jsonl \
  --data-column-mapper '{"kind":"generative_column_mapper","column_mappings":{"text_column":"prompt"}}' \
  --output kind=json,path=/home/dsa/cascade_poc/logs/iot/prueba.json
```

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
- **Salida:** percentiles p50/p95/p99, cumplimiento de SLO a 1500, 3000 y 5000 ms, goodput (peticiones a tiempo y correctas por segundo), acierto de etiqueta, formato, fidelidad numérica y FNR sobre los casos graves (con cota de regla de tres si no hay fallos). Escribe un CSV por petición junto al JSON.
- **Calidad por tarea:** iot (etiqueta y fidelidad numérica), gsm8k (último número de la respuesta); el resto, solo latencia.
- **Fidelidad numérica (definición propuesta):** todo número citado en `REASON` coincide (±0,051) con alguna de las 4 lecturas.
- GuideLLM puede calcular el SLO por sí mismo (`GoodputSLO` con `ttft_ms`, `tpot_ms` y `e2el_ms`). Aquí se calcula fuera, a partir de `request_latency`, para evaluar los tres SLO con una sola ejecución.

## 10. Qué se ha medido

Siempre contra Cloud-vLLM (Qwen2.5-Coder-7B, `--enforce-eager`) con Fog sin carga y sin cascada.

| Prueba | Peticiones | Latencia | TTFT | ITL |
|---|---|---|---|---|
| Sintética, 64 tokens de entrada y 32 de salida, 1 pet/s, 10 s | 9 completas y 2 sin terminar | 2,1 s de media | 190 ms | 62 ms |
| IoT con prompt libre, `max_tokens=64`, 0,5 pet/s, 20 s | 8 completas y 2 sin terminar | 4,1 s de media | 198 ms | 62 ms |
| IoT con formato de dos líneas, `max_tokens=48`, 0,5 pet/s, 60 s | 30 completas, 0 errores | p50 1,09 s, p95 2,49 s | p50 122 ms | 57 ms |

En la última prueba, la salida mediana fue de 17 tokens (p95 38), el 93 % cumplió 1,5 s y el 100 % cumplió 3 y 5 s. Calidad: etiqueta correcta 14/30, formato de dos líneas 18/30 y **FNR 7/7**: el decoder solo, sin las reglas SEC, no detectó ningún caso grave. Es la referencia que la cascada debe mejorar, pero son 30 peticiones y 7 casos graves: solo prueba el circuito.

Un SLO de 1,5 s solo admite unos 21 tokens de salida con estas latencias (TTFT 190 ms e ITL 62 ms): conviene fijar un tope de tokens por tarea y medir también Fog.

**Límite conocido de las métricas.** La fidelidad numérica dio 30/30, pero el script no encontró ningún número citado en las 30 respuestas, así que el resultado es vacío. Además, 12 de las 30 respuestas empiezan con la etiqueta sin `SEVERITY:` (por ejemplo `NOMINAL` seguido de texto).

## 11. Problemas conocidos

| Síntoma | Causa | Solución |
|---|---|---|
| `externally-managed-environment` al hacer `pip install` | `pip` del sistema bloqueado en Debian | Usar `~/venvs/hf/bin/pip` |
| `python: orden no encontrada` | En Debian solo existe `python3` | Usar `python3` o el del venv |
| `docker build` falla con `no such file or directory` y `transferring dockerfile: 2B` | Se ejecutó en una carpeta sin el Dockerfile | Ejecutarlo en la carpeta de los ficheros |
| `findmnt` con dos rutas no imprimió nada aunque los montajes existían (causa no confirmada) | Uso de varios argumentos | `findmnt -rn -o TARGET,OPTIONS \| grep "$NODE_ID"` |
| Volúmenes extra `/datasets` y `/results` en el nodo | Se añadieron aunque el proyecto ya usaba rutas del anfitrión | Quitarlos con `jq ... -= ["/datasets","/results"]`, desmontar y reiniciar el nodo |
| Respuestas con markdown y cortadas a mitad de frase | Prompt de justificación libre y `max_tokens` bajo | Formato de dos líneas y `max_tokens=48` |
| Una petición `incomplete` con estado `cancelled` en el JSON que la tabla de GuideLLM no cuenta | Petición en vuelo al cortar por `max_duration` | Contar solo las completadas y dar margen de duración |

## 12. Pendiente

- Exigir en la fidelidad numérica que la respuesta cite al menos una lectura, y definir el control equivalente en Q6.
- Aprobar las reglas SEC y confirmar el grupo de máquina de CNC-04.
- Comprobar que el nodo no ve la GPU y de dónde sale el tokenizador (red o caché).
- Apuntar GuideLLM al facade del Edge-AI y aplicar la topología en cadena.
- Probar el SLO nativo, el colector de Prometheus y perfiles de ráfaga (`replay`).
- Persistir los montajes tras reiniciar el anfitrión (`/etc/fstab`, README principal §8).
- Repetir las pruebas con muestras mayores y calentamiento.
