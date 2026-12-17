#!/usr/bin/env bash
set -euo pipefail

PROJ="78466838-4fdb-4cfe-a0e8-9d6f081ddbfe"
BASE="/home/dsa/GNS3/projects/${PROJ}/project-files/docker"

declare -A VOLS=(
  ["IoT-Client"]="/home/dsa/cascade_poc/datasets /home/dsa/cascade_poc/logs/iot"
  ["Edge-AI"]="/home/dsa/.cache/huggingface /home/dsa/cascade_poc/datasets /home/dsa/cascade_poc/configs /home/dsa/cascade_poc/app_edge /home/dsa/cascade_poc/logs/edge"
  ["Gateway-Adm"]="/home/dsa/cascade_poc/configs /home/dsa/cascade_poc/app_gateway /home/dsa/cascade_poc/logs/gateway"
  ["Fog-vLLM"]="/home/dsa/.cache/huggingface /home/dsa/cascade_poc/logs/fog"
  ["Cloud-vLLM"]="/home/dsa/.cache/huggingface /home/dsa/cascade_poc/logs/cloud"
)

for NODE in "${!VOLS[@]}"; do
  CNAME="GNS3.${NODE}.${PROJ}"
  UUID=$(docker inspect -f '{{range .Mounts}}{{.Source}}{{"\n"}}{{end}}' "$CNAME" 2>/dev/null | grep -oP 'project-files/docker/\K[^/]+' | head -n1 || true)

  if [[ -z "$UUID" ]]; then
    echo "[ERROR] Contenedor $CNAME no encontrado o detenido."
    continue
  fi

  for SRC in ${VOLS[$NODE]}; do
    DST="${BASE}/${UUID}${SRC}"
    mkdir -p "$SRC"
    sudo mkdir -p "$DST"

    if ! mountpoint -q "$DST"; then
      sudo mount --bind "$SRC" "$DST"
    fi

    FSTAB_LINE="${SRC} ${DST} none bind 0 0"
    if ! grep -qxF "$FSTAB_LINE" /etc/fstab; then
      echo "$FSTAB_LINE" | sudo tee -a /etc/fstab >/dev/null
    fi
    echo "[OK] $NODE ($UUID) -> $SRC"
  done
done

sudo mount -a
