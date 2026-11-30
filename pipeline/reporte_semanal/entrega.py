"""Manda el reporte armado por dos caminos, cada uno con su propio registro para no repetir:

- Correo (desde el 24-nov, Juan: «tiene que llegarle al correo de Francisco junto a Alejandro y Horacio», «también me
  debe llegar a mí»): PDF adjunto, desde jerry@funnelchat.com a cfg["correo"]["para"]. El cuerpo es el análisis de la
  semana (analisis.py: lo importante y qué sugiere, con cifras comprobadas); si no se pudo escribir, sale el resumen de
  cifras y se le avisa a Juan por WhatsApp. No depende del modo prueba del WhatsApp.
- WhatsApp: PDF + mensaje al grupo «FUNNELCHAT - EQUIPO» (modo equipo), o solo a Juan en modo prueba.

Interruptores (~/pipeline/state/): reporte-semanal-off (no manda nada) · reporte-semanal-correo-off (no manda el correo)
· reporte-semanal-prueba (el WhatsApp va solo a Juan).
Idempotente por semana: <estado_envio> guarda lo mandado («<lunes>:correo», «<lunes>:grupo» o «<lunes>:prueba») y no se
repite. Si el correo falla, el WhatsApp sale igual y la corrida termina con error. --seco: dice lo que mandaría, sin mandar.
El grupo se busca por NOMBRE y MODO exactos en wa-grupos.json: nunca otro grupo.
"""

import json
import os
import re
import sys
import time


def _bandeja(ctx):
    sys.path.insert(0, os.path.expanduser(ctx.cfg["rutas"]["scripts"]))
    import dm_bandeja
    return dm_bandeja


def _grupo(ctx):
    d = json.load(open(os.path.expanduser(ctx.cfg["rutas"]["wa_grupos"])))
    g = d.get("grupos", d)
    hits = [k for k, v in g.items() if isinstance(v, dict) and v.get("nombre") == ctx.cfg["grupo_nombre"]
            and v.get("modo") == ctx.cfg["grupo_modo"]]
    if len(hits) != 1:
        raise RuntimeError("no encuentro un único grupo «%s» en modo %s" % (ctx.cfg["grupo_nombre"], ctx.cfg["grupo_modo"]))
    return hits[0]


def _juan(ctx):
    p = json.load(open(os.path.expanduser("~/pipeline/state/personas.json")))
    for v in p.values():
        if isinstance(v, dict) and v.get("rol") == "approver":
            for w in v.get("whatsapp") or []:
                n = re.sub(r"[^0-9]", "", str(w))
                if n:
                    return "%s@s.whatsapp.net" % n
    raise RuntimeError("no encuentro el WhatsApp de Juan en personas.json")


def _avisar_juan(ctx, texto):
    try:
        _bandeja(ctx).wa_enviar(_juan(ctx), texto)
    except Exception as x:  # noqa: BLE001
        ctx.log("no pude avisar a Juan: %s" % x)


def _guardar(est_p, est):
    tmp = est_p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(est, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, est_p)


def armar_correo(cfg_correo, lunes, texto, pdf, analisis=None):
    """El correo del reporte: asunto = primera línea del resumen; cuerpo = el análisis de la semana (o, si no lo hay, el
    resto del resumen); el deck en PDF adjunto."""
    from email.message import EmailMessage
    from email.utils import formatdate, make_msgid

    lineas = texto.strip().splitlines()
    m = EmailMessage()
    m["From"] = "Jerry 2.0 <%s>" % cfg_correo["de"]
    m["To"] = ", ".join(cfg_correo["para"])
    m["Subject"] = lineas[0]
    m["Date"] = formatdate(localtime=False)
    m["Message-ID"] = make_msgid(domain=cfg_correo["de"].split("@")[1])
    if analisis:   # 24-nov (Juan): «más compacto, más directo»
        m.set_content("Hola,\n\n%s\n\nEl detalle, en el deck adjunto. Si algo no cuadra, respóndeme este correo.\n\nJerry 2.0\n"
                      % analisis.strip())
    else:
        m.set_content("Hola,\n\n%s\n\nJerry 2.0\nLo armo y lo mando cada lunes a las 8:00 (hora Bogotá). Si algo no cuadra, "
                      "responde este correo.\n" % "\n".join(lineas[1:]).strip())
    with open(pdf, "rb") as fh:
        m.add_attachment(fh.read(), maintype="application", subtype="pdf",
                         filename="Reporte_semanal_FunnelChat_%s.pdf" % lunes)
    return m


