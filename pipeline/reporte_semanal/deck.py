"""El deck HTML (una <section> de 1920×1080 por diapositiva) del reporte semanal por dominio.

Títulos = conclusión, armados por reglas (plantilla por métrica + explicador: si una cuenta explica más del 50 % de la
variación, el título la nombra). Actual, anterior y tendencia (verde
mejora, rojo empeora, gris igual ±3 %). Sin dato: «Sin medición» + motivo + fecha. Pie con fuente y corte.
Por dominio, NUNCA por desarrollador: no hay autores ni responsables en ninguna parte. Issues y PRs van al final
(24-nov, Juan): primero los datos del producto.
"""

import base64
import datetime as dt
import os

from . import foto as foto_mod
from . import util
from .graficos import (AMBAR, CIAN, PIE, ROJO, SUB, VERDE, actual, apiladas, barras, celda_var, chip, clase_tend, e,
                       leyenda, mini, tabla)

U = util


class Datos:
    """Las 6 fotos (la última es la semana reportada) con acceso cómodo a métricas, series y tendencias."""

    def __init__(self, fotos, lunes, cfg):
        self.f = fotos
        self.cfg = cfg
        self.lunes = U.semanas_hasta(lunes, len(fotos))
        self.ejes = [U.etiqueta_eje(x) for x in self.lunes]
        self.sm = []  # (dominio, métrica, motivo, desde); el anexo que las listaba salió del deck el 24-nov (Juan)
        self.act_f = fotos[-1] or {}
        self.umbral = cfg.get("umbral_gris_pct", 3.0)
        self.marcas = {}   # 24-nov (Juan): los festivos no explican las métricas; no se marcan ni se citan

    def v(self, k, i=-1):
        return foto_mod.metrica(self.f[i], k, "no hay foto de esa semana")

    def n(self, k, i=-1):
        return U.num(self.v(k, i))

    def s(self, k):
        return [self.v(k, i) for i in range(len(self.f))]

    def sentido(self, k):
        return self.cfg["sentidos"].get(k, "mas")

    def tend(self, k):
        return U.tendencia(self.v(k), self.v(k, -2), self.sentido(k), self.umbral)

    def var(self, k):
        return U.fmt_var(self.v(k), self.v(k, -2))

    def pct(self, k):
        return U.variacion(self.v(k), self.v(k, -2))

    def det(self, dom, i=-1):
        f = self.f[i] or {}
        return (f.get("detalle") or {}).get(dom) or {}

    def top(self, k, i=-1):
        f = self.f[i] or {}
        return (f.get("top_cuentas") or {}).get(k) or []

    def issues(self, dom, i=-1):
        f = self.f[i] or {}
        return (f.get("issues") or {}).get(dom)

    def prs(self, dom, i=-1):
        f = self.f[i] or {}
        return (f.get("prs") or {}).get(dom) or {"n": 0, "lista": []}

    def anotar_sm(self, dominio, metrica, v):
        if U.es_sm(v):
            v = v or {}
            clave = (dominio, metrica)
            if clave not in {(a, b) for a, b, _, _ in self.sm}:
                self.sm.append((dominio, metrica, v.get("sin_medicion", "sin dato"), v.get("desde", "")))

    def internas(self):
        return (self.act_f.get("internas") or {}).get("cuentas", "?")


# ---------------------------------------------------------------------------------------------------- utilidades
def _b64(ruta, mime):
    return "data:%s;base64,%s" % (mime, base64.b64encode(open(ruta, "rb").read()).decode())


def css(raiz):
    est = os.path.join(raiz, "estatico")
    mont = _b64(os.path.join(est, "montserrat.woff2"), "font/woff2")
    dm = _b64(os.path.join(est, "dmsans.woff2"), "font/woff2")
    fondo = _b64(os.path.join(est, "fondo.jpg"), "image/jpeg")
    portada = _b64(os.path.join(est, "portada.jpg"), "image/jpeg")
    return """
@font-face{font-family:'Montserrat';src:url(%s) format('woff2');font-weight:100 900;font-display:block}
@font-face{font-family:'DM Sans';src:url(%s) format('woff2');font-weight:100 1000;font-display:block}
@page{size:1920px 1080px;margin:0}
html,body{margin:0;padding:0;background:#13122a}
*{box-sizing:border-box}
section{position:relative;width:1920px;height:1080px;overflow:hidden;background:#13122a url(%s) no-repeat 0 0/1920px 1080px;
 color:#f2f1f8;font-family:'DM Sans',Arial,sans-serif;padding:112px 128px 150px;display:flex;flex-direction:column;gap:22px;
 page-break-after:always;break-after:page}
section.portada{background-image:url(%s);padding:0}
p{margin:0}
.k{font-family:Montserrat,Arial,sans-serif;font-size:24px;font-weight:700;letter-spacing:5px;color:#70e4f9}
h2{font-family:Montserrat,Arial,sans-serif;font-size:50px;font-weight:800;line-height:1.1;margin:0;width:1664px;color:#f2f1f8}
h2.l{font-size:44px}h2.xl{font-size:40px}
.pie{position:absolute;left:128px;bottom:48px;width:1664px;font-size:20px;line-height:1.35;color:#8f97b8}
.fila{display:flex;gap:24px;min-height:0}
.col{display:flex;flex-direction:column;gap:18px;min-height:0}
.card{background:#1d1c3a;border:1px solid #3a3868;border-radius:20px;padding:22px 26px;min-height:0}
.card h3{font-family:Montserrat,Arial,sans-serif;font-size:26px;font-weight:700;margin:0 0 8px;color:#f2f1f8}
.mini{padding:14px 18px}.mini .mt{font-size:21px;color:#f2f1f8;font-weight:700}.mini .mv{font-size:20px}
.act .s{font-size:24px;color:#b8c2e0}.act .s2{font-size:26px;color:#b8c2e0;margin-top:6px}
.act .big{font-family:Montserrat,Arial,sans-serif;font-weight:800;line-height:1.02;margin-top:6px}
.act .var{font-family:Montserrat,Arial,sans-serif;font-size:32px;font-weight:700;margin:6px 0 10px}
.txt{font-size:23px;line-height:1.38;color:#b8c2e0}.txt b{color:#f2f1f8}
.v{color:#75d31f}.r{color:#ff6b6b}.g{color:#b8c2e0}.sm{color:#8f97b8;font-style:italic}
.ambar{border:2px solid #ffa94d;background:rgba(255,169,77,.08)}
.ambar h3{color:#ffa94d}
table{border-collapse:collapse;width:100%%;color:#f2f1f8;border:1px solid #3a3868}
th{background:#26244a;text-align:left;padding:9px 12px;font-weight:700;color:#f2f1f8;vertical-align:bottom}
td{background:#1d1c3a;padding:8px 12px;border-top:1px solid #3a3868;vertical-align:top}
td.num,th.num{text-align:right}
tr.tot td{background:#26244a;font-weight:700}
.chip{display:inline-block;border:2px solid;border-radius:999px;padding:8px 22px;margin:0 12px 12px 0;font-size:24px;
 font-family:Montserrat,Arial,sans-serif;font-weight:700}
.ley{font-size:20px;color:#b8c2e0}.ley span{margin-right:22px}.ley i{display:inline-block;width:16px;height:16px;border-radius:4px;margin-right:8px;vertical-align:-2px}
.franja{font-size:22px;line-height:1.4;color:#b8c2e0;padding:14px 22px}
.franja b{color:#f2f1f8}
""" % (mont, dm, fondo, portada)


def titulo_h2(t):
    c = "xl" if len(t) > 150 else "l" if len(t) > 112 else ""
    return '<h2 class="%s">%s</h2>' % (c, e(t))


def seccion(id_, kicker, titulo, cuerpo, pie, color=CIAN):
    return ('<section id="%s"><p class="k" style="color:%s">%s</p>%s%s<p class="pie">%s</p></section>'
            % (e(id_), color, e(kicker), titulo_h2(titulo), cuerpo, e(pie)))


def pie(d, fuente, internas=True):
    lun = d.lunes[-1]
    partes = [fuente]
    if internas:
        partes.append("Sin %s cuentas internas" % d.internas())
    partes += ["Corte: %s" % U.corte_texto(lun), "Semana %s" % U.rango_texto(lun)]
    return " · ".join(partes)


def sube_baja(p, sube="sube", baja="baja"):
    return sube if (p or 0) >= 0 else baja


def pct_abs(p, dec=1):
    return U.fmt_num(abs(p), dec) + " %" if p is not None else "s/d"


def num_o_sm(d, dom, k, fmt=U.fmt_num):
    v = d.v(k)
    if U.es_sm(v):
        d.anotar_sm(dom, k, v)
        return '<span class="sm">Sin medición</span>'
    return e(fmt(v))


def explica(d, k_top, k_total, umbral=0.5):
    return U.explicador(d.top(k_top), d.top(k_top, -2), d.v(k_total), d.v(k_total, -2), umbral, completo_n=30)


def issues_txt(o):
    if not o:
        return "Sin medición"
    return "%d (%d/%d)" % (o["pendientes"], o["criticas"], o["altas"])


def franja_issues(d, dom, nombre, cobertura=True):
    o = d.issues(dom)
    p = d.prs(dom)
    if not o:
        cuerpo = "<b>Issues:</b> Sin medición"
    else:
        cuerpo = ("<b>Issues:</b> inicio %d + nuevas %d − cerradas %d = <b>%d pendientes</b> · %d críticas · %d altas"
                  % (o["inicio"], o["nuevas"], o["cerradas"], o["pendientes"], o["criticas"], o["altas"]))
        if o.get("lista"):
            cuerpo += " (" + "; ".join("#%s %s, %d días" % (x["numero"], e(x["titulo"][:60]), x["dias"]) for x in o["lista"][:2]) + ")"
    cuerpo += " · <b>PRs a producción:</b> %d" % p["n"]
    if p.get("lista"):
        cuerpo += " (" + "; ".join("#%s %s" % (x["numero"], e(_sin_prefijo(x["titulo"])[:48])) for x in p["lista"][:3]) + ")"
    if cobertura:
        cuerpo += " · cobertura parcial"
    return '<div class="card franja"><b>ISSUES Y PRODUCCIÓN · %s.</b> %s</div>' % (e(nombre.upper()), cuerpo)


def _sin_prefijo(t):
    import re
    return re.sub(r"^(\[[^\]]*\]\s*)+", "", t or "").strip()


def serie_prs(d, dom):
    return [((f or {}).get("prs") or {}).get(dom, {}).get("n", 0) if f and "github" in (f.get("fuentes") or {}) and
            (f["fuentes"]["github"].get("ok")) else U.sin_medicion("sin foto") for f in d.f]


