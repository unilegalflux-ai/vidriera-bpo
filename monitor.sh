#!/bin/bash
# VIDRIERA BPO - revisa si los sitios de los clientes responden y avisa al celular si cambia algo.
# Deja el resultado en /opt/bpo/vid/estado.json (lo muestra la vidriera).
set -a; . <(grep -E '^[A-Z_]+=' /opt/bpo/config.txt); set +a
EST=/var/lib/bpo/monitor; mkdir -p "$EST" /opt/bpo/vid
ahora=$(date '+%d/%m %H:%M')

avisar() {  # titulo  mensaje  prioridad
  [ -n "$NTFY_TEMA" ] || return
  curl -s --max-time 20 -H "Title: $1" -H "Priority: $3" -d "$2" "https://ntfy.sh/$NTFY_TEMA" >/dev/null
}

# Si la PC no tiene internet, no culpar a los clientes (al arrancar, esperar hasta 2 minutos)
sin_red=1
for i in 1 2 3 4 5 6; do
  curl -s --max-time 15 -o /dev/null https://www.google.com && { sin_red=; break; }
  sleep 20
done

TSV=$(mktemp)
while IFS='|' read -r nombre url; do
  nombre=$(echo "$nombre" | tr -d '\r' | xargs); url=$(echo "$url" | tr -d '\r' | xargs)
  [ -z "$nombre" ] || [ -z "$url" ] || [[ "$nombre" == \#* ]] && continue
  clave=$(echo "$nombre" | md5sum | cut -c1-10)
  if [ -n "$sin_red" ]; then
    estado="sin-red"
  else
    estado="caido"
    for intento in 1 2; do
      cuerpo=$(curl -s --max-time 30 -L -w '\n%{http_code}' "$url")
      code=$(echo "$cuerpo" | tail -1)
      if [ "$code" -ge 200 ] 2>/dev/null && [ "$code" -lt 500 ]; then
        estado="ok"
        echo "$cuerpo" | grep -q '"degradado"' && estado="atencion"
        break
      fi
      sleep 15
    done
  fi
  antes=$(cat "$EST/$clave" 2>/dev/null)
  if [ "$estado" != "sin-red" ] && [ -n "$antes" ] && [ "$estado" != "$antes" ]; then
    case "$estado" in
      caido)    avisar "CAIDO: $nombre" "$nombre no responde ($url). Revisar antes que el cliente." urgent ;;
      atencion) avisar "Con problemas: $nombre" "$nombre responde pero dice que algo anda mal. Mirar la vidriera." high ;;
      ok)       avisar "Volvio: $nombre" "$nombre responde de nuevo." default ;;
    esac
  fi
  [ "$estado" != "sin-red" ] && echo "$estado" > "$EST/$clave"
  printf '%s\t%s\n' "$nombre" "$estado" >> "$TSV"
done < /opt/bpo/sitios.txt

python3 - "$TSV" "$ahora" <<'EOF'
import json, os, sys
filas = [l.rstrip("\n").split("\t") for l in open(sys.argv[1], encoding="utf-8") if "\t" in l]
tmp = "/opt/bpo/vid/estado.json.tmp"
json.dump({"hora": sys.argv[2], "sitios": [{"nombre": n, "estado": e} for n, e in filas]}, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
os.chmod(tmp, 0o644); os.replace(tmp, "/opt/bpo/vid/estado.json")
EOF
rm -f "$TSV"
