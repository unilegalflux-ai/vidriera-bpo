#!/usr/bin/env python3
"""VIDRIERA BPO - junta los datos cada 30 segundos y los deja en /opt/bpo/vid/datos.js (la pagina lo lee).
- Vidrieras de los clientes: /opt/bpo/vidrieras.txt  (Nombre|enlace, lo carga AGREGAR_A_LA_VIDRIERA.cmd)
- Estado de los sitios: /opt/bpo/vid/estado.json (lo escribe monitor.sh)
- Pamela y Noticias: ultimos mensajes de sus canales ntfy (config.txt: NTFY_PAMELA, NTFY_NOTICIAS)
Si aparece una alerta nueva, suena la alarma."""
import json
import math
import os
import shutil
import struct
import subprocess
import time
import urllib.request
import wave

BASE = "/opt/bpo"
OUT = BASE + "/vid"
UA = {"User-Agent": "vidriera-bpo/1.0"}


def cfg():
    d = {}
    try:
        for l in open(BASE + "/config.txt", encoding="utf-8", errors="ignore"):
            l = l.strip()
            if l and not l.startswith("#") and "=" in l:
                k, v = l.split("=", 1)
                d[k.strip()] = v.strip()
    except OSError:
        pass
    return d


def lista(nombre):
    out = []
    try:
        for l in open(BASE + "/" + nombre, encoding="utf-8", errors="ignore"):
            l = l.strip().replace("\r", "")
            if not l or l.startswith("#") or "|" not in l:
                continue
            n, u = l.split("|", 1)
            if n.strip() and u.strip().startswith("http"):
                out.append((n.strip(), u.strip()))
    except OSError:
        pass
    return out


def traer(url, timeout=20):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


NOMBRES = {"job_confirmar_pedidos_web": "Confirmar pedidos web", "job_informe_matutino": "Informe de la mañana",
           "job_monitor_pedidos": "Monitor de pedidos", "job_remitos_trabados_tick": "Remitos trabados",
           "job_enriquez_tick": "Logística Enríquez", "job_cola_pdf": "Cola de remitos PDF", "job_reprocesar_cola": "Reintentos",
           "job_chequeo_saldo_ia_tick": "Saldo de la IA", "job_reclamos_sin_acusar_tick": "Reclamos sin acusar",
           "job_control_diario_tick": "Control diario", "job_digest_alertas": "Resumen de alertas", "job_cierre_dia_tick": "Cierre del día",
           "job_insumos_tick": "Insumos", "job_plan_produccion": "Plan de producción", "job_compras_semana_tick": "Lista de compras",
           "job_liquidacion_semanal_tick": "Liquidación semanal", "job_backup_data": "Copia de seguridad",
           "job_webhook_watchdog": "Vigilante de Telegram", "job_alerta_stock_bajo": "Stock bajo",
           "job_recepcion_proactiva": "Recepción de mercadería", "job_guard_conteo_ausente_tick": "Conteo ausente"}


def nombre_trabajo(n):
    if n in NOMBRES:
        return NOMBRES[n]
    n = n.replace("job_", "").replace("_tick", "").replace("_", " ")
    return n[:1].upper() + n[1:]


def desde_health(nombre, d):
    """Sistema sin GET /api/v1/vidriera: arma la vidriera con su /health publico (trabajos y si fallaron)."""
    jobs = d.get("jobs") or []
    mal = [j for j in jobs if j.get("estado") != "ok" or j.get("error")]
    odoo = d.get("odoo") or {}
    tg = d.get("telegram") or {}
    alertas = [{"texto": f"{nombre_trabajo(j.get('nombre', ''))}: {(j.get('error') or j.get('estado') or 'falló')[:90]}", "desde": j.get("ultima_corrida_art", "")} for j in mal]
    if isinstance(odoo, dict) and odoo.get("online") is False:
        alertas.append({"texto": "Odoo no responde", "desde": ""})
    if (tg.get("mas_viejo_min") or 0) > 15:
        alertas.append({"texto": f"Telegram atrasado: {tg.get('cola_pendientes', 0)} mensaje(s) sin salir", "desde": ""})
    ultima = max((j.get("ultima_corrida_art", "") for j in jobs), key=lambda x: (x[3:5], x[:2], x[6:]), default="")
    estado = "falla" if alertas else "bien"
    return {"cliente": nombre, "hora": time.strftime("%d/%m/%Y %H:%M"), "estado": estado, "alertas": alertas,
            "tarjetas": [{"titulo": "Trabajos de Hermes", "estado": estado,
                          "texto": "Todavía no tiene vidriera propia: se ve el estado de sus trabajos automáticos.",
                          "numeros": [{"valor": f"{len(jobs) - len(mal)}/{len(jobs)}", "etiqueta": "andan bien"},
                                      {"valor": str(len(mal)), "etiqueta": "con error"},
                                      {"valor": ultima or "–", "etiqueta": "última actividad"},
                                      {"valor": "sí" if odoo.get("online", True) else "NO", "etiqueta": "Odoo en línea"}]}],
            "eventos": [], "mapa": [],
            "agentes": [{"nombre": nombre_trabajo(j.get("nombre", "")), "cada": j.get("intervalo", ""),
                         "ultima": j.get("ultima_corrida_art", ""), "estado": "falló" if j in mal else "bien"} for j in jobs]}