# ---------------------------------------------------------------------------------------------------- diapositivas
def portada(d, enviado):
    lun = d.lunes[-1]
    dom = lun + dt.timedelta(days=6)
    ant = d.lunes[-2]
    chips = "".join(chip(x["nombre"], x["color"]) for x in d.cfg["dominios"])
    tomada = d.act_f.get("tomada")
    try:
        tb = dt.datetime.fromisoformat(tomada).astimezone(U.BOGOTA).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        tb = "s/d"
    sem = U.semana_iso(lun).split("-W")[1]
    return """<section class="portada" id="portada">
<p class="k" style="position:absolute;top:250px;left:160px;width:1300px;color:#70e4f9">REPORTE SEMANAL POR DOMINIO · SEMANA %s</p>
<h1 style="position:absolute;top:310px;left:160px;width:1300px;margin:0;font-family:Montserrat,Arial,sans-serif;font-size:96px;font-weight:800;line-height:1.05;color:#f2f1f8">%s</h1>
<p style="position:absolute;top:540px;left:160px;width:1250px;font-size:32px;line-height:1.4;color:#f2f1f8">Semana reportada: lunes %d %s 00:00 – domingo %d %s 23:59 (hora Bogotá)</p>
<p style="position:absolute;top:600px;left:160px;width:1250px;font-size:30px;line-height:1.4;color:#b8c2e0">Comparada con %s · evolutivo de 6 semanas (%s a %s)</p>
<div style="position:absolute;top:700px;left:160px;width:1450px">%s</div>
<p class="pie" style="left:160px;width:1600px">Lo arma Jerry 2.0 (PO) con datos de producción en solo lectura · Por dominio, nunca por desarrollador · Sin %s cuentas internas · Corte: %s · Foto tomada: %s</p>
</section>""" % (sem, e(U.fecha_larga(enviado).capitalize()), lun.day, U.MESES_CORTOS[lun.month - 1], dom.day,
                  U.MESES_CORTOS[dom.month - 1], e(U.rango_texto(ant)), d.ejes[0], d.ejes[-1], chips, d.internas(),
                  e(U.corte_texto(lun)), tb)


def tablero(d):
    filas = []

    def ind(k, fmt=U.fmt_num, dom=None):
        v = d.v(k)
        if U.es_sm(v):
            d.anotar_sm(dom or k.split(".")[0], k, v)
            return ('<span class="sm">Sin medición</span>', "")
        return ("%s (%s)" % (e(fmt(v)), e(d.var(k))), clase_tend(d.tend(k)))

    def iss(dom):
        return issues_txt(d.issues(dom)) if d.issues(dom) else ("0 (0/0)" if dom != "infra" else '<span class="sm">Sin medición (3)</span>')

    def prs(dom):
        return str(d.prs(dom)["n"])

    # alertas por reglas
    e_env = explica(d, "mensajes.enviados", "mensajes.enviados")
    fest = 5 in d.marcas
    al_msg = []
    if e_env:
        al_msg.append("%s = %s %% de la caída" % (e_env["id"], U.fmt_num(100 * e_env["parte"])) if e_env["delta"] < 0 else
                      "%s = %s %% de la subida" % (e_env["id"], U.fmt_num(100 * e_env["parte"])))
    if fest:
        al_msg.append("lunes %d festivo" % d.lunes[-1].day)
    rt = d.det("api").get("rechazos_top")
    al_api = ("%s rechazos 4xx de la cuenta %s" % (U.fmt_num(rt["valor"]), rt["id"])) if rt and rt["valor"] >= 50 else "—"
    pro, dob = d.n("ia.respuestas_pro"), d.n("ia.debitos_dobles")
    al_ia = ("Pro: %s respuestas, %s débitos dobles" % (U.fmt_num(pro), U.fmt_num(dob))) if pro and dob is not None and dob < pro / 10 else "—"
    ruido = d.det("infra").get("p2_ruido")
    al_inf = ("%s de %s alarmas P2 son ruido" % (ruido["n"], U.fmt_num(d.n("infra.alarmas_p2")))) if ruido else "—"
    costo_api = '<span class="sm">Sin medición (1)</span>'
    filas.append(['<b style="color:#70e4f9">Cobros por IA</b>', ind("ia.respuestas"),
                  ("Paquetes %s (%s)" % (U.fmt_usd(d.v("ia.paquetes_usd")), U.fmt_num(U.delta(d.v("ia.paquetes_usd"), d.v("ia.paquetes_usd", -2)) or 0, 2, signo=True)),
                   clase_tend(d.tend("ia.paquetes_usd"))),
                  ind("ia.costo_total_medido_usd", lambda x: U.fmt_usd(x, False)), iss("ia"), prs("ia"), e(al_ia)])
    filas.append(['<b style="color:#75d31f">Mensajes</b>', ind("mensajes.total"),
                  (("Recibidos %s (%s)" % (U.fmt_num(d.v("mensajes.recibidos")), d.var("mensajes.recibidos"))),
                   clase_tend(d.tend("mensajes.recibidos"))), costo_api, iss("mensajes"), prs("mensajes"),
                  e("; ".join(al_msg) or "—")])
    filas.append(['<b style="color:#ffd166">Nueva API</b>', ind("api.llamadas"),
                  ("%s cuentas (%s)" % (U.fmt_num(d.v("api.cuentas")), U.fmt_num(U.delta(d.v("api.cuentas"), d.v("api.cuentas", -2)) or 0, signo=True)),
                   clase_tend(d.tend("api.cuentas"))), costo_api, iss("api"), prs("api"), e(al_api)])
    filas.append(['<b style="color:#7d97ff">Pagos</b>', ind("pagos.cobros"),
                  ("MRR aprox. %s (%s)" % (U.fmt_usd(d.v("pagos.mrr_usd"), False), d.var("pagos.mrr_usd")), clase_tend(d.tend("pagos.mrr_usd"))),
                  ("lista %s (%s)" % (U.fmt_usd(d.v("pagos.usd_lista"), False), d.var("pagos.usd_lista")), clase_tend(d.tend("pagos.usd_lista"))),
                  iss("pagos"), prs("pagos"),
                  e("%s altas (%s) contra %s bajas" % (U.fmt_num(d.v("pagos.altas")), d.var("pagos.altas"), U.fmt_num(d.v("pagos.bajas_confirmadas"))))])
    filas.append(['<b style="color:#8b7cf6">Nova</b>', ind("nova.turnos"),
                  ("%s cuentas (%s)" % (U.fmt_num(d.v("nova.cuentas")), d.var("nova.cuentas")), clase_tend(d.tend("nova.cuentas"))),
                  (("%s (%s)" % (e(U.fmt_usd(d.v("nova.costo_usd"), False)), e(d.var("nova.costo_usd"))), clase_tend(d.tend("nova.costo_usd")))
                   if nova_real(d) else "≤ %s (techo)" % e(U.fmt_usd(d.v("nova.techo_usd"), False))), iss("nova"), prs("nova"),
                  (e("%s conversaciones · %s exitosas · p50 %s s" % (U.fmt_num(d.v("nova.conversaciones")), U.fmt_pct(d.v("nova.pct_exitosas")),
                                                                    U.fmt_num(d.v("nova.p50_s"), 1)))
                   if nova_real(d) else "Costo real sin medición")])
    if not U.es_sm(d.v("comunidades.envios")) and U.num(d.v("comunidades.envios")) is not None:
        filas.append(['<b style="color:#fd9aed">Comunidades</b>', ind("comunidades.envios"),
                      ("%s cuentas (%s)" % (U.fmt_num(d.v("comunidades.usuarios_activos")), d.var("comunidades.usuarios_activos")),
                       clase_tend(d.tend("comunidades.usuarios_activos"))),
                      '<span class="sm">Sin medición</span>', iss("comunidades"), prs("comunidades"),
                      e("%s de envíos con fallo completo" % U.fmt_pct(d.v("comunidades.pct_fallo"), 1))])
    else:
        filas.append(['<b style="color:#fd9aed">Comunidades</b>', ('<span class="sm">Sin medición (sin lectura de groups)</span>', ""),
                      ("Disponib. %s" % U.fmt_pct(d.v("comunidades.disponibilidad"), 3), clase_tend(U.tendencia(d.v("comunidades.disponibilidad"), d.v("comunidades.disponibilidad", -2), "mas", 0.05))),
                      '<span class="sm">Sin medición</span>', iss("comunidades"), prs("comunidades"), "Falta la credencial de groups"])
    d.anotar_sm("comunidades", "comunidades.envios", d.v("comunidades.envios"))
    filas.append(['<b style="color:#ffa94d">Infraestructura</b>', ("AWS %s (%s)" % (U.fmt_usd(d.v("infra.aws_usd"), False), d.var("infra.aws_usd")), clase_tend(d.tend("infra.aws_usd"))),
                  ("Disponib. %s" % U.fmt_pct(d.v("infra.disponibilidad"), 3), clase_tend(U.tendencia(d.v("infra.disponibilidad"), d.v("infra.disponibilidad", -2), "mas", 0.05))),
                  e(U.fmt_usd(d.v("infra.aws_usd"), False)), '<span class="sm">Sin medición (3)</span>', "—", e(al_inf)])
    filas = [f[:4] + f[6:] for f in filas]   # 24-nov: issues y PRs van al final del deck
    t = tabla(["Dominio", "Indicador principal (actual · var.)", "Segundo indicador", "Costo USD semana", "Alerta de la semana"],
              filas, ["16%", "22%", "22%", "16%", "24%"], fs=22)
    aws, ia = d.n("infra.aws_usd"), d.n("ia.costo_total_medido_usd")
    nov = d.n("nova.costo_usd") if nova_real(d) else None
    tot = sum(x for x in (aws, ia, nov) if x is not None)
    suma_nova = (" + Nova %s" % U.fmt_usd(nov, False)) if nov is not None else ""
    faltan_costo = "comunidades: sin medición" if nov is not None else "Nova y comunidades: sin medición"
    franja = ('<div class="card franja" style="font-size:19px;line-height:1.35;padding:12px 20px"><b>Costo medido de la semana:</b> AWS %s + IA %s%s = <b>USD %s</b> '
              '(%s). <span style="color:#8f97b8">(1) AWS no tiene etiquetas de costo por dominio. Issues y PRs de cada dominio: al final del deck.</span> '
              'Color: <span class="v">verde mejora</span> · <span class="r">rojo empeora</span> · <span class="g">gris igual (±3 %%)</span>.</div>'
              % (U.fmt_usd(aws, False), U.fmt_usd(ia, False), suma_nova, U.fmt_usd(tot, False), faltan_costo))
    # título
    pm, pa, pi = d.pct("mensajes.total"), d.pct("api.llamadas"), d.pct("ia.costo_total_medido_usd")
    causa = []
    if e_env and e_env["delta"] < 0:
        causa.append("una cuenta")
    if fest:
        causa.append("un festivo")
    titulo = "Los mensajes %s %s%s; la API pública %s %s y la IA cuesta %s %s" % (
        "bajan" if (pm or 0) < 0 else "suben", pct_abs(pm), (" por " + " y ".join(causa)) if causa and (pm or 0) < 0 else "",
        "crece" if (pa or 0) >= 0 else "cae", pct_abs(pa), pct_abs(pi), "menos" if (pi or 0) < 0 else "más")
    return seccion("tablero", "TABLERO GENERAL · POR DOMINIO", titulo, t + franja,
                   pie(d, "Fuentes: DB contacts y DB users (MySQL prod, solo lectura), llm_usage_logs, api_call_log, Cost Explorer, vigía, GitHub"))


