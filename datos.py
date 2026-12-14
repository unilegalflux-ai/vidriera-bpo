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
import sys
import time
import unicodedata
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
    global _marcado_ok
    if not _marcado_ok:   # esta versión arrancó y escribió datos: queda marcada como buena
        try:
            import hashlib
            with open(OUT + "/datos_ok", "w", encoding="utf-8") as f:
                f.write(hashlib.sha256(open(os.path.abspath(__file__), "rb").read()).hexdigest())
            _marcado_ok = True
        except OSError:
            pass


_marcado_ok = False


def pagina_al_dia(c):
    """Cada 2 minutos: si en GitHub hay una pantalla nueva (vidriera.html), la baja sola. Sin esperar la media hora ni tocar el pendrive."""
    base = (c.get("ACTUALIZAR_DESDE") or "").rstrip("/")
    if not base:
        return
    import hashlib
    for l in traer(base + "/lista.txt?t=" + str(int(time.time()))).splitlines():
        partes = l.split()
        if len(partes) == 2 and partes[1] == "datos.py":
            propio = os.path.abspath(__file__)
            try:
                actual = hashlib.sha256(open(propio, "rb").read()).hexdigest()
            except OSError:
                actual = ""
            intento = (open(OUT + "/datos_intento", encoding="utf-8").read().strip() if os.path.exists(OUT + "/datos_intento") else "")
            bueno = (open(OUT + "/datos_ok", encoding="utf-8").read().strip() if os.path.exists(OUT + "/datos_ok") else "")
            if actual != partes[0] and not (intento == partes[0] and bueno != partes[0]):   # si esa versión ya falló, no se reintenta
                with urllib.request.urlopen(urllib.request.Request(base + "/datos.py?t=" + str(int(time.time())), headers=UA), timeout=30) as r:
                    nuevo = r.read()
                if hashlib.sha256(nuevo).hexdigest() == partes[0]:
                    compile(nuevo, "datos.py", "exec")
                    destino = OUT + "/datos_nuevo.py"
                    with open(destino + ".tmp", "wb") as f:
                        f.write(nuevo)
                    os.replace(destino + ".tmp", destino)
                    with open(OUT + "/datos_intento", "w", encoding="utf-8") as f:
                        f.write(partes[0])
                    os.execv(sys.executable, [sys.executable, destino])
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



# ---------------- vigilancia del reparto (rastro, detenido, desvío, puntos de carga) ----------------
def _nm(x):
    x = unicodedata.normalize("NFD", str(x or "").lower())
    return "".join(ch for ch in x if unicodedata.category(ch) != "Mn").strip()


def _dist(a, b):
    """metros entre dos puntos (lat, lon)"""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371000 * 2 * math.asin(math.sqrt(h))


def _dist_tramo(p, a, b):
    """metros desde p hasta el tramo recto a-b (aproximado, alcanza para una ciudad)"""
    k = math.cos(math.radians(p[0]))
    ax, ay, bx, by, px, py = a[1] * k, a[0], b[1] * k, b[0], p[1] * k, p[0]
    dx, dy = bx - ax, by - ay
    t = 0 if dx == dy == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return _dist(p, (ay + t * dy, (ax + t * dx) / k))


def _edad_min(v):
    """'hace 1 h 38 min' -> 98; 'recién' -> 0; sin dato -> None"""
    v = str(v or "").lower()
    if not v or v in ("—", "-", "–"):
        return None
    if "reci" in v or "ahora" in v:
        return 0
    import re
    h = re.search(r"(\d+)\s*h", v)
    m = re.search(r"(\d+)\s*min", v)
    if not h and not m:
        return None
    return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0)


PUNTOS_CARGA_DEF = "11 de Septiembre@-31.4437293,-64.1482679;El Retoño"
_km_cache = {}


