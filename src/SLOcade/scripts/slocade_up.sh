#!/usr/bin/env bash
# slocade_up.sh : arranca la cascada SLOcade dentro de los nodos GNS3, desde el anfitrion.
#   ./slocade_up.sh up      arranca lo que falte (idempotente: salta lo que ya responde)
#   ./slocade_up.sh restart recarga Gateway y Edge con el codigo nuevo (up no reinicia lo que ya responde)
#   ./slocade_up.sh status  muestra el estado de cada servicio
#   ./slocade_up.sh smoke   3 peticiones de prueba desde el IoT-Client hacia el Edge
# Orden: Cloud vLLM -> Fog vLLM (SECUENCIAL, para que cada vLLM calcule su memoria libre sin
# pisarse) -> LiteLLM del Fog -> Gateway-Adm -> Edge-AI.
# Los ficheros .py (edge_facade.py sec.py audit.py rag.py router.py gateway_adm.py) se copian a los nodos
# desde SRC (por defecto, la carpeta de este script; tambien se buscan en sus subcarpetas). Los contenedores nuevos empiezan limpios: tras
# reabrir el proyecto en GNS3 hay que volver a ejecutar `up`.
set -u
PROJ=c09b3a48-80e0-41be-968c-f9906799e101
nd() { echo "GNS3.$1.$PROJ"; }
CLOUD=$(nd Cloud-vLLM); FOG=$(nd Fog-vLLM); GW=$(nd Gateway-Adm); EDGE=$(nd Edge-AI); IOT=$(nd IoT-Client)
HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${SRC:-$HERE}
# busca un fichero en SRC o en sus subcarpetas: vale una carpeta plana o la del repo (scripts/<Nodo>/)
srcf() { local d; for d in "$SRC" "$SRC"/*/; do [ -f "${d%/}/$1" ] && { echo "${d%/}/$1"; return 0; }; done
         echo "  no encuentro $1 en $SRC ni en sus subcarpetas" >&2; return 1; }
LOGS=/home/dsa/cascade_poc/logs
KEYFILE=${KEYFILE:-$HOME/cascade_poc/litellm.key}
EDGE_LOG=${EDGE_LOG:-/tmp/edge.jsonl}
HFENV="export HF_HOME=\${HF_HOME:-/home/dsa/.cache/huggingface}; export HF_HUB_OFFLINE=1;"

# clave maestra de LiteLLM (el proxy se niega a arrancar sin ella); fichero 0600, no va al repo
if [ ! -s "$KEYFILE" ]; then
  mkdir -p "$(dirname "$KEYFILE")"; (umask 077; openssl rand -hex 16 > "$KEYFILE")
fi
KEY=$(cat "$KEYFILE")

# codigo HTTP desde dentro de un nodo: con curl (nodos vLLM/IoT) o con el python de un venv (Gateway)
# (curl imprime 000 y ademas sale con error: por eso no se usa `|| echo 000`, que duplicaba el 000)
http()  { local c; c=$(docker exec "$1" sh -c "curl -s -o /dev/null -m 3 -w '%{http_code}' '$2'" 2>/dev/null); c=${c: -3}; echo "${c:-000}"; }
pyhttp(){ local c; c=$(docker exec "$1" "$2" -c "import urllib.request as u;print(u.urlopen('$3',timeout=3).status)" 2>/dev/null); c=${c: -3}; echo "${c:-000}"; }

wait_for() {  # nombre  timeout_s  funcion  args...
  local name=$1 t=$2; shift 2; local i=0
  printf "  esperando %s " "$name"
  while [ $i -lt "$t" ]; do
    [ "$("$@")" = 200 ] && { echo " ok (${i}s)"; return 0; }
    printf "."; sleep 5; i=$((i+5))
  done
  echo " NO responde tras ${t}s"; return 1
}

start_vllm() {  # nodo  puerto  modelo  mem  carpeta_log
  local node=$1 port=$2 model=$3 mem=$4 dir=$5
  if [ "$(http "$node" "http://127.0.0.1:$port/v1/models")" = 200 ]; then echo "vLLM $model ya activo"; return 0; fi
  echo "arrancando vLLM $model (:$port)"
  docker exec -d "$node" bash -lc "$HFENV mkdir -p $LOGS/$dir; nohup vllm serve $model --host 0.0.0.0 --port $port --dtype bfloat16 --max-model-len 4096 --max-num-seqs 4 --gpu-memory-utilization $mem --enforce-eager > $LOGS/$dir/vllm.log 2>&1"
  wait_for "vLLM $model" 900 http "$node" "http://127.0.0.1:$port/v1/models" || { echo "  mira: tail -50 $LOGS/$dir/vllm.log"; return 1; }
}

start_litellm_fog() {
  if [ "$(http "$FOG" http://127.0.0.1:8002/health/liveliness)" = 200 ]; then echo "LiteLLM del Fog ya activo"; return 0; fi
  echo "arrancando LiteLLM en el Fog (:8002 -> vLLM :8001, desborde al Cloud)"
  docker exec -d -e LITELLM_MASTER_KEY="$KEY" "$FOG" bash -lc "mkdir -p $LOGS/fog; nohup litellm --config /opt/litellm/litellm_fog.yaml --host 0.0.0.0 --port 8002 > $LOGS/fog/litellm.log 2>&1"
  wait_for "LiteLLM del Fog" 180 http "$FOG" http://127.0.0.1:8002/health/liveliness || echo "  mira: tail -50 $LOGS/fog/litellm.log"
}

# para procesos por su linea de comandos leyendo /proc (no hace falta pkill). El patron lleva un corchete
# ([:]) para que el propio shell que ejecuta el bucle no se mate a si mismo.
stop_proc() {  # nodo  patron_con_corchete
  docker exec "$1" sh -c "for p in /proc/[0-9]*; do grep -qa '$2' \$p/cmdline 2>/dev/null && kill \${p#/proc/} 2>/dev/null; done; true"
}

restart_py() {  # recarga Gateway y Edge con el codigo nuevo (los vLLM y el LiteLLM del Fog no se tocan)
  echo "parando Gateway y Edge"
  stop_proc "$GW" 'gateway_adm[:]app'
  stop_proc "$EDGE" 'edge_facade[:]app'
  local i
  for i in $(seq 1 20); do   # esperar a que ambos dejen de responder; si no, start_* dira "ya activo" y no recargara nada
    [ "$(pyhttp "$GW" /opt/slocade/bin/python http://127.0.0.1:8003/healthz)" != 200 ] && \
    [ "$(pyhttp "$EDGE" python3 http://127.0.0.1:8000/healthz)" != 200 ] && break
    sleep 1
  done
  start_gateway && start_edge
}

start_gateway() {
  docker cp "$(srcf gateway_adm.py)" "$GW:/opt/slocade/gateway_adm.py" || return 1
  if [ "$(pyhttp "$GW" /opt/slocade/bin/python http://127.0.0.1:8003/healthz)" = 200 ]; then
    echo "Gateway ya activo (si has cambiado gateway_adm.py, reinicia el nodo para recargarlo)"; return 0; fi
  echo "arrancando Gateway-Adm (:8003)"
  docker exec -d -e FOG_URL=http://167.155.27.2:8002 -e FOG_METRICS_URL=http://167.155.27.2:8001 -e FOG_API_KEY="$KEY" \
    -e CLOUD_URL=http://167.155.37.2:8002 "$GW" sh -c "cd /opt/slocade && nohup /opt/slocade/bin/uvicorn gateway_adm:app --host 0.0.0.0 --port 8003 > /tmp/gateway.log 2>&1"
  wait_for "Gateway" 60 pyhttp "$GW" /opt/slocade/bin/python http://127.0.0.1:8003/healthz || echo "  mira: docker exec $GW tail -30 /tmp/gateway.log"
}

start_edge() {
  docker exec "$EDGE" mkdir -p /opt/slocade-edge || return 1
  for f in edge_facade.py sec.py audit.py rag.py router.py; do docker cp "$(srcf $f)" "$EDGE:/opt/slocade-edge/$f" || return 1; done
  if [ "$(pyhttp "$EDGE" python3 http://127.0.0.1:8000/healthz)" = 200 ]; then
    echo "Edge ya activo (si has cambiado el codigo, reinicia el nodo para recargarlo)"; return 0; fi
  echo "arrancando Edge-AI (:8000), RAG y router en modo sustituto ligero"
  docker exec -d -e GATEWAY_URL=http://167.155.47.1:8003 -e LOG_PATH="$EDGE_LOG" -e RAG_EMBEDDER=hash -e RAG_RERANKER=overlap \
    -e HF_HUB_OFFLINE=1 "$EDGE" sh -c "cd /opt/slocade-edge && nohup python3 -m uvicorn edge_facade:app --host 0.0.0.0 --port 8000 > /tmp/edge.log 2>&1"
  wait_for "Edge" 60 pyhttp "$EDGE" python3 http://127.0.0.1:8000/healthz || echo "  mira: docker exec $EDGE tail -30 /tmp/edge.log"
}

status() {
  echo "Cloud vLLM   :8002  $(http "$CLOUD" http://127.0.0.1:8002/v1/models)"
  echo "Fog vLLM     :8001  $(http "$FOG" http://127.0.0.1:8001/v1/models)"
  echo "Fog LiteLLM  :8002  $(http "$FOG" http://127.0.0.1:8002/health/liveliness)"
  echo "Gateway      :8003  $(pyhttp "$GW" /opt/slocade/bin/python http://127.0.0.1:8003/healthz)"
  echo "Edge         :8000  $(pyhttp "$EDGE" python3 http://127.0.0.1:8000/healthz)"
  echo "IoT -> Edge  (167.155.17.2:8000/health)  $(http "$IOT" http://167.155.17.2:8000/health)"
  echo "Edge -> Gateway /admission (lo que ve Q1):"
  docker exec "$EDGE" python3 -c "import urllib.request as u
try:
    print(u.urlopen('http://167.155.47.1:8003/admission',timeout=5).read().decode()[:600])
except Exception as e:
    print('  el Gateway no responde desde el Edge:', type(e).__name__)" 2>&1 | tail -3
}

# N peticiones WARNING a la vez desde el IoT-Client: con max_parallel_requests=2 en el LiteLLM del Fog,
# las que sobren deben desbordar al Cloud. Muestra la ruta de cada una y el upstream que registro el Edge.
burst() {
  local n=${1:-6} P BODY
  P=$(printf 'Industrial plant monitoring. Latest sensor readings (x):\\n- CNC-04 vibration: %s mm/s\\n- FURN-02 temperature: %s celsius\\n- HYD-07 pressure: 8.00 bar\\n- PAINT-01 humidity: 40.0 percent\\nReply in exactly two lines, with no markdown:\\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\\nREASON: <one sentence of at most 20 words quoting the key readings>' 3.0 60.0)
  BODY="{\"model\":\"Qwen/Qwen2.5-Coder-7B-Instruct\",\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"$P\"}]}],\"max_tokens\":48}"
  echo "--- $n peticiones WARNING simultaneas (rutas que ve el cliente)"
  docker exec "$IOT" sh -c "for i in \$(seq 1 $n); do curl -s -m 180 -D - -o /dev/null http://167.155.17.2:8000/v1/chat/completions -H 'content-type: application/json' -d '$BODY' | grep -i '^x-slocade-route' & done; wait" | sort | uniq -c
  echo "--- upstream registrado por el Edge en esas $n peticiones (fog, cloud, fog>cloud, deg)"
  docker exec "$EDGE" tail -n "$n" "$EDGE_LOG" | grep -o '"upstream": "[a-z>]*"' | sort | uniq -c
}

smoke() {
  for v in "1.0 60.0" "3.0 60.0" "5.0 60.0"; do
    set -- $v
    P=$(printf 'Industrial plant monitoring. Latest sensor readings (x):\\n- CNC-04 vibration: %s mm/s\\n- FURN-02 temperature: %s celsius\\n- HYD-07 pressure: 8.00 bar\\n- PAINT-01 humidity: 40.0 percent\\nReply in exactly two lines, with no markdown:\\nSEVERITY: <NOMINAL, WARNING, CRITICAL or COMPOUND_CRITICAL_FAULT>\\nREASON: <one sentence of at most 20 words quoting the key readings>' "$1" "$2")
    BODY="{\"model\":\"Qwen/Qwen2.5-Coder-7B-Instruct\",\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"text\",\"text\":\"$P\"}]}],\"max_tokens\":48}"
    echo "--- vibracion $1 mm/s, temperatura $2"
    docker exec "$IOT" curl -s -i -m 180 http://167.155.17.2:8000/v1/chat/completions -H 'content-type: application/json' -d "$BODY" \
      | grep -i -o -E '^x-slocade-[a-z]+: .*|"content":"[^"]*"|^HTTP/[0-9.]+ [0-9]+'
  done
}

case "${1:-}" in
  up)     start_cloud() { start_vllm "$CLOUD" 8002 Qwen/Qwen2.5-Coder-7B-Instruct 0.57 cloud; }
          start_fog()   { start_vllm "$FOG"   8001 Microsoft/Phi-3.5-mini-instruct 0.35 fog; }
          start_cloud && start_fog && start_litellm_fog && start_gateway && start_edge && { echo; status; } ;;
  restart) restart_py && { echo; status; } ;;
  status) status ;;
  burst)  burst "${2:-6}" ;;
  smoke)  smoke ;;
  *)      echo "uso: $0 up|restart|status|smoke|burst [N]"; exit 2 ;;
esac
