#!/usr/bin/env python3
"""Salud de mensajería: cada 30 min mira las métricas agregadas de WhatsApp de producción (API de insights), sin agentes ni LLM.

Todo sale de los rollups por hora de insights (device_logs_hourly y device_connection_hourly), y se mira solo la última hora
completa que todavía no se revisó, comparada con los últimos 7 días:
- Por proveedor (Z-API, Meta, FunApi, Z-API Lite): tasa de error de las llamadas, latencia promedio y tráfico que se cae
  contra la misma hora de los días anteriores (un proveedor que deja de recibir llamadas es una caída o webhooks cortados).
- Desconexiones de dispositivos en la hora (una ola es una caída del proveedor o un baneo masivo).
- Posibles baneos que reporta el proveedor, dispositivos nuevos en la cadena de quemado (shadow ban y después baneo) y
  dispositivos con rechazos en bucle.
- Que los rollups de insights estén al día: si el cron se atrasa, todo lo demás mira datos viejos.
- Que la API de Z-API responda (el token de la bóveda solo ve instancias de prueba: sirve para eso).
Avisa en #infra (🔴 con mención a Juan, 🟡 sin mención), avisa cuando se normaliza y deja cada aviso en el informe (hallazgo).
Solo lectura (mensajeria_ro); nunca pide los logs crudos, que traen mensajes y teléfonos. Estado en
~/pipeline/state/salud-mensajeria.json. Lo corre el timer fischer-salud-mensajeria. `--probar [horas]`: calcula e imprime sin
avisar ni guardar (opcional: revisa las últimas N horas completas).
"""
import fcntl, json, re, statistics, sys, time
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F = ST / "salud-mensajeria.json"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))
import mensajeria_ro as msj  # noqa: E402

PROBAR = "--probar" in sys.argv
DIAS_BASE = 7
MAX_HORAS = 6            # si estuvo parado, no revisa más de 6 horas hacia atrás
QUIETAS = 2              # horas seguidas sin la señal para darla por normalizada
RECORDAR_H = 6
ATRASO_AMARILLO_H, ATRASO_ROJO_H = 3, 8
# tasa de error por proveedor en la hora: avisa si pasa de max(veces × p95 de la semana, piso) con al menos MIN_LLAMADAS
ERROR = {"amarillo": (3, 0.03), "rojo": (6, 0.10)}
MIN_LLAMADAS, MIN_ERRORES_ROJO = 200, 50
LATENCIA_VECES, LATENCIA_MIN_MS = 3, 2000
CAIDA_TRAFICO, CAIDA_MIN_NORMAL = 0.2, 300   # menos del 20 % de lo normal a esa hora, si lo normal es al menos 300 llamadas
DESCONEXIONES = {"amarillo": (5, 25), "rojo": (10, 80)}   # (veces el p95 de la semana, piso) por hora
RECONECTAN = 0.8         # olas del 7, 11 y 13-oct (166 a 239 en una hora): se reconectaron casi todas en la misma hora
BANEOS = {"amarillo": 5, "rojo": 15}                       # posibles baneos por hora (lo normal: 0 a 3)
ZAPI_FALLAS = 3


def titulo(k):
    tipo, _, prov = k.partition(":")
    nombre = msj.PROVEEDORES.get(int(prov), prov) if prov.isdigit() else ""
    return {"error": f"errores de {nombre}", "latencia": f"latencia de {nombre}", "trafico": f"tráfico de {nombre}",
            "desconexiones": "ola de desconexiones", "baneos": "posibles baneos", "rollups": "atraso de los rollups de insights"}.get(tipo, k)


def atras_probar():
    i = sys.argv.index("--probar") + 1 if PROBAR else 0
    return int(sys.argv[i]) if PROBAR and i < len(sys.argv) and sys.argv[i].isdigit() else 1


def hora_txt(t):
    return t.strftime("%d-%m %H:%M")


def pct(x):
    return f"{x * 100:.1f} %".replace(".", ",")


def p95(xs):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * 0.95))] if xs else 0


def avisar(texto, mencion=True):
    if PROBAR:
        print(("[con mención] " if mencion else "[sin mención] ") + texto)
        return
    try:
        import fischer_discord as fd
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def anotar(titulo, detalle):
    if PROBAR:
        return
    try:
        import hallazgo
        hallazgo.anotar("salud-mensajeria", titulo, detalle, "", "Mensajería de WhatsApp en producción")
    except Exception as e:
        print("no pude anotar:", e)


