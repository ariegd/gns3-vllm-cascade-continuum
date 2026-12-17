#!/usr/bin/env bash
# bind_gns3.sh — enlaza carpetas del anfitrión con los volúmenes de los nodos Docker de GNS3.
#
# REQUISITO PREVIO: cada ruta de abajo debe estar declarada en "extra_volumes" del nodo
# (en el .gns3 o en la plantilla). El script lo comprueba y avisa si falta.
#
# Uso (con el proyecto ABIERTO y los nodos PARADOS):
#   ./bind_gns3.sh               # crea los montajes y las entradas de /etc/fstab
#   ./bind_gns3.sh --purge-old   # además elimina montajes y fstab del proyecto anterior
#   FORCE=1 ./bind_gns3.sh       # monta aunque no detecte el volumen declarado
set -euo pipefail

PROJ="c09b3a48-80e0-41be-968c-f9906799e101"
OLD_PROJ="78466838-4fdb-4cfe-a0e8-9d6f081ddbfe"   # solo se usa con --purge-old
BASE="/home/dsa/GNS3/projects/${PROJ}/project-files/docker"
FORCE="${FORCE:-0}"

HF_HUB="/home/dsa/.cache/huggingface/hub"          # solo 'hub': no expone el token de HF
POC="/home/dsa/cascade_poc"
IOT_TOKENIZER_DIR="${HF_HUB}/models--Qwen--Qwen2.5-Coder-7B-Instruct"  # tokenizador local para GuideLLM (--processor); cámbialo si usas otro

# Formato: "ruta_anfitrion:modo" (ro = solo lectura, rw = lectura y escritura).
# La ruta dentro del contenedor es la misma que en el anfitrión.
declare -A VOLS=(
  ["Cloud-vLLM"]="${HF_HUB}:ro ${POC}/logs/cloud:rw"
  ["Fog-vLLM"]="${HF_HUB}:ro ${POC}/logs/fog:rw"
  ["Gateway-Adm"]="${POC}/configs:ro ${POC}/app_gateway:ro ${POC}/logs/gateway:rw"
  ["Edge-AI"]="${HF_HUB}:ro ${POC}/datasets:ro ${POC}/configs:ro ${POC}/app_edge:ro ${POC}/logs/edge:rw"
  ["IoT-Client"]="${POC}/datasets:ro ${IOT_TOKENIZER_DIR}:ro ${POC}/logs/iot:rw"
)
ORDER=(Cloud-vLLM Fog-vLLM Gateway-Adm Edge-AI IoT-Client)

die()  { echo "[ERROR] $*" >&2; exit 1; }
warn() { echo "[AVISO] $*" >&2; }

[[ -d "$HF_HUB" ]] || die "No existe la caché de Hugging Face: $HF_HUB"
[[ -d "$BASE" ]]   || die "No existe $BASE (¿proyecto abierto en GNS3?)"

# --- Limpieza opcional del proyecto anterior ---------------------------------
if [[ "${1:-}" == "--purge-old" ]]; then
  echo "[INFO] Eliminando montajes y entradas de fstab del proyecto ${OLD_PROJ}"
  sudo cp /etc/fstab "/etc/fstab.bak.$(date +%s)"
  findmnt -rn -o TARGET | grep -F "$OLD_PROJ" | sort -r | while read -r m; do
    sudo umount "$m" || warn "No se pudo desmontar $m"
  done
  sudo sed -i "\#${OLD_PROJ}#d" /etc/fstab
fi

# --- Funciones ----------------------------------------------------------------
find_container() {
  # Busca el contenedor del nodo (parado o en marcha) dentro de este proyecto.
  docker ps -a --format '{{.Names}}' | grep -F "$PROJ" | grep -F ".$1." | head -n1 || true
}

mounted_sources() {
  docker inspect -f '{{range .Mounts}}{{.Source}}{{"\n"}}{{end}}' "$1"
}

bind_one() {
  local src="$1" dst="$2" mode="$3"
  mkdir -p "$src"
  if ! mountpoint -q "$dst"; then
    sudo mount --bind "$src" "$dst"
    [[ "$mode" == "ro" ]] && sudo mount -o remount,bind,ro "$dst"
  fi
  local line="${src} ${dst} none bind,${mode},nofail 0 0"
  if ! grep -qF " ${dst} none " /etc/fstab; then
    echo "$line" | sudo tee -a /etc/fstab >/dev/null
  fi
}

# --- Bucle principal ------------------------------------------------------------
missing=0
for NODE in "${ORDER[@]}"; do
  CNAME="$(find_container "$NODE")"
  if [[ -z "$CNAME" ]]; then
    warn "$NODE: no hay contenedor en el proyecto $PROJ (¿proyecto abierto?)"
    missing=1
    continue
  fi

  SOURCES="$(mounted_sources "$CNAME")"
  UUID="$(grep -oP 'project-files/docker/\K[^/]+' <<<"$SOURCES" | head -n1 || true)"
  if [[ -z "$UUID" ]]; then
    warn "$NODE: no se pudo obtener el UUID del nodo desde $CNAME"
    missing=1
    continue
  fi

  for ENTRY in ${VOLS[$NODE]}; do
    SRC="${ENTRY%:*}"
    MODE="${ENTRY##*:}"
    DST="${BASE}/${UUID}${SRC}"

    if ! grep -qxF "$DST" <<<"$SOURCES" && [[ "$FORCE" != "1" ]]; then
      warn "$NODE: ${SRC} no figura como extra_volume del nodo (falta declararla en el .gns3 y reabrir el proyecto)"
      missing=1
      continue
    fi

    [[ -d "$DST" ]] || mkdir -p "$DST"
    bind_one "$SRC" "$DST" "$MODE"
    echo "[OK] $NODE ($UUID) -> $SRC [$MODE]"
  done
done

echo
if [[ "$missing" -ne 0 ]]; then
  warn "Hay volúmenes sin enlazar. Revisa los avisos de arriba antes de arrancar los nodos."
fi

cat <<EOF
Siguiente paso: arranca los nodos en este orden (Cloud-vLLM primero, luego Fog-vLLM).
Dentro de Edge, Fog y Cloud usa:
  export HF_HUB_CACHE=${HF_HUB}
  export HF_HUB_OFFLINE=1
  export HF_HOME=/tmp/hf
Comprobación de solo lectura (debe fallar):
  touch ${HF_HUB}/prueba
EOF
