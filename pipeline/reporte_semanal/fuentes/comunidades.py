"""Dominio «Comunidades»: mensajes programados a grupos y sus entregas (DB groups).

Desde el 23-nov hermes lee groups con el usuario jerry_ro (solo SELECT sobre la base de la app) por el túnel del
jumpbox. scheduled_messages no tiene índice por send_at y message_deliveries pesa ~68 GB con índice
(scheduled_message_id, …): se acota scheduled_messages por rango de PK (búsqueda binaria por created_at, 45 días antes
de la semana) y las entregas se cuentan por scheduled_message_id en tramos. Sin cuentas internas.
La IA de campañas (campaign_ai_usage_daily) y los casos de soporte quedan «Sin medición» por ahora.
"""

import datetime as dt

DESDE = "2026-11-23"
EJECUTADOS = (2, 3, 6)   # SUCCESS, FAILED, PARTIALLY_FAILED (ScheduleMessageStatusEnum)
FALLIDO, PARCIAL = 3, 6
TRAMO = 400


def _primer_id_desde(g, cuando):
    """El primer id de scheduled_messages con created_at >= cuando (búsqueda binaria por la PK)."""
    r = g.q("SELECT MIN(id) lo, MAX(id) hi FROM scheduled_messages")[0]
    lo, hi = int(r["lo"] or 0), int(r["hi"] or 0)
    while lo < hi:
        mid = (lo + hi) // 2
        x = g.q("SELECT id, created_at FROM scheduled_messages WHERE id >= %s ORDER BY id LIMIT 1", (mid,))
        if not x:
            hi = mid
            continue
        if str(x[0]["created_at"]) >= cuando:
            hi = mid
        else:
            lo = int(x[0]["id"]) + 1
    return lo


def medir(ctx, sem):
    il = ctx.il()
    A, B = sem["A"], sem["B"]
    g = ctx.base("groups")
    desde = (sem["a"] - dt.timedelta(days=45)).strftime("%Y-%m-%d %H:%M:%S")
    lo = _primer_id_desde(g, desde)
    filas = g.q("SELECT id, user_id, status FROM scheduled_messages WHERE id >= %s AND send_at >= %s AND send_at < %s "
                "AND deleted_at IS NULL AND status <> 8 AND user_id NOT IN (" + il + ")", (lo, A, B))
    ejec = [f for f in filas if int(f["status"]) in EJECUTADOS]
    ids = [int(f["id"]) for f in ejec]
    total = ok = 0
    for i in range(0, len(ids), TRAMO):
        parte = ids[i:i + TRAMO]
        r = g.q("SELECT COUNT(*) n, SUM(error_type IS NULL AND (status_code IS NULL OR status_code < 400)) ok "
                "FROM message_deliveries WHERE scheduled_message_id IN (" + ",".join(str(x) for x in parte) + ")",
                explicar=(i == 0))[0]   # el plan es el mismo en todos los tramos
        total += int(r["n"] or 0)
        ok += int(r["ok"] or 0)
    fallidos = sum(1 for f in ejec if int(f["status"]) == FALLIDO)
    parciales = sum(1 for f in ejec if int(f["status"]) == PARCIAL)
    M = {
        "comunidades.usuarios_activos": len({int(f["user_id"]) for f in ejec}),
        "comunidades.programados": len(ejec),
        "comunidades.envios": ok,
        "comunidades.envios_fallidos": total - ok,
        "comunidades.pct_fallo": round(100.0 * fallidos / len(ejec), 2) if ejec else 0.0,
        "comunidades.parciales": parciales,
        "comunidades.ia_usd": {"sin_medicion": "falta mapear campaign_ai_usage_daily (costo de IA de campañas)", "desde": DESDE},
        "comunidades.casos_soporte": {"sin_medicion": "el generador v1 no lee Notion (312 de 500 filas sin fecha legible)",
                                      "desde": DESDE},
    }
    return {"metricas": M}
