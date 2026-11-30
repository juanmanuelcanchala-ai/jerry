"""Ayudantes puros del reporte semanal por dominio: semana Bogotá, formato de cifras y tendencia.

Sin red ni base: todo lo de aquí tiene pruebas unitarias (tests/test_util.py).
Bogotá es UTC-5 todo el año (Colombia no tiene horario de verano).
"""

import datetime as dt
import math

BOGOTA = dt.timezone(dt.timedelta(hours=-5), "America/Bogota")
MENOS = "−"  # signo menos tipográfico (−), como en la quincenal
MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]
MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


# ----------------------------------------------------------------------------------------------- semana Bogotá
def lunes_de(fecha):
    """El lunes (date) de la semana de `fecha` (date en hora Bogotá)."""
    return fecha - dt.timedelta(days=fecha.weekday())


def ahora_bogota(ahora_utc=None):
    ahora_utc = ahora_utc or dt.datetime.now(dt.timezone.utc)
    return ahora_utc.astimezone(BOGOTA)


def semana_cerrada(ahora_utc=None):
    """El lunes de la última semana CERRADA (lunes 00:00 a domingo 23:59 Bogotá) en el momento `ahora_utc`.
    Un lunes a las 00:00 Bogotá en punto la semana anterior ya está cerrada."""
    hoy = ahora_bogota(ahora_utc).date()
    return lunes_de(hoy) - dt.timedelta(days=7)


def rango_utc(lunes):
    """[lunes 00:00 Bogotá, lunes siguiente 00:00 Bogotá) en UTC sin tz: (05:00 del lunes, 05:00 del lunes siguiente)."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    if lunes.weekday() != 0:
        raise ValueError("la semana empieza un lunes: %s" % lunes)
    a = dt.datetime.combine(lunes, dt.time()) + dt.timedelta(hours=5)
    return a, a + dt.timedelta(days=7)


def sql_ts(d):
    return d.strftime("%Y-%m-%d %H:%M:%S")


def iso_z(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def semana_iso(lunes):
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    y, w, _ = lunes.isocalendar()
    return "%d-W%02d" % (y, w)


def semanas_hasta(lunes, n=6):
    """Los `n` lunes que terminan en `lunes` (incluido), del más viejo al más nuevo."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    return [lunes - dt.timedelta(days=7 * i) for i in range(n - 1, -1, -1)]


def etiqueta_eje(lunes):
    """12/10 para el eje de los evolutivos (día/mes del lunes)."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    return "%d/%d" % (lunes.day, lunes.month)


def rango_texto(lunes):
    """«16–22 nov 2026» (mismo mes) o «26 oct – 1 nov 2026»."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    dom = lunes + dt.timedelta(days=6)
    if lunes.month == dom.month:
        return "%d–%d %s %d" % (lunes.day, dom.day, MESES_CORTOS[dom.month - 1], dom.year)
    return "%d %s – %d %s %d" % (lunes.day, MESES_CORTOS[lunes.month - 1], dom.day, MESES_CORTOS[dom.month - 1], dom.year)


def fecha_larga(d):
    """«lunes 23 de noviembre de 2026»."""
    return "%s %d de %s de %d" % (DIAS[d.weekday()], d.day, MESES[d.month - 1], d.year)


