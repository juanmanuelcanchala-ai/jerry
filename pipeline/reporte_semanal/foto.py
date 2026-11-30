"""Foto semanal: <estado>/<lunes>.json (p. ej. 2026-11-16.json). Escritura atómica (tmp + rename), esquema versionado.

Solo guarda agregados: nunca teléfonos, correos ni texto de mensajes. Una semana cerrada no se recalcula: el
evolutivo sale de las 6 últimas fotos.
"""

import datetime as dt
import json
import os

from . import util

VERSION = 1


def ruta(estado, lunes):
    return os.path.join(estado, "%s.json" % lunes)


def nueva(lunes, cfg):
    a, b = util.rango_utc(lunes)
    return {
        "version": VERSION,
        "semana": util.semana_iso(lunes),
        "lunes": str(lunes),
        "desde_utc": util.iso_z(a),
        "hasta_utc": util.iso_z(b),
        "corte_ids": {},
        "tomada": None,
        "origen": "medicion",
        "internas": {},
        "fuentes": {},
        "metricas": {},
        "detalle": {},
        "fotos": {},
        "top_cuentas": {},
        "issues": {},
        "prs": {},
    }


def leer(estado, lunes):
    p = ruta(estado, lunes)
    if not os.path.exists(p):
        return None
    d = json.load(open(p))
    if d.get("version") != VERSION:
        raise ValueError("foto %s con versión %s (se espera %s)" % (p, d.get("version"), VERSION))
    return d


def guardar(estado, f):
    os.makedirs(estado, exist_ok=True)
    f["actualizada"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    p = ruta(estado, f["lunes"])
    tmp = p + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(f, fh, ensure_ascii=False, indent=1, sort_keys=False)
    os.replace(tmp, p)
    return p


def metrica(f, clave, motivo_si_falta=None):
    """El valor de `clave` en la foto `f`, o un «Sin medición» con el motivo de su fuente si no está."""
    if f is None:
        return util.sin_medicion(motivo_si_falta or "no hay foto de esa semana")
    v = f.get("metricas", {}).get(clave)
    if v is not None:
        return v
    dom = clave.split(".")[0]
    for nombre, st in (f.get("fuentes") or {}).items():
        if nombre == dom and not st.get("ok"):
            return util.sin_medicion(st.get("motivo") or "la fuente falló", st.get("desde"))
    return util.sin_medicion(motivo_si_falta or "no se midió esa semana")


def serie(fotos, clave, motivo_si_falta=None):
    """La serie de `clave` en las fotos (lista alineada con las semanas; None = no hay foto)."""
    return [metrica(f, clave, motivo_si_falta) for f in fotos]