# ------------------------------------------------------------------------------------------------ COBROS POR IA
def ia_1(d):
    k = "ia.costo_total_medido_usd"   # 24-nov: un solo costo de IA en todo el deck (plataforma + chat); Nova va aparte
    pr, pc = d.pct("ia.respuestas"), d.pct("ia.usd_por_respuesta")
    titulo = "La IA costó %s (%s) con %s %s respuestas: cada respuesta %s a USD %s" % (
        U.fmt_usd(d.v(k)), d.var(k), pct_abs(pr), "menos" if (pr or 0) < 0 else "más",
        "bajó" if (pc or 0) < 0 else "subió", U.fmt_num(d.v("ia.usd_por_respuesta"), 4))
    graf = ('<div class="card" style="flex:2"><h3>Costo de IA (USD) · semana actual en cian</h3>%s</div>'
            % barras(d.s(k), d.ejes, 1060, 300, lambda x: U.fmt_num(x, 2), d.marcas, "Costo de IA por semana"))
    minis = '<div class="fila">%s%s%s%s</div>' % (
        mini("Respuestas de IA", d.s("ia.respuestas"), d.ejes, "mas", w=230, h=118),
        mini("USD por respuesta", d.s("ia.usd_por_respuesta"), d.ejes, "menos", lambda x: U.fmt_num(x, 4), w=230, h=118),
        mini("Cuentas con IA", d.s("ia.cuentas_con_ia"), d.ejes, "mas", w=230, h=118),
        mini("Contactos atendidos", d.s("ia.contactos"), d.ejes, "mas", w=230, h=118))
    fac = (d.det("ia").get("factor_gemini") or {}).get("gemini/gemini-3.5-flash")
    amb = ""
    if fac is None or fac < 0.6:
        amb = ('<p class="txt" style="color:#ffa94d;margin-top:8px">Ámbar: el costo de Gemini 3.5 Flash es el que registra '
               'LiteLLM (unas 0,34 veces el precio de lista); sin verificar contra la factura de Google.</p>')
    notas = ('<p class="txt">Por qué: %s respuestas %s y el costo por respuesta %s %s. USD por cuenta con IA: <b>%s</b> (antes %s).</p>%s'
             % (U.fmt_num(abs(U.delta(d.v("ia.respuestas"), d.v("ia.respuestas", -2)) or 0)), "menos" if (pr or 0) < 0 else "más",
                "bajó" if (pc or 0) < 0 else "subió", pct_abs(pc), U.fmt_num(d.v("ia.usd_por_cuenta"), 2),
                U.fmt_num(d.v("ia.usd_por_cuenta", -2), 2), amb))
    tarjeta = actual("ACTUAL · costo de la semana", d.v(k), d.v(k, -2), "menos", U.fmt_usd,
                     lambda x: U.fmt_usd(x, signo=True), notas, grande=72)
    cuerpo = ('<div class="fila" style="flex:1"><div class="col" style="flex:2.1">%s%s</div><div style="flex:1">%s</div></div>'
              % (graf, minis, tarjeta))
    return seccion("ia-1", "COBROS POR IA · 1/4 · EVOLUTIVO · USO Y COSTO", titulo, cuerpo,
                   pie(d, "Costo de IA = plataforma (llm_usage_logs, costo LiteLLM, sin BYOK) + IA del chat (chat_ai_usage_events); Nova va en su dominio · "
                          "ai_usage_events (DB contacts) · Semanas previas al 12/11 recalculadas a precio LiteLLM"))


def ia_2(d):
    provs = [("Google", "ia.costo_google_usd", "texto del agente"), ("OpenAI", "ia.costo_openai_usd", ""),
             ("ElevenLabs (voz)", "ia.costo_elevenlabs_usd", ""), ("Fireworks", "ia.costo_fireworks_usd", ""),
             ("Anthropic", "ia.costo_anthropic_usd", "")]
    filas = []
    for nom, k, uso in provs:
        filas.append([e(nom), (e(U.fmt_usd(d.v(k), False)), "num"), (e(U.fmt_usd(d.v(k, -2), False)), "num"),
                      celda_var(d.v(k), d.v(k, -2), "menos"), e(uso)])
    filas.append(["IA del chat de conversations (estimado)", (e(U.fmt_usd(d.v("ia.chat_ia_usd"), False)), "num"),
                  (e(U.fmt_usd(d.v("ia.chat_ia_usd", -2), False)), "num"), celda_var(d.v("ia.chat_ia_usd"), d.v("ia.chat_ia_usd", -2), "menos"),
                  "%s transcripciones, %s min" % (U.fmt_num(d.v("ia.chat_transcripciones")), U.fmt_num(d.v("ia.chat_minutos"), 1))])
    if False:   # 24-nov: Nova ya no va en esta tabla (su costo está en su dominio)
        filas.append(["Nova (costo real)", (e(U.fmt_usd(d.v("nova.costo_usd"), False)), "num"),
                      (e(U.fmt_usd(d.v("nova.costo_usd", -2), False)), "num"), celda_var(d.v("nova.costo_usd"), d.v("nova.costo_usd", -2), "menos"),
                      "%s turnos · %s c/u" % (U.fmt_num(d.v("nova.turnos")), U.fmt_usd(d.v("nova.costo_por_turno")))])
    else:
        pass
    sm_com = d.v("comunidades.ia_usd") if U.es_sm(d.v("comunidades.ia_usd")) else U.sin_medicion("sin credencial del cluster groups", "2026-11-23")
    filas.append(["Comunidades (IA de campañas)", ('<span class="sm">Sin medición</span>', ""), "", "", ""])
    d.anotar_sm("ia", "Costo USD de la IA de comunidades", sm_com)
    k = "ia.costo_total_medido_usd"
    tot, tot_ant, rot = d.v(k), d.v(k, -2), "<b>COSTO DE IA</b>"
    filas.append([(rot, ""), ("<b>%s</b>" % e(U.fmt_usd(tot, False)), "num"),
                  (e(U.fmt_usd(tot_ant, False)), "num"), celda_var(tot, tot_ant, "menos"), ""])
    # fila con colspan para Nova y comunidades
    t = tabla(["Proveedor / función", "Semana", "Anterior", "Var.", "Uso"], filas, ["34%", "14%", "14%", "12%", "26%"], fs=21)
    t = t.replace('<td class="">' , "<td>")
    series = [("Google", d.s("ia.costo_google_usd"), "#70e4f9"), ("OpenAI", d.s("ia.costo_openai_usd"), "#75d31f"),
              ("ElevenLabs", d.s("ia.costo_elevenlabs_usd"), "#fd9aed"),
              ("Resto", [_suma(d.v("ia.costo_fireworks_usd", i), d.v("ia.costo_anthropic_usd", i), d.v("ia.costo_otros_usd", i)) for i in range(len(d.f))], "#8f97b8")]
    graf = ('<div class="card" style="flex:1"><h3>Costo de la plataforma por proveedor</h3>%s%s</div>'
            % (apiladas(series, d.ejes, 560, 420, lambda x: U.fmt_num(x, 0), "Costo por proveedor, 6 semanas", fs=19), leyenda(series)))
    g = d.n("ia.costo_google_usd")
    tot = d.n("ia.costo_total_medido_usd")
    titulo = "Google es el %s %% del costo de IA: %s de %s" % (
        U.fmt_num(100.0 * g / tot if g and tot else 0), U.fmt_usd(g), U.fmt_usd(tot))
    nota = ('<p class="txt sm" style="margin-top:10px">Nova no está en esta tabla: su costo real (%s) va en su dominio.</p>'
            % e(U.fmt_usd(d.v("nova.costo_usd")) if nova_real(d) else "sin medición"))
    cuerpo = '<div class="fila" style="flex:1"><div style="flex:1.75">%s%s</div>%s</div>' % (t, nota, graf)
    return seccion("ia-2", "COBROS POR IA · 2/4 · COSTOS POR PROVEEDOR Y FUNCIÓN (USD)", titulo, cuerpo,
                   pie(d, "Fuente: llm_usage_logs (plataforma = llave platform + sin marca; incluye %s con user_id vacío) y chat_ai_usage_events a precio de lista · Sin BYOK"
                       % U.fmt_usd(d.v("ia.costo_sin_usuario_usd"))))


def _suma(*vals):
    xs = [U.num(v) for v in vals]
    if all(x is None for x in xs):
        return U.sin_medicion("sin dato")
    return sum(x or 0 for x in xs)


def ia_3(d):
    k = "ia.paquetes_usd"
    serie = d.s(k)
    nums = [U.num(x) for x in serie]
    maximo = nums[-1] is not None and nums[-1] == max(x for x in nums if x is not None) and nums[-1] > 0
    pc = d.pct("ia.creditos_consumidos")
    titulo = "Se vendieron %s en paquetes de créditos (%s compras, %s cuentas)%s; el consumo %s %s" % (
        U.fmt_usd(d.v(k)), U.fmt_num(d.v("ia.paquetes_compras")), U.fmt_num(d.v("ia.paquetes_cuentas")),
        ", el máximo de 6 semanas" if maximo else "", "bajó" if (pc or 0) < 0 else "subió", pct_abs(pc))
    series = [("Nova", d.s("ia.creditos_nova"), "#8b7cf6"), ("Agentes", d.s("ia.creditos_agentes"), "#70e4f9"),
              ("Flujos", d.s("ia.creditos_flujos"), "#75d31f"),
              ("Redes y otros", [_suma(d.v("ia.creditos_redes", i), d.v("ia.creditos_otro", i)) for i in range(len(d.f))], "#8f97b8")]
    pn = 100.0 * (d.n("ia.creditos_nova") or 0) / (d.n("ia.creditos_consumidos") or 1)
    c1 = ('<div class="card" style="flex:1.45"><h3>Créditos consumidos por origen</h3>%s%s<p class="txt">Semana: Nova <b>%s</b> (%s) · agentes %s · '
          'flujos %s · redes %s · <span class="%s">%s</span> · %s cuentas consumen</p></div>'
          % (apiladas(series, d.ejes, 700, 330, U.fmt_corto, "Créditos por origen", fs=19), leyenda(series),
             U.fmt_num(d.v("ia.creditos_nova")), U.fmt_pct(pn, 1), U.fmt_num(d.v("ia.creditos_agentes")),
             U.fmt_num(d.v("ia.creditos_flujos")), U.fmt_num(d.v("ia.creditos_redes")), clase_tend(d.tend("ia.creditos_consumidos")),
             d.var("ia.creditos_consumidos"), U.fmt_num(d.v("ia.cuentas_consumen"))))
    tipos = d.det("ia").get("paquetes_por_tipo") or {}
    c2 = ('<div class="card" style="flex:1"><h3>Paquetes cobrados (USD)</h3>%s<p class="txt">%s%s</p></div>'
          % (barras(serie, d.ejes, 470, 300, lambda x: U.fmt_num(x, 0), None, "Paquetes cobrados por semana", fs=19),
             e(" + ".join("%s %s" % (v, k_) for k_, v in sorted(tipos.items())) or "sin compras"),
             ("; %s fallida(s) de %s" % (U.fmt_num(d.v("ia.paquetes_fallidos")), U.fmt_usd(d.v("ia.paquetes_fallidos_usd"))))
             if (d.n("ia.paquetes_fallidos") or 0) > 0 else ""))
    notas = ('<p class="txt">Margen bruto estimado por crédito vendido: <b>%s–%s %%</b> (costo %s por crédito del agente).</p>'
             '<p class="txt" style="margin-top:8px">Billeteras: %s · %s con saldo · %s con autorrecarga.</p>'
             % (U.fmt_num(d.v("ia.margen_min_pct"), 0), U.fmt_num(d.v("ia.margen_max_pct"), 0), U.fmt_usd(d.v("ia.costo_por_credito_usd")).replace(",", ",", 1),
                U.fmt_num(d.v("ia.billeteras")), U.fmt_num(d.v("ia.billeteras_con_saldo")), U.fmt_num(d.v("ia.autorrecarga"))))
    tarjeta = actual("ACTUAL · paquetes", d.v(k), d.v(k, -2), "mas", U.fmt_usd, lambda x: U.fmt_usd(x, signo=True), notas, grande=60)
    pro, dob = d.n("ia.respuestas_pro"), d.n("ia.debitos_dobles")
    ver = ""
    if pro and dob is not None:
        falt = max(pro - dob, 0)
        ver = ('<div class="card ambar franja"><b style="color:#ffa94d">A verificar:</b> %s respuestas Pro y solo %s débitos de 2 créditos: '
               'hasta unos %s créditos sin cobrar por semana (%s–%s a precio de paquete). Tarjeta para el dominio. '
               '<span style="color:#8f97b8">El único ingreso explícito por IA son los paquetes; payments y Hotmart no tienen conceptos de IA '
               'y los créditos del plan van dentro de la suscripción.</span></div>'
               % (U.fmt_num(pro), U.fmt_num(dob), U.fmt_num(falt), U.fmt_usd(falt * 0.0198), U.fmt_usd(falt * 0.025, False)))
    cuerpo = ('<div class="fila" style="flex:1">%s%s<div style="flex:0.95">%s</div></div>%s' % (c1, c2, tarjeta, ver))
    return seccion("ia-3", "COBROS POR IA · 3/4 · CRÉDITOS Y LO QUE SE FACTURA", titulo, cuerpo,
                   pie(d, "Fuente: ai_quota_ledger_entries y ai_quota_purchase_attempts (DB users), ai_usage_events (DB contacts) · Precio de paquetes según config ai_quota"))


