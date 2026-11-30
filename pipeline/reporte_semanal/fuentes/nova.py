"""Dominio «Nova»: turnos cobrados en créditos (débitos nova_turn del libro de créditos, DB users) y, desde que la
clave nominal «jerry.reporte» está en ADMIN_ACCESS_KEYS de Nova (PR #1100), el uso real de assistant.usage_log
(costo, conversaciones, consultas exitosas, Soporte, tiempo de respuesta) y las respuestas útiles de assistant.feedback.

usage_log se lee por POST /api/admin/db/query (solo SELECT, timeout del lado de Nova) con la clave de
~/.hermes/secretos/NOVA_ADMIN_KEY_JERRY. Si la clave no existe o Nova contesta 401/403 (el PR no está desplegado), esas
métricas quedan «Sin medición» con el motivo, y el resto del dominio sale igual que antes. Sin cuentas internas
(user_id y cuenta_id). La clave nunca se imprime ni se guarda en la foto.
"""

import json
import os
import urllib.error
import urllib.request

from .. import util as U

URL = "https://assistant.funnelchat.app/api/admin/db/query"
CLAVE = os.path.expanduser("~/.hermes/secretos/NOVA_ADMIN_KEY_JERRY")
DESDE = "2026-11-23"
LIMITE_INTERNAS = 5000   # NOT IN con miles de ids sigue siendo una sola consulta corta sobre idx_usage_ts

USO = """SELECT count(*) FILTER (WHERE blocked_reason IS NULL) AS turnos_servidos,
       count(DISTINCT conversation_id) FILTER (WHERE blocked_reason IS NULL) AS conversaciones,
       count(DISTINCT coalesce(cuenta_id, user_id)) FILTER (WHERE blocked_reason IS NULL) AS cuentas_uso,
       coalesce(sum(cost_usd), 0) AS costo_usd,
       count(*) FILTER (WHERE blocked_reason IS NULL AND NOT had_error) AS exitosas,
       count(*) FILTER (WHERE had_error) AS errores,
       count(*) FILTER (WHERE promesa_falsa) AS promesas_falsas,
       count(*) FILTER (WHERE 'soporte' = ANY(domains)) AS soporte,
       count(*) FILTER (WHERE blocked_reason IS NOT NULL) AS bloqueados,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE blocked_reason IS NULL) AS p50_ms,
       percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) FILTER (WHERE blocked_reason IS NULL) AS p95_ms
FROM assistant.usage_log
WHERE ts >= '{A}+00' AND ts < '{B}+00'
  AND coalesce(user_id, 0) NOT IN ({il}) AND coalesce(cuenta_id, user_id, 0) NOT IN ({il})"""

FEEDBACK = """SELECT count(*) FILTER (WHERE rating > 0) AS utiles, count(*) FILTER (WHERE rating < 0) AS no_utiles
FROM assistant.feedback
WHERE ts >= '{A}+00' AND ts < '{B}+00' AND kind = 'message' AND coalesce(user_id, 0) NOT IN ({il})"""

USO_METRICAS = ("nova.conversaciones", "nova.cuentas_uso", "nova.costo_usd", "nova.costo_por_turno", "nova.pct_exitosas",
                "nova.errores", "nova.promesas_falsas", "nova.soporte", "nova.p50_s", "nova.p95_s", "nova.pct_utiles",
                "nova.valoraciones")


class SinAcceso(Exception):
    pass