def km_ruta(pts):
    """km por calles entre los puntos en orden (OSRM); si no responde, línea recta x 1,3. Devuelve (km, 'calles'|'recta')."""
    pts = [p for p in pts if p]
    if len(pts) < 2:
        return None, None
    clave = tuple((round(a, 4), round(b, 4)) for a, b in pts)
    if clave in _km_cache:
        return _km_cache[clave]
    try:
        url = "https://router.project-osrm.org/route/v1/driving/" + ";".join("%.6f,%.6f" % (b, a) for a, b in pts) + "?overview=false"
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=10) as r:
            j = json.loads(r.read())
        res = (round(j["routes"][0]["distance"] / 1000, 1), "calles")
    except Exception:
        res = (round(sum(_dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1)) * 1.3 / 1000, 1), "recta")
    if len(_km_cache) > 200:
        _km_cache.clear()
    _km_cache[clave] = res
    return res


def _hhmm(t):
    return time.strftime("%H:%M", time.localtime(t))


def vigilar_reparto(clientes, c, est):
    """Mira la posición del chofer cada 30 s. Devuelve (alertas, datos para la pantalla).
    Reglas: GPS de más de 15 min = sin señal (nunca 'detenido'); detenido = GPS al día y sin moverse
    fuera de una parada o punto de carga; desvío = lejos del camino entre la última entrega y la próxima (estimado)."""
    hoy = time.strftime("%Y-%m-%d")
    if est.get("dia") != hoy:
        guardar = est.get("puntos", {})
        est.clear()
        est.update({"dia": hoy, "circ": {}, "puntos": guardar})
    est.setdefault("puntos", {})
    ahora = time.time()
    det_min = float(c.get("MINUTOS_DETENIDO", "20") or 20)
    desv_m = float(c.get("KM_DESVIO", "2") or 2) * 1000
    nombres_carga, extra = [], {}
    for x in (c.get("PUNTOS_CARGA") or PUNTOS_CARGA_DEF).split(";"):
        x = x.strip()
        if "@" in x:
            n, ll = x.split("@", 1)
            try:
                la, lo = (float(v) for v in ll.split(","))
                extra[n.strip()] = (la, lo)
            except ValueError:
                pass
            x = n.strip()
        if x:
            nombres_carga.append(x)
    alertas, salida = [], {}
    for cl in clientes:
        if not cl.get("ok"):
            continue
        d = cl["data"]
        mp = d.get("mapa") or []
        coords = {}
        for m in mp:
            if m.get("tipo") in ("parada", "carga") and m.get("lat") is not None:
                coords[_nm(str(m.get("texto", "")).split(":")[0])] = (m["lat"], m["lon"])
        choferes = [m for m in mp if m.get("tipo") == "chofer" and m.get("lat") is not None]
        for t in d.get("tarjetas") or []:
            tit = str(t.get("titulo", ""))
            if "🚚" not in tit or "circuito" not in tit.lower() or "paradas" not in t:
                continue
            partes = [p.strip() for p in tit.replace("🚚", "").split("·")]
            circ, chofer = partes[0], " · ".join(partes[1:])
            color = circ.replace("Circuito", "").strip()
            m = next((m for m in choferes if "(" + color + ")" in str(m.get("texto", ""))), None)
            if m is None and chofer:
                m = next((m for m in choferes if chofer.split(" ")[0] in str(m.get("texto", ""))), None)
            if m is None and len(choferes) == 1:
                m = choferes[0]
            edad = next((_edad_min(n.get("valor")) for n in t.get("numeros") or [] if n.get("etiqueta") == "ubicación"), None)
            paradas = t.get("paradas") or []
            entregada = lambda p: "entregad" in _nm(p.get("estado"))
            pend = [p for p in paradas if not entregada(p)]
            activo = bool(pend) and any(p.get("hora") for p in paradas)   # ya salió y le quedan paradas
            clave = cl["nombre"] + "|" + circ
            s = est["circ"].setdefault(clave, {"rastro": [], "carga": {}, "ev": {}})
            pos = (m["lat"], m["lon"]) if m is not None and edad is not None and edad <= 15 else None
            r = s["rastro"]
            if pos:
                tpos = ahora - edad * 60
                if not r or (tpos > r[-1][0] + 20 and (_dist((r[-1][1], r[-1][2]), pos) > 40 or tpos - r[-1][0] > 300)):
                    r.append([round(tpos), pos[0], pos[1]])
                    del r[:-600]
            quieto = None
            if pos and r:
                qd = r[-1][0]
                for q in reversed(r):
                    if _dist((q[1], q[2]), pos) <= 120:
                        qd = q[0]
                    else:
                        break
                quieto = (ahora - qd) / 60
            # puntos de carga: se mide cuánto tiempo pasa dentro de un radio de 200 m (estimado por GPS)
            puntos = {}
            for n in nombres_carga:
                k = next((k for k in coords if _nm(n) in k or k in _nm(n)), None)
                if k:                       # lo que manda Enríquez hoy manda; se recuerda para los días siguientes
                    est["puntos"][n] = list(coords[k])
                if n in est["puntos"]:
                    puntos[n] = tuple(est["puntos"][n])
                elif n in extra:
                    puntos[n] = extra[n]
            for n, pc in puntos.items():
                vis = s["carga"].setdefault(n, [])
                if pos:
                    dentro = _dist(pos, pc) <= 200
                    abierta = vis and vis[-1][1] is None
                    if dentro and not abierta:
                        vis.append([round(ahora - edad * 60), None])
                    elif not dentro and abierta:
                        vis[-1][1] = round(ahora - edad * 60)
            todos = list(coords.values()) + list(puntos.values())
            cerca = bool(pos) and any(_dist(pos, q) <= 250 for q in todos)
            # tramo previsto: de la última entrega a la próxima parada
            hechas = sorted([p for p in paradas if entregada(p) and p.get("hora")], key=lambda p: p["hora"])
            prox = next((p for p in pend if "va para" in _nm(p.get("estado"))), None) or (sorted(pend, key=lambda p: p.get("n") or 0)[0] if pend else None)
            a = coords.get(_nm(hechas[-1]["nombre"])) if hechas else None
            b = coords.get(_nm(prox["nombre"])) if prox else None
            if prox and any(_nm(n) in _nm(prox["nombre"]) and s["carga"].get(n) for n in puntos):
                b = None   # la "próxima" es un punto de carga donde ya estuvo: no hay tramo para comparar
            desvio_m = _dist_tramo(pos, a, b) if (pos and a and b) else None
            ev = s["ev"]
            inicio = next(iter(puntos.values()), None)
            orden = [coords.get(_nm(p["nombre"])) for p in sorted(paradas, key=lambda p: p.get("n") or 0)]
            km_tot, fuente = km_ruta([inicio] + orden)
            visit = [coords.get(_nm(p["nombre"])) for p in sorted([p for p in paradas if p.get("hora") and "va para" not in _nm(p.get("estado"))], key=lambda p: p["hora"])]
            km_hec, _ = km_ruta([inicio] + visit + ([pos] if pos else [])) if visit else (0.0, fuente)

            def evento(tipo, cond, inicio, texto):
                if cond:
                    ev.setdefault(tipo, inicio)
                    alertas.append({"de": cl["nombre"], "texto": texto(ev[tipo]), "desde": _hhmm(ev[tipo]), "reparto": tipo})
                else:
                    ev.pop(tipo, None)

            evento("sin_senal", activo and (edad is None or edad > 15) and c.get("ALARMA_SIN_SENAL", "si").lower() != "no",
                   ahora - (edad or 0) * 60,
                   lambda i: circ + ": dejó de compartir la ubicación (última de las " + _hhmm(i) + ")")
            evento("detenido", activo and bool(pos) and not cerca and quieto is not None and quieto >= det_min,
                   ahora - (quieto or 0) * 60,
                   lambda i: circ + ": detenido desde las " + _hhmm(i) + " en un lugar que no es parada ni punto de carga")
            evento("desvio", activo and desvio_m is not None and desvio_m > desv_m and _dist(pos, b) > 1000 and not cerca,
                   ahora,
                   lambda i: circ + ": posible desvío de la ruta prevista desde las " + _hhmm(i) + " (entre " + hechas[-1]["nombre"] + " y " + prox["nombre"] + ", estimado)")
            salida[clave] = {
                "cliente": cl["nombre"], "circ": circ,
                "rastro": [[_hhmm(q[0]), q[1], q[2]] for q in r[-300:]],
                "gps_min": edad, "quieto_min": None if quieto is None else round(quieto),
                "en_parada": cerca, "desvio_km": None if desvio_m is None else round(desvio_m / 1000, 1),
                "carga": [{"nombre": n, "coords": list(puntos[n]),
                           "visitas": [{"llego": _hhmm(v[0]), "salio": _hhmm(v[1]) if v[1] else None,
                                        "min": round(((v[1] or ahora) - v[0]) / 60)} for v in s["carga"].get(n, [])]}
                          for n in nombres_carga if n in puntos] +
                         [{"nombre": n, "coords": None, "visitas": []} for n in nombres_carga if n not in puntos],
                "eventos": [{"tipo": k, "desde": _hhmm(v)} for k, v in ev.items()],
                "km_total": km_tot, "km_hechos": km_hec, "km_fuente": fuente,
                "km_desde": next(iter(puntos), None),
            }
    return alertas, salida