def ia_4(d):
    p = d.n("ia.pct_byok")
    una = int(round(100.0 / p)) if p else None
    titulo = "%s (%s): %s llaves activas en %s cuentas" % (
        ("Una de cada %d respuestas de IA ya usa la llave del cliente" % una) if una and una <= 10 else "Las respuestas con la llave del cliente son",
        U.fmt_pct(p), U.fmt_num(d.v("ia.llaves_byok")), U.fmt_num(d.v("ia.llaves_byok_cuentas")))
    c1 = ('<div class="card" style="flex:1"><h3>%% de respuestas con llave del cliente (BYOK)</h3>%s'
          '<p class="txt">%s respuestas BYOK (antes %s) · %s cuentas usaron BYOK (antes %s). Gris: métrica neutra.</p></div>'
          % (barras(d.s("ia.pct_byok"), d.ejes, 760, 320, lambda x: U.fmt_num(x, 1), None, "Porcentaje BYOK por semana", fs=20),
             U.fmt_num(d.v("ia.respuestas_byok")), U.fmt_num(d.v("ia.respuestas_byok", -2)), U.fmt_num(d.v("ia.cuentas_byok")),
             U.fmt_num(d.v("ia.cuentas_byok", -2))))
    llaves = (d.f[-1] or {}).get("fotos", {}).get("llaves_ia") or []
    nombres = {"openai": "OpenAI", "anthropic": "Anthropic", "gemini": "Gemini", "elevenlabs": "ElevenLabs", "groq": "Groq"}
    lista = " · ".join("%s %s" % (nombres.get(str(r["proveedor"]).lower(), r["proveedor"]), int(r["llaves"])) for r in llaves)
    c2 = ('<div class="card" style="flex:1"><h3>Llaves de IA activas (foto al corte)</h3><p class="txt" style="font-size:26px">%s</p>'
          '<p class="txt" style="margin-top:10px">%s con error · %s de %s agentes encendidos con llave propia (%s cuentas)</p>'
          '<p class="txt sm" style="margin-top:14px">Evolutivo: Sin medición antes del 23/11 (no hay historia; la foto semanal empieza el 23/11).</p></div>'
          % (e(lista or "Sin medición"), U.fmt_num(d.v("ia.llaves_byok_error")), U.fmt_num(d.v("ia.agentes_llave_propia")),
             U.fmt_num(d.v("ia.agentes_encendidos")), U.fmt_num(d.v("ia.agentes_llave_propia_cuentas"))))
    d.anotar_sm("ia", "Evolutivo de llaves BYOK y billeteras (antes del 23/11)", U.sin_medicion("no hay historia: la foto semanal empieza el 23/11", "2026-11-23"))
    cuerpo = '<div class="fila" style="flex:1">%s%s</div>' % (c1, c2)
    return seccion("ia-4", "COBROS POR IA · 4/4 · LLAVES PROPIAS (BYOK)", titulo, cuerpo,
                   pie(d, "Fuente: ai_usage_events, ai_llm_provider_keys y ai_assistants (DB contacts)"))


# ------------------------------------------------------------------------------------------------ MENSAJES
def _por_dia_lunes(d, i):
    pdia = d.det("mensajes", i).get("por_dia") or {}
    lun = str(d.lunes[i])
    return (pdia.get(lun) or {}).get("enviados")


def msg_1(d):
    pr, pe = d.pct("mensajes.recibidos"), d.pct("mensajes.enviados")
    ex = explica(d, "mensajes.enviados", "mensajes.enviados")
    fest = 5 in d.marcas
    tail = []
    if ex:
        tail.append("una cuenta (%s) explica el %s %% de la %s de envíos" % (ex["id"], U.fmt_num(100 * ex["parte"]),
                                                                            "caída" if ex["delta"] < 0 else "subida"))
    if fest:
        tail.append("el lunes fue festivo")
    titulo = "Se recibieron %s mensajes (%s) y se enviaron %s (%s)%s" % (
        U.fmt_num(d.v("mensajes.recibidos")), d.var("mensajes.recibidos"), U.fmt_num(d.v("mensajes.enviados")),
        d.var("mensajes.enviados"), (": " + " y ".join(tail)) if tail else "")
    g = '<div class="fila">%s%s</div><div class="fila">%s%s</div>' % (
        mini("Mensajes totales", d.s("mensajes.total"), d.ejes, "mas", w=520, h=165, marcas=d.marcas),
        mini("RECIBIDOS", d.s("mensajes.recibidos"), d.ejes, "mas", w=520, h=165, marcas=d.marcas).replace('class="card mini"', 'class="card mini" style="border:2px solid #70e4f9"'),
        mini("Enviados", d.s("mensajes.enviados"), d.ejes, "mas", w=520, h=165, marcas=d.marcas),
        mini("Cuentas activas", d.s("mensajes.cuentas_activas"), d.ejes, "mas", U.fmt_num, w=520, h=165, marcas=d.marcas))
    por = []
    if ex:
        por.append("la cuenta %s %s %s envíos" % (ex["id"], "bajó" if ex["delta"] < 0 else "subió", U.fmt_num(abs(ex["delta"]))))
    l_act, l_ant = _por_dia_lunes(d, -1), _por_dia_lunes(d, -2)
    if fest and l_act and l_ant:
        por.append("el lunes %d (festivo) salieron %s, contra %s el lunes %d" % (d.lunes[-1].day, U.fmt_num(l_act), U.fmt_num(l_ant), d.lunes[-2].day))
    notas = ('<p class="txt">Por qué: %s. %s cuentas envían y %s reciben.</p><p class="txt" style="margin-top:8px">Disponibilidad '
             '<b>%s</b> (antes %s): conversations, chat, wapi y flows.</p>'
             % (e("; ".join(por) or "sin una causa única"), U.fmt_num(d.v("mensajes.cuentas_envian")), U.fmt_num(d.v("mensajes.cuentas_reciben")),
                U.fmt_pct(d.v("mensajes.disponibilidad"), 3), U.fmt_pct(d.v("mensajes.disponibilidad", -2), 3)))
    d.anotar_sm("mensajes", "Costo del dominio (AWS)", U.sin_medicion("AWS no tiene etiquetas de costo por dominio", "2026-11-23"))
    tarjeta = actual("RECIBIDOS · ACTUAL", d.v("mensajes.recibidos"), d.v("mensajes.recibidos", -2), "mas", U.fmt_num, None, notas, grande=80)
    cuerpo = '<div class="fila" style="flex:1"><div class="col" style="flex:2.2">%s</div><div style="flex:1">%s</div></div>' % (g, tarjeta)
    return seccion("msg-1", "MENSAJES · 1/3 · EVOLUTIVO", titulo, cuerpo,
                   pie(d, "Fuente: DB contacts (messages; enviados own=1, recibidos own=0; sin acciones, notas ni notificaciones, type 7, 8 y 17), DB users (titulares) · Cada semana cortada por id el lunes siguiente 05:30, sin filas tardías"),
                   "#75d31f")


def msg_2(d):
    pd_, pa, pi = d.pct("mensajes.env_difusion"), d.pct("mensajes.env_auto"), d.pct("mensajes.env_ia")
    ex = explica(d, "mensajes.difusiones", "mensajes.env_difusion")
    titulo = "Las difusiones %s %s%s; automatizaciones %s y el agente IA %s" % (
        "cayeron" if (pd_ or 0) < 0 else "subieron", pct_abs(pd_), " por una sola cuenta" if ex else "",
        U.fmt_pct(pa, 1, signo=True) if pa is not None else "s/d",
        ("se mantiene (%s)" % U.fmt_pct(pi, 1, signo=True)) if pi is not None and abs(pi) <= 3 else (U.fmt_pct(pi, 1, signo=True) if pi is not None else "s/d"))
    filas = []
    for nom, k in (("Automatizaciones", "mensajes.env_auto"), ("Difusiones", "mensajes.env_difusion"),
                   ("Chat (incluye la API)", "mensajes.env_chat"), ("Agente IA", "mensajes.env_ia"),
                   ("Sin origen (a confirmar)", "mensajes.env_sinorigen")):
        filas.append([e(nom)] + [(e(U.fmt_num(x)), "num") for x in d.s(k)] + [celda_var(d.v(k), d.v(k, -2), d.sentido(k))])
    t = tabla(["Origen"] + d.ejes + ["Var."], filas, ["27%"] + ["11%"] * 6 + ["7%"], fs=21)
    top = d.top("mensajes.enviados")[:5]
    lis = "".join("<tr><td>%s</td><td>%s</td><td class=\"num\">%s</td></tr>" % (x["id"], e(x["nombre"][:26]), U.fmt_num(x["valor"])) for x in top)
    der = ('<div class="card" style="flex:1"><h3>Concentración</h3><p class="txt">Las 10 primeras cuentas hacen el <b>%s</b> de las difusiones.%s</p>'
           '<p class="txt" style="margin-top:10px"><b>Top 5 cuentas por enviados</b></p><table style="font-size:20px">%s</table></div>'
           % (U.fmt_pct(d.v("mensajes.concentracion_top10_difusiones_pct")),
              (" La %s pasó de %s a %s mensajes de difusión." % (ex["id"], U.fmt_num(ex["ant"]), U.fmt_num(ex["act"]))) if ex else "", lis))
    amb = ('<div class="card ambar franja"><b style="color:#ffa94d">Cambio de definición:</b> desde este reporte se excluyen las acciones, notas y '
           'notificaciones de flujo (type 7, 8 y 17: %s en la semana). Con la regla de la quincenal, las automatizaciones darían %s.</div>'
           % (U.fmt_num(d.v("mensajes.excluidas")), U.fmt_num(d.v("mensajes.regla_quincenal_auto"))))
    cuerpo = '<div class="fila" style="flex:1"><div style="flex:2.3">%s</div>%s</div>%s' % (t, der, amb)
    return seccion("msg-2", "MENSAJES · 2/3 · ENVIADOS POR ORIGEN", titulo, cuerpo,
                   pie(d, "Fuente: DB contacts (messages own=1 por origin) · «Sin origen» = own=1 con origin vacío: probables ecos del teléfono por QR o integraciones, a confirmar con conversations"),
                   "#75d31f")


