"""Cuerpo del correo del reporte semanal: un análisis que Claude (claude-tarea, cupo reservado) escribe cada semana con el
texto del deck y las cifras de las 6 fotos. 24-nov, Juan: «la idea es que en el cuerpo sugiera mejoras o dé puntos
importantes, no que sea algo genérico, plano, preescrito».

Control: cada cifra del texto tiene que estar tal cual en los datos que se le pasaron (el deck o las métricas). Si alguna
no está, o el texto se pasa de largo, se le pide una vez más con la lista de lo que no calzó; si vuelve a fallar,
generar() devuelve None y el correo sale con el resumen de cifras (entrega.py avisa a Juan). El análisis queda en
<salida>/analisis.json (con el hash de los datos: si no cambian, no se vuelve a pedir) y el de la semana anterior se le
pasa para que haga seguimiento de lo que sugirió.
"""

import datetime as dt
import hashlib
import html.parser
import json
import os
import re
import subprocess

from . import foto, util as U

VERSION = 3   # sube si cambian las instrucciones: invalida el análisis guardado
PALABRAS_MAX = 230   # el pedido dice 180: margen para que no se pierda una semana por poco
CLAUDE_TAREA = "~/.local/bin/claude-tarea"
TOPE_S = 20 * 60

INSTRUCCIONES = """Eres Jerry 2.0, el PO de FunnelChat. Escribe el CUERPO del correo con el que mandas el reporte semanal \
por dominio de la semana {rango} a los socios (Francisco, Alejandro, Horacio y Juan). El deck va adjunto con todo el \
detalle: el correo es corto y va a lo que hay que saber y hacer.

Datos (lo único que puedes usar), más abajo:
- DECK: el texto de cada diapositiva (títulos, notas, tablas y alertas).
- MÉTRICAS: cada métrica con actual, anterior, variación, serie de 6 semanas (de la más vieja a la reportada) y \
«mejor_si»: «mas» (mejor si sube), «menos» (mejor si baja) o «neutra».
- ANÁLISIS ANTERIOR: lo que escribiste la semana pasada (puede no haber).

Formato (texto plano de correo; sin Markdown, nada de #, ** ni tablas; viñetas con «•»):
- Una línea de apertura: lo más importante de la semana, con su cifra. No saludes (el correo ya empieza con «Hola,»).
- «Lo importante»: 3 viñetas como máximo, de una o dos líneas cada una: qué cambió, con cifra, y por qué importa.
- «Qué haría»: 3 viñetas como máximo, de una línea cada una: la acción concreta y el dato que la justifica.
- Solo si hay análisis anterior y algo de eso cambió: una línea «Seguimiento:» con lo que pasó.
- Nada más: sin firma, sin despedida y sin decir que el deck va adjunto (eso lo agrega el correo).
Máximo 180 palabras en total.

Tono: como un PO que les escribe a sus socios. Frases cortas, directas, humanas. Primero lo que importa. Sin relleno, \
sin frases de cortesía y sin jerga técnica: nada de nombres de tablas, de alarmas o de endpoints; di qué es en palabras \
simples («una alarma de accounts que avisa de más», «el envío de mensajes por la API»).

Reglas:
- Cada cifra sale tal cual de DECK o MÉTRICAS, con el mismo formato (2.627.179 · 13,1 % · USD 196,24). No calcules \
cifras nuevas, no redondees distinto ni conviertas a «millones» o «mil». Usa pocas cifras: solo las que sostienen cada \
punto.
- Cada cifra va con el mismo sujeto y la misma unidad que en los datos: si el deck dice «difusiones», no digas \
«envíos»; si dice «llamadas», no digas «usuarios».
- Nada genérico: cada punto lleva un dato de esta semana. Nada de «seguir monitoreando», «es importante», «optimizar».
- No inventes causas. Si el deck no explica un cambio, dilo en pocas palabras («sin causa clara todavía»).
- Elige por impacto en el negocio (ingresos, costos, clientes, riesgo). Mira lo que va contra «mejor_si», lo que se \
repite varias semanas y lo que el deck marca como alerta o «A verificar».
- Por dominio, nunca por persona ni por desarrollador. A una cuenta de cliente la nombras por su número, como en el deck.

Responde SOLO con el cuerpo, entre una línea «@@CUERPO@@» y una línea «@@FIN@@». Nada antes ni después.
"""


