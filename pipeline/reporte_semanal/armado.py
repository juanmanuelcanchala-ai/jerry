"""Arma el reporte de una semana: deck HTML (deck.render) → PDF con Chromium → mensaje corto para el grupo.

No mide ni manda nada: lee las 6 fotos de <estado> (la última es la semana reportada) y escribe en <salida>
(por defecto <estado>/salidas/<lunes>/): reporte.html, Reporte_semanal_<lunes>.pdf y mensaje.txt.
"""

import datetime as dt
import os
import subprocess

from . import deck, foto, util


def _pdf(ctx, html_path, pdf_path):
    chrome = os.path.expanduser(ctx.cfg["rutas"]["chromium"])
    if not os.path.exists(chrome):   # cualquier chromium de Playwright que haya en la máquina
        base = os.path.expanduser("~/.cache/ms-playwright")
        for d in sorted(os.listdir(base) if os.path.isdir(base) else [], reverse=True):
            c = os.path.join(base, d, "chrome-linux64", "chrome")
            if d.startswith("chromium-") and os.path.exists(c):
                chrome = c
                break
    r = subprocess.run([chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-pdf-header-footer",
                        "--run-all-compositor-stages-before-draw", "--virtual-time-budget=8000",
                        "--print-to-pdf=%s" % pdf_path, "file://%s" % html_path],
                       capture_output=True, text=True, timeout=300)
    if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) < 10_000:
        raise RuntimeError("no se generó el PDF: %s" % (r.stderr or "")[-300:])
    return pdf_path


def _cifra(d, k, fmt=util.fmt_num, dec=0):
    v = d.v(k)
    if v is None or isinstance(v, dict):
        return "sin medición"
    p = d.pct(k)
    var = "" if p is None else " (%s%s %%)" % ("+" if p >= 0 else "−", util.fmt_num(abs(p), 1))
    return "%s%s" % (fmt(v, dec) if dec else fmt(v), var)


def mensaje(d, lunes):
    """5-6 cifras clave, por dominio, para el grupo (texto plano de WhatsApp, sin Markdown pesado)."""
    lineas = [
        "Reporte semanal por dominio · %s" % util.rango_texto(lunes),
        "",
        "• Mensajes: %s en total · recibidos %s" % (_cifra(d, "mensajes.total"), _cifra(d, "mensajes.recibidos")),
        "• IA: costo USD %s · respuestas %s" % (_cifra(d, "ia.costo_total_medido_usd", util.fmt_num, 2),
                                                             _cifra(d, "ia.respuestas")),
        "• Nueva API: %s llamadas · %s cuentas" % (_cifra(d, "api.llamadas"), _cifra(d, "api.cuentas")),
        "• Pagos: MRR USD %s · %s cobros" % (_cifra(d, "pagos.mrr_usd", util.fmt_num, 2), _cifra(d, "pagos.cobros")),
    ]
    if util.num(d.v("nova.costo_usd")) is not None:   # desde el PR #1100 (costo real de assistant.usage_log)
        lineas.append("• Nova: costo real USD %s · %s conversaciones" % (_cifra(d, "nova.costo_usd", util.fmt_num, 2),
                                                                        _cifra(d, "nova.conversaciones")))
    lineas += [
        "",
        "Comparado con la semana anterior (lunes a domingo, hora Bogotá). El deck completo, con el evolutivo de 6 semanas "
        "por dominio, va adjunto.",
    ]
    return "\n".join(lineas)


def armar(ctx, lunes, salida=None):
    semanas = util.semanas_hasta(lunes, 6)
    fotos = [foto.leer(ctx.estado, s) for s in semanas]
    if fotos[-1] is None:
        raise RuntimeError("no hay foto de la semana %s: corre «medir» primero" % lunes)
    d = deck.Datos(fotos, lunes, ctx.cfg)
    html, n = deck.render(d, ctx.raiz, dt.datetime.now(dt.timezone.utc))
    salida = os.path.abspath(os.path.expanduser(salida or os.path.join(ctx.estado, "salidas", str(lunes))))
    os.makedirs(salida, exist_ok=True)
    h = os.path.join(salida, "reporte.html")
    with open(h, "w") as fh:
        fh.write(html)
    pdf = _pdf(ctx, h, os.path.join(salida, "Reporte_semanal_%s.pdf" % lunes))
    if os.path.getsize(pdf) > ctx.cfg.get("pdf_max_bytes", 60_000_000):
        raise RuntimeError("el PDF pesa demasiado para WhatsApp (%d bytes)" % os.path.getsize(pdf))
    m = mensaje(d, lunes)
    with open(os.path.join(salida, "mensaje.txt"), "w") as fh:
        fh.write(m + "\n")
    return {"html": h, "pdf": pdf, "mensaje": os.path.join(salida, "mensaje.txt"), "diapositivas": n,
            "sin_medicion": len(d.sm)}