def bucket(s):
    return datetime.strptime(s[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)


def borde(fr, clave):
    d = (fr.get(clave) or {}).get("data_through")
    return datetime.fromisoformat(d.replace("Z", "+00:00")) if d else None


def medir(hora, prov, sesion, baneos):
    """Las señales de una hora completa: {clave: (nivel, línea)}."""
    out = {}
    for p in prov:
        nombre = msj.PROVEEDORES.get(p["provider"], p.get("provider_name") or str(p["provider"]))
        serie = {bucket(x["bucket"]): x for x in p.get("series") or []}
        x = serie.get(hora)
        previas = [v for t, v in serie.items() if hora - timedelta(days=DIAS_BASE) <= t < hora]
        if not x or len(previas) < 24:
            continue
        tasas = [v["error_rate"] or 0 for v in previas if (v.get("request_count") or 0) >= MIN_LLAMADAS]
        req, err, tasa = x.get("request_count") or 0, x.get("error_count") or 0, x.get("error_rate") or 0
        base_tasa = p95(tasas)
        nivel = None
        if req >= MIN_LLAMADAS:
            for n in ("rojo", "amarillo"):
                veces, piso = ERROR[n]
                if tasa >= max(veces * base_tasa, piso) and (n != "rojo" or err >= MIN_ERRORES_ROJO):
                    nivel = n
                    break
        if nivel:
            clases = sorted((x.get("error_count_by_class") or {}).items(), key=lambda kv: -kv[1])
            cls = ", ".join(f"{c} {n}" for c, n in clases[:3] if n)
            out[f"error:{p['provider']}"] = (nivel, f"- **{nombre}**: {pct(tasa)} de las llamadas fallan ({err} de {req}; lo normal "
                                                    f"es hasta {pct(base_tasa)})" + (f". Tipo: {cls}" if cls else ""))
        lat = [v["duration_ms_avg"] for v in previas if v.get("duration_ms_avg") and (v.get("request_count") or 0) >= MIN_LLAMADAS]
        prom = x.get("duration_ms_avg") or 0
        if lat and req >= MIN_LLAMADAS and prom >= max(LATENCIA_VECES * statistics.median(lat), LATENCIA_MIN_MS):
            out[f"latencia:{p['provider']}"] = ("amarillo", f"- **{nombre}** responde lento: {prom / 1000:.1f} s en promedio (lo normal "
                                                            f"es {statistics.median(lat) / 1000:.1f} s)")
        misma = [v.get("request_count") or 0 for t, v in serie.items() if t < hora and t.hour == hora.hour
                 and t >= hora - timedelta(days=DIAS_BASE)]
        normal = statistics.median(misma) if len(misma) >= 4 else 0
        if normal >= CAIDA_MIN_NORMAL and req < CAIDA_TRAFICO * normal:
            nivel = "rojo" if req == 0 and normal >= 1000 else "amarillo"
            out[f"trafico:{p['provider']}"] = (nivel, f"- **{nombre}** casi no tiene tráfico: {req} llamadas en la hora (lo normal a "
                                                      f"esa hora es ~{int(normal)}). Puede ser una caída o webhooks cortados")
    ses = {bucket(x["bucket"]): x for x in sesion.get("series") or []}
    x = ses.get(hora)
    previas = [v.get("disconnect_count") or 0 for t, v in ses.items() if hora - timedelta(days=DIAS_BASE) <= t < hora]
    if x and len(previas) >= 24:
        d, base, c = x.get("disconnect_count") or 0, p95(previas), x.get("connect_count") or 0
        for n in ("rojo", "amarillo"):
            veces, piso = DESCONEXIONES[n]
            if d >= max(veces * base, piso):
                # si casi todos volvieron a conectarse en la misma hora fue un reinicio del proveedor, no una caída: sin mención
                vuelven = c >= RECONECTAN * d
                out["desconexiones"] = ("amarillo" if vuelven else n,
                                        f"- **Ola de desconexiones**: {d} dispositivos se desconectaron en la hora (lo normal es hasta "
                                        f"{base}); " + (f"{c} se reconectaron en la misma hora" if vuelven else
                                                        f"solo {c} conexiones en la misma hora: no se están recuperando"))
                break
    ban = {bucket(x["bucket"]): x for x in baneos.get("series") or []}
    x = ban.get(hora)
    if x:
        n_ban = (x.get("reason_counts") or {}).get("possible_ban", 0)
        for n in ("rojo", "amarillo"):
            if n_ban >= BANEOS[n]:
                out["baneos"] = (n, f"- **{n_ban} posibles baneos** en la hora, según el proveedor (lo normal es 0 a 3)")
                break
    return out


def main():
    lock = open(ST / "salud-mensajeria.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    primera = not EST_F.exists()
    est = {} if primera else json.loads(EST_F.read_text())
    ahora = datetime.now(timezone.utc)
    nuevos, verdes, recordar, notas = [], [], [], []
    activas = est.setdefault("senales", {})

    # 1. que la API de Z-API responda
    try:
        msj.instancias(max_paginas=1)
        if (est.pop("_zapi_falla", None) or {}).get("n", 0) >= ZAPI_FALLAS:
            verdes.append("- la API de Z-API volvió a responder")
    except Exception as e:
        f = est.setdefault("_zapi_falla", {"desde": ahora.isoformat(timespec="minutes"), "n": 0})
        f["n"] += 1
        if f["n"] == ZAPI_FALLAS:
            nuevos.append(("amarillo", f"- **La API de Z-API no responde** hace ~{ZAPI_FALLAS * 30} min ({str(e)[:150]})"))

    # 2. métricas de insights
    try:
        fr = msj.insights("rollup-freshness").get("data") or {}
        hoy = ahora.date()
        rango = {"from": str(hoy - timedelta(days=DIAS_BASE + 1 + atras_probar() // 24)), "to": str(hoy), "granularity": "hour"}
        prov = msj.insights("provider-health", **rango).get("providers") or []
        sesion = msj.insights("session", **rango)
        baneos = msj.insights("possible-bans", **rango)
        quema = msj.insights("burning-chain", **{**rango, "from": str(hoy - timedelta(days=1))})
        sombra = msj.insights("shadow-bans", **{**rango, "from": str(hoy - timedelta(days=1))})
    except Exception as e:
        print(ahora.isoformat(timespec="seconds"), "no pude leer insights:", str(e)[:300])
        f = est.setdefault("_falla", {"desde": ahora.isoformat(timespec="minutes"), "n": 0})
        f["n"] += 1
        if f["n"] == 3:
            avisar(f"🟡 **Salud de mensajería**: no puedo leer las métricas de insights hace ~1 h ({str(e)[:200]}). Mientras tanto no "
                   "hay aviso de errores de proveedores, desconexiones ni baneos.", mencion=False)
        guardar(est)
        return
    if (est.pop("_falla", None) or {}).get("n", 0) >= 3:
        verdes.append("- volví a leer las métricas de insights")

    b_logs, b_con = borde(fr, "logs"), borde(fr, "connection")
    atraso_h = (ahora - min(b for b in (b_logs, b_con) if b)).total_seconds() / 3600 if (b_logs or b_con) else 99
    if atraso_h >= ATRASO_AMARILLO_H:
        n = "rojo" if atraso_h >= ATRASO_ROJO_H else "amarillo"
        lineas = {"rollups": (n, f"- **Los rollups de insights están atrasados {int(atraso_h)} h**: las métricas de mensajería del "
                                 "backoffice (y este agente) miran datos viejos. Revisar el cron de rollup de device_logs")}
    else:
        lineas = {}
    # la última hora completa en los dos rollups; las que faltan revisar desde la última corrida, como mucho MAX_HORAS
    tope = min(b for b in (b_logs, b_con) if b) - timedelta(hours=1) if (b_logs and b_con) else None
    horas = []
    if tope:
        ultima = datetime.fromisoformat(est["_hora"]) if est.get("_hora") else tope - timedelta(hours=1)
        h = max(ultima + timedelta(hours=1), tope - timedelta(hours=MAX_HORAS - 1))
        if PROBAR:
            h = tope - timedelta(hours=atras_probar() - 1)
        while h <= tope:
            horas.append(h)
            h += timedelta(hours=1)
    vistas_hora, inicio = {}, {}
    for h in horas:
        medidas = medir(h, prov, sesion, baneos)
        if PROBAR and atras_probar() > 1:
            for k, v in medidas.items():
                print("  ", hora_txt(h), v[0], v[1])
        for k, v in medidas.items():
            vistas_hora[k] = (v[0], v[1] + f" ({hora_txt(h)} UTC)")
            inicio.setdefault(k, h.isoformat())
    lineas.update(vistas_hora)

    # dispositivos nuevos en la cadena de quemado o con rechazos en bucle (ids internos, sin teléfonos)
    conocidos = est.setdefault("dispositivos", {})
    quemados = [str(c.get("device_id")) for c in quema.get("chain") or [] if c.get("device_id")]
    bucle = [str(d.get("device_id")) for d in sombra.get("devices") or [] if d.get("retry_loop_suspected")]
    for tipo, ids, texto in (("quema", quemados, "pasaron de shadow ban a posible baneo (cadena de quemado)"),
                             ("bucle", bucle, "tienen rechazos de shadow ban en bucle (reintentos que siguen quemando el número)")):
        nuevos_ids = [i for i in ids if f"{tipo}:{i}" not in conocidos]
        for i in nuevos_ids:
            conocidos[f"{tipo}:{i}"] = ahora.isoformat(timespec="minutes")
        if nuevos_ids and not primera:
            nuevos.append(("amarillo", f"- **{len(nuevos_ids)} dispositivo(s) {texto}**: device_id "
                                       + ", ".join(nuevos_ids[:10]) + ("…" if len(nuevos_ids) > 10 else "")))
    for k in [k for k, t in conocidos.items() if ahora - datetime.fromisoformat(t) > timedelta(days=14)]:
        conocidos.pop(k)

    # abrir, recordar y cerrar señales
    revisadas = bool(horas) or "rollups" in lineas
    for k, (nivel, linea) in lineas.items():
        a = activas.get(k)
        if not a:
            activas[k] = {"nivel": nivel, "desde": ahora.isoformat(timespec="minutes"), "aviso": ahora.isoformat(timespec="minutes"),
                          "quietas": 0, "linea": linea, "inicio": inicio.get(k) or ahora.isoformat(timespec="minutes")}
            nuevos.append((nivel, linea))
        else:
            a.update(quietas=0, linea=linea)
            if nivel == "rojo" and a["nivel"] != "rojo":
                a.update(nivel="rojo", aviso=ahora.isoformat(timespec="minutes"))
                nuevos.append(("rojo", linea))
            elif ahora - datetime.fromisoformat(a["aviso"]) >= timedelta(hours=RECORDAR_H):
                a["aviso"] = ahora.isoformat(timespec="minutes")
                recordar.append(linea + f" — desde {hora_txt(datetime.fromisoformat(a['desde']))} UTC")
    for k in [k for k in activas if k not in lineas]:
        if k == "rollups" or revisadas:
            activas[k]["quietas"] += len(horas) if k != "rollups" else QUIETAS
        if activas[k]["quietas"] >= QUIETAS:
            a = activas.pop(k)
            verdes.append(f"- {titulo(k)}: se normalizó (desde {hora_txt(datetime.fromisoformat(a['desde']))} UTC)")

    for _, linea in nuevos:
        texto = re.sub(r"\*\*|^- ", "", linea)
        anotar(texto[:120], texto)
    rojos = [l for n, l in nuevos if n == "rojo"]
    amarillos = [l for n, l in nuevos if n != "rojo"]
    if primera:
        texto = ("📶 **Salud de mensajería activa**: cada 30 min mira en insights la tasa de error, la latencia y el tráfico de Z-API, "
                 "Meta, FunApi y Z-API Lite, las desconexiones, los posibles baneos y la cadena de quemado de producción, contra los "
                 f"últimos {DIAS_BASE} días. Avisa acá.")
        if nuevos:
            texto += "\nYa estaba pasando:\n" + "\n".join(l for _, l in nuevos)
        avisar(texto, mencion=False)
    else:
        if rojos:
            avisar("🔴 **Mensajería (WhatsApp)**:\n" + "\n".join(rojos))
        partes = [t + "\n".join(ls) for t, ls in (("🟡 **Mensajería (WhatsApp)**:\n", amarillos), ("🟢 **Se normalizó (mensajería)**:\n", verdes),
                                                  ("⏳ **Sigue pasando (mensajería)**:\n", recordar)) if ls]
        if partes:
            avisar("\n\n".join(partes), mencion=False)
    if horas and not PROBAR:
        est["_hora"] = horas[-1].isoformat()
    guardar(est)
    if not PROBAR:
        import externos
        externos.foto()
    print(ahora.isoformat(timespec="seconds"), f"horas revisadas: {', '.join(hora_txt(h) for h in horas) or 'ninguna nueva'}",
          f"atraso rollups {atraso_h:.1f} h", f"activas: {len(activas)}",
          f"avisos: {len(nuevos)} nuevos, {len(verdes)} normalizados" if nuevos or verdes else "",
          ("notas: " + "; ".join(notas)) if notas else "")


def guardar(est):
    if PROBAR:
        return
    est["_ultima"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    t = EST_F.with_suffix(".tmp")
    t.write_text(json.dumps(est, ensure_ascii=False, indent=1))
    t.replace(EST_F)


if __name__ == "__main__":
    main()