def ntfy_ultimo(tema, etiqueta=None):
    """Ultimo mensaje publicado en el canal (ntfy guarda unas 12 horas). Devuelve dict o None.
    Con etiqueta: solo los mensajes que la llevan; sin etiqueta: solo los que no llevan ninguna."""
    if not tema:
        return None
    ultimo = None
    for l in traer(f"https://ntfy.sh/{tema}/json?poll=1&since=24h").splitlines():
        try:
            m = json.loads(l)
        except ValueError:
            continue
        tags = m.get("tags") or []
        if (etiqueta in tags) if etiqueta else not tags:
            if m.get("event") == "message" and m.get("message"):
                ultimo = m
    if not ultimo:
        return None
    texto = ultimo["message"]
    adj = ultimo.get("attachment") or {}
    if adj.get("url") and (str(adj.get("name", "")).endswith(".json") or "json" in str(adj.get("type", ""))):
        texto = traer(adj["url"])  # mensajes de mas de 4 KB: ntfy los guarda como archivo (dura 3 horas)
    try:
        d = json.loads(texto)
    except ValueError:
        d = {"texto": texto}
    d.setdefault("recibido", time.strftime("%d/%m %H:%M", time.localtime(ultimo.get("time", time.time()))))
    return d


def hacer_alarma(path):
    with wave.open(path, "w") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        frames = b""
        for nota in (880, 0, 880, 0, 1175):
            for i in range(int(22050 * 0.22)):
                v = int(12000 * math.sin(2 * math.pi * nota * i / 22050)) if nota else 0
                frames += struct.pack("<h", v)
        w.writeframes(frames)


