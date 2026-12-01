#!/bin/bash
# VIDRIERA BPO - se actualiza sola desde internet (sin sacar el pendrive).
# Baja la lista de archivos publicada (lista.txt: sha256  nombre) y cambia solo los que cambiaron.
# Nunca toca config.txt, vidrieras.txt ni sitios.txt (datos propios: quedan solo en el pendrive).
# Si algo falla, sigue andando la version que ya tiene.
set -a; . <(grep -E '^[A-Z_]+=' /opt/bpo/config.txt); set +a
BASE="${ACTUALIZAR_DESDE:-https://raw.githubusercontent.com/unilegalflux-ai/vidriera-bpo/main}"
LOG=/var/log/bpo/actualizar.log; mkdir -p /var/log/bpo
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
log(){ echo "$(date '+%d/%m %H:%M') $*" >> "$LOG"; }

curl -sfL --max-time 30 "$BASE/lista.txt?t=$(date +%s)" -o "$TMP/lista.txt" || { log "sin lista (sin internet o sin repositorio)"; exit 0; }
cambios=0
while read -r sum nombre; do
  [ -z "$sum" ] || [ -z "$nombre" ] && continue
  case "$nombre" in config.txt|vidrieras.txt|sitios.txt|*/*|.*) continue ;; esac   # nunca los propios (claves, canales, direcciones de clientes) ni rutas raras
  case "$nombre" in vidriera.html) destino=/opt/bpo/vid/vidriera.html ;; *.sh|*.py|*.txt) destino=/opt/bpo/$nombre ;; *) continue ;; esac
  actual=$(sha256sum "$destino" 2>/dev/null | cut -d' ' -f1)
  [ "$actual" = "$sum" ] && continue
  curl -sfL --max-time 60 "$BASE/$nombre?t=$(date +%s)" -o "$TMP/$nombre" || { log "no pude bajar $nombre"; continue; }
  [ "$(sha256sum "$TMP/$nombre" | cut -d' ' -f1)" = "$sum" ] || { log "$nombre llego distinto, no lo uso"; continue; }
  tr -d '\r' < "$TMP/$nombre" > "$destino.nuevo" && mv -f "$destino.nuevo" "$destino"
  case "$nombre" in *.sh|*.py) chmod 755 "$destino" ;; *) chmod 644 "$destino" ;; esac
  [ "$nombre" = vidriera.html ] && chown mint: "$destino"
  [ "$nombre" = datos.py ] && pkill -f /opt/bpo/datos.py   # tablero.sh lo vuelve a arrancar solo
  log "actualizado $nombre"; cambios=$((cambios+1))
done < "$TMP/lista.txt"
[ "$cambios" -gt 0 ] && log "listo: $cambios archivo(s) nuevos"
exit 0