def corte_texto(lunes):
    """«22/11/2026 23:59 (Bogotá)»: el domingo de la semana."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    dom = lunes + dt.timedelta(days=6)
    return "%02d/%02d/%d 23:59 (Bogotá)" % (dom.day, dom.month, dom.year)


def festivos_en(lunes, festivos):
    """Los festivos (lista de 'AAAA-MM-DD') que caen en la semana de `lunes`."""
    if isinstance(lunes, str):
        lunes = dt.date.fromisoformat(lunes)
    dias = {str(lunes + dt.timedelta(days=i)) for i in range(7)}
    return sorted(f for f in festivos if f in dias)


# ----------------------------------------------------------------------------------------------- «Sin medición»
def sin_medicion(motivo, desde=None):
    """Valor de una métrica que no se pudo medir: se muestra «Sin medición» + motivo (+ desde)."""
    d = {"sin_medicion": str(motivo or "sin dato")}
    if desde:
        d["desde"] = str(desde)
    return d


def es_sm(v):
    return v is None or isinstance(v, dict) and "sin_medicion" in v


def num(v):
    """El número de una métrica, o None si es «Sin medición»."""
    if es_sm(v):
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return None if isinstance(v, float) and math.isnan(v) else v
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def texto_sm(v, con_desde=True):
    """«Sin medición: motivo · desde 23/11/2026»."""
    if v is None:
        return "Sin medición"
    t = "Sin medición: " + v.get("sin_medicion", "sin dato")
    if con_desde and v.get("desde"):
        try:
            d = dt.date.fromisoformat(v["desde"])
            t += " · desde %02d/%02d/%d" % (d.day, d.month, d.year)
        except ValueError:
            t += " · desde " + v["desde"]
    return t


# ----------------------------------------------------------------------------------------------- formato
def _miles(entero):
    return f"{entero:,}".replace(",", ".")


def fmt_num(v, dec=0, signo=False):
    """9.069 · 2.633.591 · 98,1 (dec=1) · +28.906 (signo). Negativos con −. «Sin medición» si no hay dato."""
    x = num(v)
    if x is None:
        return "Sin medición"
    neg = x < 0
    x = abs(x)
    if dec:
        r = round(x, dec)
        ent = int(r)
        frac = ("%.*f" % (dec, r)).split(".")[1]
        s = _miles(ent) + "," + frac
    else:
        s = _miles(int(round(x)))
    if neg and s.strip("0,.") != "":
        return MENOS + s
    if signo and s.strip("0,.") != "":
        return "+" + s
    return s


def fmt_pct(v, dec=1, signo=False):
    """98,1 % · +46,6 % · −14,3 % (con signo)."""
    x = num(v)
    if x is None:
        return "Sin medición"
    return fmt_num(x, dec, signo) + " %"


def fmt_usd(v, prefijo=True, signo=False):
    """USD 192,85 (siempre dos decimales)."""
    x = num(v)
    if x is None:
        return "Sin medición"
    s = fmt_num(x, 2, signo)
    return ("USD " + s) if prefijo else s


def fmt_corto(v):
    """Para etiquetas de barras: 2,84M · 751k · 9.069 · 192,85 si tiene decimales chicos."""
    x = num(v)
    if x is None:
        return "s/m"
    a = abs(x)
    if a >= 1_000_000:
        return fmt_num(x / 1_000_000, 2) + "M"
    if a >= 100_000:
        return fmt_num(x / 1000, 0) + "k"
    if a >= 1000 or float(x).is_integer():
        return fmt_num(x)
    return fmt_num(x, 2)


def variacion(act, ant):
    """Variación porcentual (float) o None si no hay dato o el anterior es 0."""
    a, b = num(act), num(ant)
    if a is None or b is None or b == 0:
        return None
    return (a - b) * 100.0 / abs(b)


def delta(act, ant):
    a, b = num(act), num(ant)
    if a is None or b is None:
        return None
    return a - b


def tendencia(act, ant, sentido="mas", umbral=3.0):
    """'verde' (mejora), 'rojo' (empeora), 'gris' (igual ±umbral % o métrica neutra) o None (sin dato).
    sentido: 'mas' = más es mejor, 'menos' = menos es mejor, 'neutra' = siempre gris."""
    a, b = num(act), num(ant)
    if a is None or b is None:
        return None
    if sentido == "neutra":
        return "gris"
    if b == 0:
        if a == 0:
            return "gris"
        sube = a > 0
    else:
        v = (a - b) * 100.0 / abs(b)
        if abs(v) <= umbral:
            return "gris"
        sube = v > 0
    if sentido == "menos":
        sube = not sube
    return "verde" if sube else "rojo"


def fmt_var(act, ant, dec=1):
    """«−14,3 %» o, si el anterior es 0, la diferencia absoluta «+4»; «s/d» sin dato."""
    v = variacion(act, ant)
    if v is not None:
        return fmt_pct(v, dec, signo=True)
    d = delta(act, ant)
    if d is None:
        return "s/d"
    return fmt_num(d, 0 if float(d).is_integer() else 2, signo=True) if d else "igual"


def explicador(top_act, top_ant, total_act, total_ant, umbral=0.5, completo_n=None):
    """Si UNA cuenta explica más de `umbral` de la variación total (mismo signo), devuelve
    {id, nombre, act, ant, delta, parte}. top_* = [{id, nombre, valor}] (las primeras N cuentas de cada foto).
    Una cuenta que falta en una lista solo se toma como 0 si esa lista está completa (len < completo_n)."""
    dt_ = delta(total_act, total_ant)
    if not dt_:
        return None
    a = {int(x["id"]): x for x in top_act or []}
    b = {int(x["id"]): x for x in top_ant or []}
    mejor = None
    for cid in set(a) | set(b):
        if cid in a and cid in b:
            va, vb = a[cid]["valor"], b[cid]["valor"]
        elif cid in a:
            if completo_n is not None and len(b) >= completo_n:
                continue
            va, vb = a[cid]["valor"], 0
        else:
            if completo_n is not None and len(a) >= completo_n:
                continue
            va, vb = 0, b[cid]["valor"]
        d = va - vb
        if d * dt_ <= 0:
            continue
        parte = d / dt_
        if parte > umbral and (mejor is None or parte > mejor["parte"]):
            nombre = (a.get(cid) or b.get(cid) or {}).get("nombre") or ""
            mejor = {"id": cid, "nombre": nombre, "act": va, "ant": vb, "delta": d, "parte": parte}
    return mejor