class _Texto(html.parser.HTMLParser):
    """El texto visible del deck: una marca por diapositiva, tablas como «a | b | c», sin estilos ni gráficos SVG."""
    BLOQUE = {"p", "div", "h1", "h2", "h3", "tr", "li", "table", "br"}

    def __init__(self):
        super().__init__()
        self.partes, self.saltar = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "svg"):
            self.saltar += 1
        elif tag == "section":
            self.partes.append("\n\n=== DIAPOSITIVA ===\n")
        elif tag in ("td", "th"):
            self.partes.append(" | ")
        elif tag in self.BLOQUE:
            self.partes.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "svg"):
            self.saltar = max(0, self.saltar - 1)
        elif tag in self.BLOQUE:
            self.partes.append("\n")

    def handle_data(self, data):
        if not self.saltar:
            self.partes.append(data)


def texto_deck(html_txt):
    p = _Texto()
    p.feed(html_txt)
    lineas = [re.sub(r"[ \t ]+", " ", x).strip(" |") for x in "".join(p.partes).splitlines()]
    out = []
    for x in lineas:
        if x or (out and out[-1]):
            out.append(x)
    return "\n".join(out).strip()


def metricas(ctx, lunes):
    """{métrica: actual, anterior, variación, serie de 6 semanas, mejor_si}, con el formato del deck."""
    fotos = [foto.leer(ctx.estado, s) for s in U.semanas_hasta(lunes, 6)]
    act = (fotos[-1] or {}).get("metricas", {})
    sentidos = ctx.cfg.get("sentidos", {})
    out = {}
    for k in sorted(act):
        try:
            serie = [U.num(foto.metrica(f, k)) for f in fotos]
        except Exception:   # noqa: BLE001 — un valor raro no frena el análisis
            continue
        if serie[-1] is None and U.es_sm(act[k]):
            out[k] = {"sin_medicion": act[k].get("sin_medicion")}
            continue
        if all(x is None for x in serie):
            continue
        dec = 0 if all(x is None or float(x).is_integer() for x in serie) else 2

        def f(x):
            return U.fmt_num(x, dec) if x is not None else "s/d"

        a, b = serie[-1], serie[-2]
        var = "s/d"
        if a is not None and b:
            p = 100.0 * (a - b) / abs(b)
            var = "%s%s %%" % ("+" if p >= 0 else "−", U.fmt_num(abs(p), 1))
        out[k] = {"actual": f(a), "anterior": f(b), "variacion": var, "serie_6_semanas": [f(x) for x in serie],
                  "mejor_si": sentidos.get(k, "neutra")}
    return out


NUM = re.compile(r"\d+(?:[.,]\d+)*")


def _cifras(t):
    return {m.group(0).rstrip(".,") for m in NUM.finditer(t or "")}


def no_calzan(cuerpo, fuente):
    """Las cifras del texto que no están tal cual en los datos (se aceptan sueltos los enteros ≤ 31 y el año)."""
    malas = set()
    for c in _cifras(cuerpo):
        if c in fuente or (re.fullmatch(r"\d{1,2}", c) and int(c) <= 31) or re.fullmatch(r"20\d\d", c):
            continue
        malas.add(c)
    return sorted(malas)


