"""Dominio «Mensajes»: recibidos y enviados por origen y por canal (DB contacts messages + DB users devices/users).

Cuidado con el writer de producción (no hay réplica):
1. Frontera de ids por idx_created_at: lo = primer id con created_at >= lunes 05:00 UTC; hi = primer id insertado
   después del corte (lunes siguiente 05:30 Bogotá). Lo que entra tarde con fecha vieja queda fuera (se corta por id).
2. Agregado por rango de PK en tramos de 250.000 ids con pausa, con MAX_EXECUTION_TIME.
3. Antes del escaneo mira el ACU del cluster (si pasa de 64, espera).
4. Titular, internas y proveedor del número se cruzan en Python. Solo agregados; nunca texto ni teléfonos.
Definición: sin acciones, notas ni notificaciones (type 7, 8 y 17). Enviados own=1, recibidos own=0.
"""

import collections
import datetime as dt
import time

from ..sqlro import acu_contactos

PROV = {1: "zapi", 2: "meta", 3: "funapi", 4: "zapilite"}
ORIG = {"0": "auto", "1": "chat", "2": "difusion", "3": "ia"}
SQL_TRAMO = """SELECT DATE(created_at - INTERVAL 5 HOUR) dia, user_id, device_id, own, origin,
    CASE WHEN type IN (7, 8) THEN 'nota' WHEN type = 17 THEN 'notif' ELSE 'msg' END clase, COUNT(*) n
  FROM messages WHERE id >= %s AND id < %s AND created_at >= %s AND created_at < %s
  GROUP BY dia, user_id, device_id, own, origin, clase"""


def frontera(c, desde):
    """Primer id con created_at en [desde, desde + 10 min) (luego 2 h si no hubo nada)."""
    for minutos in (10, 120):
        hasta = (dt.datetime.fromisoformat(desde) + dt.timedelta(minutes=minutos)).strftime("%Y-%m-%d %H:%M:%S")
        r = c.q("SELECT MIN(id) id FROM messages WHERE created_at >= %s AND created_at < %s", (desde, hasta))
        if r and r[0]["id"]:
            return int(r[0]["id"])
    return None


def esperar_acu(ctx):
    m = ctx.cfg["medicion"]
    for i in range(m["acu_reintentos"] + 1):
        acu = acu_contactos()
        ctx.log("ACU contacts-tags-messages: %s" % acu)
        if acu is None or acu <= m["acu_max"]:
            return acu
        if i < m["acu_reintentos"]:
            time.sleep(m["acu_espera_s"])
    raise RuntimeError("el cluster contacts-tags-messages sigue por encima de %s ACU" % m["acu_max"])


