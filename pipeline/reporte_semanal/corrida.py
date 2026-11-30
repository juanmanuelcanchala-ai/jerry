"""Medición de una semana: lee la foto, mide solo las fuentes que no están en ok (hasta N intentos con espera) y guarda
fuente por fuente. Una fuente que falla queda «Sin medición» con su motivo: la corrida no aborta."""

import datetime as dt
import importlib
import time
import traceback

from . import contexto, foto, util
from .sqlro import PlanInseguro

FUENTES = ["ia", "mensajes", "api", "pagos", "nova", "comunidades", "infra", "github"]


def _motivo(e):
    if isinstance(e, PlanInseguro):
        return "plan inseguro (%s)" % e
    t = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    for s in ("password", "pass=", "secret", "token"):
        if s in t.lower():
            return type(e).__name__
    return t[:160]


def medir_semana(ctx, lunes, fuentes=None, forzar=False, intentos=None, esperas=None, solo_reintentar=False):
    """solo_reintentar: mide únicamente las fuentes que quedaron marcadas «reintentar» (midieron con un hueco que se
    destraba solo, p. ej. Nova sin la clave nominal todavía); no crea fotos ni mide fuentes nuevas."""
    cfg = ctx.cfg
    sem = contexto.semana(lunes, cfg)
    sem["foto_viva"] = (ctx.ahora.replace(tzinfo=None) - sem["corte"]) < dt.timedelta(days=8)
    f = foto.leer(ctx.estado, sem["lunes"]) or foto.nueva(sem["lunes"], cfg)
    intentos = intentos or cfg["medicion"]["intentos_fuente"]
    esperas = esperas if esperas is not None else cfg["medicion"]["esperas_reintento_s"]
    for nombre in fuentes or FUENTES:
        st = f["fuentes"].get(nombre) or {}
        if solo_reintentar and not st.get("reintentar"):
            continue
        if st.get("ok") and not st.get("reintentar") and not forzar:
            continue
        mod = importlib.import_module(".fuentes." + nombre, __package__)
        hechos = int(st.get("intentos") or 0)
        for i in range(intentos):
            t0 = time.time()
            try:
                if not f["internas"]:
                    it = ctx.internas()
                    f["internas"] = {"cuentas": it["cuentas"], "titulares": it["titulares"], "sha256": it["sha256"]}
                r = mod.medir(ctx, sem)
                for k in ("metricas", "top_cuentas", "fotos", "corte_ids", "issues", "prs"):
                    if r.get(k):
                        f[k].update(r[k])
                for k, v in (r.get("detalle") or {}).items():
                    f["detalle"][k] = v
                f["fuentes"][nombre] = {"ok": True, "intentos": hechos + i + 1, "s": round(time.time() - t0, 1),
                                        "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                if r.get("reintentar"):
                    f["fuentes"][nombre]["reintentar"] = True
                ctx.log("fuente %s %s: ok en %.1fs" % (nombre, sem["lunes"], time.time() - t0))
                break
            except Exception as e:  # noqa: BLE001 — una fuente que falla no tumba la corrida
                mot = _motivo(e)
                ctx.log("fuente %s %s: falló (%s)\n%s" % (nombre, sem["lunes"], mot, traceback.format_exc(limit=3)))
                f["fuentes"][nombre] = {"ok": False, "intentos": hechos + i + 1, "s": round(time.time() - t0, 1),
                                        "motivo": mot, "desde": str(dt.date.today()),
                                        "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
                if isinstance(e, PlanInseguro):
                    break
                if i < intentos - 1:
                    time.sleep(esperas[min(i, len(esperas) - 1)] if esperas else 0)
        f["tomada"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        atraso = ctx.ahora.replace(tzinfo=None) - sem["corte"]
        f["origen"] = "medicion" if atraso < dt.timedelta(hours=24) else "recalculo-%s" % ctx.ahora.strftime("%d%b").lower()
        foto.guardar(ctx.estado, f)
    return f


def fotos_evolutivo(estado, lunes, n=6):
    return [foto.leer(estado, x) for x in util.semanas_hasta(lunes, n)]