def msg_3(d):
    pm, pq = d.pct("mensajes.env_meta"), d.pct("mensajes.env_qr")
    fun = d.n("mensajes.envp_funapi")
    qr = d.n("mensajes.env_qr")
    mejor = "aguantó mejor" if (pq or 0) > (pm or 0) else "cayó más" if (pq or 0) < (pm or 0) else "igual"
    titulo = "El QR %s (%s) que Meta (%s); FunApi ya hace %s envíos, el %s %% del QR" % (
        mejor, U.fmt_pct(pq, 1, signo=True), U.fmt_pct(pm, 1, signo=True), U.fmt_num(fun), U.fmt_num(100.0 * fun / qr if fun and qr else 0))
    if (pq or 0) > 0 and (pm or 0) > 0:
        titulo = "Meta %s y QR %s; FunApi ya hace %s envíos, el %s %% del QR" % (
            U.fmt_pct(pm, 1, signo=True), U.fmt_pct(pq, 1, signo=True), U.fmt_num(fun), U.fmt_num(100.0 * fun / qr if fun and qr else 0))
    s_env = [("Meta", d.s("mensajes.env_meta"), "#7d97ff"), ("QR", d.s("mensajes.env_qr"), "#75d31f")]
    s_rec = [("Meta", d.s("mensajes.rec_meta"), "#7d97ff"), ("QR", d.s("mensajes.rec_qr"), "#75d31f")]
    izq = ('<div class="col" style="flex:1.6"><div class="card"><h3>Enviados Meta / QR · <span class="%s">Meta %s</span> · <span class="%s">QR %s</span></h3>%s</div>'
           '<div class="card"><h3>Recibidos Meta / QR · <span class="%s">Meta %s</span> · <span class="%s">QR %s</span></h3>%s%s</div></div>'
           % (clase_tend(d.tend("mensajes.env_meta")), d.var("mensajes.env_meta"), clase_tend(d.tend("mensajes.env_qr")), d.var("mensajes.env_qr"),
              apiladas(s_env, d.ejes, 960, 215, U.fmt_corto, "Enviados por canal", fs=18),
              clase_tend(d.tend("mensajes.rec_meta")), d.var("mensajes.rec_meta"), clase_tend(d.tend("mensajes.rec_qr")), d.var("mensajes.rec_qr"),
              apiladas(s_rec, d.ejes, 960, 200, U.fmt_corto, "Recibidos por canal", fs=18), leyenda(s_env)))
    nums = []
    for nom, k in (("Cloud (Meta)", "mensajes.numeros_meta"), ("FunApi", "mensajes.numeros_funapi"),
                   ("Z-API Lite", "mensajes.numeros_zapilite"), ("Z-API", "mensajes.numeros_zapi")):
        nums.append("%s %s" % (nom, num_o_sm(d, "mensajes", k)))
    der = ('<div class="col" style="flex:1"><div class="card"><h3>QR por proveedor (enviados)</h3><p class="txt" style="font-size:25px">'
           'FunApi <b>%s</b> · Z-API Lite %s · Z-API %s</p></div>'
           '<div class="card"><h3>Números conectados (foto al corte)</h3><p class="txt" style="font-size:25px">%s</p>'
           '<p class="txt sm">Sin historia antes del 23/11: devices no guarda fechas (la foto semanal empieza hoy).</p></div>'
           '<div class="card"><h3>Enviados con API key (nueva API)</h3><p class="txt" style="font-size:25px"><b>%s</b> en %s cuentas → ver dominio Nueva API</p></div></div>'
           % (U.fmt_num(d.v("mensajes.envp_funapi")), U.fmt_num(d.v("mensajes.envp_zapilite")), U.fmt_num(d.v("mensajes.envp_zapi")),
              " · ".join(nums), U.fmt_num(d.v("api.msgs_api")), U.fmt_num(d.v("api.msgs_api_cuentas"))))
    cuerpo = '<div class="fila" style="flex:1">%s%s</div>' % (izq, der)
    return seccion("msg-3", "MENSAJES · 3/3 · POR CANAL: API OFICIAL (META) Y QR", titulo, cuerpo,
                   pie(d, "Fuente: DB contacts messages.device_id unido a DB users devices.provider (2 = Meta; 1, 3 y 4 = QR) · device_logs_hourly no se usa porque subcuenta Meta"),
                   "#75d31f")


def _bloque_issues(d, dom, titulo_caja):
    o = d.issues(dom)
    if not o:
        return '<div class="card" style="flex:1"><h3>%s</h3><p class="sm">Sin medición</p></div>' % e(titulo_caja)
    lis = "".join('<p class="txt">#%s %s · %d días abierta</p>' % (x["numero"], e(x["titulo"][:70]), x["dias"]) for x in o["lista"][:3])
    serie = [((f or {}).get("issues") or {}).get(dom, {}).get("pendientes") if f else None for f in d.f]
    serie = [x if x is not None else U.sin_medicion("sin foto") for x in serie]
    return ('<div class="card" style="flex:1.2"><h3>%s</h3><p class="txt" style="font-size:26px">Inicio %d + nuevas %d − cerradas %d = <b>%d pendientes</b></p>'
            '<p class="txt">Críticas %d · Altas %d (sin responsable)</p>%s<p class="txt" style="margin-top:8px">Pendientes al cierre, 6 semanas:</p>%s</div>'
            % (e(titulo_caja), o["inicio"], o["nuevas"], o["cerradas"], o["pendientes"], o["criticas"], o["altas"], lis,
               barras(serie, d.ejes, 600, 170, U.fmt_num, None, "Issues pendientes por semana", fs=18)))


def _bloque_prs(d, dom):
    s = serie_prs(d, dom)
    p = d.prs(dom)
    lis = "".join('<p class="txt">#%s %s</p>' % (x["numero"], e(_sin_prefijo(x["titulo"])[:60])) for x in p.get("lista", [])[:4])
    return ('<div class="card" style="flex:1.2"><h3>PRs a producción por semana</h3>%s%s<p class="txt sm">Cobertura parcial: produccion.jsonl registra %s de %s PRs mergeados en el monorepo.</p></div>'
            % (barras(s, d.ejes, 600, 200, U.fmt_num, None, "PRs a producción por semana", fs=18), lis,
               U.fmt_num(d.v("prs.produccion_jsonl")), U.fmt_num(d.v("prs.mergeados_github"))))


# ------------------------------------------------------------------------------------------------ NUEVA API
def api_1(d):
    k = "api.llamadas"
    top = d.det("api").get("top_cuenta") or {}
    titulo = "La API pública sumó %s llamadas (%s) y ya la usan %s cuentas%s" % (
        U.fmt_num(d.v(k)), d.var(k), U.fmt_num(d.v("api.cuentas")),
        (", pero una sola (%s) hace el %s" % (top["id"], U.fmt_pct(top["parte_pct"]))) if top.get("parte_pct", 0) > 50 else "")
    graf = ('<div class="card"><h3>Llamadas de keys externas</h3>%s</div>' % barras(d.s(k), d.ejes, 1060, 150, U.fmt_num, None, "Llamadas por semana", fs=21))
    minis = '<div class="fila">%s%s%s</div><div class="fila">%s%s%s</div>' % (
        mini("Cuentas que la usan", d.s("api.cuentas"), d.ejes, "mas", U.fmt_num, w=300, h=96),
        mini("Keys con llamadas", d.s("api.keys_con_llamadas"), d.ejes, "mas", U.fmt_num, w=300, h=96),
        mini("Keys creadas", d.s("api.keys_creadas"), d.ejes, "mas", U.fmt_num, w=300, h=96),
        mini("Beta «API Keys» (acumulado)", d.s("api.beta_cuentas"), d.ejes, "mas", U.fmt_num, w=300, h=96),
        mini("Envíos aceptados", d.s("api.envios_ok"), d.ejes, "mas", U.fmt_num, w=300, h=96),
        mini("Mensajes con API key", d.s("api.msgs_api"), d.ejes, "mas", U.fmt_num, w=300, h=96))
    notas = ('<p class="txt">Sin la cuenta %s: <b>%s</b> contra %s.</p><p class="txt" style="margin-top:6px">Por backend: conversations %s · communities %s · accounts %s. '
             '%s %% GET.</p><p class="txt" style="margin-top:6px">API keys vivas: %s en %s cuentas, %s revocadas en la semana.</p>'
             % (top.get("id", "—"), U.fmt_num(d.v("api.llamadas_sin_top")), U.fmt_num(d.v("api.llamadas_sin_top", -2)),
                U.fmt_num(d.v("api.llamadas_conversations")), num_o_sm(d, "api", "api.llamadas_communities"),
                U.fmt_num(d.v("api.llamadas_accounts")), U.fmt_num(d.v("api.pct_get"), 1), U.fmt_num(d.v("api.keys_vivas")),
                U.fmt_num(d.v("api.keys_vivas_cuentas")), U.fmt_num(d.v("api.keys_revocadas"))))
    tarjeta = actual("ACTUAL · llamadas", d.v(k), d.v(k, -2), "mas", U.fmt_num, None, notas, grande=72)
    cuerpo = '<div class="fila" style="flex:1"><div class="col" style="flex:2.1">%s%s</div><div style="flex:1">%s</div></div>' % (graf, minis, tarjeta)
    com = "communities medido en la PC el 23-nov para estas 6 semanas; desde el 30-nov, Sin medición hasta la credencial" if d.det("api").get("communities_fuente") else "communities Sin medición"
    return seccion("api-1", "NUEVA API · 1/3 · EVOLUTIVO DE ADOPCIÓN", titulo, cuerpo,
                   pie(d, "Fuente: api_call_log de accounts y conversations (hermes) y de communities (%s) + mapa key→cuenta del 23-nov; personal_access_tokens (kind api_key), revoked_api_keys y user_feature_versions · Sin %s llamadas internas"
                       % (com, U.fmt_num(d.v("api.llamadas_internas")))), "#ffd166")


def api_2(d):
    rt = d.det("api").get("rechazos_top") or {}
    k = "api.err_4xx"
    titulo = "Los rechazos %s a %s (%s)%s" % (
        "subieron" if (U.delta(d.v(k), d.v(k, -2)) or 0) > 0 else "bajaron", U.fmt_num(d.v(k)), U.fmt_pct(d.v("api.tasa_error_pct"), 2),
        (": %s son de una integración (cuenta %s)" % (U.fmt_num(rt["valor"]), rt["id"])) if rt and rt.get("valor", 0) > 0.5 * (d.n(k) or 1) else "")
    pdias = rt.get("por_dia") or {}
    c1 = ('<div class="card" style="flex:1.1"><h3>Errores 4xx por semana</h3>%s<p class="txt">5xx: %s · 429: %s</p>'
          '<p class="txt" style="margin-top:6px">Rechazos de la cuenta %s por día: %s</p><p class="txt">%s</p></div>'
          % (barras(d.s(k), d.ejes, 560, 230, U.fmt_num, None, "Errores 4xx por semana", color_actual=ROJO, fs=19),
             U.fmt_num(d.v("api.err_5xx")), U.fmt_num(d.v("api.err_429")), rt.get("id", "—"),
             " · ".join(U.fmt_num(v) for _, v in sorted(pdias.items())) or "—",
             e("; ".join("%s: %s" % (c, U.fmt_num(v)) for c, v in (rt.get("codigos") or {}).items()))))
    p95b = d.det("api").get("p95_por_backend") or {}
    c2 = ('<div class="card" style="flex:0.9"><h3>Latencia (dentro de Laravel)</h3><p class="txt" style="font-size:26px">p50 ≤%s ms (antes ≤%s)</p>'
          '<p class="txt" style="font-size:26px"><span class="%s">p95 ≤%s ms (antes ≤%s) %s</span></p><p class="txt" style="font-size:26px">p99 ≤%s ms (antes ≤%s)</p>'
          '<p class="txt" style="margin-top:10px">p95 por backend: %s</p></div>'
          % (U.fmt_num(d.v("api.p50_ms")), U.fmt_num(d.v("api.p50_ms", -2)), clase_tend(d.tend("api.p95_ms")), U.fmt_num(d.v("api.p95_ms")),
             U.fmt_num(d.v("api.p95_ms", -2)), d.var("api.p95_ms"), U.fmt_num(d.v("api.p99_ms")), U.fmt_num(d.v("api.p99_ms", -2)),
             e(" · ".join("%s %s" % (b, U.fmt_num(v)) for b, v in p95b.items() if v is not None))))
    eps = d.det("api").get("top_endpoints") or []
    lis = "".join('<tr><td style="font-size:19px">%s</td><td class="num">%s</td></tr>' % (e(n_), U.fmt_num(v)) for n_, v in eps[:7])
    c3 = ('<div class="card" style="flex:1.3"><h3>Top endpoints (llamadas)</h3><table style="font-size:19px">%s</table>'
          '<p class="txt" style="margin-top:8px">%s endpoints (antes %s)</p></div>'
          % (lis, U.fmt_num(d.v("api.endpoints")), U.fmt_num(d.v("api.endpoints", -2))))
    accion = ""
    if rt and rt.get("valor", 0) >= 50:
        accion = ('<div class="card ambar franja"><b style="color:#ffa94d">Acción:</b> avisar a soporte por la cuenta %s. Motivo del rechazo: '
                  '<span class="sm">Sin medición (api_call_log guarda el status, no el código de error; agregar error_code en platform-gate lo decide Juan).</span></div>'
                  % rt["id"])
        d.anotar_sm("api", "Motivo de los rechazos 4xx", U.sin_medicion("api_call_log no guarda el código de error (cambio en platform-gate)", "2026-11-23"))
    cuerpo = '<div class="fila" style="flex:1">%s%s%s</div>%s' % (c1, c2, c3, accion)
    return seccion("api-2", "NUEVA API · 2/3 · CALIDAD: ERRORES, LATENCIA Y ENDPOINTS", titulo, cuerpo,
                   pie(d, "Fuente: api_call_log (status_code, duration_ms) de los 3 backends · Los 401 y los timeouts de API Gateway no se registran"), "#ffd166")