def _consulta(sql, clave, tope_s=60):
    cuerpo = json.dumps({"sql": sql, "limit": 10}).encode()
    pedido = urllib.request.Request(URL, data=cuerpo, method="POST", headers={
        "Authorization": "Bearer " + clave, "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "jerry-reporte-semanal"})
    try:
        with urllib.request.urlopen(pedido, timeout=tope_s) as r:
            d = json.load(r)
    except urllib.error.HTTPError as ex:
        if ex.code in (401, 403):
            raise SinAcceso("Nova contesta %d a la clave «jerry.reporte» (falta desplegar el PR #1100)" % ex.code)
        raise RuntimeError("db/query de Nova devolvió HTTP %d" % ex.code)
    if not d.get("enabled", True):
        raise SinAcceso("Nova sin base (db/query deshabilitado)")
    cols, filas = d.get("columnas") or [], d.get("filas") or []
    if not filas:
        return {}
    f = filas[0]
    return dict(zip(cols, f)) if isinstance(f, (list, tuple)) else dict(f)


def _n(v, cast=float):
    try:
        return cast(v) if v is not None else 0
    except (TypeError, ValueError):
        return 0


def _uso(ctx, sem, M):
    if not os.path.exists(CLAVE):
        raise SinAcceso("hermes no tiene la clave de Nova (NOVA_ADMIN_KEY_JERRY)")
    clave = open(CLAVE).read().strip()
    ids = ctx.internas()["ids"][:LIMITE_INTERNAS]
    il = ",".join(str(int(i)) for i in ids) or "0"
    A, B = sem["A"], sem["B"]
    r = _consulta(USO.format(A=A, B=B, il=il), clave)
    servidos = _n(r.get("turnos_servidos"), int)
    costo = round(_n(r.get("costo_usd")), 2)
    M.update({
        "nova.conversaciones": _n(r.get("conversaciones"), int),
        "nova.cuentas_uso": _n(r.get("cuentas_uso"), int),
        "nova.costo_usd": costo,
        "nova.costo_por_turno": round(costo / servidos, 4) if servidos else 0.0,
        "nova.pct_exitosas": round(100.0 * _n(r.get("exitosas"), int) / servidos, 2) if servidos else 0.0,
        "nova.errores": _n(r.get("errores"), int),
        "nova.promesas_falsas": _n(r.get("promesas_falsas"), int),
        "nova.soporte": _n(r.get("soporte"), int),
        "nova.p50_s": round(_n(r.get("p50_ms")) / 1000.0, 1),
        "nova.p95_s": round(_n(r.get("p95_ms")) / 1000.0, 1),
    })
    fb = _consulta(FEEDBACK.format(A=A, B=B, il=il), clave)
    utiles, no_utiles = _n(fb.get("utiles"), int), _n(fb.get("no_utiles"), int)
    M["nova.valoraciones"] = utiles + no_utiles
    M["nova.pct_utiles"] = round(100.0 * utiles / (utiles + no_utiles), 1) if utiles + no_utiles else U.sin_medicion(
        "nadie valoró respuestas esa semana")


def medir(ctx, sem):
    il = ctx.il()
    A, B = sem["A"], sem["B"]
    u = ctx.base("users")
    fr = u.q("SELECT id FROM ai_quota_ledger_entries WHERE created_at < %s ORDER BY id DESC LIMIT 1", (A,))
    fid = fr[0]["id"] if fr else 0
    r = u.q("""SELECT COUNT(*) turnos, COUNT(DISTINCT user_id) cuentas, -SUM(quantity)/100 creditos,
          SUM(model LIKE 'gemini%%') gemini, SUM(model LIKE '%%fireworks%%' OR model LIKE '%%deepseek%%') deepseek
        FROM ai_quota_ledger_entries
        WHERE id > %s AND created_at >= %s AND created_at < %s AND type = 'debit'
          AND external_reference LIKE 'nova_turn:%%' AND user_id NOT IN (""" + il + ")", (fid, A, B))[0]
    M: dict = {
        "nova.turnos": int(r["turnos"] or 0),
        "nova.cuentas": int(r["cuentas"] or 0),
        "nova.creditos": round(r["creditos"] or 0),
        "nova.turnos_gemini": int(r["gemini"] or 0),
        "nova.turnos_deepseek": int(r["deepseek"] or 0),
    }
    M["nova.techo_usd"] = round(M["nova.creditos"] * ctx.cfg["ia"]["nova_usd_por_credito"], 2)
    try:
        _uso(ctx, sem, M)
    except Exception as ex:  # noqa: BLE001 — sin el uso real, los créditos salen igual
        motivo = str(ex) if isinstance(ex, SinAcceso) else "db/query de Nova falló (%s)" % type(ex).__name__
        ctx.log("nova: %s; uso real queda sin medición" % motivo)
        for k in USO_METRICAS:
            M[k] = U.sin_medicion(motivo, DESDE)
        return {"metricas": M, "reintentar": True}   # la corrida siguiente lo vuelve a intentar (corrida.py)
    return {"metricas": M}