def main():
    os.makedirs(OUT, exist_ok=True)
    alarma = OUT + "/alarma.wav"
    if not os.path.exists(alarma):
        hacer_alarma(alarma)
    cache = {"pamela": None, "noticias": None, "tareas": None}
    guardado = OUT + "/ntfy_cache.json"   # ntfy borra los archivos a las 3 h: se guarda la ultima copia buena
    try:
        cache.update({k: v for k, v in json.load(open(guardado, encoding="utf-8")).items() if k in cache})
    except Exception:
        pass
    ult_lento, ult_sonido, ult_pagina, ult_estado, vistas = 0, 0, 0, 0, set()
    archivo_rep = OUT + "/reparto_estado.json"
    try:
        est_rep = json.load(open(archivo_rep, encoding="utf-8"))
    except Exception:
        est_rep = {}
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
                        with open(guardado + ".tmp", "w", encoding="utf-8") as f:
                            json.dump(cache, f, ensure_ascii=False)
                        os.replace(guardado + ".tmp", guardado)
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
        reparto = {}
        try:
            al_rep, reparto = vigilar_reparto(clientes, c, est_rep)
            alertas += al_rep
            with open(archivo_rep + ".tmp", "w", encoding="utf-8") as f:
                json.dump(est_rep, f)
            os.replace(archivo_rep + ".tmp", archivo_rep)
        except Exception as e:
            alertas.append({"de": "Vidriera", "texto": "falló la vigilancia del reparto (" + type(e).__name__ + ")", "desde": ""})
        claves = {a["de"] + "|" + a["texto"] for a in alertas}
        nuevas = claves - vistas
        if nuevas and time.time() - ult_sonido > 60 and c.get("ALARMA_SONORA", "si").lower() != "no":
            sonar(alarma)
            ult_sonido = time.time()
        vistas = claves
        escribir({"hora": time.strftime("%d/%m/%Y %H:%M:%S"), "sitios": sitios.get("sitios", []), "sitios_hora": sitios.get("hora", ""),
                  "clientes": clientes, "alertas": alertas, "pamela": cache["pamela"], "noticias": cache["noticias"], "tareas": cache["tareas"], "reparto": reparto,
                  "rotar_cada": int(c.get("SEGUNDOS_POR_PANTALLA", "20") or 20), "version": version()})
        time.sleep(30)


if __name__ == "__main__":
    main()