def api_3(d):
    k = "api.webhooks_entregas"
    ex = explica(d, "api.webhooks", k)
    titulo = "Los webhooks entregaron %s eventos (%s)%s; ya son %s cuentas" % (
        U.fmt_num(d.v(k)), d.var(k), (" por la cuenta %s" % ex["id"]) if ex else "", U.fmt_num(d.v("api.webhooks_cuentas")))
    sin = ""
    if ex:
        sin = "<p class=\"txt\">Sin la cuenta %s: %s contra %s.</p>" % (
            ex["id"], U.fmt_num((d.n(k) or 0) - ex["act"]), U.fmt_num((d.n(k, -2) or 0) - ex["ant"]))
    c1 = ('<div class="card" style="flex:1.3"><h3>Entregas de webhooks</h3>%s<p class="txt">%% OK <span class="%s">%s</span> (antes %s)</p>%s'
          '<p class="txt">%s de %s suscripciones activas; %s creadas con API key.</p></div>'
          % (barras(d.s(k), d.ejes, 760, 260, U.fmt_num, None, "Entregas de webhooks por semana", fs=20),
             clase_tend(U.tendencia(d.v("api.webhooks_ok_pct"), d.v("api.webhooks_ok_pct", -2), "mas", 0.5)),
             U.fmt_pct(d.v("api.webhooks_ok_pct"), 2), U.fmt_pct(d.v("api.webhooks_ok_pct", -2), 2), sin,
             U.fmt_num(d.v("api.webhooks_subs_activas")), U.fmt_num(d.v("api.webhooks_subs")), U.fmt_num(d.v("api.webhooks_subs_por_api"))))
    c2 = ('<div class="col" style="flex:1"><div class="card"><h3>Mensajes de WhatsApp enviados con API key</h3><p class="txt" style="font-size:26px">'
          '<b>%s</b> (%s cuentas, %s llaves, %s con error) · antes %s (%s cuentas)</p></div>'
          '<div class="card"><h3>No medido</h3><p class="txt sm">Los 401 (key inválida o revocada) y las llamadas que no llegan a un backend quedan solo en Cloudflare (sin token).</p></div></div>'
          % (U.fmt_num(d.v("api.msgs_api")), U.fmt_num(d.v("api.msgs_api_cuentas")), U.fmt_num(d.v("api.msgs_api_llaves")),
             U.fmt_num(d.v("api.msgs_api_error")), U.fmt_num(d.v("api.msgs_api", -2)), U.fmt_num(d.v("api.msgs_api_cuentas", -2))))
    d.anotar_sm("api", "401 y llamadas que no llegan a un backend", U.sin_medicion("solo en Cloudflare Workers Logs; no hay token de Cloudflare", "2026-11-23"))
    cuerpo = '<div class="fila" style="flex:1">%s%s</div>' % (c1, c2)
    return seccion("api-3", "NUEVA API · 3/3 · WEBHOOKS Y MENSAJES POR API", titulo, cuerpo,
                   pie(d, "Fuente: webhook_subscriptions y webhook_subscription_deliveries (DB users), message_api_keys + messages (DB contacts)"), "#ffd166")


# ------------------------------------------------------------------------------------------------ PAGOS
def pagos_1(d):
    pa = d.pct("pagos.altas")
    titulo = "Entraron %s cuentas pagas nuevas (%s) y se confirmaron %s bajas; el MRR aproximado %s en %s (%s)" % (
        U.fmt_num(d.v("pagos.altas")), d.var("pagos.altas"), U.fmt_num(d.v("pagos.bajas_confirmadas")),
        "se sostiene" if abs(d.pct("pagos.mrr_usd") or 0) <= 3 else ("sube" if (d.pct("pagos.mrr_usd") or 0) > 0 else "baja"),
        U.fmt_usd(d.v("pagos.mrr_usd")), d.var("pagos.mrr_usd"))
    w, h = 470, 150
    g = '<div class="fila">%s%s%s</div><div class="fila">%s%s%s</div>' % (
        mini("Cobros aprobados", d.s("pagos.cobros"), d.ejes, "mas", U.fmt_num, w=w, h=h),
        mini("USD de lista cobrados", d.s("pagos.usd_lista"), d.ejes, "mas", lambda x: U.fmt_num(x), w=w, h=h),
        mini("MRR aprox. (USD)", d.s("pagos.mrr_usd"), d.ejes, "mas", lambda x: U.fmt_num(x / 1000, 1) + "k", w=w, h=h),
        mini("Altas pagas", d.s("pagos.altas"), d.ejes, "mas", U.fmt_num, w=w, h=h),
        mini("Bajas confirmadas", d.s("pagos.bajas_confirmadas"), d.ejes, "menos", U.fmt_num, w=w, h=h),
        mini("Pedidos de baja", d.s("pagos.pedidos_baja"), d.ejes, "menos", U.fmt_num, w=w, h=h))
    tar = ('<div class="card franja">Cuentas pagas vigentes <b>%s</b> (antes %s) · Stripe %s cobros (antes %s), Hotmart %s · '
           'Bajas pedidas desde Nova Soporte: %s · Recuperadas: %s · Altas por %s.</div>'
           % (U.fmt_num(d.v("pagos.cuentas_pagas")), U.fmt_num(d.v("pagos.cuentas_pagas", -2)), U.fmt_num(d.v("pagos.cobros_stripe")),
              U.fmt_num(d.v("pagos.cobros_stripe", -2)), U.fmt_num(d.v("pagos.cobros_hotmart")), U.fmt_num(d.v("pagos.bajas_por_nova")),
              U.fmt_num(d.v("pagos.bajas_recuperadas")), U.fmt_usd(d.v("pagos.altas_usd"))))
    return seccion("pagos-1", "PAGOS · 1/2 · EVOLUTIVO", titulo, g + tar,
                   pie(d, "Fuente: payments y billing_change_requests (DB users) · USD de precio de lista (lo cobrado va en moneda local) · MRR aproximado por el último cobro vigente; el flujo de bajas existe desde el 26/10"),
                   "#7d97ff")


def pagos_2(d):
    o = d.issues("pagos") or {}
    titulo = "%s cuentas tuvieron un cobro fallido (%s) y %s pagaron un upgrade (%s)" % (
        U.fmt_num(d.v("pagos.cuentas_fallidas")), d.var("pagos.cuentas_fallidas"), U.fmt_num(d.v("pagos.upgrades")), d.var("pagos.upgrades"))
    c1 = ('<div class="card" style="flex:1"><h3>Cuentas con cobro fallido · <span class="%s">%s</span></h3>%s'
          '<p class="txt">%s intentos: Hotmart %s · Stripe %s (Stripe se registra desde el 14/11)</p></div>'
          % (clase_tend(d.tend("pagos.cuentas_fallidas")), d.var("pagos.cuentas_fallidas"),
             barras(d.s("pagos.cuentas_fallidas"), d.ejes, 760, 260, U.fmt_num, None, "Cuentas con cobro fallido", fs=20),
             U.fmt_num(d.v("pagos.intentos_fallidos")), U.fmt_num(d.v("pagos.fallidos_hotmart")), U.fmt_num(d.v("pagos.fallidos_stripe"))))
    tope = d.det("pagos").get("pedidos_tope") or []
    c2 = ('<div class="card" style="flex:1"><h3>Upgrades pagados · <span class="%s">%s</span></h3>%s'
          '<p class="txt">Pedidos de upgrade por tope: %s (antes %s)%s. Avisos de tope en conversations: %s a %s cuentas, %s clics.</p></div>'
          % (clase_tend(d.tend("pagos.upgrades")), d.var("pagos.upgrades"),
             barras(d.s("pagos.upgrades"), d.ejes, 760, 260, U.fmt_num, None, "Upgrades pagados", fs=20),
             U.fmt_num(d.v("pagos.pedidos_tope")), U.fmt_num(d.v("pagos.pedidos_tope", -2)),
             (": " + e(", ".join("%s %s" % (x["n"], x["dominio"] or "?") for x in tope))) if tope else "",
             U.fmt_num(d.v("pagos.avisos_tope")), U.fmt_num(d.v("pagos.avisos_tope_cuentas")), U.fmt_num(d.v("pagos.avisos_tope_clics"))))
    cuerpo = '<div class="fila" style="flex:1">%s%s</div>' % (c1, c2)
    return seccion("pagos-2", "PAGOS · 2/2 · COBROS FALLIDOS Y UPGRADES", titulo, cuerpo,
                   pie(d, "Fuente: payments (eventos de fallo de Hotmart y Stripe), payments.concept_kind, billing_change_requests (DB users), feature_limit_notices (DB contacts)"),
                   "#7d97ff")


# ------------------------------------------------------------------------------------------------ NOVA
def nova_real(d, i=-1):
    """Si esa semana se midió el uso real de Nova (assistant.usage_log por db/query, desde el PR #1100)."""
    return U.num(d.v("nova.costo_usd", i)) is not None