def sonar(path):
    for prog in ("paplay", "pw-play", "aplay"):
        if shutil.which(prog):
            try:
                subprocess.run([prog, path], timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                continue


def version():
    """Cambia cuando llega una pagina nueva: la vidriera se recarga sola."""
    try:
        return int(os.path.getmtime(OUT + "/vidriera.html"))
    except OSError:
        return 0


def escribir(datos):
    tmp = OUT + "/datos.js.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("window.DATOS=" + json.dumps(datos, ensure_ascii=False) + ";")
    os.replace(tmp, OUT + "/datos.js")


def pagina_al_dia(c):
    """Cada 2 minutos: si en GitHub hay una pantalla nueva (vidriera.html), la baja sola. Sin esperar la media hora ni tocar el pendrive."""
    base = (c.get("ACTUALIZAR_DESDE") or "").rstrip("/")
    if not base:
        return
    import hashlib
    for l in traer(base + "/lista.txt?t=" + str(int(time.time()))).splitlines():
        partes = l.split()
        if len(partes) == 2 and partes[1] == "vidriera.html":
            destino = OUT + "/vidriera.html"
            try:
                actual = hashlib.sha256(open(destino, "rb").read()).hexdigest()
            except OSError:
                actual = ""
            if actual != partes[0]:
                with urllib.request.urlopen(urllib.request.Request(base + "/vidriera.html?t=" + str(int(time.time())), headers=UA), timeout=30) as r:
                    nuevo = r.read()
                if hashlib.sha256(nuevo).hexdigest() == partes[0]:
                    with open(destino + ".nuevo", "wb") as f:
                        f.write(nuevo)
                    os.replace(destino + ".nuevo", destino)


def estado_pantalla(c):
    """Cada hora (y al arrancar) avisa por ntfy qué versión de pantalla tiene la PC negra y cómo anduvo la última actualización.
    Así se puede saber desde afuera si la vidriera se está actualizando sola."""
    import hashlib
    tema = (c.get("NTFY_PAMELA") or "").strip()
    if not tema:
        return
    try:
        html = open(OUT + "/vidriera.html", "rb").read()
        sha = hashlib.sha256(html).hexdigest()[:12]
        import re
        m = re.search(rb'VERSION_PANTALLA="([^"]*)"', html)
        ver = m.group(1).decode() if m else "sin número"
    except OSError:
        sha, ver = "no hay", "no hay"
    try:
        dpy = hashlib.sha256(open(os.path.abspath(__file__), "rb").read()).hexdigest()[:12]
    except OSError:
        dpy = "?"
    try:
        ult = open("/var/log/bpo/actualizar.log", encoding="utf-8", errors="ignore").read().strip().splitlines()[-3:]
    except OSError:
        ult = ["no hay registro de actualizar"]
    cuerpo = json.dumps({"hora": time.strftime("%d/%m %H:%M"), "pantalla": ver, "html": sha, "datos_py": dpy, "actualizar": ult}, ensure_ascii=False).encode()
    req = urllib.request.Request("https://ntfy.sh/" + tema, data=cuerpo, headers={**UA, "Title": "Estado vidriera", "Tags": "estado-vidriera", "Priority": "min"})
    urllib.request.urlopen(req, timeout=20).read()


def main():
    os.makedirs(OUT, exist_ok=True)
    alarma = OUT + "/alarma.wav"
    if not os.path.exists(alarma):
        hacer_alarma(alarma)
    cache = {"pamela": None, "noticias": None, "tareas": None}
    ult_lento, ult_sonido, ult_pagina, ult_estado, vistas = 0, 0, 0, 0, set()
    while True:
        c = cfg()
        clientes = []
        for nombre, url in lista("vidrieras.txt"):
            try:
                d = json.loads(traer(url))
                if "jobs" in d and "tarjetas" not in d:
                    d = desde_health(nombre, d)
                clientes.append({"nombre": nombre, "ok": True, "data": d})
            except Exception as e:
                clientes.append({"nombre": nombre, "ok": False, "error": f"no responde ({type(e).__name__})"})
        if time.time() - ult_lento > 600:      # Pamela y Noticias: cada 10 minutos
            for k, tema, etiqueta in (("pamela", c.get("NTFY_PAMELA"), None), ("noticias", c.get("NTFY_NOTICIAS"), None),
                                      ("tareas", c.get("NTFY_PAMELA"), "tareas")):
                try:
                    nuevo = ntfy_ultimo(tema, etiqueta)
                    if nuevo:
                        cache[k] = nuevo
                except Exception:
                    pass
            ult_lento = time.time()
        if time.time() - ult_estado > 3600:
            try:
                estado_pantalla(c)
            except Exception:
                pass
            ult_estado = time.time()
        if time.time() - ult_pagina > 120:
            try:
                pagina_al_dia(c)
            except Exception:
                pass
            ult_pagina = time.time()
        try:
            sitios = json.load(open(OUT + "/estado.json", encoding="utf-8"))
        except Exception:
            sitios = {"hora": "", "sitios": []}
        # alertas juntas (para la barra roja y la alarma)
        alertas = []
        for s in sitios.get("sitios", []):
            if s.get("estado") == "caido":
                alertas.append({"de": s["nombre"], "texto": "no responde", "desde": sitios.get("hora", "")})
        for cl in clientes:
            if not cl["ok"]:
                alertas.append({"de": cl["nombre"], "texto": "la vidriera no responde", "desde": ""})
                continue
            for a in cl["data"].get("alertas", []) or []:
                alertas.append({"de": cl["nombre"], "texto": a.get("texto", ""), "desde": a.get("desde", "")})
        claves = {a["de"] + "|" + a["texto"] for a in alertas}
        nuevas = claves - vistas
        if nuevas and time.time() - ult_sonido > 60 and c.get("ALARMA_SONORA", "si").lower() != "no":
            sonar(alarma)
            ult_sonido = time.time()
        vistas = claves
        escribir({"hora": time.strftime("%d/%m/%Y %H:%M:%S"), "sitios": sitios.get("sitios", []), "sitios_hora": sitios.get("hora", ""),
                  "clientes": clientes, "alertas": alertas, "pamela": cache["pamela"], "noticias": cache["noticias"], "tareas": cache["tareas"],
                  "rotar_cada": int(c.get("SEGUNDOS_POR_PANTALLA", "20") or 20), "version": version()})
        time.sleep(30)


if __name__ == "__main__":
    main()
