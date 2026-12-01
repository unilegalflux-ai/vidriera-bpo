#!/bin/bash
# VIDRIERA BPO - pantalla fija (usuario mint, arranca solo al prender).
sleep 5
# Pantalla siempre encendida
xset s off -dpms 2>/dev/null
xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/dpms-enabled -n -t bool -s false 2>/dev/null
xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/blank-on-ac -n -t int -s 0 2>/dev/null
xfconf-query -c xfce4-power-manager -p /xfce4-power-manager/inactivity-on-ac -n -t int -s 0 2>/dev/null
xfconf-query -c xfce4-screensaver -p /saver/enabled -n -t bool -s false 2>/dev/null
xfconf-query -c xfce4-screensaver -p /lock/enabled -n -t bool -s false 2>/dev/null
setxkbmap latam 2>/dev/null

# Volumen a 80 % para que la alarma se escuche
pactl set-sink-mute @DEFAULT_SINK@ 0 2>/dev/null; pactl set-sink-volume @DEFAULT_SINK@ 80% 2>/dev/null

# Juntador de datos (cada 30 s) y alarma
# (si se actualiza o se cae, vuelve a arrancar solo)
( while true; do python3 /opt/bpo/datos.py >>/tmp/datos.log 2>&1; sleep 5; done ) &

# Esperar internet (hasta 5 min); si no hay, avisar como conectarse
for i in $(seq 1 30); do
  curl -s --max-time 5 -o /dev/null https://www.google.com && break
  [ "$i" = 3 ] && notify-send -t 0 "Sin internet" "Enchufá el cable de red o conectá el WiFi (ícono abajo a la derecha)."
  sleep 10
done

# La vidriera en pantalla completa (si se cierra, vuelve a abrir sola)
while true; do
  firefox --kiosk file:///opt/bpo/vid/vidriera.html
  sleep 5
done