def nova_1(d):
    k = "nova.turnos"
    real = nova_real(d)
    if real:
        titulo = "Nova cobró %s turnos (%s) en %s cuentas (%s) y costó %s (%s); el %s de los turnos salió sin error" % (
            U.fmt_num(d.v(k)), d.var(k), U.fmt_num(d.v("nova.cuentas")), d.var("nova.cuentas"),
            U.fmt_usd(d.v("nova.costo_usd")), d.var("nova.costo_usd"), U.fmt_pct(d.v("nova.pct_exitosas")))
    else:
        titulo = "Nova cobró %s turnos (%s) en %s cuentas (%s); su costo real sigue sin medición" % (
            U.fmt_num(d.v(k)), d.var(k), U.fmt_num(d.v("nova.cuentas")), d.var("nova.cuentas"))
    graf = ('<div class="card"><h3>Turnos cobrados en créditos</h3>%s<p class="txt sm">La semana del 12/10 es parcial: los créditos de Nova arrancaron a mediados de octubre.</p></div>'
            % barras(d.s(k), d.ejes, 1060, 260, U.fmt_num, None, "Turnos de Nova por semana", color_actual="#8b7cf6", fs=21))
    if real:
        def chico(x):   # 4 minis por fila: etiquetas de 3-4 caracteres para que no se encimen
            n = U.num(x)
            return U.fmt_corto(x) if n is None else (U.fmt_num(n / 1000, 1) + "k" if abs(n) >= 1000 else U.fmt_num(n))
        minis = '<div class="fila">%s%s%s%s</div>' % (
            mini("Costo real (USD)", d.s("nova.costo_usd"), d.ejes, "menos", chico, w=230, h=118),
            mini("Conversaciones", d.s("nova.conversaciones"), d.ejes, "mas", chico, w=230, h=118),
            mini("Cuentas con turnos", d.s("nova.cuentas"), d.ejes, "mas", chico, w=230, h=118),
            mini("Créditos cobrados", d.s("nova.creditos"), d.ejes, "mas", chico, w=230, h=118))
    else:
        minis = '<div class="fila">%s%s</div>' % (
            mini("Cuentas con turnos", d.s("nova.cuentas"), d.ejes, "mas", U.fmt_num, w=480, h=120),
            mini("Créditos cobrados", d.s("nova.creditos"), d.ejes, "mas", U.fmt_corto, w=480, h=120))
    notas = ('<p class="txt">Modelo: Gemini %s · DeepSeek %s (%s).</p><p class="txt" style="margin-top:6px">Costo: techo por créditos ≈ <b>%s</b> '
             '(a USD 0,02); costo real: <span class="sm">Sin medición</span>.</p><p class="txt" style="margin-top:6px">Disponibilidad %s.</p>'
             % (U.fmt_num(d.v("nova.turnos_gemini")), U.fmt_num(d.v("nova.turnos_deepseek")), d.var("nova.turnos_deepseek"),
                U.fmt_usd(d.v("nova.techo_usd")), U.fmt_pct(d.v("nova.disponibilidad"), 3)))
    if real:
        notas = ('<p class="txt">Modelo: Gemini %s · DeepSeek %s (%s).</p><p class="txt" style="margin-top:6px">Costo real: <b>%s</b> '
                 '(%s) · %s por turno · techo por créditos %s.</p><p class="txt" style="margin-top:6px">Respuesta: p50 %s s · p95 %s s. '
                 'Disponibilidad %s.</p>'
                 % (U.fmt_num(d.v("nova.turnos_gemini")), U.fmt_num(d.v("nova.turnos_deepseek")), d.var("nova.turnos_deepseek"),
                    U.fmt_usd(d.v("nova.costo_usd")), d.var("nova.costo_usd"), U.fmt_usd(d.v("nova.costo_por_turno")),
                    U.fmt_usd(d.v("nova.techo_usd")), U.fmt_num(d.v("nova.p50_s"), 1), U.fmt_num(d.v("nova.p95_s"), 1),
                    U.fmt_pct(d.v("nova.disponibilidad"), 3)))
    tarjeta = actual("ACTUAL · turnos", d.v(k), d.v(k, -2), "mas", U.fmt_num, None, notas, grande=80)
    cuerpo = '<div class="fila" style="flex:1"><div class="col" style="flex:2.1">%s%s</div><div style="flex:1">%s</div></div>' % (graf, minis, tarjeta)
    return seccion("nova-1", "NOVA · 1/2 · EVOLUTIVO", titulo, cuerpo,
                   pie(d, "Fuente: ai_quota_ledger_entries (débitos nova_turn, DB users)%s, vigia-prod-dias.json · Los turnos cobrados no incluyen Soporte, "
                          "onboarding, turnos bloqueados ni cuentas exentas" % (", assistant.usage_log (costo real, todos los turnos)" if real else "")),
                   "#8b7cf6")


def nova_2(d):
    """Calidad de las respuestas de Nova (assistant.usage_log y feedback). Issues y PRs van al final del deck."""
    metricas = [("Turnos sin error", "nova.pct_exitosas", U.fmt_pct, "mas"), ("Turnos con error", "nova.errores", U.fmt_num, "menos"),
                ("Promesas falsas", "nova.promesas_falsas", U.fmt_num, "menos"), ("Turnos de Soporte", "nova.soporte", U.fmt_num, "neutra"),
                ("Respuestas útiles (👍)", "nova.pct_utiles", U.fmt_pct, "mas"), ("Respuesta p95 (s)", "nova.p95_s", lambda x: U.fmt_num(x, 1), "menos")]
    faltan = [(n, d.v(k)) for n, k, _, _ in metricas if U.num(d.v(k)) is None]
    for n, v in faltan:
        d.anotar_sm("nova", n, v if U.es_sm(v) and v else U.sin_medicion("hermes no lee la base de Nova", "2026-11-23"))
    if len(faltan) == len(metricas):
        titulo = "La calidad de las respuestas de Nova sigue sin medición"
        v0 = faltan[0][1]
        motivo = v0.get("sin_medicion") if U.es_sm(v0) and v0 else "hermes no lee la base de Nova"
        cuerpo = ('<div class="card"><h3>Sin medición</h3>%s</div>'
                  % tabla(["Métrica (assistant.usage_log)", "Motivo", "Desde"],
                          [[" · ".join(n for n, _ in faltan), e(motivo), "23/11/2026"]], ["44%", "40%", "16%"], fs=22))
    else:
        titulo = "Nova respondió sin error el %s de los turnos; hubo %s promesas falsas (%s) y %s turnos de Soporte" % (
            U.fmt_pct(d.v("nova.pct_exitosas")), U.fmt_num(d.v("nova.promesas_falsas")), d.var("nova.promesas_falsas"),
            U.fmt_num(d.v("nova.soporte")))
        cajas = [mini(n, d.s(k), d.ejes, sentido, fmt, w=500, h=150) for n, k, fmt, sentido in metricas]
        cuerpo = ('<div class="fila">%s%s%s</div><div class="fila">%s%s%s</div>'
                  '<p class="txt sm">Promesa falsa: Nova dijo que hizo algo y no lo hizo. Útiles: votos 👍 sobre los valorados (%s votos en la semana).</p>'
                  % tuple(cajas + [U.fmt_num(d.v("nova.valoraciones"))]))
    return seccion("nova-2", "NOVA · 2/2 · CALIDAD DE LAS RESPUESTAS", titulo, cuerpo,
                   pie(d, "Fuente: assistant.usage_log y assistant.feedback (Nova, solo lectura por db/query) · Todos los turnos servidos"), "#8b7cf6")


# ------------------------------------------------------------------------------------------------ COMUNIDADES
def com_1(d):
    medido_ok = not U.es_sm(d.v("comunidades.envios")) and U.num(d.v("comunidades.envios")) is not None
    if medido_ok:
        titulo = "Comunidades entregó %s mensajes a grupos (%s) desde %s cuentas; el %s de los envíos programados falló completo" % (
            U.fmt_num(d.v("comunidades.envios")), d.var("comunidades.envios"), U.fmt_num(d.v("comunidades.usuarios_activos")),
            U.fmt_pct(d.v("comunidades.pct_fallo"), 1))
        w, h = 470, 150
        cajas = '<div class="fila">%s%s%s</div><div class="fila">%s%s%s</div>' % (
            mini("Mensajes entregados a grupos", d.s("comunidades.envios"), d.ejes, "mas", U.fmt_num, w=w, h=h),
            mini("Cuentas que enviaron", d.s("comunidades.usuarios_activos"), d.ejes, "mas", U.fmt_num, w=w, h=h),
            mini("Envíos programados ejecutados", d.s("comunidades.programados"), d.ejes, "mas", U.fmt_num, w=w, h=h),
            mini("Entregas fallidas", d.s("comunidades.envios_fallidos"), d.ejes, "menos", U.fmt_num, w=w, h=h),
            mini("% de envíos que fallaron completos", d.s("comunidades.pct_fallo"), d.ejes, "menos", lambda x: U.fmt_num(x, 1) + " %", w=w, h=h),
            mini("Con fallo parcial", d.s("comunidades.parciales"), d.ejes, "menos", U.fmt_num, w=w, h=h))
    else:
        titulo = "Sin cifras de envíos esta semana porque falta la lectura de la base groups; la disponibilidad fue %s y hubo %s pedidos de upgrade por tope" % (
            U.fmt_pct(d.v("comunidades.disponibilidad"), 3), U.fmt_num(d.v("comunidades.pedidos_tope")))
        cajas = ""
        for nom, k in (("Usuarios activos", "comunidades.usuarios_activos"), ("Envíos a grupos", "comunidades.envios"),
                       ("% fallo completo", "comunidades.pct_fallo")):
            v = d.v(k)
            d.anotar_sm("comunidades", nom, v)
            cajas += ('<div class="card" style="flex:1"><h3>%s</h3><p class="sm" style="font-size:40px">Sin medición</p><p class="txt">%s</p></div>'
                      % (e(nom), e(U.texto_sm(v) if U.es_sm(v) else "")))
        cajas = '<div class="fila" style="flex:1">%s</div>' % cajas
    medido = ('<div class="card franja">Llamadas por la API pública a communities: <b>%s</b> (antes %s, <span class="%s">%s</span>) · '
              'Pedidos de upgrade por tope (mensajes programados): <b>%s</b> (antes %s) · Disponibilidad: <b>%s</b>, %s min caído (antes %s) · '
              'Casos de soporte en Notion: <span class="sm">Sin medición en v1</span></div>'
              % (num_o_sm(d, "comunidades", "api.llamadas_communities"), U.fmt_num(d.v("api.llamadas_communities", -2)),
                 clase_tend(d.tend("api.llamadas")), U.fmt_var(d.v("api.llamadas_communities"), d.v("api.llamadas_communities", -2)),
                 U.fmt_num(d.v("comunidades.pedidos_tope")), U.fmt_num(d.v("comunidades.pedidos_tope", -2)),
                 U.fmt_pct(d.v("comunidades.disponibilidad"), 3), U.fmt_num(d.v("comunidades.minutos_caidos")),
                 U.fmt_pct(d.v("comunidades.disponibilidad", -2), 3)))
    d.anotar_sm("comunidades", "Casos de soporte en Notion", d.v("comunidades.casos_soporte"))
    cuerpo = '%s%s' % (cajas, medido)
    fuente = ("Fuente: DB groups (scheduled_messages por rango de PK; message_deliveries por scheduled_message_id; usuario jerry_ro de solo lectura), "
              "api_call_log, billing_change_requests (DB users), vigia-prod-dias.json") if medido_ok else \
        "Fuente: api_call_log de communities (PC, 23-nov), billing_change_requests (DB users), vigia-prod-dias.json"
    d.anotar_sm("comunidades", "Costo AWS del dominio", U.sin_medicion("AWS no tiene etiquetas de costo por dominio", "2026-11-23"))
    return seccion("com-1", "COMUNIDADES · EVOLUTIVO", titulo, cuerpo, pie(d, fuente), "#fd9aed")