def _correo(ctx, lunes, res, est, seco=False):
    cc = ctx.cfg.get("correo") or {}
    if not cc.get("para"):
        return None
    if os.path.exists(os.path.expanduser(ctx.cfg["rutas"]["interruptor_correo_off"])) and not seco:
        ctx.log("reporte-semanal-correo-off: no mando el correo")
        return None
    k = "%s:correo" % lunes
    if k in est and not seco:
        ctx.log("el correo de la semana %s ya salió: no repito" % lunes)
        return est[k]
    texto = open(res["mensaje"]).read()
    if seco:
        ctx.log("[seco] mandaría por correo a %s: %s" % (", ".join(cc["para"]), os.path.basename(res["pdf"])))
        return {"seco": True}
    import smtplib
    import ssl

    analisis = None
    try:
        from . import analisis as an

        analisis = an.generar(ctx, lunes, res)
    except Exception as x:  # noqa: BLE001 — sin análisis, el correo sale igual con el resumen
        ctx.log("análisis: falló (%s: %s)" % (type(x).__name__, str(x)[:200]))
    if not analisis:
        _avisar_juan(ctx, "Reporte semanal %s: no pude escribir el análisis del correo (ver logs/reporte-semanal.log). "
                          "Lo mando con el resumen de cifras." % lunes)
    m = armar_correo(cc, lunes, texto, res["pdf"], analisis)
    clave = open(os.path.expanduser(ctx.cfg["rutas"]["clave_correo"])).read().strip()
    host, puerto, tope = cc.get("smtp") or ("smtp.gmail.com", 465, 60)
    try:
        with smtplib.SMTP_SSL(host, int(puerto), timeout=int(tope), context=ssl.create_default_context()) as s:
            s.login(cc["de"], clave)
            rechazados = s.send_message(m)
    except Exception as x:  # noqa: BLE001 — el mensaje de error nunca lleva la clave
        raise RuntimeError(("correo: %s: %s" % (type(x).__name__, x)).replace(clave, "***")[:300]) from None
    est[k] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "para": list(cc["para"]),
              "rechazados": sorted(rechazados or {}), "message_id": m["Message-ID"], "con_analisis": bool(analisis)}
    ctx.log("correo mandado a %s%s" % (", ".join(cc["para"]), (" (rechazados: %s)" % ", ".join(rechazados)) if rechazados else ""))
    return est[k]


def _whatsapp(ctx, lunes, res, est, est_p, prueba, seco=False):
    clave = "%s:%s" % (lunes, "prueba" if prueba else "grupo")
    if clave in est and not seco:
        ctx.log("la semana %s ya se mandó (%s): no repito" % (lunes, clave))
        return est[clave]
    destino = _juan(ctx) if prueba else _grupo(ctx)
    texto = open(res["mensaje"]).read().strip()
    if seco:
        ctx.log("[seco] mandaría a %s: %s + %s" % ("Juan (prueba)" if prueba else ctx.cfg["grupo_nombre"],
                                                   os.path.basename(res["pdf"]), texto.splitlines()[0]))
        return {"seco": True}
    b = _bandeja(ctx)
    r1 = b.wa_enviar_archivo(destino, res["pdf"], "document", caption=texto.splitlines()[0])
    time.sleep(100)   # el espaciado de WhatsApp entre envíos
    r2 = b.wa_enviar(destino, texto) if prueba else b.wa_enviar_grupo(destino, texto)
    est[clave] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "pdf": res["pdf"],
                  "ids": [x.get("id") if isinstance(x, dict) else None for x in (r1, r2)]}
    _guardar(est_p, est)
    ctx.log("mandado a %s: %s" % ("Juan (prueba)" if prueba else ctx.cfg["grupo_nombre"], os.path.basename(res["pdf"])))
    return est[clave]


def entregar(ctx, lunes, res, seco=False):
    off = os.path.expanduser(ctx.cfg["rutas"]["interruptor_off"])
    prueba = os.path.exists(os.path.expanduser(ctx.cfg["rutas"]["interruptor_prueba"]))
    if os.path.exists(off) and not seco:
        ctx.log("reporte-semanal-off: no mando")
        return None
    est_p = os.path.expanduser(ctx.cfg["rutas"]["estado_envio"])
    try:
        est = json.load(open(est_p))
    except Exception:
        est = {}
    fallo = None
    try:
        if _correo(ctx, lunes, res, est, seco) and not seco:
            _guardar(est_p, est)
    except Exception as x:  # noqa: BLE001 — el WhatsApp sale igual; la corrida termina con el error
        fallo = x
        ctx.log("el correo falló: %s" % x)
    r = _whatsapp(ctx, lunes, res, est, est_p, prueba, seco)
    if fallo:
        raise fallo
    return r