def _pedir(ctx, entrada, proveedor):
    # El timer corre con el PATH de systemd (sin ~/.local/bin): claude-tarea tiene que encontrar «claude».
    env = dict(os.environ)
    env["PATH"] = ":".join([os.path.expanduser("~/.local/bin"), os.path.expanduser("~/.npm-global/bin"), env.get("PATH", "/usr/bin:/bin")])
    r = subprocess.run([os.path.expanduser(CLAUDE_TAREA), "análisis del reporte semanal", "--tipo", "jerry-reporte-semanal",
                        "--estimado", "2", "--proveedor", proveedor, "--", "-p", "--output-format", "text"],
                       input=entrada, capture_output=True, text=True, timeout=TOPE_S, cwd=os.path.expanduser("~"), env=env)
    m = re.search(r"@@CUERPO@@\s*(.*?)\s*@@FIN@@", r.stdout or "", re.S)
    if not m:
        ctx.log("análisis: claude-tarea (%s) no devolvió el cuerpo (rc %s): %s" % (proveedor, r.returncode,
                                                                                    ((r.stderr or r.stdout or "")[-200:]).strip()))
        return None
    # Sin análisis anterior no hay seguimiento: el modelo a veces igual pone «Seguimiento: no hay…».
    return re.sub(r"\n*^Seguimiento:[^\n]*\bno hay\b[^\n]*$", "", m.group(1).strip(), flags=re.M | re.I).strip()


def generar(ctx, lunes, res):
    """El cuerpo del correo (texto plano) o None si no se pudo escribir uno que pase el control."""
    lunes = dt.date.fromisoformat(str(lunes))
    salida = os.path.dirname(res["html"])
    deck_txt = texto_deck(open(res["html"]).read())
    met_txt = json.dumps(metricas(ctx, lunes), ensure_ascii=False, indent=0)
    h = hashlib.sha256(("%d\n%s\n%s" % (VERSION, deck_txt, met_txt)).encode()).hexdigest()
    guardado = os.path.join(salida, "analisis.json")
    try:
        g = json.load(open(guardado))
        if g.get("hash") == h and g.get("cuerpo"):
            return g["cuerpo"]
    except Exception:   # noqa: BLE001
        pass
    anterior = ""
    try:
        prev = lunes - dt.timedelta(days=7)
        anterior = json.load(open(os.path.join(ctx.estado, "salidas", str(prev), "analisis.json"))).get("cuerpo") or ""
    except Exception:   # noqa: BLE001
        pass
    base = (INSTRUCCIONES.format(rango=U.rango_texto(lunes)) + "\n=== DECK ===\n" + deck_txt + "\n\n=== MÉTRICAS ===\n"
            + met_txt + "\n\n=== ANÁLISIS ANTERIOR ===\n" + (anterior or "(no hay)") + "\n")
    fuente = _cifras(deck_txt) | _cifras(met_txt)
    nota = ""
    for intento, proveedor in enumerate(("claude", "auto"), 1):
        cuerpo = _pedir(ctx, base + nota, proveedor)
        if not cuerpo:
            continue
        malas, palabras = no_calzan(cuerpo, fuente), len(cuerpo.split())
        if not malas and palabras <= PALABRAS_MAX:
            with open(guardado + ".tmp", "w") as fh:
                json.dump({"hash": h, "cuerpo": cuerpo, "intento": intento, "proveedor": proveedor, "palabras": palabras,
                           "at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, fh, ensure_ascii=False, indent=1)
            os.replace(guardado + ".tmp", guardado)
            ctx.log("análisis: listo (%d palabras, intento %d)" % (palabras, intento))
            return cuerpo
        ctx.log("análisis: intento %d no pasó el control (cifras que no están en los datos: %s; %d palabras)"
                % (intento, ", ".join(malas) or "ninguna", palabras))
        nota = ("\n=== CORRECCIÓN ===\nTu versión anterior no pasó el control. %s%sVuelve a escribirla completa.\n=== TU VERSIÓN ANTERIOR ===\n%s\n"
                % (("Estas cifras no están tal cual en DECK ni en MÉTRICAS: %s. Cópialas tal cual o quítalas. " % ", ".join(malas)) if malas else "",
                   ("Tenía %d palabras: el máximo es 180. " % palabras) if palabras > PALABRAS_MAX else "", cuerpo))
    return None
