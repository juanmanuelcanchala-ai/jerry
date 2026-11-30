"""Piezas visuales del deck (HTML + SVG en línea) con el estilo de la «Reunión de Métricas» quincenal:
fondo #13122a, tarjetas #1d1c3a con borde #3a3868, barras #5b6fa3 con la semana actual en cian, verde mejora,
rojo empeora, gris igual (±3 %). Un valor sin dato se dibuja como «Sin medición» (barra punteada «s/m»)."""

import html

from . import util

BG, CARD, BORDE, CABEZA = "#13122a", "#1d1c3a", "#3a3868", "#26244a"
TXT, SUB, PIE = "#f2f1f8", "#b8c2e0", "#8f97b8"
CIAN, VERDE, ROJO, AMBAR, BARRA = "#70e4f9", "#75d31f", "#ff6b6b", "#ffa94d", "#5b6fa3"
COLOR_TEND = {"verde": VERDE, "rojo": ROJO, "gris": SUB, None: SUB}
FUENTE = "DM Sans, Arial, sans-serif"


def e(t):
    return html.escape(str(t), quote=True)


def clase_tend(t):
    return {"verde": "v", "rojo": "r", "gris": "g"}.get(t, "g")


def barras(vals, etiquetas, w=1000, h=380, fmt=util.fmt_corto, marcas=None, aria="", color_actual=CIAN, fs=24,
           colores=None, valores="todas"):
    """Barras verticales; la última es la semana actual (cian). marcas = {i: 'festivo'}."""
    marcas = marcas or {}
    n = len(vals)
    nums = [util.num(v) for v in vals]
    mx = max([x for x in nums if x is not None] + [0]) or 1
    abajo = 46 + (22 if marcas else 0)
    arriba = fs + 14
    alto = h - abajo - arriba
    slot = w / n
    bw = min(slot * 0.62, 150)
    out = ['<svg role="img" aria-label="%s" width="%d" height="%d" viewBox="0 0 %d %d">' % (e(aria), w, h, w, h),
           '<line x1="0" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2"/>' % (h - abajo, w, h - abajo, BORDE)]
    for i, (x, et) in enumerate(zip(nums, etiquetas)):
        cx = slot * i + slot / 2
        actual = i == n - 1
        col = (colores[i] if colores else None) or (color_actual if actual else BARRA)
        if x is None:
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6" fill="none" stroke="%s" '
                       'stroke-dasharray="8 6" stroke-width="2"/>' % (cx - bw / 2, h - abajo - 40, bw, 40, PIE))
            out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="middle" fill="%s">s/m</text>'
                       % (cx, h - abajo - 52, FUENTE, fs - 2, PIE))
        else:
            bh = max(3.0, alto * (max(x, 0) / mx))
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="6" fill="%s"/>'
                       % (cx - bw / 2, h - abajo - bh, bw, bh, col))
            if valores == "todas" or actual:   # 24-nov: en las minis, solo la última (las demás se encimaban)
                out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="%s" fill="%s"%s>%s</text>'
                           % (cx if valores == "todas" else min(cx, w - 2), h - abajo - bh - 10, FUENTE, fs,
                              "middle" if valores == "todas" else "end", TXT if actual else SUB, ' font-weight="700"' if actual else "",
                              e(fmt(x))))
        out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="middle" fill="%s"%s>%s</text>'
                   % (cx, h - abajo + 32, FUENTE, fs - 2, CIAN if actual else SUB, ' font-weight="700"' if actual else "", e(et)))
        if i in marcas:
            out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="18" text-anchor="middle" fill="%s">%s</text>'
                       % (cx, h - abajo + 56, FUENTE, AMBAR, e(marcas[i])))
    out.append("</svg>")
    return "".join(out)