# ------------------------------------------------------------------------------------------------ INFRA
def infra_1(d):
    k = "infra.aws_usd"
    serie = [U.num(x) for x in d.s(k)]
    seguidas = 0
    for i in range(len(serie) - 1, 0, -1):
        if serie[i] is not None and serie[i - 1] is not None and serie[i] < serie[i - 1]:
            seguidas += 1
        else:
            break
    titulo = "AWS costó %s (%s)%s; sin Kiro, %s (%s)" % (
        U.fmt_usd(d.v(k)), d.var(k), {0: "", 1: "", 2: ", segunda semana seguida a la baja", 3: ", tercera semana seguida a la baja"}.get(seguidas, ", %d semanas seguidas a la baja" % seguidas),
        U.fmt_usd(d.v("infra.aws_sin_kiro_usd")), d.var("infra.aws_sin_kiro_usd"))
    graf = ('<div class="card" style="flex:1.5"><h3>Costo AWS por semana (USD) · gris: sin Kiro</h3>%s'
            '<p class="txt">Actual %s · anterior %s · <span class="%s">%s</span> · sin Kiro %s contra %s</p></div>'
            % (apiladas([("Sin Kiro", d.s("infra.aws_sin_kiro_usd"), "#5b6fa3"), ("Kiro", d.s("infra.aws_kiro_usd"), "#ffa94d")],
                        d.ejes, 960, 380, lambda x: U.fmt_num(x, 0), "Costo AWS por semana", fs=21),
               U.fmt_usd(d.v(k)), U.fmt_usd(d.v(k, -2)), clase_tend(d.tend(k)), d.var(k), U.fmt_usd(d.v("infra.aws_sin_kiro_usd")),
               U.fmt_usd(d.v("infra.aws_sin_kiro_usd", -2))))
    filas = []
    for nom, kk in (("RDS", "infra.aws_rds_usd"), ("Kiro", "infra.aws_kiro_usd"), ("S3", "infra.aws_s3_usd"),
                    ("Lambda", "infra.aws_lambda_usd"), ("EC2 (otros)", "infra.aws_ec2_otros_usd"), ("EC2", "infra.aws_ec2_usd"),
                    ("API Gateway", "infra.aws_api_gateway_usd"), ("SQS", "infra.aws_sqs_usd")):
        filas.append([nom, (e(U.fmt_usd(d.v(kk), False)), "num"), (e(U.fmt_usd(d.v(kk, -2), False)), "num"), celda_var(d.v(kk), d.v(kk, -2), "menos")])
    t = '<div class="card" style="flex:1"><h3>Por servicio</h3>%s</div>' % tabla(["Servicio", "Semana", "Anterior", "Var."], filas, None, fs=21)
    nota = ('<div class="card franja">Costo por dominio: <span class="sm">Sin medición (no hay etiquetas de costo activas; propuesta: etiquetar por app)</span>. '
            '%s</div>' % ("Los últimos días son estimados: Cost Explorer ajusta en 24 a 48 h." if d.det("infra").get("aws_estimado") else ""))
    d.anotar_sm("infra", "Costo AWS por dominio", U.sin_medicion("no hay etiquetas de costo activas", "2026-11-23"))
    return seccion("infra-1", "INFRAESTRUCTURA · 1/2 · COSTOS AWS (USD)", titulo, '<div class="fila" style="flex:1">%s%s</div>%s' % (graf, t, nota),
                   pie(d, "Fuente: AWS Cost Explorer, UnblendedCost diario (IAM jerry, solo lectura), sumado por semana en días UTC", False), "#ffa94d")


def infra_2(d):
    ruido = d.det("infra").get("p2_ruido")
    titulo = "Disponibilidad de %s con %s minutos caídos%s" % (
        U.fmt_pct(d.v("infra.disponibilidad"), 3), U.fmt_num(d.v("infra.minutos_caidos")),
        ("; %s de las %s alarmas P2 vienen de una sola alarma ruidosa" % (ruido["n"], U.fmt_num(d.v("infra.alarmas_p2")))) if ruido else "")
    caidos = d.det("infra").get("caidos") or []
    p1 = d.det("infra").get("alarmas_p1") or []

    def caja(nom, k, sentido, extra, dec=0, pct=False):
        v, a = d.v(k), d.v(k, -2)
        t = U.tendencia(v, a, sentido, 0.05 if pct else 3.0)
        val = U.fmt_pct(v, 3) if pct else U.fmt_num(v)
        ant = U.fmt_pct(a, 3) if pct else U.fmt_num(a)
        if U.es_sm(v):
            d.anotar_sm("infra", nom, v)
        return ('<div class="card" style="flex:1"><h3>%s</h3><p style="font-family:Montserrat;font-size:58px;font-weight:800" class="%s">%s</p>'
                '<p class="txt">antes %s</p><p class="txt">%s</p></div>' % (e(nom), clase_tend(t), e(val), e(ant), extra))
    fila = '<div class="fila">%s%s%s%s</div>' % (
        caja("Disponibilidad", "infra.disponibilidad", "mas", "18 chequeos del vigía", pct=True),
        caja("Minutos caídos", "infra.minutos_caidos", "menos", e(", ".join("%s %s" % (s, m) for s, m in caidos[:2]) or "—")),
        caja("Alarmas P1 (disparos)", "infra.alarmas_p1", "menos", e(", ".join("%s: %d" % (n.replace("centinela-P1-", ""), c) for n, c in p1[:2]) or "—")),
        caja("Alarmas P2 (disparos)", "infra.alarmas_p2", "menos",
             e(("%s de %s → recalibrar" % (ruido["n"], ruido["alarma"].replace("centinela-P2-", ""))) if ruido else "—")))
    doms = [("Pagos y cuentas", "pagos"), ("Mensajes", "mensajes"), ("IA", "ia"), ("Nova", "nova"), ("Comunidades", "comunidades"), ("Stats", "otros")]
    disp = " · ".join("%s %s" % (n, U.fmt_pct(d.v("%s.disponibilidad" % k), 3)) for n, k in doms)
    franja = ('<div class="card franja"><b>Disponibilidad por dominio:</b> %s<br>'
              '<b>Hallazgos del Centinela y del Investigador:</b> %s (antes %s)</div>' % (e(disp), U.fmt_num(d.v("infra.hallazgos")), U.fmt_num(d.v("infra.hallazgos", -2))))
    d.anotar_sm("infra", "Issues de infraestructura", U.sin_medicion("no hay tracker de issues de infraestructura", "2026-11-23"))
    return seccion("infra-2", "INFRAESTRUCTURA · 2/2 · DISPONIBILIDAD, INCIDENTES Y ALARMAS", titulo, fila + franja,
                   pie(d, "Fuente: vigia-prod-dias.json (18 chequeos), CloudWatch describe-alarm-history (centinela-*), produccion.jsonl · AWS guarda el historial de alarmas 30 días: cada semana se guarda una foto", False),
                   "#ffa94d")


# ------------------------------------------------------------------------------------------------ ISSUES Y PRODUCCIÓN (al final)
DOMINIOS_ISSUES = [("ia", "Cobros por IA", "#70e4f9"), ("mensajes", "Mensajes", "#75d31f"), ("api", "Nueva API", "#ffd166"),
                   ("pagos", "Pagos", "#7d97ff"), ("nova", "Nova", "#8b7cf6"), ("comunidades", "Comunidades", "#fd9aed")]


def _serie_pend(d, dom):
    s = [((f or {}).get("issues") or {}).get(dom, {}).get("pendientes") if f else None for f in d.f]
    return [x if x is not None else U.sin_medicion("sin foto") for x in s]


def issues_1(d):
    """24-nov (Juan): issues y PRs de todos los dominios juntos, al final, para no cruzarlos con los datos del producto."""
    filas, tot = [], {"cerradas": 0, "pendientes": 0, "criticas": 0, "altas": 0, "prs": 0}
    for dom, nom, color in DOMINIOS_ISSUES:
        o, p = d.issues(dom), d.prs(dom)
        prs_ant = serie_prs(d, dom)[-2]
        prs_txt = ("%d (antes %s)" % (p["n"], U.fmt_num(prs_ant))) if U.num(prs_ant) is not None else str(p["n"])
        tot["prs"] += p["n"]
        if not o:
            filas.append(['<b style="color:%s">%s</b>' % (color, nom), ('<span class="sm">Sin medición</span>', ""), "", "", "", "", "", (prs_txt, "num")])
            continue
        for k in ("cerradas", "pendientes", "criticas", "altas"):
            tot[k] += o[k]
        vieja = " ".join("#%s" % x["numero"] for x in (o.get("lista") or [])[:3]) or "—"
        filas.append(['<b style="color:%s">%s</b>' % (color, nom), (str(o["inicio"]), "num"), (str(o["nuevas"]), "num"),
                      (str(o["cerradas"]), "num"), ("<b>%d</b>" % o["pendientes"], "num"),
                      ("%d / %d" % (o["criticas"], o["altas"]), "num"), e(vieja), (prs_txt, "num")])
    filas.append(['<b style="color:#ffa94d">Infraestructura</b>', ('<span class="sm">Sin tracker de issues</span>', ""), "", "", "", "", "", "—"])
    t = tabla(["Dominio", "Al inicio", "Nuevas", "Cerradas", "Pendientes", "Críticas / altas", "Críticas o altas abiertas", "PRs a producción"],
              filas, ["17%", "9%", "9%", "10%", "11%", "12%", "17%", "15%"], fs=23)
    titulo = "Se cerraron %d issues y quedan %d pendientes (%d críticas, %d altas); salieron %d PRs a producción" % (
        tot["cerradas"], tot["pendientes"], tot["criticas"], tot["altas"], tot["prs"])
    nota = ('<p class="txt sm" style="margin-top:12px">Cada issue o PR cuenta en un solo dominio (IA &gt; Nueva API &gt; app). PRs: cobertura parcial, '
            'produccion.jsonl registra %s de %s PRs mergeados en el monorepo.</p>'
            % (U.fmt_num(d.v("prs.produccion_jsonl")), U.fmt_num(d.v("prs.mergeados_github"))))
    return seccion("issues-1", "ISSUES Y PRODUCCIÓN · 1/2 · POR DOMINIO", titulo, t + nota,
                   pie(d, "Fuente: GitHub Funnelchat20/Funnelchat por label app:* (antes del 17/11 se suman los repos archivados), produccion.jsonl", False))


def issues_2(d):
    pend = [mini(nom, _serie_pend(d, dom), d.ejes, "menos", U.fmt_num, w=212, h=130) for dom, nom, _ in DOMINIOS_ISSUES]
    prs = [mini(nom, serie_prs(d, dom), d.ejes, "neutra", U.fmt_num, w=212, h=130) for dom, nom, _ in DOMINIOS_ISSUES]
    sube = [nom for dom, nom, _ in DOMINIOS_ISSUES if (U.num(_serie_pend(d, dom)[-1]) or 0) > (U.num(_serie_pend(d, dom)[-2]) or 0)]
    titulo = ("Los pendientes subieron en %s; en el resto bajaron o quedaron igual" % ", ".join(sube)) if sube else \
        "Los pendientes bajaron o quedaron igual en todos los dominios"
    cuerpo = ('<p class="txt"><b>Issues pendientes al cierre de cada semana</b></p><div class="fila">%s</div>'
              '<p class="txt" style="margin-top:6px"><b>PRs a producción por semana</b></p><div class="fila">%s</div>'
              % ("".join(pend), "".join(prs)))
    return seccion("issues-2", "ISSUES Y PRODUCCIÓN · 2/2 · EVOLUTIVO POR DOMINIO", titulo, cuerpo,
                   pie(d, "Fuente: GitHub Funnelchat20/Funnelchat por label app:*, produccion.jsonl (cobertura parcial)", False))


DIAPOSITIVAS = [tablero, ia_1, ia_2, ia_3, ia_4, msg_1, msg_2, msg_3, api_1, api_2, api_3, pagos_1, pagos_2,
                nova_1, nova_2, com_1, infra_1, infra_2, issues_1, issues_2]


def render(d, raiz, enviado):
    partes = [portada(d, enviado)]
    for fn in DIAPOSITIVAS:
        partes.append(fn(d))
    lun = d.lunes[-1]
    return ('<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=1920">'
            '<title>Reporte semanal por dominio · %s</title><style>%s</style></head><body>%s</body></html>'
            % (e(U.rango_texto(lun)), css(raiz), "\n".join(partes))), len(partes)