def medir(ctx, sem):
    m = ctx.cfg["medicion"]
    internas = set(ctx.internas()["ids"])
    u = ctx.base("users")
    users = {int(r["id"]): (int(r["owner_id"]) if r["owner_id"] else None) for r in u.q("SELECT id, owner_id FROM users")}
    devs = {int(r["id"]): r["provider"] for r in u.q("SELECT id, provider FROM devices")}

    def titular(uid):
        o = users.get(uid)
        return o if o else uid

    c = ctx.base("contacts")
    lo = frontera(c, sem["A"])
    hi = frontera(c, sem["CORTE"])
    if hi is None:  # el corte todavía no llegó: hasta el último id de ahora
        hi = int(c.q("SELECT MAX(id) id FROM messages")[0]["id"]) + 1
    if lo is None:
        raise RuntimeError("no se encontró la frontera de ids del inicio de la semana")
    acu0 = esperar_acu(ctx)
    t0 = time.time()
    filas = collections.Counter()
    tramos = 0
    a = lo
    while a < hi:
        b = min(a + m["tramo_ids"], hi)
        for r in c.q(SQL_TRAMO, (a, b, sem["A"], sem["B"]), explicar=(tramos == 0)):
            filas[(str(r["dia"]), int(r["user_id"] or 0), r["device_id"], int(r["own"] or 0),
                   None if r["origin"] is None else str(r["origin"]), r["clase"])] += int(r["n"])
        tramos += 1
        a = b
        time.sleep(m["pausa_tramo_s"])
    seg = round(time.time() - t0, 1)
    R = collections.Counter()
    cuentas = collections.defaultdict(set)
    por_cuenta = {k: collections.Counter() for k in ("total", "enviados", "recibidos", "difusiones", "auto")}
    dias = collections.defaultdict(collections.Counter)
    for (dia, uid, did, own, orig, clase), n in filas.items():
        R["filas"] += n
        cta = titular(uid)
        if uid in internas or cta in internas:
            R["filas_internas"] += n
            continue
        prov = PROV.get(devs.get(int(did)) if did is not None else None, "sindev")
        if own == 1 and orig in ORIG:
            R["regla_quincenal_" + ORIG[orig]] += n
        if clase != "msg":
            R["excluidas"] += n
            R["excluidas_" + clase] += n
            continue
        canal = "meta" if prov == "meta" else "qr" if prov in ("zapi", "funapi", "zapilite") else "sindev"
        cuentas["activas"].add(cta)
        por_cuenta["total"][cta] += n
        if own == 1:
            R["enviados"] += n
            R["env_" + ORIG.get(orig, "sinorigen")] += n
            R["env_" + canal] += n
            R["envp_" + prov] += n
            cuentas["envian"].add(cta)
            cuentas["env_" + canal].add(cta)
            por_cuenta["enviados"][cta] += n
            if orig == "2":
                por_cuenta["difusiones"][cta] += n
            if orig == "0":
                por_cuenta["auto"][cta] += n
            dias[dia]["enviados"] += n
        else:
            R["recibidos"] += n
            R["rec_" + canal] += n
            R["recp_" + prov] += n
            cuentas["reciben"].add(cta)
            por_cuenta["recibidos"][cta] += n
            dias[dia]["recibidos"] += n
    M = {
        "mensajes.total": R["enviados"] + R["recibidos"],
        "mensajes.enviados": R["enviados"],
        "mensajes.recibidos": R["recibidos"],
        "mensajes.cuentas_activas": len(cuentas["activas"]),
        "mensajes.cuentas_envian": len(cuentas["envian"]),
        "mensajes.cuentas_reciben": len(cuentas["reciben"]),
        "mensajes.excluidas": R["excluidas"],
        "mensajes.filas_internas": R["filas_internas"],
        "mensajes.regla_quincenal_auto": R["regla_quincenal_auto"],
    }
    for k in ("auto", "difusion", "chat", "ia", "sinorigen", "meta", "qr", "sindev"):
        M["mensajes.env_" + k] = R["env_" + k]
    for k in ("meta", "qr", "sindev"):
        M["mensajes.rec_" + k] = R["rec_" + k]
    for k in ("funapi", "zapilite", "zapi"):
        M["mensajes.envp_" + k] = R["envp_" + k]
        M["mensajes.recp_" + k] = R["recp_" + k]
    tot_dif = sum(por_cuenta["difusiones"].values())
    if tot_dif:
        M["mensajes.concentracion_top10_difusiones_pct"] = round(
            100.0 * sum(v for _, v in por_cuenta["difusiones"].most_common(10)) / tot_dif, 1)
    top_ids = set()
    tops = {}
    for k, cnt in por_cuenta.items():
        tops[k] = [{"id": i, "valor": v} for i, v in cnt.most_common(30)]
        top_ids |= {x["id"] for x in tops[k]}
    nombres = {}
    if top_ids:
        for r in u.q("SELECT id, name FROM users WHERE id IN (%s)" % ",".join(str(i) for i in sorted(top_ids))):
            nombres[int(r["id"])] = (r["name"] or "").strip()[:40]
    for k in tops:
        for x in tops[k]:
            x["nombre"] = nombres.get(x["id"], "")
    D = {
        "por_dia": {d: dict(v) for d, v in sorted(dias.items())},
        "escaneo": {"lo": lo, "hi": hi, "tramos": tramos, "segundos": seg, "acu_antes": acu0,
                    "rango_ids": hi - lo, "filas_leidas": R["filas"]},
        "excluidas_por_clase": {"nota": R["excluidas_nota"], "notif": R["excluidas_notif"]},
    }
    salida = {"metricas": M, "detalle": {"mensajes": D}, "top_cuentas": {"mensajes." + k: v for k, v in tops.items()},
              "corte_ids": {"messages_lo": lo, "messages_hi": hi}}
    if sem.get("foto_viva"):
        fd = u.q("""SELECT d.provider, COUNT(*) total, SUM(d.connected = 1) conectados,
              SUM(d.connected = 1 AND d.user_id NOT IN (""" + ctx.il() + """)) conectados_externos,
              COUNT(DISTINCT CASE WHEN d.connected = 1 AND d.user_id NOT IN (""" + ctx.il() + """) THEN COALESCE(u.owner_id, u.id) END) cuentas
            FROM devices d JOIN users u ON u.id = d.user_id WHERE d.retired_at IS NULL GROUP BY d.provider""")
        salida["fotos"] = {"devices_por_proveedor": fd}
        for r in fd:
            n = PROV.get(r["provider"], str(r["provider"]))
            M["mensajes.numeros_" + n] = int(r["conectados"] or 0)
            M["mensajes.numeros_" + n + "_externos"] = int(r["conectados_externos"] or 0)
    return salida