def apiladas(series, etiquetas, w=1000, h=380, fmt=util.fmt_corto, aria="", total=True, fs=22, marcas=None):
    """series = [(nombre, [valores], color)]. La semana actual lleva el total en negrita."""
    marcas = marcas or {}
    n = len(etiquetas)
    tot = []
    for i in range(n):
        xs = [util.num(s[1][i]) for s in series]
        tot.append(None if all(x is None for x in xs) else sum(x or 0 for x in xs))
    mx = max([t for t in tot if t is not None] + [0]) or 1
    abajo = 46 + (22 if marcas else 0)
    arriba = fs + 14
    alto = h - abajo - arriba
    slot = w / n
    bw = min(slot * 0.62, 150)
    out = ['<svg role="img" aria-label="%s" width="%d" height="%d" viewBox="0 0 %d %d">' % (e(aria), w, h, w, h),
           '<line x1="0" y1="%d" x2="%d" y2="%d" stroke="%s" stroke-width="2"/>' % (h - abajo, w, h - abajo, BORDE)]
    for i in range(n):
        cx = slot * i + slot / 2
        actual = i == n - 1
        y = h - abajo
        if tot[i] is None:
            out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="40" rx="6" fill="none" stroke="%s" stroke-dasharray="8 6" '
                       'stroke-width="2"/>' % (cx - bw / 2, y - 40, bw, PIE))
            out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="middle" fill="%s">s/m</text>'
                       % (cx, y - 52, FUENTE, fs, PIE))
        else:
            for nombre, vals, col in series:
                x = util.num(vals[i]) or 0
                bh = alto * x / mx
                if bh <= 0:
                    continue
                out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s" opacity="%s"/>'
                           % (cx - bw / 2, y - bh, bw, bh, col, "1" if actual else "0.75"))
                y -= bh
            if total:
                out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="middle" fill="%s"%s>%s</text>'
                           % (cx, y - 10, FUENTE, fs, TXT if actual else SUB, ' font-weight="700"' if actual else "",
                              e(fmt(tot[i]))))
        out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="%d" text-anchor="middle" fill="%s"%s>%s</text>'
                   % (cx, h - abajo + 30, FUENTE, fs - 2, CIAN if actual else SUB, ' font-weight="700"' if actual else "",
                      e(etiquetas[i])))
        if i in marcas:
            out.append('<text x="%.1f" y="%.1f" font-family="%s" font-size="18" text-anchor="middle" fill="%s">%s</text>'
                       % (cx, h - abajo + 54, FUENTE, AMBAR, e(marcas[i])))
    out.append("</svg>")
    return "".join(out)


def leyenda(series):
    return '<p class="ley">' + " ".join(
        '<span><i style="background:%s"></i>%s</span>' % (c, e(n)) for n, _, c in series) + "</p>"


def mini(titulo, vals, etiquetas, sentido="mas", fmt=util.fmt_corto, w=360, h=150, marcas=None, umbral=3.0):
    act, ant = vals[-1], vals[-2] if len(vals) > 1 else None
    t = util.tendencia(act, ant, sentido, umbral)
    var = util.fmt_var(act, ant)
    return ('<div class="card mini"><p class="mt">%s</p>%s<p class="mv %s">%s → <b>%s</b> · %s</p></div>'
            % (e(titulo), barras(vals, [x for x in etiquetas], w, h, fmt, fs=17, marcas=marcas, valores="ultima"), clase_tend(t),
               e(fmt(ant) if util.num(ant) is not None else "s/m"), e(fmt(act) if util.num(act) is not None else "s/m"),
               e(var)))


def actual(titulo, act, ant, sentido="mas", fmt=util.fmt_num, fmt_delta=None, notas="", umbral=3.0, grande=88):
    t = util.tendencia(act, ant, sentido, umbral)
    col = COLOR_TEND[t]
    if util.num(act) is None:
        return ('<div class="card act"><p class="s">%s</p><p class="sm" style="font-size:44px">Sin medición</p>'
                '<p class="s">%s</p>%s</div>' % (e(titulo), e(util.texto_sm(act)), notas))
    d = util.delta(act, ant)
    fd = fmt_delta or (lambda x: util.fmt_num(x, 0 if float(x).is_integer() else 2, signo=True))
    linea = util.fmt_var(act, ant) + (" · " + fd(d) if d is not None and util.variacion(act, ant) is not None else "")
    return ('<div class="card act"><p class="s">%s</p><p class="big" style="color:%s;font-size:%dpx">%s</p>'
            '<p class="s2">Anterior: %s</p><p class="var" style="color:%s">%s</p>%s</div>'
            % (e(titulo), col, grande, e(fmt(act)), e(fmt(ant) if util.num(ant) is not None else "Sin medición"), col,
               e(linea), notas))


def tabla(cab, filas, anchos=None, fs=24, clase=""):
    th = "".join('<th%s>%s</th>' % (' style="width:%s"' % anchos[i] if anchos else "", c) for i, c in enumerate(cab))
    trs = []
    for f in filas:
        tds = []
        for c in f:
            if isinstance(c, tuple):
                txt, cls = c
                tds.append('<td class="%s">%s</td>' % (cls, txt))
            else:
                tds.append("<td>%s</td>" % c)
        trs.append("<tr>%s</tr>" % "".join(tds))
    return '<table class="%s" style="font-size:%dpx"><tr>%s</tr>%s</table>' % (clase, fs, th, "".join(trs))


def celda_var(act, ant, sentido="mas", umbral=3.0):
    t = util.tendencia(act, ant, sentido, umbral)
    return (e(util.fmt_var(act, ant)), clase_tend(t))


def chip(texto, color):
    return '<span class="chip" style="border-color:%s;color:%s">%s</span>' % (color, color, e(texto))
