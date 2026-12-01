#!/bin/bash
# NOTEBOOK BPO - se ejecuta como root en cada arranque (lo llama el menu de arranque).
# Tiene que ser rapido: el escritorio espera a que termine.
mkdir -p /var/log/bpo
exec >>/var/log/bpo/arranque.log 2>&1
echo "=== $(date '+%F %T') arranque"

SRC=/cdrom/bpo
[ -d "$SRC" ] || { echo "no encuentro $SRC"; exit 0; }

# 1. Copiar programas y configuracion (siempre, asi valen los cambios hechos desde Windows)
mkdir -p /opt/bpo /var/lib/bpo
for f in "$SRC"/*.sh "$SRC"/*.txt "$SRC"/*.py; do
  [ -f "$f" ] || continue
  tr -d '\r' < "$f" > "/opt/bpo/$(basename "$f")"
done
chmod 755 /opt/bpo/*.sh /opt/bpo/*.py
chmod 644 /opt/bpo/*.txt
# La vidriera (pagina + datos): carpeta del usuario mint, que es el que la muestra
mkdir -p /opt/bpo/vid
cp -f "$SRC"/vidriera.html /opt/bpo/vid/ 2>/dev/null
chown -R mint: /opt/bpo/vid; chmod 755 /opt/bpo/vid
set -a; . <(grep -E '^[A-Z_]+=' /opt/bpo/config.txt); set +a

# 2. rclone (copias de Drive)
if [ -f "$SRC/rclone" ] && ! cmp -s "$SRC/rclone" /usr/local/bin/rclone; then
  install -m 755 "$SRC/rclone" /usr/local/bin/rclone
fi

# 3. Hora de Cordoba, idioma castellano, teclado latinoamericano
ln -sf /usr/share/zoneinfo/America/Argentina/Cordoba /etc/localtime
echo America/Argentina/Cordoba > /etc/timezone
if ! locale -a 2>/dev/null | grep -qi '^es_AR.utf'; then
  sed -i 's/^# *es_AR.UTF-8/es_AR.UTF-8/' /etc/locale.gen 2>/dev/null
  grep -q '^es_AR.UTF-8' /etc/locale.gen 2>/dev/null || echo 'es_AR.UTF-8 UTF-8' >> /etc/locale.gen
  locale-gen es_AR.UTF-8 >/dev/null 2>&1
fi
printf 'LANG=es_AR.UTF-8\nLANGUAGE=es_AR:es\nLC_ALL=\n' > /etc/default/locale
cat > /etc/default/keyboard <<'EOF'
XKBMODEL="pc105"
XKBLAYOUT="latam"
XKBVARIANT=""
XKBOPTIONS=""
BACKSPACE="guess"
EOF
mkdir -p /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/00-teclado.conf <<'EOF'
Section "InputClass"
    Identifier "teclado"
    MatchIsKeyboard "on"
    Option "XkbLayout" "latam"
EndSection
EOF

# 4. Usuarios: chicos (estudio) y bpo (carga de datos). "mint" es la pantalla fija.
crear_usuario() {
  local u=$1 clave=$2 nombre=$3
  if ! id "$u" >/dev/null 2>&1; then
    useradd -m -s /bin/bash -c "$nombre" "$u"
    echo "$u:$clave" | chpasswd
    echo "usuario $u creado"
  fi
}
# (sin usuarios extra: la Samsung es solo vidriera)

autostart() {  # usuario  nombre  comando
  local u=$1 n=$2 cmd=$3 h
  h=$(getent passwd "$u" | cut -d: -f6); [ -d "$h" ] || return
  mkdir -p "$h/.config/autostart"
  cat > "$h/.config/autostart/$n.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$n
Exec=$cmd
X-GNOME-Autostart-enabled=true
EOF
  chown -R "$u:" "$h/.config"
}
autostart mint bpo-tablero /opt/bpo/tablero.sh
# El instalador de Mint no tiene sentido aca (no hay disco): sacarlo del escritorio
rm -f /home/mint/Desktop/ubiquity*.desktop /home/mint/Escritorio/ubiquity*.desktop 2>/dev/null


# 6. Tareas automaticas: vigilancia de sitios y copia nocturna
cat > /etc/systemd/system/bpo-monitor.service <<'EOF'
[Unit]
Description=BPO - vigilar sitios de clientes
[Service]
Type=oneshot
ExecStart=/opt/bpo/monitor.sh
EOF
cat > /etc/systemd/system/bpo-monitor.timer <<EOF
[Unit]
Description=BPO - vigilar sitios cada ${MINUTOS_MONITOR:-5} minutos
[Timer]
OnBootSec=2min
OnUnitActiveSec=${MINUTOS_MONITOR:-5}min
[Install]
WantedBy=timers.target
EOF
# Actualizacion sola desde internet: al minuto de prender y despues cada 30 minutos
cat > /etc/systemd/system/bpo-actualizar.service <<'EOF'
[Unit]
Description=BPO - actualizar la vidriera desde internet
[Service]
Type=oneshot
ExecStart=/opt/bpo/actualizar.sh
EOF
cat > /etc/systemd/system/bpo-actualizar.timer <<EOF
[Unit]
Description=BPO - buscar cambios de la vidriera cada ${MINUTOS_ACTUALIZAR:-30} minutos
[Timer]
OnBootSec=1min
OnUnitActiveSec=${MINUTOS_ACTUALIZAR:-30}min
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable bpo-monitor.timer bpo-actualizar.timer >/dev/null 2>&1
systemctl start --no-block bpo-monitor.timer bpo-actualizar.timer
systemctl disable --now bpo-copia.timer >/dev/null 2>&1; rm -f /etc/systemd/system/bpo-copia.*

# Firefox: sin pantallas de bienvenida ni avisos, y con permiso para sonar
for d in /usr/lib/firefox/distribution /etc/firefox/policies; do
  mkdir -p "$d"
  cat > "$d/policies.json" <<'EOF'
{"policies":{"DisableTelemetry":true,"DisableFirefoxStudies":true,"DontCheckDefaultBrowser":true,
 "OverrideFirstRunPage":"","OverridePostUpdatePage":"","DisableAppUpdate":true,"PasswordManagerEnabled":false,
 "UserMessaging":{"WhatsNew":false,"ExtensionRecommendations":false,"FeatureRecommendations":false,"UrlbarInterventions":false,"SkipOnboarding":true,"MoreFromMozilla":false,"FirefoxLabs":false,"Locked":true},
 "Permissions":{"Autoplay":{"Default":"allow-audio-video"}},
 "Preferences":{"datareporting.policy.dataSubmissionPolicyBypassNotification":{"Value":true,"Status":"locked"},
  "browser.aboutwelcome.enabled":{"Value":false,"Status":"locked"},
  "browser.sessionstore.resume_from_crash":{"Value":false,"Status":"locked"}}}}
EOF
done

# 7. Que no se suspenda nunca (funciona las 24 horas)
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\nIdleAction=ignore\n' > /etc/systemd/logind.conf.d/bpo.conf
systemctl mask --now sleep.target suspend.target hibernate.target hybrid-sleep.target >/dev/null 2>&1

# 8. Lo que necesita internet (castellano completo, herramientas) se hace solo, una vez
if [ ! -f /var/lib/bpo/red-ok ]; then
  systemd-run --unit=bpo-red --no-block /opt/bpo/configurar-red.sh >/dev/null 2>&1
fi
# 9. (quitado) Ya no se escribe nada grande en el pendrive: el sistema corre en memoria.
# 10. Abrir el escritorio y la vidriera.
#     systemd.run hace que el arranque se quede en kernel-command-line.target;
#     aca se pide el arranque grafico completo (sin esperar, para no trabarse).
systemctl --no-block start graphical.target
echo "listo"
exit 0
